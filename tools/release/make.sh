#!/bin/zsh
set -euo pipefail
umask 022
trial=no
if [[ $# == 2 && $2 == --trial ]]; then
    trial=yes
    set -- "$1"
fi
args=("$@")
if [[ $# -ge 3 && $2 == --spare && -f "$3" ]]; then
    args[3]="${3:A}"
    shift 2
fi
if [[ $# != 1 && ( $# != 2 || $2 != --withdraw ) ]]; then
    print -u2 'Usage: tools/release/make.sh 2.1.0 [--trial | --spare file]'
    exit 2
fi
cd "${0:A:h}"
dirty="$(git status --porcelain)"
[[ -z "$dirty" ]] || { print -u2 'Commit your changes first.'; exit 1; }
flags=(-c release)
if [[ $trial == yes && ${TRIAL_FENCED:-} == 1 ]]; then
    export PATH="/Applications/Xcode.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin:/Applications/Xcode.app/Contents/Developer/usr/bin:$PATH"
    export SDKROOT=/Applications/Xcode.app/Contents/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk
    flags=(--disable-sandbox --build-system native -j 4)
    python="${PY:?Set PY to the helper environment}"
else
    unset TRIAL_FENCED
    python="$(uv python find --managed-python --offline --no-project 3.13 2>/dev/null || true)"
    if [[ ${args[-1]} != --withdraw ]]; then
        ./dependencies.sh "$python"
    fi
    [[ -n $python ]] || { print -u2 "Install Python with uv python install 3.13"; exit 1; }
fi
if [[ $trial == yes ]]; then
    flags+=(-Xswiftc -DTRIAL)
    swift build $flags --scratch-path .build/trial --product release-key
    swift build $flags --package-path ../../updater --scratch-path .build/check --product update-check
    export RELEASE_KEY="$(swift build $flags --scratch-path .build/trial --show-bin-path)/release-key"
    export UPDATE_CHECK="$(swift build $flags --package-path ../../updater --scratch-path .build/check --show-bin-path)/update-check"
    exec "$python" -E -s -B tests/dry.py "$1"
fi
RELEASE_KEY="$(./build.sh)"
UPDATE_CHECK="$(swift build --package-path ../../updater -c release --show-bin-path)/update-check"
swift build --package-path ../../updater -c release --product update-check >&2
export RELEASE_KEY UPDATE_CHECK
exec "$python" -E -s -B release.py "${args[@]}"
