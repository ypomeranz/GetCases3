#!/bin/bash
# Build GetCases.app.  Run from anywhere: mac/build.sh
#
# Everything is made in ~/Library/Caches/GetCases-mac, not here: Documents is
# often kept in iCloud, which would upload the gigabyte of packages, and may
# spoil an app's signature or move its files off the Mac.
set -euo pipefail
cd "$(dirname "$0")/.."

made="$HOME/Library/Caches/GetCases-mac"
python="$made/venv/bin/python"
mkdir -p "$made"
[ -x "$python" ] || python3 -m venv "$made/venv"
"$python" -m pip install --quiet --disable-pip-version-check \
    -r requirements.txt pyinstaller

# Files iCloud has moved off this Mac to save space come back when they are
# read; one at a time, the build seems to hang on them.
offloaded() {
    find . \( -name .git -o -path ./build -o -path ./dist -o -name __pycache__ \
        -o -name test_data -o -path "./US Reports" \) -prune \
        -o -type f -flags +dataless "$@"
}
if [ -n "$(offloaded -print | head -1)" ]; then
    echo "Fetching $(offloaded -print | wc -l | tr -d ' ') files from iCloud..."
    offloaded -print0 | xargs -0 -n 8 -P 8 cat > /dev/null
fi

echo "Building. This takes a few minutes..."
"$python" -m PyInstaller --noconfirm --log-level WARN \
    --distpath "$made/dist" --workpath "$made/work" mac/GetCases-mac.spec
rm -rf "$made/dist/GetCases"        # a step on the way to the app
app="$made/dist/GetCases.app"
# With GetCases' key, where this Mac has it (see BUILDING.md).
key="${MAC_SIGNING_KEY_FILE:-$HOME/.getcases/MAC_SIGNING_KEY.txt}"
if [ -f "$key" ]; then
    mac/sign.sh "$key" "$app"
    codesign --verify "-R=$("$python" mac_update.py)" "$app" || {
        echo "It is signed with another key than CERTIFICATE in mac_update.py,"
        echo "so the copies people have would not take it for an update."
        exit 1
    }
    echo "Signed with GetCases' key."
else
    codesign --verify --deep --strict "$app"
    echo "NOT signed with GetCases' key, which is not at $key:"
    echo "copies people have will not install this one by themselves."
fi

echo "Built $made/dist/GetCases.app"
echo "Drag it to Applications. To see it in Finder:"
echo "    open -R \"$made/dist/GetCases.app\""
