"""Read-only provider smoke checks. Secrets are never printed.

By default this only reports which providers are configured. Pass ``--run`` to
perform one small read against SEC submissions and FRED observations when the
required configuration is present. No broker, no Apify run and no model call is
made.
"""

from __future__ import annotations

import argparse
import os
import sys

from trdr.sources.congress import CongressDisclosureSource
from trdr.sources.edgar import SecSubmissionsSource
from trdr.sources.fred import FredSource


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="perform one read")
    args = parser.parse_args(argv)

    fred_key = os.getenv("FRED_API_KEY")
    sec_user_agent = os.getenv("TRDR_SEC_USER_AGENT")
    congress = CongressDisclosureSource.from_env()
    apify = os.getenv("APIFY_TOKEN")

    print("provider            configured")
    print(f"FRED                {'yes' if fred_key else 'no'}")
    print(f"SEC                 {'yes' if sec_user_agent else 'no'}")
    print(f"congress API        {'yes' if congress else 'no'}")
    print(f"Apify token         {'yes' if apify else 'no'}")
    print("OpenBB SDK          optional, not checked here")

    if not args.run:
        return 0

    failures = 0
    if sec_user_agent:
        try:
            SecSubmissionsSource(user_agent=sec_user_agent).fetch(320193)
            print("SEC submissions     ok")
        except Exception as exc:
            print(f"SEC submissions     failed: {type(exc).__name__}")
            failures += 1
    if fred_key:
        try:
            FredSource(api_key=fred_key).fetch("CPIAUCSL")
            print("FRED observations   ok")
        except Exception as exc:
            print(f"FRED observations   failed: {type(exc).__name__}")
            failures += 1
    if not sec_user_agent and not fred_key:
        print("nothing to run: set TRDR_SEC_USER_AGENT and/or FRED_API_KEY")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
