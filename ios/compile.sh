#!/bin/bash
# compile.sh: compiles the iPhone app without Xcode's builder and says what is wrong. No app, no signature, nothing starts.
# Half a minute the first time, then only what changed. Works from any folder, writes only to the temporary folder.
cd "$(dirname "$0")/.." || exit 1
made="${TMPDIR:-/tmp}/hypergravity-ios-parts"; mkdir -p "$made"
exec 9> "$made/lock"; perl -MFcntl=:flock -e 'open my $lock, ">&=", 9; flock $lock, LOCK_EX'  # one at a time in this folder
sources=(); while IFS= read -r file; do sources+=("$file"); done < <(find shared vendor/SwiftMath ios/Hypergravity -name "*.swift" | sort)
mkdir -p "$made/Resources"
for catalogue in shared/Resources/*.xcstrings ios/Hypergravity/*.xcstrings; do
  xcrun xcstringstool compile "$catalogue" -o "$made/Resources" || exit 1
done
tests/parts.sh "$made/parts" "${sources[@]}"
headers="${HYPERGRAVITY_VENDOR:-$PWD/vendor}/ghostty-vt.xcframework/ios-arm64/Headers"
flags=()
[[ -f "$headers/module.modulemap" ]] && flags=(-I "$headers")
if ! xcrun --sdk iphoneos swiftc -disable-sandbox -c -parse-as-library -Onone -swift-version 5 \
  -incremental -enable-batch-mode -j 8 -output-file-map "$made/parts/map.json" -emit-module-path "$made/parts/Hypergravity.swiftmodule" \
  "${flags[@]}" -module-name Hypergravity -D HG_SWIFTMATH -target arm64-apple-ios17.0 -module-cache-path "$made/cache" "${sources[@]}" > "$made/build.txt" 2>&1; then
  grep -E "error:" "$made/build.txt" | sort -u | head -40; echo "The iPhone app does not compile."; exit 1
fi
echo "The iPhone app compiles."
