#!/bin/bash
set -eu
cd "$(dirname "$0")"
/usr/bin/codesign --verify --deep --strict Cloudfree.app
base="$PWD/Cloudfree.app/Contents/Resources/Studio"
exec "$base/runtime/bin/python3.13" -IB "$base/enterprise_launcher.py"
