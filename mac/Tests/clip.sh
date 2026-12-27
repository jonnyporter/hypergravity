#!/bin/bash
# clip.sh name [still times in seconds...]. Add the view in DepthClips.swift.
set -eu
cd "$(dirname "$0")/../.."
export HG_CLIP_NAME="${1:?clip.sh name [seconds...]}" HG_CLIP_MODE="${HG_CLIP_MODE:-clip}"
shift
export HG_CLIP_TIMES="$*" HG_CLIP_DIR="${HG_CLIP_DIR:-$PWD/../share/clips}"
mkdir -p "$HG_CLIP_DIR"
if [[ ${X_HG_PICTURES:-} != built ]]; then bash mac/run-tests.sh --build-pictures; fi
bundle="${TMPDIR:?}/hypergravity-mac-tests/HypergravityTests.xctest"
test -s "$bundle/Contents/Resources/default.metallib"
xcrun xctest -XCTest HypergravityTests.DepthClips/testCapture "$bundle"
if [[ $HG_CLIP_MODE == cost ]]; then
    cat "$HG_CLIP_DIR/$HG_CLIP_NAME.txt"
else
    test -s "$HG_CLIP_DIR/$HG_CLIP_NAME.mp4"
    printf '%s\n' "$HG_CLIP_DIR/$HG_CLIP_NAME.mp4"
fi
