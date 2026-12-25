#!/bin/zsh
# Takes the package DeckelCore from a checkout of Deckel and shows what is different from ours.
#   engine/bring-deckel.sh <checkout of Deckel>
# Nothing is taken over while the copy here has changes that are not committed.
set -euo pipefail
from="${1:?Which checkout of Deckel?}/Packages/DeckelCore"
here="${0:A:h}"
[[ -f "$from/Package.swift" ]] || { print -u2 "There is no DeckelCore in $1."; exit 1 }
if [[ -n "$(git -C "$here" status --porcelain -- DeckelCore)" ]]; then
  print -u2 "engine/DeckelCore has changes that are not committed. Commit them first."
  exit 1
fi
rsync -a --delete --exclude .build --exclude .swiftpm "$from/" "$here/DeckelCore/"
commit="$(git -C "$1" log -1 --format='%h on %D')"
git -C "$here" --no-pager diff --stat -- DeckelCore
print "Taken from $commit."
print "What is missing now stood in engine/DECKEL. Bring it back where Deckel does not have it, and note the new commit there."
