#!/bin/zsh
set -euo pipefail
cd "${0:A:h}"
swift build -c release --product release-key >&2
print "$(swift build -c release --show-bin-path)/release-key"
