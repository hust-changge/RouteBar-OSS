#!/bin/zsh
# Download only at build time. The installed app never fetches an executable.
set -eu
umask 077
cd "${0:A:h:h}"
[[ "$(uname -m)" == arm64 ]] || { echo '需要 Apple 芯片版 macOS' >&2; exit 1; }
version=v1.19.35
mkdir -p build/Engine
cd build/Engine
sha() { /usr/bin/shasum -a 256 "$1" | /usr/bin/awk '{ print $1 }'; }
fetch() {
  local dest=$1 url=$2 expected=$3
  if [[ ! -f "$dest" || "$(sha "$dest")" != "$expected" ]]; then
    /usr/bin/curl -qfsSL --proto '=https' --proto-redir '=https' --max-time 120 --retry 2 -o "$dest.tmp" "$url"
    [[ "$(sha "$dest.tmp")" == "$expected" ]] || { echo "SHA-256 校验失败" >&2; exit 1; }
    mv "$dest.tmp" "$dest"
  fi
}
fetch mihomo.gz "https://github.com/MetaCubeX/mihomo/releases/download/$version/mihomo-darwin-arm64-$version.gz" 82964a173f0c8741e22cf361dd9b78da1e8840c02ec0a1af6b5aa849a684aed7
fetch LICENSE "https://raw.githubusercontent.com/MetaCubeX/mihomo/$version/LICENSE" 3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986
gzip -dc mihomo.gz > mihomo.tmp
[[ "$(sha mihomo.tmp)" == 059cdc6ea7b10b4fdbf61be6541160a833a095f53ba1618aec3363a8c37c0f05 ]]
chmod 700 mihomo.tmp
codesign --verify --strict mihomo.tmp
mv mihomo.tmp mihomo
echo "Mihomo $version (GPL-3.0) — https://github.com/MetaCubeX/mihomo/tree/$version" > NOTICE
cat LICENSE >> NOTICE
