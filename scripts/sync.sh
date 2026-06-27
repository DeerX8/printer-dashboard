#!/usr/bin/env bash
# Sync the working tree from this Mac to the LXC (/opt/printer-fleet).
# Excludes generated/host-specific dirs so the LXC-side venv, node_modules,
# and sqlite data are preserved (NOT wiped by --delete).
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)/"
DEST="${1:-printer-lxc:/opt/printer-fleet/}"
rsync -az --delete \
  --exclude '.git' \
  --exclude '.venv' \
  --exclude '__pycache__/' \
  --exclude '*.pyc' \
  --exclude 'node_modules' \
  --exclude 'dist' \
  --exclude 'data' \
  --exclude '.pytest_cache' \
  "$SRC" "$DEST"
echo "Synced $SRC -> $DEST"
