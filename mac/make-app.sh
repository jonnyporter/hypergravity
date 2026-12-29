#!/bin/zsh
# Builds Hypergravity.app with Python, the helper and its engine inside, ready to run on a Mac
# that has none of them. It downloads nothing: Python has to be installed by uv and the packages
# have to be in uv's cache. It installs nothing either; the app is left in the build folder.
#
#   SIGN_ID    signing identity, "-" (ad hoc, only for this Mac) if not set
#   BUILD_DIR  where everything goes, mac/build if not set
#   ENGINES    the engines for local models, made by mac/engines/build.sh. "none" leaves them out
#   CONDITIONS extra Swift conditions, only for test builds
set -euo pipefail

cd "$(dirname "$0")"
MAC="$PWD"
SERVER="$MAC/../server"
SIGN_ID="${SIGN_ID:--}"
BUILD_DIR="${BUILD_DIR:-$MAC/build}"
ENGINES="${ENGINES:-$MAC/engines/build/ready}"
CONDITIONS="${CONDITIONS:-}"
PYTHON_VERSION=3.13
flags=()
if [[ -n "${RELEASE_CONFIG:-}" && "${TRIAL_FENCED:-}" == 1 ]] &&
   cmp -s ../tools/release/{apple.sh,tests/standin.sh}; then
  flags=(--disable-sandbox --build-system native)
fi

say() { print -r -- "==> $*"; }
stop() { print -r -- "make-app: $*" >&2; exit 1; }

VENDOR="${HYPERGRAVITY_VENDOR:-$MAC/../vendor}"
slice="$VENDOR/ghostty-vt.xcframework/macos-arm64_x86_64"
[[ -f "$slice/Headers/module.modulemap" && -f "$slice/libghostty-vt.a" ]] || stop "Install Ghostty with vendor/get.sh first."

command -v uv >/dev/null || stop "uv is needed to build the app (not to run it)."
command -v xcodegen >/dev/null || stop "xcodegen is needed to build the app."
[[ "$ENGINES" == none || -x "$ENGINES/hypergravity-speech" && -x "$ENGINES/llama-server" && -d "$ENGINES/mlx" ]] \
  || stop "The engines for local models are missing. Make them once with: mac/engines/build.sh"
[[ "$ENGINES" == none ]] || "$MAC/engines/build.sh" check "$ENGINES" \
  || stop "The engines for local models are older than their sources. Make them again with: mac/engines/build.sh"
PYTHON="$(uv python find --offline --managed-python --no-project "$PYTHON_VERSION" 2>/dev/null)" \
  || stop "uv has no Python $PYTHON_VERSION. Install it with: uv python install $PYTHON_VERSION"
