#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
app="${1:-$PWD/.local/build/Shard-God Tiger.app}"
mkdir -p "$app/Contents/MacOS"
cp macbook_client/native/Info.plist "$app/Contents/Info.plist"
xcrun swiftc -parse-as-library -O macbook_client/native/Tiger.swift \
  -o "$app/Contents/MacOS/TigerVoice" -framework AppKit -framework SwiftUI -framework AVFoundation -framework CoreMedia
codesign --force --sign - "$app"
codesign --verify --strict "$app"
printf '%s\n' "$app"
