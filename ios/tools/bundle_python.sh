#!/bin/sh
# The app's "Python" build phase: puts Python, its library and the modules the
# app runs into the app (see python_for_ios.py).  Not for bash by its own name,
# in which Python's utils.sh fails on a path with a space in it.
set -e
if [ ! -d "$PROJECT_DIR/build.nosync/app_packages" ]; then
    echo "error: First run: python3.14 ios/tools/python_for_ios.py fetch"
    exit 1
fi
# Xcode does not look where python.org and Homebrew put it.
PATH="$PATH:/Library/Frameworks/Python.framework/Versions/3.14/bin:/opt/homebrew/bin:/usr/local/bin"
PYTHON="${GETCASES_PYTHON:-$(command -v python3.14 || true)}"
if [ -z "$PYTHON" ]; then
    echo "error: Python 3.14 is needed to build the app (python.org has it)."
    exit 1
fi
. "$PROJECT_DIR/build.nosync/Python.xcframework/build/utils.sh"
install_stdlib build.nosync/Python.xcframework
"$PYTHON" "$PROJECT_DIR/tools/python_for_ios.py" bundle "$CODESIGNING_FOLDER_PATH"
# Each compiled module is signed as a framework of its own.
# (With no account to sign as, by nobody: enough to see that it builds.)
EXPANDED_CODE_SIGN_IDENTITY="${EXPANDED_CODE_SIGN_IDENTITY:--}"
process_dylibs build.nosync/Python.xcframework python/lib/python3.14/lib-dynload
