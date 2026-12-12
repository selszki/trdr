"""Apify actor adapter: run an actor, read its dataset, normalize items.

The token travels in an Authorization header, never in a URL or an error
message. Scraped text is untrusted data; mention counts are weak signals and
company profiles are research context, not price signals.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

import httpx

from trdr.sources._common import payload_hash


class ApifyError(RuntimeError):
    """A redacted Apify failure."""


class ApifyClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = "https://api.apify.com/v2",
        client: httpx.Client | None = None,
        timeout: float = 60.0,
    ):
        if not token or not token.strip():
            raise ValueError("Apify token is required")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._client = client
        self._timeout = timeout

    def run_actor(
        self,
        actor_id: str,
        input_data: Mapping[str, Any],
        *,
        wait_seconds: int = 120,
        limit: int = 1000,
    ) -> dict[str, Any]:
        """Run an actor and return its run metadata plus dataset items."""

        if not actor_id or "/" not in actor_id and "~" not in actor_id:
            raise ValueError("actor_id must look like owner/actor")
        if wait_seconds < 0:
            raise ValueError("wait_seconds must not be negative")
        if not 1 <= limit <= 10_000:
            raise ValueError("limit must be between 1 and 10000")

        actor_path = actor_id.replace("/", "~")
        run = self._request(
            "POST",
            f"/acts/{actor_path}/runs",
            params={"waitForFinish": wait_seconds},
            json_body=dict(input_data),
        )
        data = run.get("data") if isinstance(run, dict) else None
        if not isinstance(data, dict) or not data.get("id") or not data.get("defaultDatasetId"):
            raise ApifyError("Apify run response is missing run or dataset id")
        dataset_id = str(data["defaultDatasetId"])
        items = self._request(
            "GET",
            f"/datasets/{dataset_id}/items",
            params={"format": "json", "clean": "true", "limit": limit},
        )
        if not isinstance(items, list):
            raise ApifyError("Apify dataset items must be a JSON array")
        return {
            "run_id": str(data["id"]),
            "status": str(data.get("status", "UNKNOWN")),
            "dataset_id": dataset_id,
            "items": items,
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
    ) -> Any:
        url = f"{self._base_url}{path}"
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
        }
        try:
            if self._client is not None:
                response = self._client.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=json_body,
                    timeout=self._timeout,
                )
            else:
                response = httpx.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=json_body,
                    timeout=self._timeout,
                )
        except httpx.HTTPError:
            raise ApifyError("Apify request failed") from None
        if response.status_code >= 400:
            raise ApifyError(
                f"Apify request failed with status {response.status_code}"
            )
        try:
            return response.json()
        except ValueError:
            raise ApifyError("Apify returned a non-JSON response") from None


def normalize_apify_mentions(
    items: Iterable[Mapping[str, Any]],
    *,
    platform: str,
    query: str,
    instrument_id: str,
    source_url: str = "https://apify.com/",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Turn actor items into mention-count observations."""

    if not platform or not query or not instrument_id:
        raise ValueError("platform, query and instrument_id are required")
    materialized = [dict(item) for item in items]
    payload = {"platform": platform, "query": query, "items": materialized}
    snapshot_hash = payload_hash(payload)

    rows: list[dict[str, Any]] = []
    for item in materialized:
        observed_at = _timestamp(item)
        identifier = str(
            item.get("id")
            or item.get("post_id")
            or item.get("url")
            or f"{query}:{observed_at.isoformat()}"
        )
        metadata = {
            "platform": platform,
            "query": query,
            "instrument_id": instrument_id,
            "item_id": identifier,
        }
        for key in ("author", "username", "score", "likes", "comments"):
            if item.get(key) is not None:
                metadata[key] = str(item[key])
        text = item.get("text") or item.get("title") or item.get("caption")
        if text:
            metadata["text"] = str(text)[:280]
        rows.append(
            {
                "metric": f"apify:{platform}:mentions",
                "value": "1",
                "unit": "count",
                "period_end": observed_at.date(),
                "published_at": observed_at,
                "available_at": observed_at,
                "source_url": str(item.get("url") or item.get("link") or source_url),
                "label": "fact",
                "provider": "apify",
                "source_id": f"apify:{platform}:{query}:{identifier}:{snapshot_hash[:16]}",
                "payload_hash": snapshot_hash,
                "metadata": metadata,
            }
        )
    return payload, rows


