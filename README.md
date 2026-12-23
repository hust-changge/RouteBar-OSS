<p align="center">
  <img src="docs/images/routebar.png" width="96" alt="RouteBar 应用图标">
</p>

<h1 align="center">RouteBar</h1>

<p align="center"><strong>在 Mac 菜单栏里，为每个应用选择独立的公网出口。</strong></p>
<p align="center">v2.5.2 · Apple 芯片 · macOS 14 及以上 · <a href="LICENSE">商用须授权 · No Claude</a></p>

<p align="center">
  <a href="https://github.com/hust-changge/RouteBar-OSS/releases/download/v2.5.2/RouteBar-2.5.2-macOS-arm64.dmg"><strong>下载 2.5.2 DMG</strong></a> ·
  <a href="https://github.com/hust-changge/RouteBar-OSS/releases/download/v2.5.2/RouteBar-2.5.2-macOS-arm64.dmg.sha256">SHA-256 校验文件</a> ·
  <a href="https://github.com/hust-changge/RouteBar-OSS/releases/tag/v2.5.2">版本说明</a> ·
  <a href="SECURITY.md">安全与隐私</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/apps-dark.png">
    <img src="docs/images/apps.png" width="932" alt="RouteBar 应用分流。Claude、Muse 和 Gemini 共用美国家宽，Chrome 使用新加坡直出，系统代理关闭">
  </picture>
</p>

上图演示了两条线路同时工作。Claude、Muse 和 Gemini 共用美国家宽，Chrome 使用新加坡节点。**全局代理保持关闭**，未加入分流的应用沿用系统网络。图片使用模拟数据。保护状态与备用中转示例来自 2.5.0，部分基础界面沿用 2.3.0，版本号以安装包为准。

