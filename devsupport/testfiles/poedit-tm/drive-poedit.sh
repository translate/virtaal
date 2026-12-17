#!/bin/bash
# drive-poedit.sh <2.3|3.4> <out dir>: fills Poedit's translation memory
# from af.po and pt_BR.po through Poedit's own window under Xvfb, and
# copies the TranslationMemory folder out after each step (README.md).
# SHOTS=<dir> keeps a screenshot of each step (needs ImageMagick).
set -u
case $#:${1:-} in
    2:2.3 | 2:3.4) ;;
    *)
        echo "usage: $0 2.3|3.4 <out dir>" >&2
        exit 2
        ;;
esac
VERSION=$1
OUT=$2
HERE=$(cd "$(dirname "$0")" && pwd)
export HOME=/tmp/home DISPLAY=:99 NO_AT_BRIDGE=1 LANG=C.UTF-8
TM=$HOME/.local/share/poedit/TranslationMemory
WORK=/tmp/work
SHOTS=${SHOTS:-}
rm -rf "$TM"
mkdir -p "$HOME/.config/poedit" "$WORK" "$OUT" ${SHOTS:+"$SHOTS"}
cp "$HERE/af.po" "$HERE/pt_BR.po" "$WORK/"
# Keystrokes go to the translation, never the list.
echo focus_to_text=1 > "$HOME/.config/poedit/config"
trap 'kill $(jobs -p) 2>/dev/null' EXIT
Xvfb :99 -screen 0 1280x900x24 -nolisten tcp >/dev/null 2>&1 &
sleep 1
openbox --sm-disable >/dev/null 2>&1 &
sleep 1

STEP=0
shot() {
    STEP=$((STEP + 1))
    if [ -n "$SHOTS" ]; then import -window root "$SHOTS/$(printf %03d $STEP)-$1.png"; fi
}
fail() {
    echo "drive-poedit $VERSION: $*" >&2
    shot fail
    exit 1
}
window() { xdotool search --onlyvisible --name "$1" 2>/dev/null | head -1; }
wait_window() {
    for _ in $(seq 1 80); do
        if [ -n "$(window "$1")" ]; then return 0; fi
        sleep 0.25
    done
    fail "no window named $1"
}
key() {
    xdotool key "$@" || fail "xdotool key $*"
    sleep 0.7
}
type_text() {
    xdotool type --delay 40 "$1" || fail "xdotool type $1"
    sleep 0.7
}

start() {
    poedit "$WORK/$1" >>"$WORK/poedit.log" 2>&1 &
    PID=$!
    wait_window "$1"
    sleep 3
    xdotool windowmove "$(window "$1")" 0 0 windowsize "$(window "$1")" 1280 900
    sleep 1
    shot "open-$1"
}

save() {
    key ctrl+s
    sleep 2
    # af.po's "Copied %s of %d" fails msgfmt -c.
    if [ -n "$(window 'Validation results')" ]; then key Return; fi
    shot saved
}

quit() {
    key ctrl+q
    for _ in $(seq 1 60); do
        if ! kill -0 "$PID" 2>/dev/null; then return 0; fi
        sleep 0.25
    done
    fail "Poedit didn't quit"
}

# Types a new translation for the entry with source $1, then moves to
# another entry, which is when Poedit adds a typed translation to its TM
# (none of the entries edited here is the first). Moving also puts the
# focus in the translation; the find bar doesn't.
edit() {
    key ctrl+f
    type_text "$1"
    key Return
    key Escape
    key ctrl+Up
    key ctrl+Down
    key ctrl+a
    type_text "$2"
    shot "typed-$2"
    key ctrl+Up
}

# Preferences > TM > Manage… > Import Translation Files…: adds every
# finished translation of the file.
import_file() {
    key alt+e
    key Up
    key Return
    wait_window 'Poedit Preferences'
    key ctrl+Page_Down
    key Tab
    key Tab
    key space
    shot manage
    key Down
    key Return
    wait_window 'Select translation files to import'
    key ctrl+l
    type_text "$WORK/$1"
    key Return
    sleep 3
    shot "imported-$1"
    close 'Poedit Preferences'
}

close() {
    xdotool windowactivate "$(window "$1")"
    sleep 0.5
    key Escape
    for keys in alt+F4 ''; do
        for _ in $(seq 1 20); do
            if [ -z "$(window "$1")" ]; then return 0; fi
            sleep 0.25
        done
        if [ -n "$keys" ]; then key "$keys"; fi
    done
    fail "$1 didn't close"
}

keep() {
    rm -rf "${OUT:?}/$1"
    cp -a "$TM" "$OUT/$1" || fail "no translation memory to keep as $1"
    echo "== $VERSION $1"
    ls -l "$OUT/$1"
}

remove_entry() {
    sed -i "/^msgid \"$1\"\$/,/^\$/d" "$WORK/af.po"
}

if [ "$VERSION" = 2.3 ]; then
    # Saving adds every finished translation of the file.
    start af.po
    save
    quit
    keep af-saved

    remove_entry 'Remove this entry later'
    start af.po
    edit 'Rename the folder' 'Herbenoem die vouer'
    save
    quit
    keep af-edited

    # Each save adds the file again: a new segment, and the copies it
    # replaces deleted; segments merge from the tenth on.
    start pt_BR.po
    for _ in $(seq 1 12); do save; done
    quit
    keep merged
else
    # Opening and saving adds nothing.
    start af.po
    save
    quit
    keep af-saved

    start af.po
    import_file af.po
    quit
    keep af-imported

    remove_entry 'Remove this entry later'
    start af.po
    edit 'Rename the folder' 'Herbenoem die vouer'
    save
    quit
    keep af-edited

    # Each save adds what was typed since the last one as a new segment;
    # the last two bring back imported translations, replacing (deleting)
    # the imported copies. Segments merge from the tenth on.
    start pt_BR.po
    import_file pt_BR.po
    quit
    start pt_BR.po
    while read -r source translation; do
        edit "Show the $source" "$translation"
        save
    done <<EOF
table Exibir mesa
window Exibir janela
ladder Exibir escada
mirror Exibir espelho
needle Exibir agulha
orange Exibir laranja
river Exibir rio
saddle Exibir sela
valley Exibir vale
door Exibir porta
table Mostrar mesa
window Mostrar janela
EOF
    quit
    keep merged
fi
