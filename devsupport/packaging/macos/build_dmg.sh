#!/bin/bash
# Builds dist/Virtaal.dmg: a real, drag-to-Applications installer wrapping
# dist/Virtaal.app (build_standalone.sh's self-contained bundle - build
# that first, this doesn't do it for you).
#
# Uses dmgbuild (pure Python, no Finder AppleScript automation needed -
# more reliable in CI than create-dmg's shell+osascript approach).
# Layout/assets in devsupport/packaging/macos/dmgbuild-settings.py,
# reusing devsupport/mac-bundle/virtaal_DMG_background{,@2x}.png and
# icons/VolumeIcon_virtaal.icns.
set -eu
cd "$(git rev-parse --show-toplevel)"

# build_standalone.sh's venv: a uv-made .venv has no pip.
PYTHON="$PWD/build/standalone-venv/bin/python3"
CONSTRAINTS="$PWD/build/constraints.txt"

[ -d dist/Virtaal.app ] && [ -x "$PYTHON" ] || {
  echo "dist/Virtaal.app or build/standalone-venv not found - run build_standalone.sh first." >&2
  exit 1
}

# uv.lock's version.
devsupport/packaging/export_constraints.sh "$CONSTRAINTS"
"$PYTHON" -m pip install -q -c "$CONSTRAINTS" dmgbuild

rm -f dist/Virtaal.dmg
"$PYTHON" -m dmgbuild --settings devsupport/packaging/macos/dmgbuild-settings.py \
  --detach-retries 30 \
  "Virtaal" dist/Virtaal.dmg

# Unsigned (ad-hoc) builds leave the .dmg itself unsigned - an ad-hoc
# signature on a disk image means nothing to Gatekeeper.
if [ -n "${CODESIGN_IDENTITY:-}" ]; then
  # Retried for the same timestamp-server failures as codesign_app.sh.
  for attempt in 1 2 3; do
    codesign --sign "$CODESIGN_IDENTITY" --force --timestamp dist/Virtaal.dmg && break
    [ "$attempt" = 3 ] && exit 1
    sleep 10
  done
  codesign --verify --verbose=2 dist/Virtaal.dmg
fi

# The app must still pass a strict check inside the image: anything
# dmgbuild writes onto it after signing breaks its seal (#4280).
MOUNT=$(mktemp -d)
hdiutil attach -nobrowse -readonly -mountpoint "$MOUNT" dist/Virtaal.dmg >/dev/null
trap 'hdiutil detach "$MOUNT" -quiet; rmdir "$MOUNT"' EXIT
codesign --verify --deep --strict "$MOUNT/Virtaal.app"

echo "Built dist/Virtaal.dmg"
