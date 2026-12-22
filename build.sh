#!/bin/zsh
set -euo pipefail
cd "${0:A:h}"
umask 077
unset SDKROOT
Tools/fetch-engine.sh
name=RouteBar
bundle=org.routebar.app
flags=()
if [[ "${1:-}" == --preview ]]; then
  name=RouteBarPreview
  bundle=org.routebar.preview
  flags=(-D PREVIEW Tools/Preview.swift)
fi
app="${ROUTEBAR_BUILD_DIR:-build}/$name.app"
mkdir -p "$app/Contents/Helpers" "$app/Contents/MacOS" "$app/Contents/Resources/Backend" build/RouteBar.iconset
if [[ ! -f build/RouteBar.icns || Tools/Icon.swift -nt build/RouteBar.icns ]]; then
  xcrun swift Tools/Icon.swift build/RouteBar.iconset
  iconutil -c icns build/RouteBar.iconset -o build/RouteBar.icns
fi
mkdir -p "$app/Contents/Resources/Tools"
cp Tools/connect_mcp.py "$app/Contents/Resources/Tools/"
cp build/RouteBar.icns "$app/Contents/Resources/"
cp LICENSE THIRD_PARTY.md "$app/Contents/Resources/"
cp build/Engine/mihomo "$app/Contents/Helpers/"
cp build/Engine/NOTICE "$app/Contents/Resources/LICENSE-mihomo.txt"
Tools/bundle-python.sh "$app/Contents/Resources/Python"
xcrun swiftc -file-prefix-map "$PWD=." -parse-as-library -swift-version 5 -target arm64-apple-macosx14.0 \
  -module-name RouteBarVault Tools/RouteBarVault.swift -o "$app/Contents/Helpers/RouteBarVault"
codesign --force --identifier org.routebar.vault --sign - --timestamp=none "$app/Contents/Helpers/RouteBarVault"
cp Backend/{vault,relay,home_upgrade,control,bindings,bridge_template,fresh_bridge,lanes,stage_routes,subscriptions,home,gateway,macproxy,globalproxy,mcp_settings,mcp_stdio,routebar_mcp}.py "$app/Contents/Resources/Backend/"
cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
<key>CFBundleIdentifier</key><string>$bundle</string>
<key>CFBundleExecutable</key><string>RouteBar</string>
<key>CFBundleDisplayName</key><string>RouteBar</string>
<key>CFBundleName</key><string>RouteBar</string>
<key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
<key>CFBundleIconFile</key><string>RouteBar</string>
<key>CFBundleDevelopmentRegion</key><string>zh_CN</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>7</string>
<key>CFBundleShortVersionString</key><string>2.5.0</string>
<key>LSUIElement</key><true/>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSPrincipalClass</key><string>NSApplication</string>
</dict></plist>
PLIST
plutil -lint "$app/Contents/Info.plist"
xcrun swiftc -file-prefix-map "$PWD=." -swift-version 5 -target "$(uname -m)-apple-macosx14.0" -module-name RouteBar \
  Sources/*.swift "${flags[@]}" -o "$app/Contents/MacOS/RouteBar"
chmod 700 "$app/Contents/MacOS/RouteBar"
codesign --force --sign - --timestamp=none "$app"
codesign --verify --strict --deep "$app"
if [[ "$name" == RouteBarPreview ]]; then
  "$app/Contents/MacOS/RouteBar"
else
  printf '%s\n' "${app:A}"
fi
