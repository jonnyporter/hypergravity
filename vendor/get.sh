#!/bin/bash
set -euo pipefail
tools=$(cd "$(dirname "$0")" && pwd)
cd "${HYPERGRAVITY_VENDOR:-$tools}"
if [[ -e ghostty-vt.xcframework ]]; then
    echo "Move the existing ghostty-vt.xcframework aside first." >&2
    exit 1
fi
stage=$(mktemp -d .ghostty.XXXXXXXX)
trap 'rm -rf "$stage"' EXIT
curl --fail --location --proto '=https' --proto-redir '=https' \
    https://release.files.ghostty.org/libghostty-vt/1.1.0/ghostty-vt-1.1.0.xcframework.zip -o "$stage/vt.zip"
echo "b5f38b438b152a9814ecb17b97b8303e61a56533613034f4486af4395def236a  $stage/vt.zip" | shasum -a 256 -c -
ditto -x -k "$stage/vt.zip" "$stage/unpacked"
"$tools/one-object.sh" "$stage/unpacked/ghostty-vt.xcframework"
mv "$stage/unpacked/ghostty-vt.xcframework" .
