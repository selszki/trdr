"""Alpaca corporate-actions announcements.

The endpoint is part of the Alpaca Trading API. Announcements are normalized
into dated events; split/dividend events can be mapped to the replay contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

import httpx

from trdr.broker.alpaca import LIVE_BASE_URL, PAPER_BASE_URL
from trdr.replay import CorporateAction


class AlpacaCorporateActionsError(RuntimeError):
    """A redacted corporate-actions failure."""


@dataclass(frozen=True)
class CorporateActionEvent:
    event_id: str
    action_type: str
    symbol: str
    cusip: str | None
    ex_date: date | None
    record_date: date | None
    payable_date: date | None
    rate: Decimal | None
    old_rate: Decimal | None
    new_rate: Decimal | None
    raw: dict[str, Any]


class AlpacaCorporateActionsClient:
    def __init__(
        self,
        key_id: str,
        secret_key: str,
        *,
        stage: str = "paper",
        base_url: str | None = None,
        client: httpx.Client | None = None,
        timeout: float = 20.0,
    ):
        if not key_id or not secret_key:
            raise ValueError("Alpaca key_id and secret_key are required")
        if stage not in ("paper", "live"):
            raise ValueError("stage must be paper or live")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self._key_id = key_id
        self._secret_key = secret_key
        self._base_url = (
            base_url
            or (PAPER_BASE_URL if stage == "paper" else LIVE_BASE_URL)
        ).rstrip("/")
        self._client = client
        self._timeout = timeout

    def fetch(
        self,
        *,
        since: date | None = None,
        until: date | None = None,
        types: tuple[str, ...] = ("dividend", "split", "merger", "spin_off"),
        symbol: str | None = None,
        page_size: int = 100,
        max_pages: int = 10,
    ) -> dict[str, Any]:
        if page_size < 1 or page_size > 1000:
            raise ValueError("page_size must be between 1 and 1000")
        if max_pages < 1:
            raise ValueError("max_pages must be at least 1")
        if not types:
            raise ValueError("types must not be empty")

        announcements: list[Any] = []
        token: str | None = None
        for _ in range(max_pages):
            params: dict[str, Any] = {
                "ca_types": ",".join(types),
                "page_size": page_size,
            }
            if since is not None:
                params["since"] = since.isoformat()
            if until is not None:
                params["until"] = until.isoformat()
            if symbol is not None:
                params["symbol"] = symbol
            if token is not None:
                params["page_token"] = token
            payload = self._request("/v2/corporate_actions/announcements", params)
            page = payload.get("announcements")
            if not isinstance(page, list):
                raise AlpacaCorporateActionsError(
                    "corporate-actions response missing announcements"
                )
            announcements.extend(page)
            token = payload.get("next_page_token")
            if not token:
                break
        else:
            raise AlpacaCorporateActionsError(
                "corporate-actions pagination exceeded max_pages"
            )
        return {"announcements": announcements}

    def _request(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "APCA-API-KEY-ID": self._key_id,
            "APCA-API-SECRET-KEY": self._secret_key,
            "Accept": "application/json",
        }
        url = f"{self._base_url}{path}"
        try:
            if self._client is not None:
                response = self._client.request(
                    "GET", url, headers=headers, params=params, timeout=self._timeout
                )
            else:
                response = httpx.request(
                    "GET", url, headers=headers, params=params, timeout=self._timeout
                )
        except httpx.HTTPError:
            raise AlpacaCorporateActionsError("corporate-actions request failed") from None
        if response.status_code >= 400:
            raise AlpacaCorporateActionsError(
                f"corporate-actions request failed with status {response.status_code}"
            )
        payload = response.json()
        if not isinstance(payload, dict):
            raise AlpacaCorporateActionsError(
                "corporate-actions response is not an object"
            )
        return payload


def normalize_corporate_actions(
    payload: Mapping[str, Any],
) -> list[CorporateActionEvent]:
    announcements = payload.get("announcements")
    if not isinstance(announcements, list):
        raise ValueError("payload must contain an announcements array")
    events: list[CorporateActionEvent] = []
    for item in announcements:
        if not isinstance(item, Mapping):
            raise ValueError("announcement must be an object")
        event_id = str(item.get("id") or item.get("announcement_id") or "")
        symbol = str(item.get("symbol") or "")
        if not event_id or not symbol:
            raise ValueError("announcement requires id and symbol")
        action = str(
            item.get("ca_type")
            or item.get("type")
            or item.get("action_type")
            or "unknown"
        ).lower()
        events.append(
            CorporateActionEvent(
                event_id=event_id,
                action_type=action,
                symbol=symbol,
                cusip=None if item.get("cusip") in (None, "") else str(item["cusip"]),
                ex_date=_date(item.get("ex_date")),
                record_date=_date(item.get("record_date")),
                payable_date=_date(item.get("payable_date")),
                rate=_decimal(item.get("rate")),
                old_rate=_decimal(item.get("old_rate")),
                new_rate=_decimal(item.get("new_rate")),
                raw=dict(item),
            )
        )
    return events


def to_replay_action(
    event: CorporateActionEvent,
    *,
    instrument_id: str,
    effective_at: Any,
    available_at: Any,
    ingested_at: Any,
    published_at: Any,
) -> CorporateAction:
    if "split" in event.action_type:
        if not event.old_rate or not event.new_rate or event.old_rate <= 0:
            raise ValueError("split announcement needs positive old_rate and new_rate")
        kind = "split"
        amount = event.new_rate / event.old_rate
    elif "dividend" in event.action_type:
        if event.rate is None:
            raise ValueError("dividend announcement needs a rate")
        kind = "dividend"
        amount = event.rate
    else:
        raise ValueError("unsupported corporate action for replay")
    return CorporateAction(
        action_id=event.event_id,
        instrument_id=instrument_id,
        kind=kind,
        effective_at=effective_at,
        available_at=available_at,
        amount=amount,
        ingested_at=ingested_at,
        published_at=published_at,
    )


def _date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ValueError("corporate action date must be ISO") from None


def _decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("corporate action rate must be numeric") from None
    if not result.is_finite():
        raise ValueError("corporate action rate must be finite")
    return result
