#!/bin/zsh
set -euo pipefail
umask 077
if [[ $# == 3 && $1 == save && $2 == spare && -d "$3" ]]; then
    set -- save spare "${3:A}"
elif [[ $# != 2 || ( $1 != create && $1 != public ) || ( $2 != active && $2 != spare ) ]]; then
    print -u2 'Usage: tools/release/keys.sh create|public active|spare'
    print -u2 '       tools/release/keys.sh save spare <folder>'
    exit 2
fi
cd "${0:A:h}"
RELEASE_KEY="$(./build.sh)"
export RELEASE_KEY
exec ./apple.sh key "$@"
