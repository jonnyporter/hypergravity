#!/bin/bash
# Render via the Mac test bundle. No app launch, window, helper or live account.
set -eu
cd "$(dirname "$0")/../.."
export HG_PICTURE_BOOK="$PWD/../pictures/book"
case ${1:-} in
    --light|--large)
        export HG_BOOK_VARIANT="${1#--}"
        export HG_PICTURE_BOOK="$HG_PICTURE_BOOK/$HG_BOOK_VARIANT"
        ;;
esac
mkdir -p "$HG_PICTURE_BOOK"
if [[ ${1:-} == --cloud ]]; then
    export HG_CLOUD_PICTURES="$HG_PICTURE_BOOK/cloud"
    mkdir -p "$HG_CLOUD_PICTURES"
    bash mac/run-tests.sh PictureBookTests/testCloudPages
    test -s "$HG_CLOUD_PICTURES/phone-several.png"
    exit 0
fi
if [[ ${1:-} == --readme ]]; then export HG_README=1; fi
if [[ ${1:-} == --modes ]]; then
    export HG_PICTURE_BOOK="$PWD/../pictures"
    bash mac/run-tests.sh PictureBookTests/testModes ModelTests/testSessionModes
    test -s "$HG_PICTURE_BOOK/phone-320-bypass.png"
    exit 0
fi
if [[ ${1:-} == --chooser ]]; then
    export HG_CHOOSER_PICTURES="$PWD/../pictures/chooser"
    mkdir -p "$HG_CHOOSER_PICTURES"
    bash mac/run-tests.sh PictureBookTests/testChooser PictureBookTests/testChooserForms
    HG_BOOK_VARIANT=large xcrun xctest \
        -XCTest HypergravityTests.PictureBookTests/testChooser,HypergravityTests.PictureBookTests/testChooserForms \
        "${TMPDIR:?}/hypergravity-mac-tests/HypergravityTests.xctest"
    test -s "$HG_CHOOSER_PICTURES/codex-mac.png"
    exit 0
fi
if [[ ${1:-} == --start ]]; then  # the page before the first word, in every state; HG_START_ONLY=ready,projects draws only these
    export HG_START_PAGES="$PWD/../pictures/start"
    mkdir -p "$HG_START_PAGES"
    bash mac/run-tests.sh --build-pictures
    export HG_BOOK_LIBRARY="${TMPDIR:?}/hypergravity-mac-tests/HypergravityTests.xctest/Contents/Resources/default.metallib"
    xcrun xctest -XCTest HypergravityTests.StartPageTests/testPictures "${TMPDIR:?}/hypergravity-mac-tests/HypergravityTests.xctest"
    exit 0
fi
if [[ ${1:-} == --duo ]]; then
    bash mac/run-tests.sh PictureBookTests/testResizeKeepsDetail PictureBookTests/testDuoPages
    test -s "$HG_PICTURE_BOOK/sheet-reading-bent.png"
    printf '%s\n' "$HG_PICTURE_BOOK"
    exit 0
fi
if [[ ${X_HG_PICTURES:-} != built ]]; then bash mac/run-tests.sh --build-pictures; fi
bundle="${TMPDIR:?}/hypergravity-mac-tests/HypergravityTests.xctest"
export HG_BOOK_LIBRARY="$bundle/Contents/Resources/default.metallib"
test -s "$HG_BOOK_LIBRARY"
xcrun xctest -XCTest HypergravityTests.PictureBookTests/testPages "$bundle"
if [[ -n ${HG_README:-} ]]; then
    mkdir -p docs/pictures
    for page in mac phone; do
        image="$HG_PICTURE_BOOK/$page-indexed.png"
        ffmpeg -loglevel error -y -threads 1 -filter_complex_threads 1 -i "$HG_PICTURE_BOOK/$page.png" \
            -filter_complex 'split[a][b];[a]palettegen=reserve_transparent=0[p];[b][p]paletteuse=dither=none' \
            -threads 1 "$image"
        test "$(wc -c < "$image")" -lt 300000
        cp "$image" "docs/pictures/$page.png"
    done
    exit 0
fi
test -s "$HG_PICTURE_BOOK/sheet-mac-1440.png"
printf '%s\n' "$HG_PICTURE_BOOK"
