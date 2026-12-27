#!/bin/zsh
# pack.sh <app> <build folder>: builds the hands and puts them into Hypergravity.app, as an app of their own. Whoever
# signs the app signs them first.
#
# macOS keeps what a person allows them apart from Hypergravity and from every command that an agent runs in it. It
# knows them again in the next version by their name, their identifier and who signed them. So none of these may change.
set -euo pipefail
app="${1:a}" build="${2:a}" name=hypergravity-hands
cd "${0:h}"

shift 2
swift=(swift build "$@" --scratch-path "$build" -c release --arch arm64 --product $name -j 6)
"${swift[@]}" > "$build.log" 2>&1 || { grep -E 'error:' "$build.log" | sort -u >&2; print -u2 "The hands did not build. All of it: $build.log"; exit 1; }

hands="$app/Contents/Helpers/Hypergravity Hands.app/Contents"
mkdir -p "$hands/MacOS" "$hands/Resources"
# Without the notes for a debugger, which name the folder it was built in.
strip -S -x -o "$hands/MacOS/$name" "$("${swift[@]}" --show-bin-path)/$name" 2>/dev/null
if otool -L "$hands/MacOS/$name" | grep $'^\t' | grep -qvE '^\s(/usr/lib|/System)/'; then
  print -u2 "The hands need something that other Macs do not have."; exit 1
fi

# The same version and picture as the app. A person sees both in the settings of macOS.
cp Sources/$name/Info.plist "$hands/Info.plist"
has() { /usr/libexec/PlistBuddy -c "Print :$1" "$app/Contents/Info.plist" 2>/dev/null; }
for key in CFBundleShortVersionString CFBundleVersion; do
  value="$(has $key)" && /usr/libexec/PlistBuddy -c "Set :$key $value" "$hands/Info.plist"
done
if [[ -f "$app/Contents/Resources/AppIcon.icns" ]]; then
  cp "$app/Contents/Resources/AppIcon.icns" "$hands/Resources/"
  /usr/libexec/PlistBuddy -c "Add :CFBundleIconFile string AppIcon" "$hands/Info.plist"
fi
# A test build of the app never touches what was allowed for the real one.
[[ "$(has CFBundleIdentifier)" != *.testing ]] || /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier net.oovra.hypergravity.hands.testing" "$hands/Info.plist"
