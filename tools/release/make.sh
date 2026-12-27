#!/bin/zsh
set -euo pipefail
umask 022
args=("$@")
if [[ $# -ge 3 && $2 == --spare && -f "$3" ]]; then
    args[3]="${3:A}"
    shift 2
fi
if [[ $# != 1 && ( $# != 2 || $2 != --withdraw ) ]]; then
    print -u2 'Usage: tools/release/make.sh 2.1.0 [--spare file]'
    exit 2
fi
cd "${0:A:h}"
dirty="$(git status --porcelain)"
[[ -z "$dirty" ]] || { print -u2 'Commit your changes first.'; exit 1; }
RELEASE_KEY="$(./build.sh)"
UPDATE_CHECK="$(swift build --package-path ../../updater -c release --show-bin-path)/update-check"
swift build --package-path ../../updater -c release --product update-check >&2
export RELEASE_KEY UPDATE_CHECK
exec "$(uv python find --managed-python --offline --no-project 3.13)" -E -s -B release.py "${args[@]}"
