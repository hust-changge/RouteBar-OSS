#!/bin/zsh
# Offline payload for the installer. Reuse verified downloads, never the live app.
set -euo pipefail
umask 077
cd "${0:A:h:h}"
mkdir -p build/ProxyBridge
cd build/ProxyBridge
fetch() {
  local name=$1 url=$2 expected=$3
  if [[ ! -f "$name" || "$(/usr/bin/shasum -a 256 "$name" | /usr/bin/awk '{print $1}')" != "$expected" ]]; then
    /usr/bin/curl -qfsSL --proto '=https' --proto-redir '=https' --retry 2 --max-time 120 "$url" -o "$name.tmp"
    [[ "$(/usr/bin/shasum -a 256 "$name.tmp" | /usr/bin/awk '{print $1}')" == "$expected" ]]
    mv "$name.tmp" "$name"
  fi
}
pkg=ProxyBridge-v4.3.0-Universal-Installer.pkg
fetch "$pkg" "https://github.com/InterceptSuite/ProxyBridge/releases/download/v4.3.0_Macos/$pkg" acc5c06c8a06ebe8d7ef99d3472bc0dbc2e15e7651c7a1191de81af668e457d2
fetch LICENSE 'https://raw.githubusercontent.com/InterceptSuite/ProxyBridge/v4.3.0_Macos/LICENSE' 525ad01340fd97de6bef499c80f730aed28042d5387b2460f6626184ccb688cb
/usr/sbin/pkgutil --check-signature "$pkg" | /usr/bin/grep 'L4HJT32Z59'