[新机安装](#新机安装) · [更新旧版](#更新旧版) · [配置第一条线路](#订阅与链式代理) · [分配应用](#应用分流) · [日常使用](#快速上手) · [全局代理](#全局代理与飞连) · [断网保护](#固定-ip-与断网保护) · [MCP 接入](#mcp-接入) · [排查问题](#排查问题) · [恢复与移除](#恢复与移除)

已有线路的用户可以直接查看[应用换线步骤](#应用分流)和[出口检查方法](#检查线路是否生效)。开发者可查看[构建与迁移](#构建与迁移)。

## 已经用 Clash，为什么还要用 RouteBar？

如果你希望 **Chrome 走新加坡节点，另一个应用始终用同一个美国家宽 IP，其他应用照常联网**，RouteBar 可以在 Mac 菜单栏里完成这套配置。日常换线只需选应用和出口，不必手写进程规则或调整策略组。

RouteBar 内置 Mihomo。使用同一内核的 Clash 客户端也能通过[进程规则](https://wiki.metacubex.one/config/rules/)、[链式代理](https://wiki.metacubex.one/config/proxies/dialer-proxy/)和[自动回退](https://wiki.metacubex.one/config/proxy-groups/fallback/)搭建类似的线路。RouteBar 的优势在于把应用分配、最终出口核验和故障处理放在一起。

| 你想做的事 | 在 RouteBar 里怎么做 |
| --- | --- |
| 只给 Chrome 换线 | 关闭全局代理，完全退出 Chrome，在[应用分流](#应用分流)里给它选另一个已核验的出口，再重新打开。其他应用的分配保持不变。 |
| 中转坏了，仍用原来的家宽 IP | 给同一个最终代理[添加最多两个备用中转](#自动切换中转)。检测到故障后，RouteBar 先阻断该线路的普通流量，再换中转。只有最终 IP 与预期一致才恢复放行，全部失败时保持阻断。 |
| 确认整条线路的响应速度 | 在菜单栏点[测延迟](#测量链路延迟)。每次请求都核对出口 IP，显示 3 次 HTTPS 请求的首字节延迟中位数，包含中转和最终代理的耗时。 |

**怎么选？** 需要按应用固定出口、换中转时保持同一 IP，优先考虑 RouteBar。主要按域名分流、维护复杂规则集或自定义 DNS，沿用支持这些配置的 Clash 客户端更方便。RouteBar 只从 Clash 订阅导入支持的节点，不会套用原有分流规则和 DNS 设置。

## 2.5 系列更新

**2.5.2 更新了[许可协议](LICENSE)**。原创代码、脚本和文档商用须事先获得作者书面授权，No Claude 条款继续适用。已安装 2.5.1 的用户可选择「仅更新应用」保留配置。

| 功能 | 如何使用 |
| --- | --- |
| [测延迟](#测量链路延迟) | 2.5.1 新增。在菜单栏或出口线路卡片上查看 3 次测量的中位数，单位为 ms。 |
| [钥匙串保护](#加密已有配置) | 新订阅和新线路默认加密。旧配置可从「保护状态」迁移。 |
| [备用中转](#自动切换中转) | 每条链式线路可选两个备用节点。更换中转时，最终代理与预期 IP 保持不变。 |
| [快速复核](#固定-ip-与断网保护) | 新版守护每次成功后约 15 秒复核。全部候选失败时保持阻断，约 5 秒后重试。 |

新装默认关闭全局代理和 MCP，安装包不含可用线路或订阅。已有 2.x 的用户可先[仅更新应用](#更新旧版)，再选择迁移哪些配置。

[源码与构建](#构建与迁移) · [安全说明](SECURITY.md) · [第三方源码与许可](THIRD_PARTY.md)

## 新机安装

安装镜像内含 [ProxyBridge 4.3.0 官方安装包](https://github.com/InterceptSuite/ProxyBridge/releases/tag/v4.3.0_Macos)、Mihomo 1.19.35 和 CPython 3.12.16。新 Mac 无需另装 Clash、Xcode、Homebrew 或 Python。首次安装 ProxyBridge 需要管理员授权。

### 下载并核对安装包

把上方的 DMG 和同名 `.sha256` 文件都保存到「下载」文件夹。在终端运行以下两行。

```sh
cd ~/Downloads
shasum -a 256 -c RouteBar-2.5.2-macOS-arm64.dmg.sha256
```

看到 `RouteBar-2.5.2-macOS-arm64.dmg: OK` 再打开。若校验失败，请重新下载同一版本的两个文件。

> [!IMPORTANT]
> 官方 ProxyBridge 安装包带开发者签名和 Apple 公证。RouteBar 应用及安装器使用本机临时签名，尚未通过 Developer ID 公证。首次打开时 macOS 可能提示无法验证开发者。请先核对来源和校验值，确认信任后参照 [Apple 对单个应用的打开说明](https://support.apple.com/guide/mac-help/open-a-mac-app-from-an-unknown-developer-mh40616/mac) 操作。无需关闭 Gatekeeper。公司管理的设备可能需要 IT 授权。

### 打开安装器

双击 DMG，打开 **安装 RouteBar**，点击右下角的 **一键安装**。应用会安装到 `~/Applications/RouteBar.app`，无需拖动图标。

<p align="center">
  <img src="docs/images/install.png" width="512" alt="RouteBar 新机安装器，右下角为一键安装">
</p>

缺少 ProxyBridge 时，系统会请求管理员确认。安装器校验官方安装包后，将 ProxyBridge 安装到 `/Applications/ProxyBridge.app`。已安装且签名匹配的 4.3.0 会直接复用。遇到其他版本或正在使用的会话时，先核对原配置，安装器会保留现状。

### 允许网络扩展

RouteBar 会自动打开。如果「应用分流」显示 **分流保护未就绪**，请完成一次 macOS 授权。

1. 点 **打开系统设置**，前往 **通用 → 登录项与扩展 → 网络扩展**。系统版本不同，也可以在设置中搜索「网络扩展」。
2. 启用 **ProxyBridge**。系统询问是否允许添加网络配置时，点 **允许**。由 RouteBar 后台调用 ProxyBridge，平时保持 ProxyBridge 主窗口关闭。
3. 回到 RouteBar 点 **重新检查**。看到 **设置第一条出口线路** 就可以继续。若系统阻止了后台任务，允许相应的登录项，再打开安装器按提示点 **继续设置**。

<details>
<summary>查看等待授权时的界面</summary>

<p align="center">
  <img src="docs/images/permission.png" width="780" alt="应用分流页等待 ProxyBridge 授权，可打开系统设置或重新检查">
</p>

</details>

### 首次连接自己的家宽

新装环境不包含订阅、代理账号或应用规则，默认关闭全局代理和 MCP。安装时只建立当前用户的分流守护、初始探针规则和独立内核。系统代理、DNS、默认路由及 TUN 保持原样。

<p align="center">
  <img src="docs/images/welcome.png" width="780" alt="扩展就绪后，设置第一条出口线路提供导入订阅和手动添加线路两个入口">
</p>

| 你手头已有的配置 | 第一步 | 最终出口 |
| --- | --- | --- |
| 家宽代理，需要机场中转 | 点 **导入订阅…**，在节点旁选 **用作中转…** | [家宽的固定 IP](#填写家宽出口) |
| 家宽代理，可直接连接 | 点 **手动添加线路…**，选 **不使用中转** | [家宽的固定 IP](#填写家宽出口) |
| 只有机场订阅 | 点 **导入订阅…**，在节点旁选 **用作出口…** | [节点首次实测的 IP](#直接使用机场节点) |
| 已有核验通过的线路 | 直接去 **应用分流 → 添加应用** | [所选线路的 IP](#应用分流) |

「添加应用」变灰时，先确认扩展和守护已就绪，并完成至少一条线路的核验。

## 更新旧版

| 检测结果 | 安装器行为 |
| --- | --- |
| 已有完整的 RouteBar 2.0 至 2.5.1 环境，使用 2.5.2 安装器 | 从菜单栏退出旧版后点 **仅更新应用**。保留后台、订阅、线路、应用规则、系统代理和 MCP 设置。原应用备份在 `~/Library/Application Support/RouteBar/Backups/app-日期-随机值/`。 |
| 已有安装器对应的版本 | 可直接打开，不覆盖已安装的配置。若新装登录任务尚未注册，可继续设置。 |
| 配置残缺、旧守护缺少配置指纹、规则不匹配、未知应用或路径异常 | 停止并保留原文件。先核对原有部署，不要为了通过检查而清空目录。 |
| 1.x | 先看[从旧版迁移](#从旧版迁移)。旧迁移脚本不适用于新机。 |

从 2.3 或更早版本更新时，应用标识会变化。首次打开可能自动出现管理窗口，请核对「登录时打开」选项。登录项与后台分流服务各自独立。升级只替换菜单栏应用，不会重启 ProxyBridge 或替换已部署的守护脚本。

旧版环境可继续使用原有家宽、办公绕行和分域 DNS。下文的「原家宽」及 `home` ID 仅指这些环境。新装机器请使用自己创建的线路。

### 加密已有配置

1. 升级前请确保能从服务商处重新取得订阅和代理参数。先完成 **仅更新应用**，从菜单栏打开 **管理分流… → 保护状态**。
2. 在 **钥匙串保护** 点 **加密旧配置…**。程序逐个核对加密结果再替换原文件。可迁移旧订阅和兼容的原家宽，旧版独立线路和历史备份保持原样。部分文件失败时，已加密的文件继续有效，解决问题后可重试。
3. 确认订阅加密计数与实际数量一致。若有原家宽，应显示 **原家宽已加密**。需要升级旧版独立线路时，用同一出口创建新线路并核验，退出目标应用后再换线。
4. 升级后若 macOS 拒绝访问已有密钥，先解锁登录钥匙串，然后点 **重新授权钥匙串…**。只在系统弹窗中确认。该操作不能恢复已删除的密钥。

<details>
<summary>查看钥匙串保护和原家宽备用中转的界面</summary>

<p align="center">
  <img src="docs/images/protection.png" width="780" alt="保护状态显示一份订阅和原家宽已加密，当前使用备用中转 1">
</p>

</details>

> [!IMPORTANT]
> 主密钥留在当前 Mac 用户的登录钥匙串，不通过 iCloud 同步。仅复制配置目录到另一台 Mac 无法解密。**2.4 及更早版本不认识密文**，迁移后不要直接回退旧应用或单独恢复旧版脚本。旧客户端持有的 MCP 进程如读不到新配置，请重新连接。

## 订阅与链式代理

用「东京 01 → 美国家宽」举例。**东京 01** 负责连接家宽代理，网站最终看到的是 **家宽 IP**。如果希望网站看到东京节点的 IP，改选「用作出口…」。

### 导入订阅

1. 在首次设置页点 **导入订阅…**，也可随时进入 **机场订阅 → 导入订阅**。
2. 给订阅取个名字，最多 24 个字符。选择 **HTTPS 链接**、**本地文件** 或 **粘贴内容**，填入服务商提供的数据后点 **导入订阅**。HTTPS 地址需要直接返回订阅内容。
3. 按名称、地区或协议搜索节点。导入成功只会增加候选节点，已有线路和应用分配保持不变。

<details>
<summary>查看导入窗口、支持的格式和刷新方式</summary>

<p align="center">
  <img src="docs/images/import.png" width="508" alt="导入订阅窗口，可在 HTTPS 链接、本地文件和粘贴内容之间切换">
</p>

支持含顶层 `proxies` 的 Clash YAML / JSON，以及部分 Base64 内容和分享链接。单份最大 4 MiB，最多 4096 个节点。解析范围包括 AnyTLS、Hysteria2、VMess、VLESS、Trojan、Shadowsocks、HTTP 和 SOCKS5 的部分常见配置。插件、Reality 或未支持的传输选项可能被跳过。订阅中的分流规则、系统端口、DNS 和控制器设置不会被套用。

链接订阅可以点 **刷新…**，由本机直接向服务商请求，失败时保留上一次数据。文件和粘贴内容需要重新导入。点 **移除…** 只删除订阅记录，现有线路仍保存创建时的参数。

</details>

<p align="center">
  <img src="docs/images/subscriptions.png" width="780" alt="机场订阅列表，东京 01 行右侧分别是用作中转和用作出口">
</p>

要保留家宽 IP，在「东京 01」右侧点击 **用作中转…**。同名节点请同时核对协议。选节点时优先使用开启 TLS 证书校验的节点。

### 填写家宽出口

进入 **新增出口线路** 后，先填写线路名称，例如「美国家宽」。从订阅进入时，所选节点会自动填到「中转节点」。不需要中转时，选择 **不使用中转**。也可自定义 HTTP 或 SOCKS5 中转。

<p align="center">
  <img src="docs/images/chain.png" width="548" alt="创建美国家宽线路。中转选择东京 01，最终出口选择手动填写，使用 SOCKS5 协议">
</p>

> [!NOTE]
> 图中的 `proxy.example.com` 和 `203.0.113.42` 仅用于演示。请使用自己的代理参数。**服务器地址**用于连接代理，**预期的公网 IP** 是网站应当看到的固定地址，两者可能不同。

| 字段 | 填写说明 |
| --- | --- |
| 出口协议 | 选择与购买服务一致的 SOCKS5 或 HTTP。 |
| 服务器与端口 | 填连接代理所用的 IP 或域名，端口取值 1–65535。 |
| 用户名与密码 | 按代理服务商的认证方式填写。提供密码时也要提供用户名。 |
| 预期的公网 IP | 填网站应当看到的单个固定公网 IP。它可能与上面的代理服务器地址不同。 |

点击 **核验并保存**。若失败，依次确认中转连通性、代理认证、来源白名单和实际出口 IP。不要为了让核验通过而把未知地址设为预期值。

### 自动切换中转

在 **新增出口线路** 选择主中转，按希望尝试的顺序选 **备用 1** 和 **备用 2**。可留空。备用须来自订阅并使用启用证书校验的 TLS 传输，不能与主中转或最终代理使用相同的服务器与端口。跳过证书校验的主中转不支持自动切换。单个订阅节点直出和无中转线路均无备用选项。

<p align="center">
  <img src="docs/images/standby.png" width="548" alt="东京为主中转，按顺序备用大阪和新加坡，最终使用固定的 SOCKS5 家宽">
</p>

- **保存时**，主、备中转与最终代理以快照保存。核验成功只证明当前那条路径可用。刷新或移除订阅不会自动替换已保存的参数。
- **当前中转失效时**，先拒绝普通流量、断开旧连接，再切换前一跳并从专用探针重新核验最终 IP。只有匹配才重新放行。所有路径都失败时保持阻断，不会自动直连或接受新的 IP。
- **恢复后**，继续用当前可用中转，减少来回切换。下一次故障按顺序循环尝试其他中转。重启守护时先试主中转。可在 **出口线路** 查看当前中转、核验间隔和加密状态。

**原家宽用户** 可在 **保护状态 → 原家宽 · 自动切换中转** 选备用并保存。移除全部备用可关闭自动切换。首次保存还会加密原家宽。若只想缩短核验周期，保留空列表并点 **启用快速复核…**。正在用备用时，请等主中转恢复并重新启用后再修改列表。

首次部署时，临时任务会请求仍在运行的旧守护加快复核。**已保存 · 待后台加载** 表示保留当前健康连接，备用策略会在原线路确认阻断后或后台自然重启时加载。临时任务只跟踪本次登录的旧进程。此后改变备用列表也会等待故障阻断或下次启动。未识别的后台脚本会停止迁移。

### 更换中转并保留家宽

1. 在 **机场订阅** 找到备用节点，点 **用作中转…**。
2. 取一个新名称，在 **最终出口 → 复用已有** 里选择已保存的家宽。程序沿用最后一跳及预期 IP，中转以前一步选择的节点为准。
3. 点击 **核验并保存**，再去「应用分流」切换目标应用。**复用已有** 需要至少一条可复用的家宽线路。**复用已有 AnyTLS** 仅适用于保留原家宽的旧版环境。

### 直接使用机场节点

在 **机场订阅** 找到节点，点 **用作出口…**，取名后点 **核验并创建**。程序会锁定首次实测到的公网 IP。跳过 TLS 证书校验的节点不能直接用作出口。若服务商经常轮换公网 IP，这条线路可能反复被阻断。

### 检查线路是否生效

进入 **出口线路**，找到对应卡片，点击右下角的 **立即核验**。看到 **IP 已匹配** 后，核对卡片上的链路、应用图标和最近检查时间。新建线路尚未分配应用时，应用数为零是正常的。

<p align="center">
  <img src="docs/images/routes.png" width="790" alt="出口线路页。美国家宽卡片显示经东京 01 中转，另一张卡片显示新加坡直出，两条线路均已匹配 IP">
</p>

图中第一条线路分配给三个应用，第二条分配给 Chrome。保存线路后还需要手动绑定应用。线路核验只能确认代理入口使用的公网 IP，无法证明应用已经发出请求。

**更换凭据或节点时**，先新建并核验，再迁移应用和全局出口。等旧线路没有绑定、活动连接或全局占用后，在「出口线路」删除旧线路。原家宽是基础线路，不能从这里删除。

### 测量链路延迟

在菜单栏点击所选出口下方的 **测延迟**，或打开 **出口线路**，在指定线路上点 **测延迟**。全局代理关闭时也能测，操作不会更改系统代理、中转顺序或断网保护。

RouteBar 通过该线路的普通代理入口，向 Cloudflare Trace 连续发送 3 次独立的 HTTPS 请求。每次都要匹配锁定的出口 IP，原美国家宽还会核对美国地区。显示的 **首字节延迟** 是 3 次耗时的中位数，单位为毫秒（ms）。出口线路卡片还会显示每次读数及测量时间。

该值包含建连、代理转发、TLS 握手和站点响应时间。它和到单个中转的 ping、某个 AI 服务的响应速度会有差异。超时、出口不匹配或检测到中转切换时会丢弃本轮结果。请在链路稳定后重试。结果只保存在菜单栏应用内存中，隔日刷新后清除。普通刷新不发起测速。

## 应用分流

要让 Claude、Muse 和 Gemini 共用上面创建的「美国家宽」，只需创建一次线路，再分别添加三个应用。Chrome 如果需要独立出口，可以选择另一条已核验的线路。

### 添加、换线和解除

**修改应用绑定前**，先关闭 RouteBar 全局代理。如果显示「待恢复」，先点 **恢复设置**。保存目标应用里的工作，用 `⌘Q` 完全退出，等待助手进程结束。只关窗口可能仍有连接。

| 操作 | 步骤 |
| --- | --- |
| 添加 | **应用分流 → 添加应用 → 选择应用**，选原版 `.app`，选择已核验的线路，点 **继续 → 核验并应用**。 |
| 换线 | 点应用右侧的线路名称，选择另一条已核验线路，确认 **核验并应用**。从 RouteBar 重新打开应用。 |
| 解除 | 在线路菜单点 **使用系统网络… → 解除分流**。以后用原版图标启动。该应用将失去独立出口和断网保护，仍会遵循自身与系统的网络设置。 |

应用应直接安装在 `/Applications` 或 `~/Applications` 下，拥有独立的应用标识。不要选快捷启动器、包内助手或嵌套目录。飞连、RouteBar 和代理基础组件不能加入。应用分流使用共享规则，更新时其他受管应用可能短暂停顿。

### 应该从哪个图标打开

- **Claude Desktop 和 Google Chrome** 建议在「应用分流」里点 **打开**，也可用菜单栏应用行的启动按钮。RouteBar 会指定当前线路的本机代理。旧版专用快捷方式固定走原线路，换线后继续用旧图标可能产生代理冲突。
- **Muse、Gemini 和其他透明分流应用** 绑定成功后可从原图标或 RouteBar 启动。若应用使用独立 CLI、外部浏览器或另一个应用包，需要分别确认这些进程的路径。

### 如何理解应用状态

| 显示 | 含义 |
| --- | --- |
| 未运行 | 绑定已保存，当前没有检测到应用进程。 |
| 已指定代理 | 检测到预期的启动参数。是否已经发出请求仍需观察。 |
| 已连接 · N TCP | 当前能归属到应用包、且连到指定本机入口的 TCP 连接数。 |
| 运行中 · 透明分流 | 连接可能由系统网络扩展代管。计数为零也可能在正常传输。 |
| 代理冲突 / 需要检查 | 检查启动方式、线路核验和扩展状态，解决后再启动。 |

## 快速上手

安装后，点击屏幕右上角的**分叉箭头**打开菜单栏面板。若找不到图标，在访达按 `⇧⌘G`，输入 `~/Applications/RouteBar.app` 并打开。菜单栏应用通常不会显示 Dock 图标。

<p align="center">
  <img src="docs/images/menu.png" width="370" alt="RouteBar 菜单栏面板。顶部为全局代理和 MCP 开关，中间可切换单个应用的线路，底部可进入管理分流">
</p>

| 常用操作 | 在哪里点 |
| --- | --- |
| 打开某个应用 | 在应用行最右侧点方框箭头。管理窗口中对应的按钮叫 **打开**。 |
| 只给一个应用换 IP | 关闭全局代理，按 `⌘Q` 退出目标应用，点该行的线路名称，选择已核验的出口。 |
| 测量链路延迟 | 2.5.1 起可点菜单栏的 **测延迟**。在 **出口线路** 查看 3 次读数，点 **重新测量** 更新。 |
| 检查某条线路 | 点底部 **出口线路**，在对应卡片点 **立即核验**。仅保留原家宽的旧版环境在「应用分流」页有 **核验家宽**。 |
| 刷新状态 | 点右上角的刷新按钮，或在管理窗口按 `⌘R`。刷新界面不会发起出口核验。 |
| 设置菜单栏自启 | 点 **管理分流…**，打开侧栏底部的 **登录时打开**。 |

**只给指定应用分流时，保持顶部「全局代理」关闭。** 图中「美国家宽」是预选的全局出口，实际开关状态显示为「已关闭」。每个应用的当前出口以各自那一行的线路名称为准。

## 全局代理与飞连

只管理指定应用时，建议关闭全局开关。办公室有 VPN、专用 DNS 或其他网络代理时，先确认原有办公访问正常。

<p align="center">
  <img src="docs/images/global.png" width="790" alt="全局代理设置。美国家宽已选中，右上方系统代理开关仍关闭，下方说明飞连与恢复方式">
</p>

1. 点菜单栏的 **全局代理** 或进入同名管理页。开关初始关闭。已迁移的环境默认选中「美国家宽」。新机未保存偏好时，默认选择第一条已核验线路。关闭时改选线路只保存偏好。
2. 选一条已通过核验的出口，打开开关，确认 **核验并开启**。RouteBar 会检查目标 IP 和本机 HTTP、SOCKS5 入口，再为当前物理网络服务设置 HTTP、HTTPS、SOCKS 代理。开启时换线会重新核验。
3. 验证时，用未设置独立代理、未加入分流的应用发起新连接，或让 MCP 检测全局入口。原有长连接可能继续沿用旧路径。
4. 用完后关闭开关，确认状态回到「已关闭」。应用分流会继续运行。若显示「待恢复」，点 **恢复设置**。更换 Wi-Fi、切换 VPN 或修改应用绑定前，先关全局开关。

**影响范围**　全局入口只监听 `127.0.0.1:17895`。开关主要影响遵循系统代理的 TCP 连接，不启用 TUN，也不接管系统 DNS。自带代理的程序、部分命令行工具、UDP 和云端任务可能使用其他路径。退出菜单栏后，已开启的系统代理仍会保留。

**办公网络**　全局模式保留系统例外，绕过局域网及回环地址，并为能识别的飞连进程设置直连。迁移环境还会复用原有的办公域名规则。能识别的受管应用继续按各自绑定处理。共享系统进程、未知域名、其他 VPN 或代理仍可能改变路径。飞连指示仅反映进程状态。若办公访问异常，先关闭全局代理，再用自己已有访问权限的办公服务复测。

## 固定 IP 与断网保护

线路启动后先拒绝连接。守护进程通过独立核验入口检查实际公网 IP，匹配后放行。核验失败时切回 `REJECT` 并关闭该线路已有连接，不自动改到其他出口。已设置备用时可以替换中转，并重新核验同一家宽。家宽探测使用 Cloudflare Trace 或 ipify，新增线路使用 Cloudflare Trace。核验能确认地址是否相符，不能证明 IP 的住宅属性。

| 检查对象 | 通过后复查 | 失败后重试 | 如何手动复查 |
| --- | --- | --- | --- |
| 2.5 新建的独立线路与已加载新版守护的原家宽 | 约 15 秒 | 用尽备用后约 5 秒 | 出口线路 → 立即核验 |
| 原家宽已保存，等待旧守护交接 | 约 15 秒 | 已阻断后交接给新版 | 应用分流 → 核验家宽 |
| 尚未迁移的旧家宽 | 约 5 分钟 | 约 45 秒 | 应用分流 → 核验家宽 |
| 尚未重建的旧版独立线路 | 约 60 秒 | 约 15 秒 | 出口线路 → 立即核验 |

以上是两次核验之间的等待时间。探针请求、超时和尝试其他中转还会用时，15 秒并非最迟阻断时间。更频繁的核验会增加少量网络请求。

在 **管理分流… → 保护状态** 里，先看 ProxyBridge 网络扩展、规则与守护进程、独立内核三项。只有指定应用需要代理时，系统代理和虚拟网卡保持关闭即可。「飞连运行中」只表示检测到进程，办公业务是否可用需要另外确认。

<p align="center">
  <img src="docs/images/health.png" width="790" alt="旧版保护状态示例。2.5 还可在上方配置加密和中转">
</p>

**保护的边界**

- 定时核验有时间间隔。IP 刚变化、登录、休眠唤醒、进程意外退出和网络扩展失效时会有检测窗口。菜单栏约每 12 秒刷新状态，刷新界面不会强制线路复核。
- 原家宽应用入口保留既有内网例外。新增线路拒绝已配置的内网后缀、内网目标和 UDP，部分局域网、语音或实时功能可能不可用。Muse 在原入口保留专用 DNS 例外。已有分域 DNS 也可能影响查询相同域名的其他软件。
- **验证一款应用**时，先核对应用绑定与保护状态，再核验线路，最后让该应用实际联网。查看应用行和相关连接是否有回包。普通浏览器查 IP 只能说明该浏览器的路径。如需模拟故障，请使用隔离副本，避免中断其他应用共用的线路。

## MCP 接入

MCP 允许 AI 客户端通过本机工具检查 RouteBar。每个客户端按需启动独立的标准输入输出进程（stdio），无需填写服务器网址，也没有 MCP 网络监听端口。

### 选择权限

在 **管理分流… → MCP 接入** 打开 **启用本机 MCP 服务**。首次启用建议使用 **只读**。界面显示的「已配置」表示本机客户端登记匹配，实际连接还要在客户端中验证。

<p align="center">
  <img src="docs/images/mcp.png" width="790" alt="MCP 接入页开启只读权限，Codex、Claude Desktop 和 Claude Code 均已登记">
</p>

- **只读**提供 6 个工具。常规状态查询读取本机信息，主动核验出口会通过已配置入口向公网检测服务发出 HTTPS 请求。
- **可操作**额外提供 3 个工具，需要在界面确认 **允许操作**。权限对能启动该服务的本地客户端共同生效。操作结束后可切回只读。MCP 不提供任意命令、提权、读取凭据、新增应用或解除保护等操作。
- **关闭**会限制后续调用并重置为只读，已开始的设置事务会先完成。重新启用时从只读开始。退出菜单栏不会关闭 MCP，也不会停止应用分流。

### 登记客户端

已显示「已配置」的客户端可跳过登记，直接重新连接。脚本固定使用 `~/Applications/RouteBar.app` 内的入口，构建目录下的副本不会自动注册。

| 客户端 | 用户配置文件 | 加载方法 |
| --- | --- | --- |
| Codex | `~/.codex/config.toml` 中的 `[mcp_servers.routebar]` | 重新连接或新开会话。 |
| Claude Desktop | `~/Library/Application Support/Claude/claude_desktop_config.json` 中的 `mcpServers.routebar` | 保存工作，按 `⌘Q` 退出后重新打开。 |
| Claude Code | `~/.claude.json` 中的用户级 `mcpServers.routebar` | 在受信任目录运行 `claude mcp get routebar` 检查。 |

**批量登记**可直接使用 2.5 随附的 Python 和登记脚本。脚本会检查三份客户端配置，要求文件已经存在、归当前用户所有且不是符号链接。请先运行只读检查。若只使用其中一两个客户端，可展开下方单个客户端配置示例。

```sh
# 只检查现有配置，不需要下载源码
resources="$HOME/Applications/RouteBar.app/Contents/Resources"
"$resources/Python/bin/python3" -IB "$resources/Tools/connect_mcp.py"
```

确认检查结果后，只有需要批量登记时，才在同一终端运行写入命令。

```sh
"$resources/Python/bin/python3" -IB "$resources/Tools/connect_mcp.py" --connect
```

输出 `registered` 表示配置匹配，`ready to connect` 表示待登记。脚本不会覆盖不一致的同名服务。原文件备份位于 `~/Library/Application Support/RouteBar/Backups/clients-日期-时间/`，其中可能含其他服务的凭据。

<details>
<summary>仅登记一个客户端时的配置示例</summary>

先备份对应文件。将下方 `YOUR_NAME` 换为当前用户主目录的实际名称，也可以运行以下命令获得入口绝对路径。配置文件中的 `~` 或 `$HOME` 不一定会展开。

```sh
printf '%s\n' "$HOME/Applications/RouteBar.app/Contents/Resources/Backend/routebar_mcp.py"
```

Codex 在 TOML 文件中新增独立表。已有同名表时只修改相应字段。

```toml
[mcp_servers.routebar]
command = "/Users/YOUR_NAME/Applications/RouteBar.app/Contents/Resources/Python/bin/python3"
args = ["-IBu", "/Users/YOUR_NAME/Applications/RouteBar.app/Contents/Resources/Backend/routebar_mcp.py"]
startup_timeout_sec = 15
tool_timeout_sec = 120
```

Claude Desktop 与 Claude Code 在现有 `mcpServers` 对象内合并 `routebar` 项，保留其他配置。Claude Code 可在 `routebar` 内额外设置 `"type": "stdio"`。

```json
{
  "mcpServers": {
    "routebar": {
      "command": "/Users/YOUR_NAME/Applications/RouteBar.app/Contents/Resources/Python/bin/python3",
      "args": ["-IBu", "/Users/YOUR_NAME/Applications/RouteBar.app/Contents/Resources/Backend/routebar_mcp.py"]
    }
  }
}
```

</details>

### 可以直接问 AI 的问题

> 用 RouteBar 检查 Claude、Muse 和 Gemini 分别绑定了哪条线路，逐个核验入口 IP，再报告飞连进程和系统代理状态。只读检查，不切换线路。

> 只检查全局代理当前选中的出口。若没有开启，请保持关闭。

> 列出已有的订阅、节点数量和更新时间，不刷新订阅，也不要显示链接。

<details>
<summary>查看全部 9 个 MCP 工具、权限与参数</summary>

| 工具 | 权限 | 用途 |
| --- | --- | --- |
| `routebar_status` | 只读 | 查询版本、内核、扩展、家宽守护、TUN 和全局开关。 |
| `routebar_list_apps` | 只读 | 查询应用 ID、分配线路、运行状态、可见 TCP 数与冲突。 |
| `routebar_list_routes` | 只读 | 查询线路 ID、脱敏 IP、可用状态与最近核验时间。 |
| `routebar_list_subscriptions` | 只读 | 查询订阅摘要、节点数和是否可刷新。 |
| `routebar_check_office` | 只读 | 查询飞连进程、直连规则数量和系统代理。不会访问公司内网。 |
| `routebar_verify_exit` | 只读 | 主动核验已通过守护检查的线路、应用入口或已开启的全局入口。 |
| `routebar_set_app_route` | 可操作 | 用 `app_id` 和 `route_id` 给已分流、完全退出的应用换线。需先关闭全局代理。 |
| `routebar_set_global` | 可操作 | 传 `enabled` 开关系统代理。开启时可指定 `route_id`，关闭时只传 `{"enabled": false}`。 |
| `routebar_refresh_subscription` | 可操作 | 用 `subscription_id` 刷新已有链接订阅，保留已建线路。 |

先从列表取 ID。调用 `routebar_verify_exit` 可在 `app_id`、`route_id`、`global_proxy=true` 中指定一项。无参数时，迁移环境核验 `home`，新装环境使用全局偏好线路或首条可用线路。下面示例中的 ID 需换成 `routebar_list_routes` 返回的值。

```json
{"route_id": "YOUR_ROUTE_ID"}
```

</details>

`matches_expected_ip=true` 表示探针的 IP 匹配。`app_traffic_proven=false` 表示探针不能为应用进程的每条连接作证。`vpn_connected=null` 和 `intranet_tested=false` 表示没有确认 VPN 隧道和内网业务。应用名、线路名和订阅名可能进入客户端上下文，命名时请避开个人资料。

## 排查问题

| 现象 | 建议处理顺序 |
| --- | --- |
| 菜单栏变成警告盾牌 | 打开 **保护状态**。分别确认独立内核、ProxyBridge 扩展、规则守护和系统代理。未就绪时先别启动依赖固定 IP 的应用。 |
| ProxyBridge 未就绪 | 在 macOS 系统设置中搜索「网络扩展」，确认 ProxyBridge 已安装并获授权。保留其登录服务。无需打开 ProxyBridge 主窗口或开启 TUN。 |
| 待核验、出口不匹配或无法联网 | 到 **出口线路 → 立即核验**。检查订阅是否过期、中转是否可用、家宽凭据和预期 IP 是否正确。核验服务暂时不可达也会触发阻断。 |
| 应用仍使用旧出口 | 关闭全局代理，保存工作并退出应用及助手，检查应用右侧分配，改从 RouteBar 打开。排查旧启动器、应用自带代理或浏览器代理扩展。 |
| Muse 或 Gemini 有规则但加载失败 | 分别检查家宽入口、服务域名解析和客户端加载。原有环境若提供「检查家宽.command」，可双击检查入口、专用 DNS 和透明分流探针。它不会验证登录或发送对话。 |
| 全局开关不可用 | 检查是否有 PAC、其他系统代理、VPN 主路由或无法唯一识别的物理网络服务。保留办公配置，继续用按应用分流。 |
| 全局代理显示「待恢复」 | 点 **恢复设置**。其他工具已改动的设置可能会保留。若界面无法使用，参考[恢复与移除](#恢复与移除)。 |
| MCP 已配置但没有工具 | 检查开关与权限、应用安装位置和客户端登记。重连客户端或新开会话。旧连接可能保留工具列表。 |
| MCP 提示线路未通过守护检查 | 到界面手动复核。只读工具不会解锁被阻断的线路。 |

已安装的 2.5 版本可在终端读取状态，下面的命令不会切换出口。

```sh
"$HOME/Applications/RouteBar.app/Contents/MacOS/RouteBar" --check
```

退出码 `0` 表示总体就绪，`1` 表示状态需要检查，`2` 表示无法读取状态。重点看 `independent`、`ready`、`extension` 和 `bridge`。`global` 表示全局代理是否开启，`owned` 表示是否仍有 RouteBar 管理的系统代理记录。`mcp_clients` 统计已登记的客户端，`corp` 表示检测到飞连进程。

## 构建与迁移

日常安装请使用 [DMG](#新机安装)。以下内容供维护源码或从 1.x 迁移的用户查阅。

<details>
<summary>查看开发环境、源码构建和 DMG 测试步骤</summary>

### 适用环境

| 环境 | 能做什么 |
| --- | --- |
| 已有 RouteBar 2.x 和完整后台 | 日常使用、构建和测试，按需登记 MCP。无需执行旧版迁移。 |
| 原有 RouteBar 1.x，内部构建号为 1 | 构建后运行迁移预检。旧版服务、扩展和内核需要保持可用。 |
| 新 Mac 或只有仓库副本 | 建议直接用 DMG 安装，开发者也可以在本机构建自己的镜像。 |

使用 Apple 芯片 Mac、macOS 14 或以上、完整 Xcode 及相应的 macOS SDK。构建使用 zsh、Swift、`xcrun`、`iconutil` 和 `codesign`。构建机还需要 `zstd` 和 Xcode 提供的 `/usr/bin/python3`。目标机使用包内 Python，解析 YAML 使用 macOS 自带的 Ruby。

### 从源码构建

以下命令获取与 2.5.2 安装包对应的源码，构建应用并运行测试。

```sh
git clone --branch v2.5.2 https://github.com/hust-changge/RouteBar-OSS.git
cd RouteBar-OSS
./build.sh
/usr/bin/python3 -IB -m unittest discover -s Tests -v
```

[构建脚本](build.sh) 将应用写入 `build/RouteBar.app`，不会替换已安装的应用或重启服务。[内核获取脚本](Tools/fetch-engine.sh) 在构建时下载并校验 [Mihomo v1.19.35 的 arm64 发行文件](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.35) 和许可文本，复用通过 SHA-256 检查的缓存，并核验内核签名。应用包使用本机临时签名，未做 Developer ID 公证。

```sh
# 在已有后台的机器上，检查本次构建能否读取服务状态
./build/RouteBar.app/Contents/MacOS/RouteBar --check

# 可选。用示例数据生成界面预览，输出在 build/preview/ 目录
./build.sh --preview
```

测试使用临时目录和模拟配置。部分真实内核用例依赖 `build/Engine/mihomo` 或已安装的 `Runtime/mihomo`，缺少对应文件会跳过。若遇到 `SwiftUIMacros` 找不到插件，请用 `xcode-select -p` 和 `xcrun --sdk macosx --show-sdk-path` 检查完整 Xcode 和 SDK。若外部工具预设了不匹配的 `SDKROOT`，可在仓库根目录执行 `env -u SDKROOT ./build.sh`，只对这次构建生效。

### 公开前的安全检查

在 Git 工作区运行下列命令。第一步检查索引和工作区，拦截可疑配置、个人路径、明文凭据和未经审核的图片。后两步需要 [Gitleaks 8.30.1](https://github.com/gitleaks/gitleaks/releases/tag/v8.30.1)，请在没有本机构建缓存的干净检出中执行。

```sh
/usr/bin/python3 -IB Tools/scan_public.py
gitleaks git --redact=100 --log-opts="--all --full-history" .
gitleaks dir --redact=100 .
```

[Security 工作流](.github/workflows/security.yml) 在推送和拉取请求时执行扫描。发布前还要[单独检查 DMG 和附件](SECURITY.md#发布前检查)。

### 验证钥匙串

```sh
# 离线认证加密测试，不访问钥匙串
./build/RouteBar.app/Contents/Helpers/RouteBarVault --crypto-test

# 可选。用随机临时账户写入、读取并删除本次创建的钥匙串测试项
./build/RouteBar.app/Contents/Helpers/RouteBarVault --self-test
```

### 构建和检测 DMG

```sh
Tools/package-dmg.sh
/usr/bin/python3 -IB Tools/verify_dmg.py build/RouteBar-2.5.2-macOS-arm64.dmg
```

打包脚本将内核、Python、官方扩展安装包及相关许可放进独立的构建目录，然后生成 DMG 与 SHA-256 文件。检测脚本只读挂载镜像，验证签名和校验值，在临时用户目录检查首次部署、重复检测、离线订阅导入（内存测试替身）、三份模拟客户端配置和守护启动。测试使用模拟的扩展与登录任务，不会安装系统组件。管理员批准、真实网络扩展激活和办公内网可用性需要在目标 Mac 验证。

</details>

### 从旧版迁移

[Tools/upgrade.py](Tools/upgrade.py) 只适配已识别的 RouteBar 1 目录结构。预检会检查旧版本、规则与守护的配对、原内核、四项服务、网络扩展和已构建的新版应用。早期没有配置指纹的守护不支持自动迁移。迁移期间原线路会短暂重启，先保存工作并退出依赖这些线路的应用。

```sh
# 只做预检。看到 Ready for migration 后再决定是否安装
/usr/bin/python3 -IB Tools/upgrade.py

# 仅在符合条件的旧版 Mac 上执行
/usr/bin/python3 -IB Tools/upgrade.py --install
```

安装时会备份旧应用和相关文件，部署独立内核，更新家宽、应用入口和两项 DNS 服务。脚本会检查服务和代理入口，失败时尝试恢复。完成后运行已安装应用的 `--check`，再到界面核验线路。订阅需自行导入。请保留旧内核和备份直至确认迁移成功。

<details>
<summary>查看代码结构和目录用途</summary>

| 位置 | 作用 |
| --- | --- |
| [Sources/](Sources/) | SwiftUI / AppKit 菜单栏、应用管理、订阅、全局代理和 MCP 设置。 |
| [Backend/control.py](Backend/control.py)、[bindings.py](Backend/bindings.py) | 读取运行状态、检查入口、协调应用绑定和回滚。 |
| [Backend/home.py](Backend/home.py)、[lanes.py](Backend/lanes.py)、[subscriptions.py](Backend/subscriptions.py) | 默认家宽、独立线路、定时核验及订阅导入。 |
| [Backend/globalproxy.py](Backend/globalproxy.py)、[gateway.py](Backend/gateway.py)、[macproxy.py](Backend/macproxy.py) | 系统代理切换、本机入口和原设置恢复。 |
| [Backend/routebar_mcp.py](Backend/routebar_mcp.py)、[mcp_stdio.py](Backend/mcp_stdio.py)、[mcp_settings.py](Backend/mcp_settings.py) | MCP 工具、stdio 通信和访问权限。 |
| [Installer/](Installer/) | 首次安装、环境检查、旧版备份更新及断点继续。 |
| [Tools/](Tools/)、[Tests/](Tests/) | 构建辅助、旧版迁移、客户端登记与测试。 |

</details>

## 本机数据与隐私

下列目录均相对于 `~/Library/Application Support/`。它们只在运行环境中使用，不能用 Git 仓库代替本机备份。

| 目录或文件 | 内容 |
| --- | --- |
| `RouteBar/Subscriptions/`、`RouteBar/Lanes/` | 订阅链接、节点参数、代理凭据和独立线路守护。 |
| `RouteBar/Runtime/mihomo` | 后台实际使用的独立内核。移走菜单栏应用不会自动移除它。 |
| `RouteBar/mcp-access.json` | 本机 MCP 开关与访问级别。配置缺失、损坏或权限异常时默认关闭。 |
| `RouteBar/Backups/` | 升级备份、MCP 客户端原始配置，可能包含其他服务的凭据。 |
| `ClaudeMuseNetwork/` | 所有安装均含 ProxyBridge 规则与守护。仅旧版迁移环境包含原家宽、应用入口和分域 DNS。 |
| `ClaudeMuseNetwork/backup/routebar-*/` | 每次变更应用绑定前备份的 `apps.pbprofile` 和 `bridge.py`。 |

新订阅、新线路及已迁移的原家宽配置使用 AES-256-GCM 加密，随机密钥保存在当前用户的 macOS 钥匙串。不同文件绑定不同用途。运行时通过匿名管道把配置交给独立内核。文件权限仍限制为当前用户。旧备份、旧版独立线路、客户端配置、状态与应用规则不在这次加密范围。请勿上传运行目录、订阅链接、日志、备份或未检查的预览图。此前版本的预览和日常使用时的截图可能含本机应用名、订阅名和脱敏出口。

<details>
<summary>后台服务与端口对照</summary>

| 用途 | 本机端口或任务 |
| --- | --- |
| 全局 HTTP / SOCKS 入口 | `17895`，`local.routebar.global` |
| 原应用入口 | `17896`，`local.claudemuse.app-routing` |
| 原家宽与受认证的专用核验入口 | `17897` 和 `17898`，`local.claudemuse.home` |
| 既有服务 DNS 与 Muse 专用 DNS | `17953` 和 `17954`，`local.claudemuse.service-dns` 与 `local.claudemuse.muse-dns` |
| 新增线路 | 每条独立分配入口和核验端口，任务为 `local.routebar.lane.<端口>`。 |

不要将应用指向专用核验端口。每条新增线路保存创建时的 `worker.py`，更新菜单栏应用不会自动替换已有线路的守护代码。需要更新时先创建并核验新线路，再迁移应用。

</details>

## 恢复与移除

移除前请确认不再需要任何密文。不要删除仍在用的钥匙串项、`RouteBar/vault-id`、`ClaudeMuseNetwork/guard-25/` 或包内 `RouteBarVault` 工具。后台重启时需要这些文件和钥匙串授权。

1. **恢复系统代理**。先关闭全局代理，必要时点 **恢复设置**。若程序打不开，在「系统设置 → 网络 → 当前服务 → 详细信息 → 代理」核对，仅处理指向 `127.0.0.1:17895` 的 RouteBar 代理项，再按原记录恢复例外。不要移除飞连、其他 VPN 或公司管理的设置。
2. **移除 MCP**。先关闭本机 MCP，再从相应客户端配置中仅删除 `routebar` 项并重连。保留其他服务和后续配置，避免用旧备份覆盖整份文件。
3. **移除应用绑定和自定义线路**。先退出目标应用并选择「使用系统网络…」，或将其移至保留的线路。确认没有引用或活动连接后再删除自定义线路。
4. **停止菜单栏自启**。关闭「登录时打开」并退出 RouteBar。用户级网络服务会继续运行。当前仓库没有一键彻底卸载器，移走 `.app` 也不会撤销扩展、后台任务或分域 DNS。完整拆除前需核对原环境的部署和备份记录。

若应用规则更新失败，程序会尝试恢复原始规则。无法确认回滚时先停止使用受影响应用，在 **保护状态 → 打开规则备份** 找到同一批次的 `apps.pbprofile` 和 `bridge.py`，将它们作为一对检查。旧版环境可结合原有部署记录比对。旧版回退还涉及 `home.py`、`exit/config.yaml`、服务 plist 及模板和原内核，请保持同一批次，避免单独替换文件。

## 许可协议

Copyright © 2026 RouteBar contributors. 本仓库的原创代码、脚本与文档采用 [RouteBar 非商业许可（保留 No Claude 条款）](LICENSE)。

**未经 [@hust-changge](https://github.com/hust-changge) 事先书面授权，禁止商用**，包括销售、提供收费服务、集成到商业产品及企业内部经营使用。符合条件的使用者可免费进行非商业使用、修改和分发，须保留版权声明和完整许可。

第 2 条继续排除 Anthropic、其关联方以及为其利益运行的 Claude、Claude Code 等系统。商业授权不豁免该条款。

历史版本沿用各自的许可。[v2.5.1 安装包和对应源码仍适用 MITNC-1.0](https://github.com/hust-changge/RouteBar-OSS/blob/v2.5.1/LICENSE)，此前按 GPL-3.0-only 发布的版本仍适用 GPL。发布页提供对应版本的源码与构建材料。第三方组件保留各自许可，见[组件说明](THIRD_PARTY.md)。报告疑似泄露或安全问题请先阅读 [SECURITY.md](SECURITY.md)。

## 依赖与参考

- [ProxyBridge](https://github.com/InterceptSuite/ProxyBridge) 提供按应用拦截的网络扩展。DMG 内附官方安装包和 MIT 许可，系统扩展仍需授权。
- [python-build-standalone](https://github.com/astral-sh/python-build-standalone) 提供可重定位的 CPython。包内 `Contents/Resources/Python/` 保留运行环境与依赖许可。
- [Mihomo](https://github.com/MetaCubeX/mihomo) 提供代理链与选择组，通过 [dialer-proxy](https://wiki.metacubex.one/config/proxies/dialer-proxy/) 指定前置代理。构建产物附带其 GPL-3.0 许可文本和对应源码链接。
- [AppProxy](https://github.com/onevv/AppProxy)、[ClaudeGuard](https://github.com/NightSensingLab/ClaudeGuard) 和 [OmniLink](https://github.com/k1rnt/OmniLink) 提供交互及保护策略参考，无需安装。
