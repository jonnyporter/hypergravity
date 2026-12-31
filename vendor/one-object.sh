#!/bin/bash
# one-object.sh <ghostty-vt.xcframework>: makes one object out of the library for each processor and hides everything that is
# not Ghostty's own interface. Its copies of the compiler's helpers would otherwise clash with those that Xcode links.
# The file has the same name in every slice afterwards.
set -euo pipefail
cd "$1"
made=$(mktemp -d "${TMPDIR:-/tmp}/one-object.XXXXXXXX")
trap 'rm -rf "$made"' EXIT
for slice in macos-* ios-*; do
    case "$slice" in
        macos-*) platform=(macos 14.0 14.0) ;;
        *-simulator) platform=(ios-simulator 17.0 17.0) ;;
        *) platform=(ios 17.0 17.0) ;;
    esac
    library=$(ls "$slice"/*.a)
    parts=()
    for processor in $(lipo -archs "$library"); do
        lipo "$library" -thin "$processor" -output "$made/thin.a" 2>/dev/null || cp "$library" "$made/thin.a"
        # Xcode 26 rejects attempts to re-export Ghostty's private SIMD helpers.
        # Intersect the prefix with the actual public symbols for this slice.
        xcrun nm -m -gU "$made/thin.a" | awk '!/private external/ && $NF ~ /^_ghostty_/ {print $NF}' | sort -u > "$made/public"
        grep -Fxq _ghostty_terminal_new "$made/public"
        xcrun ld -r -arch "$processor" -platform_version "${platform[@]}" -all_load "$made/thin.a" -exported_symbols_list "$made/public" -o "$made/$processor.o"
        xcrun libtool -static -no_warning_for_no_symbols -o "$made/$slice-$processor.a" "$made/$processor.o"
        parts+=("$made/$slice-$processor.a")
    done
    lipo -create "${parts[@]}" -output "$made/$slice.a"
    rm "$library"
    mv "$made/$slice.a" "$slice/libghostty-vt.a"
done
sed -i '' 's/libghostty-vt-fat\.a/libghostty-vt.a/' Info.plist
