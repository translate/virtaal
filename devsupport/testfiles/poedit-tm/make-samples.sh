#!/bin/bash
# Writes the samples here again (see README.md), in Docker: Poedit 2.3 and
# 3.4 driven under Xvfb, then Lucene++ writing the other layouts and
# listing every sample's documents. Takes about six minutes.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)

image() {
    docker build -q -t "poedit-tm-$1" --build-arg "BASE=$2" - >/dev/null <<'EOF'
ARG BASE
FROM ${BASE}
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends \
        poedit xvfb openbox xdotool x11-utils gettext procps fonts-dejavu-core \
        g++ liblucene++-dev libboost-dev libboost-system-dev > /dev/null \
    && rm -rf /var/lib/apt/lists/*
EOF
}

run() {
    local version=$1
    shift
    docker run --rm --user "$(id -u):$(id -g)" -v "$HERE:/samples" "poedit-tm-${version%%.*}" \
        timeout -s KILL 1200 bash -c 'ulimit -c 0; "$@"' bash "$@"
}

image 2 ubuntu:20.04
image 3 ubuntu:24.04
# Into new/ first: the samples are only replaced once every run worked.
rm -rf "$HERE/new"
run 2.3 /samples/drive-poedit.sh 2.3 /samples/new/poedit-2.3
run 3.4 /samples/drive-poedit.sh 3.4 /samples/new/poedit-3.4
run 3.4 /samples/lucene-samples.sh /samples/new/lucene++-3.0.9
run 2.3 /samples/lucene-samples.sh --list /samples/new/poedit-2.3
run 3.4 /samples/lucene-samples.sh --list /samples/new/poedit-3.4
for dir in poedit-2.3 poedit-3.4 lucene++-3.0.9; do
    rm -rf "${HERE:?}/$dir"
    mv "$HERE/new/$dir" "$HERE/$dir"
done
rmdir "$HERE/new"
