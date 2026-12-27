#!/bin/bash
# Render via the Mac test bundle. No app launch, window, helper or live account.
set -eu
cd "$(dirname "$0")/../.."
export HG_PICTURE_BOOK="$PWD/../pictures/book"
mkdir -p "$HG_PICTURE_BOOK"
if [[ ${1:-} == --readme ]]; then export HG_README=1; fi
bash mac/run-tests.sh PictureBookTests/testPages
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
