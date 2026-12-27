#!/bin/bash
# Pair the installed phone sources with this checkout's helper.
set -euo pipefail
cd "$(dirname "$0")/../.."
revision=9cccfa71
before="${TMPDIR:-/tmp}/hg-before-$(printf %s "$PWD" | cksum | cut -d" " -f1)-$(git rev-parse "$revision")"
mkdir -p "$before"
exec 9> "$before/lock"
perl -MFcntl=:flock -e 'open my $lock, ">&=", 9; flock $lock, LOCK_EX'
if [[ ! -f "$before/prepared" ]]; then
  git archive "$revision" tests/Phone shared ios/Hypergravity/App mac/Hypergravity/Model server/hypergravity_server |
    tar -xf - -C "$before"
  mv "$before/server" "$before/old-server"
  ln -s "$PWD/server" "$before/server"
  ln -s ../../../../ios/Hypergravity/App/ChatModel.swift "$before/tests/Phone/Sources/Phone/ChatModel.swift"
  echo 'final class TipJarManager { func recordCompletedUsageTurn() {} }' > "$before/tests/Phone/Sources/Phone/Tips.swift"
  touch "$before/prepared"
fi
test -d "$before/old-server/hypergravity_server"
if [[ ${1:-} == --prepare ]]; then
  echo "$before/old-server"
  exit
fi
export HG_SOURCES="$PWD"
export DEVELOPER_DIR="${DEVELOPER_DIR:-$(xcode-select -p)}"
export HYPERGRAVITY_PYTHON="${HYPERGRAVITY_PYTHON:-${PY:-$PWD/server/.venv/bin/python}}"
test -x "$HYPERGRAVITY_PYTHON"
test "$before/server" -ef "$PWD/server"
source="$before/tests/Phone/Tests/PhoneTests/Before.swift"
cmp -s tests/Before/Before.swift "$source" || cp tests/Before/Before.swift "$source"
home=$(mktemp -d "${TMPDIR:-/tmp}/before.XXXXXX")
trap 'rm -rf "$home"' EXIT
export CFFIXED_USER_HOME="$home"
swift test --package-path "$before/tests/Phone" --disable-sandbox --build-system native -j 4 --filter Before.test23InstalledPhone
