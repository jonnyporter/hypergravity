#!/bin/bash
# run-tests.sh [Class or Class/test ...]: compiles the Mac app together with its own tests and runs them, in a minute and
# a half the first time, then only what changed, in about twenty seconds. No window, no app, no Xcode project. Works from
# any folder, writes only to the temporary folder.
cd "$(dirname "$0")/.." || exit 1
made="${TMPDIR:-/tmp}/hypergravity-mac-tests"
group=
journeys=
cases=(mac/Tests)
if [[ ${1:-} == --journeys ]]; then
  shift
  journeys=yes
  if [[ ${1:-} == --engine ]]; then
    export HYPERGRAVITY_ENGINE="$2"
    shift 2
  fi
  case ${1:-full} in
    full|short) group=${1:-full} ;;
  esac
  if [[ "$group" == full || "$*" == *test23* || "$*" == Journeys ]]; then
    HG_OLD_SERVER=$(tests/Before/run.sh --prepare) || exit 1
    export HG_OLD_SERVER
  fi
  made="${TMPDIR:-/tmp}/journey"
  cases=(mac/Tests/{RealHelperTests,TestDefaults}.swift tests/Journeys tests/Phone/Sources/Phone/NoKeychain.swift
    ios/Hypergravity/App/{AppState,PairingModel,Overview,ChatModel}.swift)
  export HYPERGRAVITY_PYTHON="${HYPERGRAVITY_PYTHON:-${PY:-$PWD/server/.venv/bin/python}}"
  home=$(mktemp -d "${TMPDIR:-/tmp}/hg.XXXXXX") || exit 1
  trap 'rm -rf "$home"' EXIT
  export HOME="$home" CFFIXED_USER_HOME="$home"
fi
bundle="$made/HypergravityTests.xctest/Contents"; mkdir -p "$bundle/MacOS"
exec 9> "$made/lock"; perl -MFcntl=:flock -e 'open my $lock, ">&=", 9; flock $lock, LOCK_EX'  # one at a time in this folder
developer="$(xcrun --sdk macosx --show-sdk-platform-path)/Developer"
sources=(); while IFS= read -r file; do sources+=("$file"); done < <(find shared vendor/SwiftMath mac/Hypergravity "${cases[@]}" -name "*.swift" ! -path "*/App/Main.swift" | sort)
tests/parts.sh "$made/parts" "${sources[@]}"
vt="${HYPERGRAVITY_VENDOR:-$PWD/vendor}/ghostty-vt.xcframework/macos-arm64_x86_64"
flags=()
if [[ -f "$vt/libghostty-vt.a" ]]; then
  flags=(-I "$vt/Headers" -L "$vt" -lghostty-vt)
fi
run_group() {
  "$HYPERGRAVITY_PYTHON" tests/Journeys/group.py "$made/HypergravityTests.xctest" "$group" > "$made/run.txt" 2>&1
  code=$?
  grep -E "error:|skipped|crashed|Fatal|^Journeys " "$made/run.txt" | head -60
  exit $code
}

if [[ -n "$journeys" ]]; then
  flags+=(-D HG_JOURNEYS)
  if [[ -n "$group" ]]; then
    compiler=$(xcrun --sdk macosx swiftc --version) || exit 1
    stamp=$("$HYPERGRAVITY_PYTHON" tests/Journeys/group.py --inputs "$compiler" "$developer" "$vt" "${sources[@]}") || exit 1
    if [[ -x "$bundle/MacOS/HypergravityTests" && -f "$bundle/Info.plist" && -f "$made/inputs" && $(<"$made/inputs") == "$stamp" ]]; then
      run_group
    fi
  fi
  rm -f "$made/inputs"
