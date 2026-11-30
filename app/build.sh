#!/bin/zsh
# Build "Study Player.app", install it to ~/Applications, and add it to the Dock (once).
set -e
cd "${0:A:h}"
PROJECT="${0:A:h:h}"
OUT="build/Study Player.app"
DEST="$HOME/Applications/Study Player.app"

rm -rf build && mkdir -p "$OUT/Contents/MacOS" "$OUT/Contents/Resources"

# icon
[[ -f AppIcon.png ]] || (cd "$PROJECT" && uv run --with pillow python app/make_icon.py app/AppIcon.png)
ICONSET=build/AppIcon.iconset && mkdir -p $ICONSET
for s in 16 32 128 256 512; do
  sips -z $s $s AppIcon.png --out $ICONSET/icon_${s}x${s}.png >/dev/null
  sips -z $((s*2)) $((s*2)) AppIcon.png --out $ICONSET/icon_${s}x${s}@2x.png >/dev/null
done
iconutil -c icns $ICONSET -o "$OUT/Contents/Resources/AppIcon.icns"

swiftc -O main.swift -o "$OUT/Contents/MacOS/StudyPlayer" -framework Cocoa -framework WebKit

cat > "$OUT/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Study Player</string>
  <key>CFBundleDisplayName</key><string>Study Player</string>
  <key>CFBundleIdentifier</key><string>com.ken.studyplayer</string>
  <key>CFBundleExecutable</key><string>StudyPlayer</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.1</string>
  <key>CFBundleVersion</key><string>2</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>LSApplicationCategoryType</key><string>public.app-category.education</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>StudyProjectDir</key><string>$PROJECT</string>
</dict></plist>
EOF

codesign --force --sign - "$OUT" >/dev/null 2>&1 || true
mkdir -p "$HOME/Applications"
rm -rf "$DEST" && cp -R "$OUT" "$DEST"
echo "installed: $DEST"

# Dock (only if it isn't there yet)
if ! defaults read com.apple.dock persistent-apps 2>/dev/null | grep -q "Study%20Player.app"; then
  defaults write com.apple.dock persistent-apps -array-add "<dict><key>tile-data</key><dict><key>file-data</key><dict><key>_CFURLString</key><string>file://${DEST// /%20}/</string><key>_CFURLStringType</key><integer>15</integer></dict></dict></dict>"
  killall Dock
  echo "added to Dock"
fi
