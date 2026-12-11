#!/bin/zsh
# Mirror everything shareable into Box so Ian can read it. Git metadata, venv, and raw scans stay out.
set -e
SRC="/Users/bohdancherkai/Desktop/Cave Mapping"
DST="/Users/bohdancherkai/Library/CloudStorage/Box-Box/Cave Mapping/Shared"
mkdir -p "$DST"
rsync -a --delete \
  --exclude '.git' --exclude '.venv' --exclude 'data/' --exclude '__pycache__' --exclude '.DS_Store' \
  "$SRC/" "$DST/"
# outputs worth sharing (small): processed results
mkdir -p "$DST/outputs"
rsync -a --delete --exclude '*.ply' --exclude '*.las' "$SRC/data/processed/" "$DST/outputs/"
echo "synced to Box at $(date '+%Y-%m-%d %H:%M')" > "$DST/LAST_SYNC.txt"
echo "ok: $DST"
