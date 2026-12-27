#!/bin/bash
# Only this adapter talks to the Keychain and Apple's services.
set -euo pipefail
action=$1
shift
case "$action" in
    archive) exec "$@" ;;
    profile) exec xcrun notarytool history --keychain-profile Hypergravity --output-format json ;;
    identity)
        security find-identity -v -p codesigning | sed -nE 's/.*"(Developer ID Application: .*)"/\1/p'
        ;;
    requirement) codesign --verify --strict --deep -R="$2" "$1" ;;
    team) codesign --verify --strict -R="anchor apple generic and certificate leaf[subject.OU] = \"$2\" and certificate leaf[field.1.2.840.113635.100.6.1.13] exists" "$1" ;;
    sign) codesign --force --timestamp --options runtime --sign "$SIGN_ID" "$@" ;;
    submit) exec xcrun notarytool submit "$1" --keychain-profile Hypergravity --wait --timeout 30m --output-format json ;;
    log) xcrun notarytool log "$1" --keychain-profile Hypergravity ;;
    staple) xcrun stapler staple "$1" && xcrun stapler validate "$1" ;;
    app) spctl --assess --type execute --verbose "$1" ;;
    image) spctl --assess --type open --context context:primary-signature --verbose "$1" ;;
    key) exec "$RELEASE_KEY" "$@" ;;
    *) exit 2 ;;
esac