PYTHON_HOME="$("$PYTHON" -I -c 'import sys; print(sys.base_prefix)')"
[[ "$PYTHON_HOME" == */uv/python/* ]] || stop "This is not the Python that uv installed: $PYTHON_HOME"

# A new folder for every run, so nothing old can end up in the app.
mkdir -p "$BUILD_DIR"
STAGE="$(mktemp -d "$BUILD_DIR/stage.XXXXXX")"
HELPER="$STAGE/helper"
mkdir -p "$HELPER/bin" "$HELPER/lib"
trap 'rm -rf -- "${STAGE:?}"' EXIT

say "Python from $(basename "$PYTHON_HOME")"
LIBRARY="$HELPER/lib/python$PYTHON_VERSION"
cp "$PYTHON_HOME/bin/python$PYTHON_VERSION" "$HELPER/bin/hypergravity-helper"
# Left out: tests, the developer's tools, Tk, and everything that installs packages.
rsync -a \
  --exclude __pycache__ --exclude /site-packages --exclude '/config-*' \
  --exclude /test --exclude /idlelib --exclude /tkinter --exclude /turtledemo --exclude /turtle.py \
  --exclude /ensurepip --exclude /venv --exclude /pydoc_data --exclude /_pyrepl --exclude /lib2to3 \
  --exclude '_tkinter*' --exclude '_dbm*' --exclude EXTERNALLY-MANAGED \
  "$PYTHON_HOME/lib/python$PYTHON_VERSION/" "$LIBRARY/"
# Python notes where it was installed, which names the home folder of whoever builds this.
sed -i '' "s|$PYTHON_HOME|/python|g" "$LIBRARY"/_sysconfigdata_*.py

say "Packages from uv's cache, as locked"
(cd "$SERVER" && uv export --offline --frozen --no-dev --no-emit-project --quiet -o "$STAGE/requirements.txt") >/dev/null
uv pip install --offline --quiet --no-deps --require-hashes --no-compile-bytecode --link-mode copy \
  --python "$PYTHON" --target "$STAGE/packages" -r "$STAGE/requirements.txt" \
  || stop "A package is not in uv's cache. Fetch it once with: cd server && uv sync --python $PYTHON_VERSION"
# Left out: what is only used while developing the helper, tests and sources of compiled parts.
rsync -a \
  --exclude /bin --exclude /.lock --exclude __pycache__ --exclude tests --exclude test \
  --exclude /watchfiles --exclude '/watchfiles-*' --exclude /dotenv --exclude '/python_dotenv-*' \
  --exclude /yaml --exclude /_yaml --exclude '/pyyaml-*' \
  --exclude '*.pyi' --exclude '*.c' --exclude '*.pyx' --exclude '*.pxd' \
  "$STAGE/packages/" "$LIBRARY/site-packages/"
rsync -a --exclude __pycache__ "$SERVER/hypergravity_server" "$LIBRARY/site-packages/"
cp "$MAC/../shared/Resources/default-keybindings.json" "$LIBRARY/site-packages/hypergravity_server/default-keybindings.json"
engines=()
if [[ "$ENGINES" != none ]]; then
  # MLX has a folder of its own, so that the helper itself never loads anything from it.
  mkdir "$HELPER/engines"
  rsync -a --exclude __pycache__ "$ENGINES/llama-server" "$ENGINES/hypergravity-speech" "$ENGINES/mlx" "$HELPER/engines/"
  engines=("$ENGINES/licenses" "$HELPER/engines/mlx")
fi

RUN="$HELPER/bin/hypergravity-helper"
say "Licenses"
"$RUN" -I -B tools/licenses.py "$HELPER" ../shared/Fonts/LICENSES.txt licenses/python-parts.txt $engines > "$STAGE/Acknowledgements.txt"

# Compiled now, since the app must not change after it is signed. The compiled files do not
# depend on dates, which copying would change. They do not name the folder of this build either.
say "Compiling"
"$RUN" -I -B -m compileall -q -j 0 -s "$HELPER" -p /helper --invalidation-mode unchecked-hash "$HELPER" >/dev/null

say "The engine"
engine=(swift build $flags --package-path ../engine --scratch-path "$BUILD_DIR/engine" -c release --arch arm64 --product hypergravity-engine -j 6)
"${engine[@]}" > "$BUILD_DIR/engine.log" 2>&1 \
  || { grep -E 'error:' "$BUILD_DIR/engine.log" | sort -u >&2; stop "The engine did not build. All of it: $BUILD_DIR/engine.log"; }
# Without the notes for a debugger, which name the folder it was built in.
strip -S -x -o "$HELPER/bin/hypergravity-engine" "$("${engine[@]}" --show-bin-path)/hypergravity-engine" 2>/dev/null
if otool -L "$HELPER/bin/hypergravity-engine" | grep $'^\t' | grep -qvE '^\s(/usr/lib|/System)/'; then
  stop "The engine needs something that other Macs do not have."
fi

say "The docs helper"
docs=(swift build $flags --package-path ../docs-helper --scratch-path "$BUILD_DIR/docs-helper" -c release --arch arm64 --product hypergravity-docs -j 6)
"${docs[@]}" > "$BUILD_DIR/docs-helper.log" 2>&1 \
  || { grep -E 'error:' "$BUILD_DIR/docs-helper.log" | sort -u >&2; stop "The docs helper did not build. All of it: $BUILD_DIR/docs-helper.log"; }
# Without the notes for a debugger, which name the folder it was built in.
strip -S -x -o "$HELPER/bin/hypergravity-docs" "$("${docs[@]}" --show-bin-path)/hypergravity-docs" 2>/dev/null
if otool -L "$HELPER/bin/hypergravity-docs" | grep $'^\t' | grep -qvE '^\s(/usr/lib|/System)/'; then
  stop "The docs helper needs something that other Macs do not have."
fi

say "The app"
xcodegen generate --quiet
conditions=()
# A test build gets a name of its own, so that it never touches the choices of the real app.
[[ -n "$CONDITIONS" ]] && conditions=(
  "SWIFT_ACTIVE_COMPILATION_CONDITIONS=\$(inherited) $CONDITIONS"
  PRODUCT_BUNDLE_IDENTIFIER=net.oovra.hypergravity.mac.testing
)
if [[ -n "${RELEASE_CONFIG:-}" ]]; then
  [[ -z "$CONDITIONS" && ( "$ENGINES" != none || $#flags -gt 0 ) && "$SIGN_ID" == "Developer ID Application: "* ]] \
    || stop "A release needs the model engines, Developer ID and no test conditions."
  conditions=("MARKETING_VERSION=$RELEASE_VERSION" "CURRENT_PROJECT_VERSION=$RELEASE_BUILD")
fi
NEW="$STAGE/Hypergravity.app"
if (( $#flags )); then
  zsh ../tools/release/tests/compile.sh "$NEW" "$slice"
else
  xcodebuild build -project Hypergravity.xcodeproj -scheme Hypergravity -configuration Release \
    -destination 'platform=macOS,arch=arm64' ONLY_ACTIVE_ARCH=YES -derivedDataPath "$BUILD_DIR/dd" -jobs 6 \
    HYPERGRAVITY_VENDOR="$VENDOR" CODE_SIGNING_ALLOWED=NO $conditions > "$BUILD_DIR/xcodebuild.log" 2>&1 \
    || { grep -E 'error:' "$BUILD_DIR/xcodebuild.log" | sort -u >&2; stop "The app did not build. All of it: $BUILD_DIR/xcodebuild.log"; }
  ditto "$BUILD_DIR/dd/Build/Products/Release/Hypergravity.app" "$NEW"
fi
# As for the engine: the notes for a debugger name the folder it was built in. The plug-ins have such notes too.
for program in "$NEW/Contents/MacOS/Hypergravity" "$NEW"/Contents/PlugIns/*/Contents/MacOS/*(N); do
  strip -S "$program" 2>/dev/null
done
mv "$HELPER" "$NEW/Contents/Resources/helper"
cp "$STAGE/Acknowledgements.txt" "$NEW/Contents/Resources/"
mkdir -p "$NEW/Contents/Resources/bin"
install -m 755 tools/hyg "$NEW/Contents/Resources/bin/hyg"
say "The hands"
../hands/pack.sh "$NEW" "$BUILD_DIR/hands" $flags || stop "Without them no agent can work in other apps."
# The distribution script adds the signed update URL and public keys before the final seal.
if [[ "$SIGN_ID" != - && -z "$CONDITIONS" ]]; then
  say "The updater"
  /bin/bash ../updater/pack.sh "$NEW" "$BUILD_DIR/updater" > "$BUILD_DIR/updater.log" 2>&1 \
    || stop "The updater did not build. See $BUILD_DIR/updater.log"
fi
xattr -cr "$NEW"
found="$(grep -rlF -e "$HOME" -e "${${MAC:h}#/private}" "$NEW" || true)"
[[ -z "$found" ]] || stop "Your home folder, or the one this was built in, is named in: $found"

if [[ -n "${RELEASE_CONFIG:-}" ]]; then
  if [[ ! -x "$NEW/Contents/Helpers/hypergravity-update" ]]; then
    updater=(swift build $flags --package-path ../updater --scratch-path "$BUILD_DIR/updater" -c release --arch arm64 --product hypergravity-update)
    "${updater[@]}"
    strip -S -x -o "$NEW/Contents/Helpers/hypergravity-update" "$("${updater[@]}" --show-bin-path)/hypergravity-update"
  fi
  "$PYTHON" -E -s -B ../tools/release/seal.py "$NEW" "$RELEASE_CONFIG"
  mv "$NEW" "$BUILD_DIR/Hypergravity.app"
  exit 0
fi

say "Signing with ${SIGN_ID/#-/an ad hoc signature}"
sign=(codesign --force --options runtime --sign "$SIGN_ID")
entitled=()
if [[ "$SIGN_ID" == - ]]; then
  # Without a team, the helper could not load its own signed libraries.
  cat > "$STAGE/adhoc.entitlements" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>com.apple.security.cs.disable-library-validation</key><true/></dict></plist>
PLIST
  entitled=(--entitlements "$STAGE/adhoc.entitlements")
else
  sign+=(--timestamp)
fi
IN="$NEW/Contents/Resources/helper"
libraries=()
while IFS= read -r file; do
  [[ "$(file -b "$file")" == Mach-O* ]] && libraries+=("$file")
done < <(find "$IN" -type f ! -path "$IN/bin/*" \( -name '*.so' -o -name '*.dylib' -o -perm -100 \))
(( $#libraries )) && "${sign[@]}" $libraries 2>/dev/null
"${sign[@]}" --identifier net.oovra.hypergravity.engine "$IN/bin/hypergravity-engine" 2>/dev/null
"${sign[@]}" --identifier net.oovra.hypergravity.docs "$IN/bin/hypergravity-docs" 2>/dev/null
"${sign[@]}" $entitled --identifier net.oovra.hypergravity.helper "$IN/bin/hypergravity-helper" 2>/dev/null
"${sign[@]}" "$NEW/Contents/Helpers/Hypergravity Hands.app" 2>/dev/null
"${sign[@]}" "$NEW/Contents/PlugIns/DockTile.docktileplugin"
signedParts=$(( $#libraries + 5 ))
if [[ -x "$NEW/Contents/Helpers/hypergravity-update" ]]; then
  (( signedParts += 1 ))
  "${sign[@]}" --identifier net.oovra.hypergravity.update "$NEW/Contents/Helpers/hypergravity-update"
fi
"${sign[@]}" --entitlements "$MAC/Hypergravity/Hypergravity.entitlements" "$NEW" 2>/dev/null
codesign --verify --deep --strict "$NEW"
if find "$NEW" -type l -exec readlink {} + | grep -q '^/'; then stop "A link points outside the app."; fi

APP="$BUILD_DIR/Hypergravity.app"
if [[ -e "$APP" ]]; then mv "$APP" "$STAGE/before.app"; fi
mv "$NEW" "$APP"
say "$APP"
say "$(du -sm "$APP" | cut -f1) MB, of which the helper $(du -sm "$APP/Contents/Resources/helper" | cut -f1) MB, $signedParts signed parts inside"