def company_profiles(
    items: Iterable[Mapping[str, Any]],
) -> list[dict[str, str]]:
    """Extract canonical private-company research fields from actor items."""

    profiles: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("Apify company item must be a mapping")
        name = _first(item, "name", "company_name", "organization_name")
        if not name:
            raise ValueError("Apify company item is missing a name")
        profiles.append(
            {
                "name": name,
                "domain": _first(item, "domain", "website", "website_url", "url") or "",
                "description": _first(
                    item, "description", "short_description", "about"
                )
                or "",
                "funding": _first(
                    item, "funding_total", "total_funding", "funding"
                )
                or "",
                "employees": _first(
                    item, "employee_count", "employees", "num_employees"
                )
                or "",
                "location": _first(
                    item, "location", "headquarters", "hq"
                )
                or "",
                "linkedin": _first(item, "linkedin_url", "linkedin") or "",
            }
        )
    return profiles


def _first(item: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = item.get(key)
        if value not in (None, ""):
            return str(value)
    return None


def _timestamp(item: Mapping[str, Any]) -> datetime:
    for key in ("timestamp", "created_at", "createdAt", "publishedAt", "date", "time"):
        value = item.get(key)
        if value is None:
            continue
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            seconds = float(value)
            if abs(seconds) > 10_000_000_000:
                seconds /= 1000
            try:
                return datetime.fromtimestamp(seconds, tz=timezone.utc)
            except (ValueError, OSError):
                continue
        if isinstance(value, str):
            normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
            try:
                parsed = datetime.fromisoformat(normalized)
            except ValueError:
                continue
            if parsed.utcoffset() is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
    raise ValueError("Apify item has no parseable timestamp")


def ingest_apify_mentions(
    store: Any,
    client: ApifyClient,
    actor_id: str,
    input_data: Mapping[str, Any],
    *,
    platform: str,
    query: str,
    instrument_id: str,
    retrieved_at: datetime,
    ingested_at: datetime,
    wait_seconds: int = 120,
    limit: int = 1000,
) -> int:
    from trdr.ingest.observations import ingest_normalized_rows

    result = client.run_actor(
        actor_id, input_data, wait_seconds=wait_seconds, limit=limit
    )
    payload, rows = normalize_apify_mentions(
        result["items"],
        platform=platform,
        query=query,
        instrument_id=instrument_id,
    )
    return ingest_normalized_rows(
        store,
        provider="apify",
        source_id=f"apify:{platform}:{query}:{result['run_id']}",
        source_url=f"https://console.apify.com/actors/runs/{result['run_id']}",
        payload=payload,
        rows=rows,
        instrument_id=instrument_id,
        retrieved_at=retrieved_at,
        ingested_at=ingested_at,
    )


def apify_company_note_body(profile: Mapping[str, Any]) -> str:
    return json.dumps(dict(profile), sort_keys=True, separators=(",", ":"))


def ingest_apify_companies(
    knowledge: Any,
    client: ApifyClient,
    actor_id: str,
    input_data: Mapping[str, Any],
    *,
    available_at: datetime,
    topic_prefix: str = "crunchbase",
    wait_seconds: int = 120,
    limit: int = 1000,
    actor: str = "apify",
) -> int:
    """Run a company actor and write one hashed knowledge note per company."""

    result = client.run_actor(
        actor_id, input_data, wait_seconds=wait_seconds, limit=limit
    )
    profiles = company_profiles(result["items"])
    for index, profile in enumerate(profiles):
        body = dict(profile)
        body["provenance"] = {
            "actor_id": actor_id,
            "run_id": result["run_id"],
            "dataset_id": result["dataset_id"],
        }
        note_id = "note-" + hashlib.sha256(
            f"apify:{result['run_id']}:{profile['name']}".encode()
        ).hexdigest()[:24]
        knowledge.add_note(
            topic=f"{topic_prefix}: {profile['name']}",
            body=apify_company_note_body(body),
            label="fact",
            evidence_ids=(
                f"apify:{result['run_id']}:{result['dataset_id']}:{index}",
            ),
            available_at=available_at,
            note_id=note_id,
            actor=actor,
        )
    return len(profiles)
