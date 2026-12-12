#!/usr/bin/env bash
set -euo pipefail

: "${TRDR_DATABASE_DSN:?TRDR_DATABASE_DSN is required}"
: "${1:?usage: restore_postgres.sh <dump file>}"

file="$1"
if [ ! -f "$file" ]; then
  echo "dump not found: $file" >&2
  exit 1
fi

if [ -f "$file.sha256" ]; then
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum -c "$file.sha256"
  else
    shasum -a 256 -c "$file.sha256"
  fi
fi

echo "This will replace objects in the database named by TRDR_DATABASE_DSN."
read -r -p "Continue? [y/N] " answer
if [ "$answer" != "y" ]; then
  echo "aborted"
  exit 1
fi

pg_restore --clean --if-exists --no-owner --dbname="$TRDR_DATABASE_DSN" "$file"
