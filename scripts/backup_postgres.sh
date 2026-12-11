#!/usr/bin/env bash
set -euo pipefail

: "${TRDR_DATABASE_DSN:?TRDR_DATABASE_DSN is required}"

out_dir="${1:-backups}"
mkdir -p "$out_dir"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
file="$out_dir/trdr-${stamp}.dump"

pg_dump --format=custom --no-owner --dbname="$TRDR_DATABASE_DSN" --file="$file"

if command -v sha256sum >/dev/null 2>&1; then
  sha256sum "$file" > "$file.sha256"
else
  shasum -a 256 "$file" > "$file.sha256"
fi

echo "$file"
