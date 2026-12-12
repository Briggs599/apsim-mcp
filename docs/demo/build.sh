#!/usr/bin/env bash
# Rebuild docs/demo.gif, docs/demo.mp4 and docs/demo-poster.png from this folder.
#
#   bash docs/demo/build.sh
#
# Needs Node with Playwright (npm i -g playwright && npx playwright install chromium)
# and ffmpeg. index.html is a replay of a real apsim-mcp session; the chart reads
# dalby_wheat_n_factorial.csv, the Report table that session returned.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
DOCS="$(dirname "$HERE")"
FPS=20
POSTER_T=16.0           # a time inside the final hold, before the loop fade
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Let a globally installed Playwright resolve too.
export NODE_PATH="${NODE_PATH:-}:$(npm root -g 2>/dev/null || true)"

echo "Rendering frames..."
node "$HERE/record.js" "$WORK/frames" "$FPS"
node "$HERE/record.js" "$WORK/poster" --at "$POSTER_T"

echo "Encoding GIF..."
# mpdecimate drops identical frames so held frames cost nothing; the GIF keeps
# their timing because frames are written with variable delays (-fps_mode vfr).
ffmpeg -v error -y -framerate "$FPS" -i "$WORK/frames/f%05d.png" \
  -vf "mpdecimate=hi=1:lo=1:frac=0,split[a][b];[a]palettegen=max_colors=128:stats_mode=full[p];[b][p]paletteuse=dither=none:diff_mode=rectangle" \
  -fps_mode vfr -loop 0 "$DOCS/demo.gif"

echo "Encoding MP4..."
ffmpeg -v error -y -framerate "$FPS" -i "$WORK/frames/f%05d.png" \
  -vf "scale=1200:-2:flags=lanczos" -c:v libx264 -preset slow -crf 24 -tune animation \
  -pix_fmt yuv420p -movflags +faststart "$DOCS/demo.mp4"

cp "$WORK/poster/at_${POSTER_T}0.png" "$DOCS/demo-poster.png"

ls -l "$DOCS/demo.gif" "$DOCS/demo.mp4" "$DOCS/demo-poster.png"
