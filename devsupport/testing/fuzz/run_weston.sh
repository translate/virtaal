#!/bin/sh
# Runs a command as a Wayland client of a Weston started here on the X
# display it's given (Weston's headless backend has no seat, which breaks
# GTK's focus handling). Fails if GTK doesn't get a Wayland display.
#
# Usage: xvfb-run -a devsupport/testing/fuzz/run_weston.sh <command...>
#   xvfb-run -a devsupport/testing/fuzz/run_weston.sh \
#       devsupport/testing/fuzz/run_fuzz.sh --no-sweep --duration-seconds 600

set -eu

if [ "$#" -eq 0 ]; then
    echo "usage: $0 <command...>" >&2
    exit 2
fi
own_runtime=
if [ -z "${XDG_RUNTIME_DIR:-}" ] || [ ! -w "$XDG_RUNTIME_DIR" ]; then
    own_runtime=$(mktemp -d)
    XDG_RUNTIME_DIR=$own_runtime
    export XDG_RUNTIME_DIR
fi
socket=virtaal-fuzz-$$
log=${WESTON_LOG:-$XDG_RUNTIME_DIR/weston.log}
weston --backend=x11 --renderer=pixman --socket="$socket" --width=1000 --height=740 >"$log" 2>&1 &
weston_pid=$!
trap 'kill "$weston_pid" 2>/dev/null || true; [ -z "$own_runtime" ] || rm -rf "$own_runtime"' EXIT

i=0
while [ ! -S "$XDG_RUNTIME_DIR/$socket" ]; do
    i=$((i + 1))
    if [ "$i" -gt 100 ] || ! kill -0 "$weston_pid" 2>/dev/null; then
        echo "Weston didn't start" >&2
        cat "$log" >&2
        exit 1
    fi
    sleep 0.1
done

export WAYLAND_DISPLAY="$socket" GDK_BACKEND=wayland
display=$("${PYTHON:-python3}" -c '
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk
display = Gdk.Display.get_default()
print(display.__gtype__.name if display else "none")
')
echo "GDK display: $display"
if [ "$display" != GdkWaylandDisplay ]; then
    echo "GTK didn't get a Wayland display" >&2
    exit 1
fi

"$@"
