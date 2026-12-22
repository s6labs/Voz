#!/bin/bash
# Build "Voz.app" (default: on the Desktop).
# Double-click it to open the reader; drop PDFs on it to open them.
#   scripts/make_app.sh [destination folder]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${1:-$HOME/Desktop}"
APP="$DEST/Voz.app"
PY="${VOZ_PY:-${STORY_READER_PY:-$ROOT/.venv/bin/python}}"   # override: tests only
LOG="$HOME/Library/Logs/Voz.log"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

[ -x "$PY" ] || { echo "Missing $PY — run the install steps in README.md first." >&2; exit 1; }

# AppleScript droplet: runs the reader in the background and returns at once.
cat > "$WORK/launcher.applescript" <<OSA
on run
	-- The launch must leave nothing holding do shell script's output pipe, or
	-- the applet waits forever and every later drop on the icon is lost:
	-- background only the python command (in its own subshell), with all
	-- three of its streams redirected.
	do shell script "cd " & quoted form of "$ROOT" & " && (nohup " & quoted form of "$PY" & " app.py >> " & quoted form of "$LOG" & " 2>&1 < /dev/null &)"
end run

on open theItems
	set args to ""
	repeat with f in theItems
		set args to args & " " & quoted form of (POSIX path of f)
	end repeat
	do shell script "cd " & quoted form of "$ROOT" & " && (nohup " & quoted form of "$PY" & " app.py --open" & args & " >> " & quoted form of "$LOG" & " 2>&1 < /dev/null &)"
end open
OSA

# Tests read the launcher without building the app.
if [ -n "${VOZ_PRINT_LAUNCHER:-${STORY_READER_PRINT_LAUNCHER:-}}" ]; then cat "$WORK/launcher.applescript"; exit 0; fi

rm -rf "$APP"
osacompile -o "$APP" "$WORK/launcher.applescript"

PLIST="$APP/Contents/Info.plist"
PB=/usr/libexec/PlistBuddy
$PB -c "Set :CFBundleName Voz" "$PLIST" 2>/dev/null || $PB -c "Add :CFBundleName string Voz" "$PLIST"
$PB -c "Add :CFBundleIdentifier string io.s6labs.voz" "$PLIST" 2>/dev/null || $PB -c "Set :CFBundleIdentifier io.s6labs.voz" "$PLIST"
$PB -c "Delete :CFBundleDocumentTypes" "$PLIST" 2>/dev/null || true
$PB -c "Add :CFBundleDocumentTypes array" "$PLIST"
$PB -c "Add :CFBundleDocumentTypes:0 dict" "$PLIST"
$PB -c "Add :CFBundleDocumentTypes:0:CFBundleTypeName string PDF document" "$PLIST"
$PB -c "Add :CFBundleDocumentTypes:0:CFBundleTypeRole string Viewer" "$PLIST"
$PB -c "Add :CFBundleDocumentTypes:0:LSHandlerRank string Alternate" "$PLIST"
$PB -c "Add :CFBundleDocumentTypes:0:LSItemContentTypes array" "$PLIST"
$PB -c "Add :CFBundleDocumentTypes:0:LSItemContentTypes:0 string com.adobe.pdf" "$PLIST"

# Icon
ICON_NAME="$($PB -c "Print :CFBundleIconFile" "$PLIST" 2>/dev/null || echo applet)"
ICON_NAME="${ICON_NAME%.icns}"
if swift "$ROOT/scripts/make_icon.swift" "$WORK/icon.png" >/dev/null 2>&1; then
  SET="$WORK/icon.iconset"; mkdir -p "$SET"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$WORK/icon.png" --out "$SET/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$WORK/icon.png" --out "$SET/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$SET" -o "$APP/Contents/Resources/$ICON_NAME.icns"
  cp "$WORK/icon.png" "$ROOT/web/icon.png"
  rm -f "$APP/Contents/Resources/Assets.car"
else
  echo "(icon not drawn: swift unavailable; using the default applet icon)"
fi

# The Info.plist changed, so sign the bundle again (ad hoc, for this computer only).
codesign --force --deep -s - "$APP" >/dev/null 2>&1 || true
touch "$APP"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" >/dev/null 2>&1 || true
echo "Built $APP"
