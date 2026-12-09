#!/bin/bash
# Notarizes and staples a signed Virtaal.app or .dmg:
#   notarize.sh dist/Virtaal.app
#   notarize.sh dist/Virtaal.dmg
#
# Authenticates with an App Store Connect API key rather than an Apple
# ID, so there's no password or 2FA prompt: $APPLE_API_KEY_PATH (the
# AuthKey_<id>.p8 file), $APPLE_API_KEY_ID and $APPLE_API_ISSUER_ID.
#
# notarytool only accepts a zip, dmg or pkg - an .app is zipped with
# ditto for the upload, and the ticket stapled to the .app itself.
set -euo pipefail

target="$1"
[ -e "$target" ] || {
  echo "$target not found." >&2
  exit 1
}

auth=(--key "$APPLE_API_KEY_PATH" --key-id "$APPLE_API_KEY_ID" --issuer "$APPLE_API_ISSUER_ID")

workdir="$(mktemp -d)"
trap 'rm -rf "$workdir"' EXIT

upload="$target"
if [ -d "$target" ]; then
  upload="$workdir/$(basename "$target").zip"
  ditto -c -k --sequesterRsrc --keepParent "$target" "$upload"
fi

# Apple occasionally drops or times out a request ("The network connection
# was lost", error 68; "The request timed out").
retry() {
  for wait in 30 60 90 120 0; do
    "$@" && return
    sleep "$wait"
  done
  return 1
}

xcrun notarytool submit "$upload" "${auth[@]}" --output-format json > "$workdir/submit.json"
id="$(plutil -extract id raw "$workdir/submit.json")"
# A status check can time out while Apple carries on with the submission.
# 15 minutes in all.
deadline=$((SECONDS + 900))
while minutes=$(((deadline - SECONDS) / 60)) && [ "$minutes" -gt 0 ]; do
  xcrun notarytool wait "$id" "${auth[@]}" --timeout "${minutes}m" && break
  sleep 30
done
# Accepted or Invalid is in the status, not the exit code.
retry xcrun notarytool info "$id" "${auth[@]}" --output-format json > "$workdir/result.json"
status="$(plutil -extract status raw "$workdir/result.json")"
echo "Notarization $id: $status"

if [ "$status" != Accepted ]; then
  xcrun notarytool log "$id" "${auth[@]}"
  exit 1
fi

if [ -d "$target" ]; then
  retry xcrun stapler staple "$target"
elif ! retry xcrun stapler staple "$target"; then
  # The app inside is stapled, and Gatekeeper checks a notarized .dmg
  # online (#4456).
  echo "::warning::stapler couldn't reach Apple; $target is notarized but not stapled."
  exit 0
fi
# The ticket is already stapled; validate only re-checks it with Apple.
retry xcrun stapler validate "$target" ||
  echo "::warning::stapler validate couldn't reach Apple; $target is stapled."
