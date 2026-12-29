#!/bin/zsh
# Check the full offline inputs before compiling either release tool.
set -eu
cd "${0:A:h}/../.."
errors=()
engines="${ENGINES:-$PWD/mac/engines/build/ready}"
if [[ ! -x "$engines/llama-server" || ! -x "$engines/hypergravity-speech" || ! -d "$engines/mlx" ]] ||
   ! mac/engines/build.sh check "$engines" >/dev/null 2>&1; then
  errors+=("Build the local engines with mac/engines/build.sh")
fi
slice="${HYPERGRAVITY_VENDOR:-$PWD/vendor}/ghostty-vt.xcframework/macos-arm64_x86_64"
[[ -f "$slice/Headers/module.modulemap" && -f "$slice/libghostty-vt.a" ]] ||
  errors+=("Install Ghostty with vendor/get.sh")
work="$(mktemp -d "$TMPDIR/release.XXXXXX")"
trap 'rm -rf -- "${work:?}"' EXIT
if [[ -z "$1" ]] ||
   ! (cd server && uv export --offline --frozen --no-dev --no-emit-project --quiet -o "$work/requirements.txt") >/dev/null ||
   ! uv pip install --offline --quiet --no-deps --require-hashes --no-compile-bytecode --link-mode copy \
     --python "$1" --target "$work/packages" -r "$work/requirements.txt"; then
  errors+=("Prepare Python and the locked packages with (cd server && uv sync --python 3.13)")
fi
if (( $#errors )); then
  print -u2 -l -- "$errors[@]"
  exit 1
fi
