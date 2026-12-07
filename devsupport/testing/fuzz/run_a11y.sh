#!/bin/sh
# Runs a command with the accessibility bus up and an AT-SPI client
# (a11y_client.py) connected for the whole run, as with a screen reader.
# Starts its own session bus. Fails if the client can't see a GTK window
# before the command, or saw no Virtaal process during it.
#
# Usage: xvfb-run -a devsupport/testing/fuzz/run_a11y.sh <command...>
#   xvfb-run -a devsupport/testing/fuzz/run_a11y.sh \
#       devsupport/testing/fuzz/run_fuzz.sh --duration-seconds 600

set -eu

if [ "$#" -eq 0 ]; then
    echo "usage: $0 <command...>" >&2
    exit 2
fi
if [ -z "${VIRTAAL_A11Y_SESSION:-}" ]; then
    VIRTAAL_A11Y_SESSION=1 exec dbus-run-session -- "$0" "$@"
fi
# shellcheck disable=SC1007  # deliberate: CDPATH= scoped to this one cd
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PYTHON=${PYTHON:-python3}
unset NO_AT_BRIDGE
# fuzz_ui.py keeps GTK's accessibility bridge on in its children.
FUZZ_ACCESSIBILITY=1
export FUZZ_ACCESSIBILITY

launcher=${AT_SPI_BUS_LAUNCHER:-/usr/libexec/at-spi-bus-launcher}
"$launcher" --launch-immediately &
launcher_pid=$!
log=$(mktemp)
client_pid=
trap 'kill "$launcher_pid" ${client_pid:+"$client_pid"} 2>/dev/null || true; rm -f "$log"' EXIT

"$PYTHON" "$script_dir/a11y_client.py" --check
"$PYTHON" "$script_dir/a11y_client.py" >"$log" 2>&1 &
client_pid=$!

status=0
"$@" || status=$?

if ! kill -0 "$client_pid" 2>/dev/null; then
    cat "$log"
    echo "The AT-SPI client stopped during the run" >&2
    exit 1
fi
kill -TERM "$client_pid"
wait "$client_pid" || true
client_pid=
grep -v '^a11y client: sees Virtaal' "$log" || true
if grep -q '^a11y client: sees Virtaal' "$log"; then
    exit "$status"
fi
echo "The AT-SPI client saw no Virtaal process" >&2
exit 1
