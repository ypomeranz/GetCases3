#!/bin/bash
# Sign an app with the key mac/make_key.sh made: mac/sign.sh KEY APP
#
# Apple does not know the key, so macOS still asks before a downloaded app is
# first opened.  What the key does is make each build the same program to macOS
# as the last, and let a GetCases know its next version (mac_update.py).
set -euo pipefail
[ $# = 2 ] || { sed -n 2p "$0"; exit 2; }
key=$1 app=$2
work=$(mktemp -d)
keychain="$work/signing.keychain-db"
password=$(uuidgen)
# The keychains macOS looks in, which codesign goes by whatever it is told.
looked_in=()
while IFS= read -r line; do
    line=${line#*\"}
    looked_in+=("${line%\"*}")
done < <(security list-keychains -d user)
finish() {
    security list-keychains -d user -s "${looked_in[@]+"${looked_in[@]}"}" || true
    security delete-keychain "$keychain" 2> /dev/null || true
    rm -rf "$work"
}
trap finish EXIT

umask 077
tr -d ' \r\n' < "$key" | openssl base64 -d -A > "$work/key.p12"
# A keychain of its own, gone again after: what is in yours is not touched.
security create-keychain -p "$password" "$keychain"
security set-keychain-settings "$keychain"
security unlock-keychain -p "$password" "$keychain"
security list-keychains -d user -s "$keychain" "${looked_in[@]+"${looked_in[@]}"}"
security import "$work/key.p12" -k "$keychain" -P getcases -T /usr/bin/codesign > /dev/null || {
    echo "$key is not the text mac/make_key.sh made: copy it again, all of it."
    exit 1
}
security set-key-partition-list -S apple-tool:,apple: -s -k "$password" \
    "$keychain" > /dev/null
identity=$(security find-identity -p codesigning "$keychain" |
    awk '$1 == "1)" { print $2; exit }')
[ -n "$identity" ] || { echo "There is no signing key in $key."; exit 1; }
codesign --force --deep --timestamp=none --keychain "$keychain" \
    --sign "$identity" "$app"
codesign --verify --deep --strict "$app"
