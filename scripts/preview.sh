#!/usr/bin/env bash
# Screenshot a served copy of the dashboard: preview.sh <page-url> <output.png>
# The output is only written when the page has rendered its data, so a failure keeps the old image.
set -euo pipefail
url=$1 out=$2
chrome=${CHROME:-google-chrome}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# --no-sandbox is for CI containers; this only ever opens our own page.
flags=(--headless=new --no-sandbox --disable-gpu --hide-scrollbars --virtual-time-budget=5000
  --blink-settings=preferredColorScheme=0 --window-size=1280,672 --force-device-scale-factor=1.875)

timeout 60 "$chrome" "${flags[@]}" --user-data-dir="$tmp/a" --dump-dom "$url" > "$tmp/page.html" 2>/dev/null
grep -q '<tr class="overall">' "$tmp/page.html" || { echo "[WARN] page did not render its data"; exit 1; }

timeout 60 "$chrome" "${flags[@]}" --user-data-dir="$tmp/b" --screenshot="$tmp/preview.png" "$url" 2>/dev/null
[ -s "$tmp/preview.png" ] || { echo "[WARN] no screenshot was taken"; exit 1; }
cp "$tmp/preview.png" "$out"
echo "[OK] wrote $out"
