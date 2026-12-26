#!/bin/zsh
# bundle.sh <folder with the built HandsTestApp> : packs it as an app and says where it is.
# macOS knows a program by name only when it is in a bundle.
set -e
app="$1/HandsTest.app"
mkdir -p "$app/Contents/MacOS"
cp "${0:h}/Info.plist" "$app/Contents/Info.plist"
# A new file each time, because macOS remembers the signature of the old one.
rm -f "$app/Contents/MacOS/HandsTestApp"
cp "$1/HandsTestApp" "$app/Contents/MacOS/HandsTestApp"
echo "$app/Contents/MacOS/HandsTestApp"
