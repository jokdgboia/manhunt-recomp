#!/bin/sh
# Builds Manhunt.app in the project folder: double-click it to play without
# Terminal. It runs tools/launch.sh (card backup, controls.txt, session log in
# recomp/sessions/, then the play copy). The project folder's path is stored
# in the app, so the app can be moved (e.g. to Applications) or kept in the Dock.
# Run again after moving the project folder.
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
APP="$ROOT/Manhunt.app"
case "$APP" in
*/Manhunt.app) rm -rf "$APP" ;;
esac
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>Manhunt</string>
    <key>CFBundleDisplayName</key><string>Manhunt</string>
    <key>CFBundleIdentifier</key><string>local.recomp.manhunt</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>CFBundleShortVersionString</key><string>1.0</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleExecutable</key><string>Manhunt</string>
    <key>CFBundleIconFile</key><string>Manhunt</string>
    <key>LSMinimumSystemVersion</key><string>13.0</string>
    <key>LSApplicationCategoryType</key><string>public.app-category.games</string>
    <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST

# The launcher: the project folder stored at build time (the folder around the
# app as a fallback); exec keeps the game in the app's own process (one Dock icon).
cat > "$APP/Contents/MacOS/Manhunt" <<LAUNCH
#!/bin/sh
MANHUNT_ROOT="$ROOT"
[ -d "\$MANHUNT_ROOT/recomp" ] || MANHUNT_ROOT=\$(cd "\$(dirname "\$0")/../../.." && pwd)
export MANHUNT_ROOT
exec "\$MANHUNT_ROOT/tools/launch.sh"
LAUNCH
chmod +x "$APP/Contents/MacOS/Manhunt"

# Icon: drawn here (a camcorder viewfinder with a red recording light).
ICONSET=$(mktemp -d)/Manhunt.iconset
mkdir -p "$ICONSET"
python3 - "$ICONSET" <<'PY'
import sys
from PIL import Image, ImageDraw
out = sys.argv[1]
def draw(size):
    s = 1024
    img = Image.new('RGBA', (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((40, 40, s - 40, s - 40), radius=200, fill=(22, 22, 24, 255))
    # viewfinder corner brackets
    w, m, L = 34, 210, 150
    white = (225, 225, 225, 255)
    def box(x0, y0, x1, y1):
        d.rectangle((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), fill=white)
    for x, y, dx, dy in ((m, m, 1, 1), (s - m, m, -1, 1), (m, s - m, 1, -1), (s - m, s - m, -1, -1)):
        box(x, y, x + dx * L, y + dy * w)   # horizontal arm
        box(x, y, x + dx * w, y + dy * L)   # vertical arm
    # recording light
    r = 120
    cx, cy = s // 2, s // 2
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(205, 28, 28, 255))
    return img.resize((size, size), Image.LANCZOS)
for base in (16, 32, 128, 256, 512):
    draw(base).save(f'{out}/icon_{base}x{base}.png')
    draw(base * 2).save(f'{out}/icon_{base}x{base}@2x.png')
PY
/usr/bin/iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/Manhunt.icns"
rm -rf "$(dirname "$ICONSET")"
touch "$APP"
echo "made $APP"