fi
for module in UpdateKit UpdateDelivery; do
  if [[ ! -f "$made/$module.o" || -n $(find "updater/Sources/$module" -name '*.swift' -newer "$made/$module.o" -print -quit) ||
      ( "$module" == UpdateDelivery && "$made/UpdateKit.o" -nt "$made/UpdateDelivery.o" ) ]]; then
    xcrun --sdk macosx swiftc -disable-sandbox -parse-as-library -swift-version 6 -package-name updater \
      -module-name "$module" -whole-module-optimization -emit-module -emit-object -I "$made" -I updater/Sources/Removal \
      -emit-module-path "$made/$module.swiftmodule" -o "$made/$module.o" -target arm64-apple-macos14.0 \
      -module-cache-path "$made/cache" updater/Sources/"$module"/*.swift || exit 1
  fi
done
flags+=(-I "$made" -I updater/Sources/Removal "$made/UpdateKit.o" "$made/UpdateDelivery.o")
if ! xcrun --sdk macosx swiftc -disable-sandbox -emit-library -parse-as-library -Onone -swift-version 5 \
  -incremental -enable-batch-mode -j 8 -output-file-map "$made/parts/map.json" -emit-module-path "$made/parts/HypergravityTests.swiftmodule" \
  "${flags[@]}" -module-name HypergravityTests -D DEBUG -D HG_TESTING -D HG_SWIFTMATH -target arm64-apple-macos14.0 -module-cache-path "$made/cache" \
  -F "$developer/Library/Frameworks" -I "$developer/usr/lib" -L "$developer/usr/lib" -framework XCTest -lXCTestSwiftSupport \
  -Xlinker -bundle -Xlinker -rpath -Xlinker "$developer/Library/Frameworks" -Xlinker -rpath -Xlinker "$developer/usr/lib" \
  -o "$bundle/MacOS/HypergravityTests" "${sources[@]}" > "$made/build.txt" 2>&1; then
  grep -E "error:|^ld:" "$made/build.txt" | sort -u | head -40; echo "The Mac app does not compile together with its tests."; exit 1
fi
# The font of the formulas, where a built app has it too.
mkdir -p "$bundle/Resources"; cp -R vendor/SwiftMath/mathFonts.bundle "$bundle/Resources/"
mkdir -p "$bundle/Resources"
cp mac/Hypergravity/IconPictures/*.png "$bundle/Resources/" || exit 1
for catalogue in shared/Resources/*.xcstrings mac/Hypergravity/*.xcstrings; do
  xcrun xcstringstool compile "$catalogue" -o "$bundle/Resources" || exit 1
done
cat > "$bundle/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>net.oovra.hypergravity.mac.tests</string>
<key>CFBundleExecutable</key><string>HypergravityTests</string>
<key>CFBundlePackageType</key><string>BNDL</string>
</dict></plist>
PLIST
if [[ ${1:-} == --build-pictures ]]; then
  # Keep ordinary test runs independent of the optional Metal toolchain.
  sdk=$(xcrun --sdk macosx --show-sdk-path) || exit 1
  # Not with --sdk: that way xcrun does not find a toolchain that Xcode loaded later.
  compiler=(xcrun metal); linker=(xcrun metallib)
  if [[ -n ${METAL_TOOLCHAIN_BIN:-} ]]; then
    compiler=("$METAL_TOOLCHAIN_BIN/metal"); linker=("$METAL_TOOLCHAIN_BIN/metallib")
  fi
  objects=()
  while IFS= read -r file; do
    object="$made/parts/${file//\//_}.air"
    "${compiler[@]}" -target air64-apple-macos14.0 -isysroot "$sdk" -c "$file" -o "$object" || exit 1
    objects+=("$object")
  done < <(find shared -name '*.metal' | sort)
  "${linker[@]}" "${objects[@]}" -o "$bundle/Resources/default.metallib"
  exit $?
fi
# One list with commas: of several -XCTest only the last would count.
only=(); if (($#)); then names="$(printf "HypergravityTests.%s," "$@")"; only=(-XCTest "${names%,}"); fi
if [[ -n "$group" ]]; then
  printf '%s\n' "$stamp" > "$made/inputs"
  run_group
fi
xcrun xctest "${only[@]}" "$made/HypergravityTests.xctest" > "$made/run.txt" 2>&1; code=$?
grep -E "error:|skipped|crashed|Fatal" "$made/run.txt" | sed "s#$PWD/##" | sort -u | head -60
grep -E "Executed [0-9]+ tests" "$made/run.txt" | tail -1; exit $code
