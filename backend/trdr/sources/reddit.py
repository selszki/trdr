"""Reddit listing normalizer.

Posts are observations, not instructions. The text is untrusted and the
normalized metric is a mention count, never a trade trigger by itself.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from trdr.sources._common import JsonTransport, get_json, payload_hash


_SUBREDDIT = re.compile(r"[A-Za-z0-9_]{1,64}\Z")


def normalize_reddit_listing(
    payload: dict[str, Any], *, subreddit: str
) -> list[dict[str, Any]]:
    if not subreddit or not _SUBREDDIT.fullmatch(subreddit):
        raise ValueError("subreddit must be a valid name")
    try:
        children = payload["data"]["children"]
    except (KeyError, TypeError):
        raise ValueError("reddit payload missing data.children") from None
    if not isinstance(children, list):
        raise ValueError("reddit children must be an array")
    snapshot_hash = payload_hash(payload)

    rows: list[dict[str, Any]] = []
    for child in children:
        if not isinstance(child, dict) or not isinstance(child.get("data"), dict):
            raise ValueError("reddit child must contain a data object")
        data = child["data"]
        for field in ("id", "title", "created_utc"):
            if field not in data:
                raise ValueError(f"reddit post missing {field}")
        try:
            created = datetime.fromtimestamp(
                float(data["created_utc"]), tz=timezone.utc
            )
        except (TypeError, ValueError, OSError):
            raise ValueError("reddit created_utc is invalid") from None
        post_id = str(data["id"])
        permalink = data.get("permalink")
        url = (
            f"https://www.reddit.com{permalink}"
            if isinstance(permalink, str) and permalink.startswith("/")
            else f"https://www.reddit.com/comments/{post_id}"
        )
        metadata = {
            "subreddit": subreddit,
            "post_id": post_id,
            "title": str(data["title"])[:500],
        }
        for key in ("author", "score", "num_comments"):
            if data.get(key) is not None:
                metadata[key] = str(data[key])
        rows.append(
            {
                "metric": "reddit:mentions",
                "value": "1",
                "unit": "count",
                "period_end": created.date(),
                "published_at": created,
                "available_at": created,
                "source_url": url,
                "label": "fact",
                "provider": "reddit",
                "source_id": f"reddit:{subreddit}:{post_id}:{snapshot_hash[:16]}",
                "payload_hash": snapshot_hash,
                "metadata": metadata,
            }
        )
    return rows


class RedditSource:
    def __init__(
        self,
        *,
        user_agent: str,
        transport: JsonTransport = get_json,
        timeout: float = 15.0,
    ):
        if not user_agent or not user_agent.strip():
            raise ValueError("user_agent must identify the application and contact")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.user_agent = user_agent
        self.transport = transport
        self.timeout = timeout

    def fetch(self, subreddit: str, *, limit: int = 100) -> dict[str, Any]:
        if not subreddit or not _SUBREDDIT.fullmatch(subreddit):
            raise ValueError("subreddit must be a valid name")
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        url = f"https://www.reddit.com/r/{subreddit}/new.json?limit={limit}"
        try:
            return self.transport(
                url, {"User-Agent": self.user_agent, "Accept": "application/json"}, self.timeout
            )
        except Exception:
            raise RuntimeError("Reddit listing fetch failed") from None
