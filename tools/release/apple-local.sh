#!/bin/bash
# Called from ship.py inside a disposable checkout, without GitHub credentials.
set -euo pipefail
cd "$(dirname "$0")/../.."
out=${1:?Choose a fresh package directory}
[[ "$(uname -s)" = Darwin && "$(uname -m)" = arm64 ]]
unset UV_PYTHON_PREFERENCE HYPERGRAVITY_VENDOR BUILD_DIR CONDITIONS RELEASE_CONFIG
xcodebuild -version
xcrun metal --version
command -v xcodegen
uv python install 3.13
uv sync --directory server --locked --managed-python --python 3.13
./vendor/get.sh
uv export --directory server --offline --frozen --no-dev --no-emit-project --quiet -o "$TMPDIR/requirements.txt" >/dev/null
python=$(uv python find --offline --managed-python --no-project 3.13)
# A frozen sync may skip the registry metadata needed by the offline installer.
args=(--no-deps --require-hashes --no-compile-bytecode --link-mode copy --python "$python" -r "$TMPDIR/requirements.txt")
uv pip install "${args[@]}" --target "$TMPDIR/seed"
uv pip install --offline "${args[@]}" --target "$TMPDIR/check"
swift test --package-path updater -j 3
./ios/compile.sh
./mac/run-tests.sh UpdateTests ModelTests
if [[ -z "${ENGINES:-}" ]] || ! ./mac/engines/build.sh check "$ENGINES"; then
    unset ENGINES
    ./mac/engines/build.sh mlx whisper llama
fi
./tools/release/mac-download.sh "$out"
