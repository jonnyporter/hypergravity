#!/bin/bash
# Render via the Mac test bundle. No app launch, window, helper or live account.
set -eu
cd "$(dirname "$0")/../.."
export HG_PICTURE_BOOK="$PWD/../pictures/book"
mkdir -p "$HG_PICTURE_BOOK"
bash mac/run-tests.sh PictureBookTests/testPages
test -s "$HG_PICTURE_BOOK/sheet-mac-1440.png"
printf '%s\n' "$HG_PICTURE_BOOK"
