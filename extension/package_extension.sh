#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ../dist
OUT="../dist/copytrap-canvas-extension.zip"
rm -f "$OUT"
zip -r "$OUT" manifest.json popup.html popup.css popup.js worker.js scope.js canvas.js notice.css icons/
echo "Built Chrome Web Store package: $OUT"
