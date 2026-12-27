#!/bin/zsh
set -euo pipefail
[[ $# == 1 || ( $# == 3 && $2 == --spare ) ]] || {
    print -u2 'Usage: tools/release/withdraw.sh 2.1.0 [--spare file]'
    exit 2
}
exec "${0:A:h}/make.sh" "$@" --withdraw
