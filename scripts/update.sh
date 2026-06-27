#!/usr/bin/env bash
# Update to the latest version with one command.
set -euo pipefail
cd "$(dirname "$0")/.."
git pull --ff-only
docker compose up -d --build
docker image prune -f
echo ">> Updated."
