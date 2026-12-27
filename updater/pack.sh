#!/bin/bash
# The caller signs the program with the other nested code.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
build=(swift build --package-path "$here" --scratch-path "$2/build" --disable-sandbox --build-system native
       --cache-path "$2/cache" --config-path "$2/config" --security-path "$2/security" -c release
       --arch arm64 --product hypergravity-update -j 3 -Xlinker -dead_strip)
"${build[@]}" >&2
program="$1/Contents/Helpers/hypergravity-update"
mkdir -p "$1/Contents/Helpers"
strip -S -x -o "$program" "$("${build[@]}" --show-bin-path)/hypergravity-update"
if otool -L "$program" | grep $'^\t' | grep -qvE '^\s(/usr/lib|/System)/'; then
    echo "The updater needs a library that is missing on other Macs." >&2
    exit 1
fi
