#!/usr/bin/env bash
set -euo pipefail

ROOT="${ARKON_ROOT:-/opt/arkon}"
cd "$ROOT"

mkdir -p data
chown -R 10000:10000 data

docker compose -f compose.arkon.yml pull
docker compose -f compose.arkon.yml up -d
docker compose -f compose.arkon.yml ps
