#!/bin/zsh
# The build host has Xcode. On the target Mac, use the interpreter in the app.
set -eu
exec /usr/bin/python3 -IB "${0:A:h}/bundle_python.py" "$@"
