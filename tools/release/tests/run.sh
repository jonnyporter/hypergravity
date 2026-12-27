#!/bin/zsh
# Separate scratch directory so the trial signer never shares a build with the real one.
set -euo pipefail
cd "${0:A:h}/.."
flags=(--disable-sandbox --build-system native -j 4)
trial=(swift build $flags --scratch-path .build/trial -Xswiftc -DTRIAL)
"${trial[@]}" --product release-key
export RELEASE_KEY="$("${trial[@]}" --show-bin-path)/release-key"
swift build $flags --package-path ../../updater --product update-check
export UPDATE_CHECK="$(swift build $flags --package-path ../../updater --show-bin-path)/update-check"
exec "${PY:-python3}" -E -s -B tests/trial.py
