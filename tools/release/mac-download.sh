#!/bin/bash
# A standalone disk image for manual installation, independent of UpdateKit's signed feed.
set -euo pipefail
cd "$(dirname "$0")/../.."
out=${1:?Supply the output directory}
mkdir -p "$out"
out=$(cd "$out" && pwd -P)
version=$(server/.venv/bin/python tools/release/desktop.py version)
image="$out/Hypergravity-$version-macos-arm64.dmg"
test ! -e "$image"
tmp=$(mktemp -d)
mounted=0
cleanup() {
  if ((mounted)); then hdiutil detach "$tmp/check" || return; fi
  rm -rf -- "$tmp"
}
trap cleanup EXIT
unset RELEASE_CONFIG CONDITIONS
export BUILD_DIR="${BUILD_DIR:-$PWD/mac/build}" SIGN_ID=-
./mac/make-app.sh
mkdir "$tmp/stage" "$tmp/check"
ditto --noextattr --noqtn --norsrc "$BUILD_DIR/Hypergravity.app" "$tmp/stage/Hypergravity.app"
chmod -R a+rX "$tmp/stage/Hypergravity.app"
ln -s /Applications "$tmp/stage/Applications"
cp LICENSE NOTICE "$tmp/stage/"
hdiutil create -quiet -format UDZO -fs HFS+ -volname Hypergravity -srcfolder "$tmp/stage" "$image"
hdiutil verify "$image"
hdiutil attach -readonly -nobrowse -noautoopen -mountpoint "$tmp/check" "$image"
mounted=1
app="$tmp/check/Hypergravity.app"
test "$(readlink "$tmp/check/Applications")" = /Applications
test "$(plutil -extract CFBundleShortVersionString raw "$app/Contents/Info.plist")" = "$version"
test "$(plutil -extract CFBundleVersion raw "$app/Contents/Info.plist")" = "$(awk '/^CURRENT_PROJECT_VERSION = /{print $3}' Version.xcconfig)"
codesign --verify --deep --strict "$app"
diff -qr "$tmp/stage/Hypergravity.app" "$app"
mkdir "$tmp/home"
HOME="$tmp/home" CFFIXED_USER_HOME="$tmp/home" "$app/Contents/Resources/bin/hyg" --version | grep -Fx "hyg $version"
