#!/bin/bash
# Make the key GetCases.app is signed with: mac/make_key.sh FILE
#
# Done once.  FILE is all there is of it, as text, for GitHub's secret
# MAC_SIGNING_KEY and for the Macs that build GetCases (see BUILDING.md).
# Never put it in the repository: whoever has it can make what every copy of
# GetCases takes for its next version.  Those copies know the key by its
# certificate's SHA-1, which this prints, for CERTIFICATE in mac_update.py.
set -euo pipefail
[ $# = 1 ] || { sed -n 2p "$0"; exit 2; }
[ ! -e "$1" ] || { echo "$1 is there already"; exit 1; }
umask 077
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

cat > "$work/about" <<'ABOUT'
[req]
prompt = no
distinguished_name = whose
x509_extensions = what_for
[whose]
CN = GetCases
[what_for]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
ABOUT
openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 10950 \
    -config "$work/about" -keyout "$work/key" -out "$work/certificate" 2> /dev/null
# The Mac's keychain reads only the older way of packing the two; the password
# has to be there, and keeps nothing secret.
older=$(openssl pkcs12 -export -help 2>&1 | grep -q -- -legacy && echo -legacy || true)
openssl pkcs12 -export $older -name GetCases -passout pass:getcases \
    -certpbe PBE-SHA1-3DES -keypbe PBE-SHA1-3DES -macalg sha1 \
    -inkey "$work/key" -in "$work/certificate" -out "$work/both"
openssl base64 -in "$work/both" -out "$1"
openssl x509 -in "$work/certificate" -noout -fingerprint -sha1 |
    sed 's/.*=//; s/://g' | tr A-F a-f
