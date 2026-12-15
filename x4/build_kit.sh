#!/usr/bin/env bash
# Collect everything the X4 needs into site/x4/ so install.py can fetch it.
# Runs in GitHub Actions (needs internet). Usage: x4/build_kit.sh site
set -euo pipefail
OUT="${1:-site}/x4"
WORK="$(mktemp -d)"
DEV="$WORK/device"
mkdir -p "$DEV/lib"
printf 'Adafruit CircuitPython 10.3.2 on 2026-11-11; Xteink X4 with ESP32-C3\nBoard ID:xteink_x4\n' > "$DEV/boot_out.txt"

pip install --quiet circup
LIBS="adafruit_requests adafruit_connection_manager adafruit_display_text adafruit_xteink_x4 adafruit_miniqr adafruit_httpserver"
circup --path "$DEV" --cpy-version 10.3.2 --board-id xteink_x4 install $LIBS || \
  circup --path "$DEV" install $LIBS || true

# Fallback for the X4 helper if it isn't in a bundle: take the source from PyPI.
if ! ls "$DEV/lib" | grep -qi xteink; then
  echo "adafruit_xteink_x4 not found via circup; trying PyPI"
  pip download --quiet --no-deps --no-binary :all: -d "$WORK/pypi" adafruit-circuitpython-xteink-x4 || true
  for f in "$WORK"/pypi/*; do
    case "$f" in
      *.tar.gz) tar -xzf "$f" -C "$WORK/pypi" ;;
      *.zip) unzip -q "$f" -d "$WORK/pypi" ;;
    esac
  done
  src=$(find "$WORK/pypi" -name 'adafruit_xteink_x4*' \( -name '*.py' -o -type d \) | grep -v egg-info | head -1 || true)
  if [ -n "$src" ]; then cp -r "$src" "$DEV/lib/"; fi
fi
echo "lib contents:"; ls -la "$DEV/lib"
for need in xteink miniqr httpserver; do
  ls "$DEV/lib" | grep -qi "$need" || { echo "ERROR: $need missing"; exit 1; }
done

rm -rf "$OUT"; mkdir -p "$OUT/files"
cp -r "$DEV/lib" "$OUT/files/lib"
cp x4/boot.py x4/safemode.py x4/code.py "$OUT/files/"

# Pre-compile the program to .mpy so the X4 doesn't spend RAM compiling it at boot.
MPY="$WORK/mpy-cross"
for v in 10.3.2 10.3.1 10.3.0 10.2.0 10.1.0 10.0.0; do
  if curl -sfL -o "$MPY" "https://adafruit-circuit-python.s3.amazonaws.com/bin/mpy-cross/linux-amd64/mpy-cross-linux-amd64-$v.static"; then
    chmod +x "$MPY"; echo "mpy-cross $v"; break
  fi
done
for m in report setup_mode fetch; do
  if [ -x "$MPY" ] && "$MPY" -o "$OUT/files/lib/$m.mpy" "x4/$m.py"; then
    echo "compiled $m.mpy"
  else
    echo "mpy-cross unavailable; shipping $m.py"; cp "x4/$m.py" "$OUT/files/lib/$m.py"
  fi
done
cp x4/install.py "$OUT/install.py"
# boot.py first, code.py last so a half-finished install never runs new code with missing libs
( cd "$OUT/files" && { find lib -type f | sort; echo boot.py; echo safemode.py; echo code.py; } ) > "$WORK/list"
python3 - "$WORK/list" "$OUT/manifest.json" <<'PY'
import json, sys
import os
files = [l.strip() for l in open(sys.argv[1]) if l.strip()]
base = os.path.join(os.path.dirname(sys.argv[2]), "files")
sizes = {f: os.path.getsize(os.path.join(base, f)) for f in files}
json.dump({"files": files, "sizes": sizes}, open(sys.argv[2], "w"), indent=1)
print(len(files), "files in manifest")
PY
