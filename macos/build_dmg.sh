#!/bin/bash
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
"$HERE/build_app.sh" --bundle
mkdir -p "$ROOT/dist"
DMG="$ROOT/dist/CopyTrap-Classroom.dmg"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
cp -R "$ROOT/CopyTrap Classroom.app" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
hdiutil create -volname "CopyTrap Classroom" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
echo "Created $DMG"
