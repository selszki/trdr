"""Verify Alpaca paper credentials from an env file without printing secrets.

Usage:
    python3 scripts/verify_alpaca_paper.py [--env ~/.trdr/paper.env] [--base-url ...]

The endpoint base should be ``https://paper-api.alpaca.markets/v2``; the script
appends ``/account``.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import urllib.error
import urllib.request


def load_env(path: str) -> dict[str, str]:
    values: dict[str, str] = {}
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=os.path.expanduser("~/.trdr/paper.env"))
    parser.add_argument(
        "--base-url", default="https://paper-api.alpaca.markets/v2"
    )
    args = parser.parse_args(argv)

    try:
        values = load_env(args.env)
    except OSError as exc:
        print(f"cannot read {args.env}: {exc.strerror}", file=sys.stderr)
        return 1

    key = values.get("TRDR_PAPER_ALPACA_KEY_ID", "")
    secret = values.get("TRDR_PAPER_ALPACA_SECRET_KEY", "")
    if not key or not secret:
        print("missing TRDR_PAPER_ALPACA_KEY_ID or TRDR_PAPER_ALPACA_SECRET_KEY")
        return 1

    try:
        mode = stat.S_IMODE(os.stat(args.env).st_mode)
        if mode & 0o077:
            print(f"warning: {args.env} is mode {oct(mode)}; expected 600")
    except OSError:
        pass

    url = args.base_url.rstrip("/") + "/account"
    request = urllib.request.Request(
        url,
        headers={
            "APCA-API-KEY-ID": key,
            "APCA-API-SECRET-KEY": secret,
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        print(f"account HTTP {exc.code}")
        if exc.code in (401, 403):
            print("check that these are PAPER keys")
        return 1
    except Exception as exc:
        print(f"request failed: {type(exc).__name__}")
        return 1

    print("account HTTP 200")
    for field in (
        "status",
        "currency",
        "account_blocked",
        "trading_blocked",
        "pattern_day_trader",
        "buying_power",
        "cash",
    ):
        if field in payload:
            print(f"{field}: {payload[field]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
