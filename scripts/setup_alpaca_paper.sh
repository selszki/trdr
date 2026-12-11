#!/usr/bin/env bash
set -euo pipefail

BASE_URL="https://paper-api.alpaca.markets"
ENV_DIR="${HOME}/.trdr"
ENV_FILE="${ENV_DIR}/paper.env"

command -v curl >/dev/null 2>&1 || { echo "curl is required" >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "python3 is required" >&2; exit 1; }

printf 'Alpaca paper key id: ' >&2
IFS= read -r -s key
printf '\nAlpaca paper secret: ' >&2
IFS= read -r -s secret
printf '\n' >&2

if [ -z "${key}" ] || [ -z "${secret}" ]; then
  echo "Both the key id and secret are required." >&2
  exit 1
fi

tmp_body="$(mktemp)"
tmp_env=""
cleanup() {
  rm -f "${tmp_body}"
  if [ -n "${tmp_env}" ]; then rm -f "${tmp_env}"; fi
}
trap cleanup EXIT

status_code="$(
  curl -sS -o "${tmp_body}" -w '%{http_code}' \
    -H "APCA-API-KEY-ID: ${key}" \
    -H "APCA-API-SECRET-KEY: ${secret}" \
    -H 'Accept: application/json' \
    "${BASE_URL}/v2/account"
)" || status_code="000"

if [ "${status_code}" != "200" ]; then
  echo "Verification failed (HTTP ${status_code})." >&2
  case "${status_code}" in
    401|403)
      echo "Check that these are keys from the PAPER account, not live." >&2
      ;;
    000)
      echo "Could not reach Alpaca. Check your network." >&2
      ;;
  esac
  exit 1
fi

python3 - "${tmp_body}" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    account = json.load(handle)

print("Credentials valid.")
print(f"  status: {account.get('status')}")
print(f"  currency: {account.get('currency')}")
print(f"  account_blocked: {account.get('account_blocked')}")
print(f"  trading_blocked: {account.get('trading_blocked')}")
print(f"  pattern_day_trader: {account.get('pattern_day_trader')}")
PY

mkdir -p "${ENV_DIR}"
umask 077
tmp_env="$(mktemp)"
if [ -f "${ENV_FILE}" ]; then
  grep -vE '^(TRDR_STAGE|TRDR_PAPER_ALPACA_KEY_ID|TRDR_PAPER_ALPACA_SECRET_KEY)=' "${ENV_FILE}" > "${tmp_env}" || true
fi

{
  printf 'TRDR_STAGE=paper\n'
  printf 'TRDR_PAPER_ALPACA_KEY_ID=%s\n' "${key}"
  printf 'TRDR_PAPER_ALPACA_SECRET_KEY=%s\n' "${secret}"
} >> "${tmp_env}"

mv "${tmp_env}" "${ENV_FILE}"
chmod 600 "${ENV_FILE}"
unset key secret

echo
echo "Saved to ${ENV_FILE} (mode 600)."
echo "Load with: set -a; source \"${ENV_FILE}\"; set +a"
