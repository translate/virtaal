#!/bin/bash
# Runs smoke_test_appimage.sh in a bare distribution image, with only
# what every desktop has installed (no GTK, no Python; on AlmaLinux,
# Xwayland and dnf bring them):
#   smoke_test_distro.sh IMAGE APPIMAGE
# e.g. smoke_test_distro.sh fedora:45 build/appimage/Virtaal-linux-x86_64.AppImage
set -eu

IMAGE="$1"
APPIMAGE="$(realpath "$2")"
HERE="$(cd "$(dirname "$0")" && pwd)"

echo "== pulling $IMAGE"
pull() {
    if command -v timeout >/dev/null; then
        timeout 120 docker pull -q "$IMAGE"
    else
        docker pull -q "$IMAGE"
    fi
}
for attempt in 1 2 3; do
    pull && break
    [ "$attempt" = 3 ] && exit 1
done
echo "== pulled (${SECONDS}s)"

hu=()
if [ -n "${HUNSPELL_HU_DIR:-}" ]; then
    hu=(-v "$(realpath "$HUNSPELL_HU_DIR"):/test/hu:ro" -e HUNSPELL_HU_DIR=/test/hu)
fi
docker run --rm --init "${hu[@]}" \
    -v "$APPIMAGE:/test/Virtaal.AppImage:ro" \
    -v "$HERE/smoke_test_appimage.sh:/test/smoke_test_appimage.sh:ro" \
    "$IMAGE" bash -c '
set -eu
. /etc/os-release
echo "== installing packages"
# A stalled mirror can hold the package manager for good: retry it.
fetch() {
    for attempt in 1 2 3; do
        timeout 180 "$@" >/dev/null && return
        echo "== $* failed (${SECONDS}s)"
        # A killed pacman leaves its lock behind.
        rm -f /var/lib/pacman/db.lck
    done
    return 1
}
family=$ID
case " $ID ${ID_LIKE:-} " in
    *" rhel "*) family=rhel ;;
    *" fedora "*) family=fedora ;;
    *" suse "*) family=suse ;;
esac
display=
case "$family" in
    ubuntu|debian)
        export DEBIAN_FRONTEND=noninteractive
        printf "%s\n" "Acquire::Retries \"3\";" "Acquire::http::Timeout \"30\";" \
            "Acquire::https::Timeout \"30\";" > /etc/apt/apt.conf.d/80retries
        packages="xvfb xauth hunspell-en-us libxcb1 libwayland-client0 libwayland-egl1
            libwayland-cursor0 libfontconfig1 procps gsettings-desktop-schemas libglib2.0-bin"
        # Ubuntu sets its desktop defaults (the Yaru theme) as schema
        # overrides for its own desktop.
        if [ "$ID" = ubuntu ]; then
            packages="$packages ubuntu-settings"
            export XDG_CURRENT_DESKTOP=ubuntu:GNOME
        fi
        fetch apt-get update -qq
        echo "== updated (${SECONDS}s)"
        fetch apt-get install -y -qq --no-install-recommends --download-only $packages
        echo "== downloaded (${SECONDS}s)"
        apt-get install -y -qq --no-install-recommends $packages >/dev/null
        ;;
    fedora|rhel)
        # Give up on a mirror sending under 100 kB/s for 30 seconds.
        echo "minrate=100000" >> /etc/dnf/dnf.conf
        packages="hunspell-en-US libxcb libwayland-client libwayland-egl libwayland-cursor
            fontconfig procps-ng gsettings-desktop-schemas glib2"
        options=
        if [ "$family" = fedora ]; then
            packages="$packages xorg-x11-server-Xvfb xvfb-run xauth"
        else
            # RHEL 10 has no Xvfb: Xwayland on a headless mutter, which
            # brings GTK 3, as on every RHEL desktop. GTK would pick
            # mutter over Xwayland.
            packages="$packages xwayland-run mutter xorg-x11-xauth"
            options=--setopt=install_weak_deps=False
            display="xwfb-run -c mutter -- env GDK_BACKEND=x11"
        fi
        fetch dnf makecache -q
        echo "== updated (${SECONDS}s)"
        fetch dnf install -y -q $options --downloadonly $packages
        echo "== downloaded (${SECONDS}s)"
        dnf install -y -q $options $packages >/dev/null
        ;;
    suse)
        packages="xorg-x11-server-Xvfb xvfb-run xauth myspell-en_US libxcb1 libwayland-client0
            libwayland-egl1 libwayland-cursor0 fontconfig dejavu-fonts procps gsettings-desktop-schemas
            glib2-tools"
        fetch zypper --non-interactive refresh
        echo "== updated (${SECONDS}s)"
        fetch zypper --non-interactive --no-refresh install --no-recommends --download-only $packages
        echo "== downloaded (${SECONDS}s)"
        zypper --non-interactive --no-refresh install --no-recommends $packages >/dev/null
        ;;
    arch)
        packages="xorg-server-xvfb xorg-xauth hunspell-en_us libxcb wayland fontconfig ttf-dejavu
            procps-ng gsettings-desktop-schemas glib2"
        fetch pacman -Sy --noconfirm
        echo "== updated (${SECONDS}s)"
        fetch pacman -Suw --noconfirm --needed $packages
        echo "== downloaded (${SECONDS}s)"
        pacman -Su --noconfirm --needed $packages >/dev/null
        ;;
    *)
        echo "No package list for $ID" >&2
        exit 1
        ;;
esac
echo "== packages installed (${SECONDS}s)"
$display /test/smoke_test_appimage.sh /test/Virtaal.AppImage
'
