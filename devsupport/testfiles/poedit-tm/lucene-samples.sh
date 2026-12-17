#!/bin/bash
# lucene-samples.sh <dir>: writes the Lucene++ samples into <dir>, and
# lucene-samples.sh --list <dir>: only lists them, writing <sample>.json
# beside each sample folder in <dir>.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
build() {
    g++ -std=c++17 -o "/tmp/$1" "$HERE/$1.cpp" -llucene++ -lboost_system -pthread
}
build lucene-dump
if [ "$1" = --list ]; then
    dir=$2
else
    dir=$1
    build lucene-variants
    mkdir -p "$dir"
    /tmp/lucene-variants "$dir"
fi
for folder in "$dir"/*/; do
    /tmp/lucene-dump "$folder" > "${folder%/}.json"
done
