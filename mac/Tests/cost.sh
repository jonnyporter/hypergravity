#!/bin/bash
# cost.sh name. Use the same build as clip.sh.
set -eu
export HG_CLIP_MODE=cost
exec bash "$(dirname "$0")/clip.sh" "${1:?cost.sh name}"
