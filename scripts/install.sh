#!/usr/bin/env bash
# First-time install on a fresh Debian host: Docker + the Printer Fleet stack.
# Idempotent — safe to re-run.
set -euo pipefail
cd "$(dirname "$0")/.."

# --- Docker + compose plugin ---
if ! command -v docker >/dev/null 2>&1; then
  echo ">> Installing Docker..."
  curl -fsSL https://get.docker.com | sh
fi

# --- Swap (Docker builds are memory-hungry on low-RAM boxes; non-fatal) ---
# Use dd (not fallocate) — swap files must not be sparse.
if ! swapon --show=NAME --noheadings | grep -q . && [ "$(free -m | awk '/^Mem:/{print $2}')" -lt 2000 ]; then
  echo ">> Adding 2G swap for build headroom..."
  if dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none \
     && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile; then
    grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  else
    echo "   (could not enable swap; continuing without it)"
    rm -f /swapfile
  fi
fi

# --- Config files from examples (never clobber existing) ---
[ -f .env ]        || cp .env.example .env
[ -f config.yaml ] || cp config.example.yaml config.yaml
[ -f go2rtc.yaml ] || cp go2rtc.example.yaml go2rtc.yaml
mkdir -p data
echo ">> Using config.yaml / go2rtc.yaml / .env (edit them to add printers & cameras)."

# --- Build + start ---
docker compose up -d --build
echo ">> Done. Dashboard: http://$(hostname -I | awk '{print $1}')/"
