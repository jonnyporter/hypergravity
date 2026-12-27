#!/bin/bash
# Exercise the packaged program without a release key, an app or a network.
set -euo pipefail
dir=$(mktemp -d "$TMPDIR/update-test.XXXXXX")
trap 'rm -rf -- "${dir:?}"' EXIT
/bin/bash "$(dirname "$0")/../pack.sh" "$dir/Trial.app" "$1"
program="$dir/Trial.app/Contents/Helpers/hypergravity-update"
codesign --force --timestamp=none --options runtime --sign - --identifier net.oovra.hypergravity.update "$program"
codesign --verify --strict "$program"
strings -a "$program" > "$dir/strings"
grep -q 'notarized' "$dir/strings"
grep -q '1.2.840.113635.100.6.1.13' "$dir/strings"
if grep -E 'UpdateKitTests|UpdateTrial|UpdateDelivery|URLSession|--(ad-hoc|trial|requirement)' "$dir/strings"; then exit 1; fi
cd "$dir"
echo '{"requirement":"true","mode":"adHoc"}' > settings.json
for arg in "" --trial "--requirement=true" "-mode adHoc"; do
    code=0
    HG_UPDATE_REQUIREMENT=true HG_UPDATE_MODE=adHoc "$program" $arg < settings.json > reply || code=$?
    [[ ! -s reply ]]
    if [[ -z "$arg" ]]; then [[ $code == 1 ]]; else [[ $code == 64 ]]; fi
done
echo "The release program refused the untrusted caller and all options."
