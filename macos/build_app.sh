#!/bin/bash
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
APP="$ROOT/CopyTrap Classroom.app"
SELF_CONTAINED="${1:-}"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" /tmp/swift-module-cache

TMPDIR=/tmp swiftc -O -module-cache-path /tmp/swift-module-cache -framework AppKit "$HERE/CopyTrapMenu.swift" -o "$APP/Contents/MacOS/CopyTrapClassroom"

cat > "$APP/Contents/Info.plist" << 'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>CopyTrapClassroom</string>
  <key>CFBundleIdentifier</key>
  <string>org.dominares.copytrap.classroom</string>
  <key>CFBundleName</key>
  <string>CopyTrap Classroom</string>
  <key>CFBundleDisplayName</key>
  <string>CopyTrap Classroom</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>0.2.0</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>LSUIElement</key>
  <true/>
</dict>
</plist>
PLIST

if [ "$SELF_CONTAINED" = "--bundle" ]; then
  cp "$ROOT/server.py" "$ROOT/qr.py" "$ROOT/qti.py" "$ROOT/lti.py" "$APP/Contents/Resources/"
  cp -R "$ROOT/quizzes" "$ROOT/templates" "$ROOT/web" "$APP/Contents/Resources/"
fi

echo "Built $APP"
