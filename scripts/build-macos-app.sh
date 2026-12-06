#!/usr/bin/env bash
# Build (and optionally install) a stably code-signed macOS Dot.app so macOS TCC
# preserves Accessibility & Screen Recording permissions across rebuilds.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_BUNDLE="$ROOT_DIR/apps/dot-hud/src-tauri/target/release/bundle/macos/Dot.app"
INSTALL_APP=false

for arg in "$@"; do
  case "$arg" in
    --install) INSTALL_APP=true ;;
    *) echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

detect_identity() {
  if [[ -n "${APPLE_SIGNING_IDENTITY:-}" ]]; then
    echo "$APPLE_SIGNING_IDENTITY"
    return
  fi
  local identities
  identities="$(security find-identity -v -p codesigning 2>/dev/null || true)"
  for pattern in "Developer ID Application:" "Apple Development:" "Dot Local Dev"; do
    local match
    match="$(echo "$identities" | grep "$pattern" | head -n 1 | sed -E 's/.*"([^"]+)".*/\1/' || true)"
    if [[ -n "$match" ]]; then
      echo "$match"
      return
    fi
  done
}

IDENTITY="$(detect_identity)"
if [[ -n "$IDENTITY" ]]; then
  echo "Signing Dot.app with stable identity: $IDENTITY"
  export APPLE_SIGNING_IDENTITY="$IDENTITY"
else
  echo "Warning: No macOS code-signing identity found; building ad-hoc (TCC permissions may reset on rebuild)." >&2
fi

cd "$ROOT_DIR"
npm run tauri --workspace apps/dot-hud -- build --bundles app

if [[ -n "$IDENTITY" ]]; then
  # Ensure the outer bundle & Info.plist are bound with a stable designated requirement
  codesign --force --deep --sign "$IDENTITY" "$APP_BUNDLE"
fi

echo "Signature verification:"
codesign -dv --verbose=2 "$APP_BUNDLE" 2>&1 | grep -E "^(Identifier|Authority|TeamIdentifier|Signature|Info\.plist)=" || true
codesign -d -r - "$APP_BUNDLE" 2>&1 | grep -E "^designated =>" || true

if [[ "$INSTALL_APP" == "true" ]]; then
  pkill -f "Dot.app/Contents/MacOS/dot-hud" || true
  pkill -f "dot_daemon" || true
  rm -rf /Applications/Dot.app
  cp -R "$APP_BUNDLE" /Applications/Dot.app
  open /Applications/Dot.app
  echo "Installed and launched /Applications/Dot.app"
fi
