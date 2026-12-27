#!/bin/bash
set -eu
action=$1
shift
case "$action" in
    archive) exec "${@:1:9}" "" ;;
    profile) [[ ${ANSWER:-} != missing ]] ;;
    identity) [[ ${ANSWER:-} != missing ]] || exit 1; echo "Developer ID Application: Trial (ABCDEFGHIJ)" ;;
    team) codesign -dv "$1" 2>&1 | grep -q 'Signature=adhoc' ;;
    sign) exec codesign --force --timestamp=none --options runtime --sign - "$@" ;;
    key)
        "$RELEASE_KEY" "$@"
        if [[ $1 == sign && ${ANSWER:-} == changed ]]; then
            echo damage >> "$(dirname "$5")/Hypergravity-2.1.0.zip"
        fi ;;

    submit)
        case "${ANSWER:-accepted}" in
            comment)
                if [[ $1 == *.dmg ]]; then
                    printf 'extra\n' | /usr/bin/zip -z "${1%.dmg}.zip" >/dev/null
                fi
                echo '{"status":"Accepted"}' ;;
            accepted|changed) echo '{"status":"Accepted"}' ;;
            rejected) echo '{"status":"Invalid","id":"00000000-0000-0000-0000-000000000000"}' ;;
            never) exec sleep 30 ;;
        esac ;;
    log) echo "rejection log" >&2 ;;
    requirement) codesign --verify --strict --deep -R='identifier "net.oovra.hypergravity.mac"' "$1" ;;
    staple|image|app) codesign --verify --strict "$1" ;;
    *) exit 2 ;;
esac
