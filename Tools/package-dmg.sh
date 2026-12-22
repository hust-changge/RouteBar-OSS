#!/bin/zsh
# Produce one offline installer. Stage only immutable project-owned resources.
set -euo pipefail
unset SDKROOT
umask 077
cd "${0:A:h:h}"
Tools/fetch-proxybridge.sh
out=RouteBar-2.5.0-macOS-arm64.dmg
work="$(mktemp -d "$PWD/build/release-XXXXXXXX")"
export ROUTEBAR_BUILD_DIR="$work"
./build.sh
root="$work/volume"
app="$root/安装 RouteBar.app"
mkdir -p "$app/Contents"/{Helpers,Resources,MacOS}
mv "$work/RouteBar.app" "$app/Contents/Helpers/"
cp Installer/setup_mac.py "$app/Contents/Resources/"
cp build/ProxyBridge/ProxyBridge-v4.3.0-Universal-Installer.pkg "$app/Contents/Resources/ProxyBridge.pkg"
cp build/ProxyBridge/LICENSE "$app/Contents/Resources/LICENSE-ProxyBridge.txt"
cp build/RouteBar.icns "$app/Contents/Resources/"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>org.routebar.installer</string>
<key>CFBundleExecutable</key><string>RouteBarInstaller</string>
<key>CFBundleDisplayName</key><string>安装 RouteBar</string>
<key>CFBundleName</key><string>安装 RouteBar</string>
<key>CFBundleIconFile</key><string>RouteBar</string>
<key>CFBundleDevelopmentRegion</key><string>zh_CN</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>7</string>
<key>CFBundleShortVersionString</key><string>2.5.0</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
plutil -lint "$app/Contents/Info.plist"
xcrun swiftc -file-prefix-map "$PWD=." -parse-as-library -swift-version 5 -target arm64-apple-macosx14.0    Installer/Installer.swift -o "$app/Contents/MacOS/RouteBarInstaller"
chmod -R a+rX "$root"
codesign --force --sign - --timestamp=none "$app"
chmod -R a+rX "$root"
codesign --verify --strict --deep "$app"
hdiutil create -quiet -fs HFS+ -volname 'RouteBar 2.5.0' -srcfolder "$root" -format UDZO   -imagekey zlib-level=7 "$work/$out"
hdiutil verify -quiet "$work/$out"
mv "$work/$out" "build/$out"
(cd build && shasum -a 256 "$out" > "$out.sha256" && shasum -a 256 -c "$out.sha256")
