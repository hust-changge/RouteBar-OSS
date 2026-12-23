# RouteBar 2.5.1 · 源码和第三方组件

RouteBar 的原创代码、构建脚本和文档采用 MIT + NO CLAUDE（MITNC-1.0，SPDX `LicenseRef-MITNC-1.0`）。版权归 RouteBar contributors 所有。完整协议见 [LICENSE](LICENSE)。本程序不提供担保。安装包中的各个独立组件保留各自的许可和版权声明。

2.5.1 源码见[主分支](https://github.com/hust-changge/RouteBar-OSS/tree/main)。已发布的安装包对应 [RouteBar v2.5.0 源码及构建脚本](https://github.com/hust-changge/RouteBar-OSS/tree/v2.5.0) · [DMG 与配套源码下载](https://github.com/hust-changge/RouteBar-OSS/releases/tag/v2.5.0)

## Mihomo v1.19.35

RouteBar 以独立进程运行 MetaCubeX 项目发布的 [macOS arm64 程序](https://github.com/MetaCubeX/mihomo/releases/download/v1.19.35/mihomo-darwin-arm64-v1.19.35.gz)。解压后原样分发，使用 GPLv3。原许可位于应用内的 `Contents/Resources/LICENSE-mihomo.txt`。

| 配套材料 | 取用方式 |
| --- | --- |
| 对应源码、许可证、构建脚本、go.mod、go.sum | [同版源码压缩包](https://github.com/hust-changge/RouteBar-OSS/releases/download/v2.5.0/mihomo-v1.19.35-source.tar.gz) · [上游提交 af0c8cd](https://github.com/MetaCubeX/mihomo/tree/af0c8cd6fe314e01cad8bb6bfbe3df717262a1a0) |
| 上游同版本 Go 依赖及附带声明 | [同版依赖压缩包](https://github.com/hust-changge/RouteBar-OSS/releases/download/v2.5.0/mihomo-v1.19.35-vendor.tar.gz) · [原始 vendor.tar.gz](https://github.com/MetaCubeX/mihomo/releases/download/v1.19.35/vendor.tar.gz) |
| 编译步骤与工具 | [上游构建工作流](https://github.com/MetaCubeX/mihomo/blob/v1.19.35/.github/workflows/build.yml) · [上游发布的构建工具链](https://github.com/MetaCubeX/mihomo/releases/download/v1.19.35/toolchain.tar.gz) |

在有公开根证书包的 Linux 构建机上，依次解压源码和依赖。源码包来自上游标签 `v1.19.35`，依赖包解压后应当生成 `vendor/`。以该版本的工作流为准，选择 Darwin arm64 目标、Go 1.26、`CGO_ENABLED=0` 和 `with_gvisor`。上游构建还会更新公开根证书列表并写入版本和构建时间。以下示例可生成同目标程序，时间、工具链或证书差异会改变二进制摘要。

```sh
tar -xzf mihomo-v1.19.35-source.tar.gz
tar -xzf mihomo-v1.19.35-vendor.tar.gz -C mihomo-1.19.35
cd mihomo-1.19.35
cp /etc/ssl/certs/ca-certificates.crt component/ca/ca-certificates.crt
CGO_ENABLED=0 GOOS=darwin GOARCH=arm64 go build -mod=vendor -tags with_gvisor -trimpath \
  -ldflags "-X github.com/metacubex/mihomo/constant.Version=v1.19.35 -w -s -buildid=" .
```

## ProxyBridge 4.3.0

[InterceptSuite / ProxyBridge](https://github.com/InterceptSuite/ProxyBridge/tree/v4.3.0_Macos) · [上游正式安装包](https://github.com/InterceptSuite/ProxyBridge/releases/tag/v4.3.0_Macos) · [MIT 许可](https://github.com/InterceptSuite/ProxyBridge/blob/v4.3.0_Macos/LICENSE)

DMG 内的安装器保留原厂签名的通用 PKG 和 `Contents/Resources/LICENSE-ProxyBridge.txt`。RouteBar 只调用其公开的命令行入口。安装或启用网络扩展仍需用户授权。

## CPython 3.12.16

使用 [Astral python-build-standalone 20261215](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215) 的 Apple Silicon 运行时。[CPython 源码](https://github.com/python/cpython/tree/v3.12.16)及其依赖遵循各自许可。打包脚本只选取所需的解释器、标准库与扩展，移除 pip、Tk、IDLE 和测试等内容。应用内 `Contents/Resources/Python/NOTICE.txt` 记录原始下载地址与摘要，`licenses/` 保留许可和版权声明。

## 界面与名称

文档示例中的第三方应用名称及图标用于说明如何选择应用。相应商标、图标及其他第三方内容的权利归各自权利人所有。RouteBar 与这些产品及其提供方没有隶属关系。
