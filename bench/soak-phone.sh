#!/bin/bash
# Use the same keychain-free client source list as tests/Phone.
set -eu
cd "$(dirname "$0")/.."
mkdir -p bench/.build
export CLANG_MODULE_CACHE_PATH="$PWD/bench/.build/soak-modules"
find -L tests/Phone/Sources/Phone -name '*.swift' | LC_ALL=C sort > bench/.build/soak.files
swiftc -Xfrontend -disable-sandbox -j 2 -whole-module-optimization -Onone \
    -parse-as-library -module-name Phone -target "$(uname -m)-apple-macosx14.0" \
    -swift-version 5 -sdk "${SDKROOT:-$(xcrun --sdk macosx --show-sdk-path)}" \
    @bench/.build/soak.files bench/SoakPhone.swift -o bench/.build/SoakPhone
