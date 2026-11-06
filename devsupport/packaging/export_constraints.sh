#!/bin/bash
# Writes uv.lock's versions of the release builds' Python packages to $1,
# as a pip constraints file. Needs uv; fails if uv.lock is out of date.
set -eu
uv export --quiet --locked --no-hashes --no-emit-project \
    --project "$(dirname "$0")/../.." \
    --extra spellcheck --extra termbase --group build-app -o "$1"
