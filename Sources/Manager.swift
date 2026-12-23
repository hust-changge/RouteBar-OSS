import SwiftUI
import AppKit

struct InspectorView: View {
    @EnvironmentObject var model: Model
    let state: Snapshot
    @ViewBuilder func check(_ icon: String, _ title: String, _ note: String, _ result: String, _ ok: Bool? = nil) -> some View {
        HStack(spacing:12) {
            Image(systemName:icon).frame(width:22).font(.system(size:17)).foregroundStyle(.secondary)
            VStack(alignment:.leading,spacing:3) {
                Text(title).fontWeight(.medium)
                Text(note).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
            }
            Spacer(minLength:8)
            if let ok { StatusLabel(ok:ok,text:result) }
            else { Text(result).font(.callout).foregroundStyle(.secondary) }
        }.padding(.horizontal,16).padding(.vertical,13)
    }
    var body: some View {
        if let security = state.security {
            ProtectionSettings(state: state, security: security)
        } else {
            KeychainAuthorization()
        }
        Surface {
            check("shield.checkered","ProxyBridge 网络扩展","按应用处理连接，不接管系统 DNS。",state.extensionReady ? "已启用":"未就绪",state.extensionReady)
            Divider().padding(.leading,52)
            check("switch.2","规则与守护进程","核对配置摘要、已加载规则数量及后台进程。",state.bridge ? "运行中":"需检查",state.bridge)
            Divider().padding(.leading,52)
            if !state.isNewSetup {
                check("rectangle.connected.to.line.below","原有应用代理入口","使用已有的内网例外，转发到家宽保护入口。",state.front ? "已就绪":"不可用",state.front)
                Divider().padding(.leading,52)
            }
            check("building.2","飞连","只检查本机进程，不访问公司内网。",state.corp ? "运行中":"未检测到")
            Divider().padding(.leading,52)
            check("globe","系统代理",state.globalNote.isEmpty ? "影响遵循系统代理设置的应用。" : state.globalNote,state.globalStatus,state.globalProblem ? false : nil)
            Divider().padding(.leading,52)
            check("cpu","RouteBar 独立内核",state.isNewSetup ? "Mihomo 1.19.35 · 每条新线路按需启动独立守护。" : "Mihomo 1.19.35 · 家宽、应用入口和两项专用 DNS。",state.engineReady ? "已就绪":"需检查",state.engineReady)
            Divider().padding(.leading,52)
            check("cable.connector","家宽虚拟网卡","仅检查 RouteBar 本身，不修改系统路由。",state.tun.map { $0 ? "已开启" : "已关闭" } ?? "未知",state.tun == true ? false : nil)
        }
        Text("保护范围").font(.headline)
        Text("新版守护约每 15 秒复核固定 IP，失败时阻断连接，约 5 秒后重试。登录、唤醒和两次检查之间仍有时间窗口。外部浏览器、独立 CLI、系统 DNS 及云端任务需单独确认。")
            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
        HStack {
            Button("打开规则备份") {
                NSWorkspace.shared.open(FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/ClaudeMuseNetwork/backup"))
            }
            Spacer()
            Text("后台保护独立于菜单栏运行").font(.caption).foregroundStyle(.secondary)
        }
    }
}

struct ApplicationsView: View {
    @EnvironmentObject var model: Model
    let state: Snapshot
    var body: some View {
        HStack(spacing:12) {
            Image(systemName:state.healthy ? "checkmark.shield.fill":"exclamationmark.shield.fill")
                .font(.system(size:27,weight:.medium)).foregroundStyle(state.healthy ? teal : .orange)
            VStack(alignment:.leading,spacing:4) {
                Text(state.headline).font(.headline)
                Text("\(state.apps.count) 个应用  ·  \(state.routes.filter(\.online).count) 条已核验线路")
                    .font(.callout).foregroundStyle(.secondary)
            }
            Spacer()
            if let lane = state.route(homePort) {
                Button("核验家宽") { model.verify(lane) }.controlSize(.regular)
            }
        }.padding(17).background((state.healthy ? teal : .orange).opacity(0.09),in:RoundedRectangle(cornerRadius:14))
        if state.isNewSetup && (!state.bridgeOK || state.routes.isEmpty) {
            FirstConnection(state: state)
        } else if state.apps.isEmpty {
            VStack(spacing:12) {
                Image(systemName:"plus.app").font(.system(size:32)).foregroundStyle(.secondary)
                Text(state.bridgeOK ? "选择一个应用，分配已核验的出口。" : "请先检查分流服务。")
                Button(state.bridgeOK ? "添加应用" : "查看保护状态") {
                    if state.bridgeOK { model.addApp() } else { model.section = .health }
                }
            }.padding(40).frame(maxWidth:.infinity)
        } else {
            Surface {
                ForEach(state.apps) { app in
                    let lane = state.route(app.port)
                    let ok = state.ready(app)
                    VStack(alignment:.leading,spacing:7) {
                        HStack(spacing:12) {
                            AppIcon(path:app.path,size:40)
                            VStack(alignment:.leading,spacing:4) {
                                Text(app.name).font(.system(size:14,weight:.semibold)).lineLimit(1)
                                HStack(spacing:5) {
                                    Circle().fill(!ok ? Color.orange : (app.running ? teal : Color.secondary.opacity(0.55))).frame(width:6,height:6)
                                    Text(ok ? app.activity : "需要检查").font(.caption).foregroundStyle(.secondary)
                                }
                            }.help(app.path)
                            Spacer(minLength:2)
                            Choice(app:app,state:state)
                                .help("TCP 规则端口 \(app.port)，启动入口 \(app.entry)。 \(lane?.ip ?? "")")
                            Button { model.launch(app) } label: {
                                Text("打开").frame(minWidth:34)
                            }.disabled(!ok).help("核对分流后打开 \(app.name)")
                        }
                        if !app.warning.isEmpty {
                            Text(app.warning).font(.callout).foregroundStyle(.orange).padding(.leading,52)
                        }
                    }.padding(.horizontal,16).padding(.vertical,13)
                    if app.id != state.apps.last?.id { Divider().padding(.leading,68) }
                }
            }
        }
        HStack(alignment:.top,spacing:8) {
            Image(systemName:"info.circle")
            Text("切换前请先退出目标应用。Claude 和 Chrome 请从这里打开，旧家宽图标会沿用原线路。连接数仅统计可见的本机代理连接。")
                .fixedSize(horizontal:false,vertical:true)
        }.font(.callout).foregroundStyle(.secondary)
    }
}

struct Manager: View {
    @EnvironmentObject var model: Model
    var body: some View {
        HStack(spacing:0) {
            VStack(alignment:.leading,spacing:7) {
                HStack(spacing:10) {
                    Mark(size:37)
                    VStack(alignment:.leading,spacing:2) {
                        Text("RouteBar").font(.system(size:17,weight:.bold))
                        Text("应用出口管理").font(.caption).foregroundStyle(.secondary)
                    }
                }.padding(.leading,9).padding(.bottom,21)
                ForEach(SectionID.allCases) { item in
                    let sel = model.section == item
                    Button {
                        model.section = item
                    } label: {
                        HStack(spacing:11) {
                            Image(systemName:item.icon).font(.system(size:14,weight:.medium))
                                .frame(width:18).foregroundStyle(sel ? teal : .secondary)
                            Text(item.rawValue).font(.system(size:14,weight:sel ? .semibold : .regular)).lineLimit(1)
                            Spacer()
                            if let snap = model.data, item == .global {
                                if snap.globalProxy.enabled || snap.globalProxy.owned {
                                    Text(snap.globalProblem ? "检查" : "开").font(.caption)
                                        .foregroundStyle(snap.globalProblem ? Color.orange : teal)
                                }
                            } else if let snap = model.data, item == .mcp {
                                Text(snap.mcp.sidebarStatus).font(.caption).foregroundStyle(snap.mcp.accent)
                                    .accessibilityLabel(snap.mcp.status)
                            } else if let snap = model.data, item != .health {
                                Text("\(item == .apps ? snap.apps.count : item == .subscriptions ? snap.feeds.count : snap.routes.count)").monospacedDigit().font(.caption).foregroundStyle(.secondary)
                            }
                        }.padding(.horizontal,11).frame(height:38)
                            .background(sel ? teal.opacity(0.14) : Color.clear,in:RoundedRectangle(cornerRadius:9)).contentShape(Rectangle())
                    }.buttonStyle(.plain)
                }
                Spacer()
                if let data = model.data {
                    VStack(alignment:.leading,spacing:7) {
                        Text("本机网络").font(.caption).foregroundStyle(.secondary)
                        HStack {
                            Text("系统代理")
                            Spacer()
                            Text(data.globalProxy.needsRestore ? "待恢复" : (data.systemProxy ? (data.globalProxy.enabled ? "已开启" : "外部代理") : "已关闭"))
                                .foregroundStyle(data.globalProblem ? Color.orange : .secondary)
                        }
                        HStack {Text("飞连");Spacer(); Text(data.corp ? "运行中":"未检测到").foregroundStyle(.secondary)}
                        Text("刷新于 " + Date(timeIntervalSince1970:TimeInterval(data.time)).formatted(date:.omitted,time:.standard)).monospacedDigit().font(.caption).foregroundStyle(.secondary)
                    }.font(.callout).padding(.horizontal,10).padding(.bottom,10)
                }
                Divider()
                Toggle("登录时打开",isOn:Binding(get:{model.login},set:{model.loginToggle($0)}))
                    .toggleStyle(.switch).controlSize(.small).frame(maxWidth:.infinity,alignment:.leading).padding(.horizontal,8).padding(.top,6)
                    .help("只控制菜单栏自启，分流守护独立运行")
            }.frame(width:164).padding(.horizontal,13).padding(.top,20).padding(.bottom,19)
                .background(Color(nsColor:.windowBackgroundColor).overlay(Color.primary.opacity(0.036)))
            Divider()
            VStack(alignment:.leading,spacing:0) {
                HStack(spacing:10) {
                    VStack(alignment:.leading,spacing:6) {
                        Text(model.section.rawValue).font(.system(size:24,weight:.bold))
                        Text(subtitle).font(.callout).foregroundStyle(.secondary).lineLimit(2)
                    }
                    Spacer()
                    Button { model.sync(["action":"status"],"正在刷新本机状态…") } label: {
                        Image(systemName:"arrow.clockwise").frame(height:19)
                    }.help("刷新本机状态").keyboardShortcut("r")
                    if [.apps, .lanes, .subscriptions].contains(model.section) {
                        Button {
                            if model.section == .apps { model.addApp() }
                            else if model.section == .subscriptions { model.importing = true }
                            else { model.editing = true }
                        } label: {
                            Label(model.section == .apps ? "添加应用" : model.section == .subscriptions ? "导入订阅" : "新增线路",systemImage:"plus")
                                .frame(height:19)
                        }.buttonStyle(.borderedProminent).tint(teal)
                        .disabled(model.section == .apps && (model.data?.bridgeOK != true || model.data?.routes.contains(where: { $0.online }) != true))
                    }
                }.disabled(model.busy != nil).padding(.horizontal,25).padding(.vertical,20)
                ScrollView {
                    VStack(alignment:.leading,spacing:16) {
                        Feedback()
                        if let data = model.data {
                            if !data.issue.isEmpty { Text(data.issue).foregroundStyle(.orange) }
                            Group {
                                switch model.section {
                                case .apps:
                                    ApplicationsView(state:data)
                                case .global:
                                    GlobalProxyView(state:data)
                                case .lanes:
                                    ForEach(data.routes) { r in RouteCard(route:r,state:data) }
                                    HStack(spacing:11) {
                                        Image(systemName:"point.3.connected.trianglepath.dotted").font(.title2).foregroundStyle(teal)
                                        VStack(alignment:.leading,spacing:3) {
                                            Text("独立的代理链").font(.headline)
                                            Text("可选订阅节点或手动中转，搭配已有或新的家宽出口。").font(.callout).foregroundStyle(.secondary)
                                        }
                                        Spacer()
                                        Button("添加线路…") { model.editing = true }
                                    }.padding(15).background(teal.opacity(0.07),in:RoundedRectangle(cornerRadius:12))
                                    Text("新增线路只在固定 IP 匹配后启用。更换凭据时，请先新建并核验线路，再迁移应用。")
                                        .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
                                case .subscriptions:
                                    SubscriptionsView(state:data)
                                case .mcp:
                                    MCPSettingsView(state:data.mcp)
                                case .health:
                                    InspectorView(state:data)
                                }
                            }.disabled(model.busy != nil)
                        } else if model.failure && model.section == .health {
                            KeychainAuthorization().disabled(model.busy != nil)
                        } else if !model.failure {
                            ProgressView("正在检查本机分流…").frame(maxWidth:.infinity).padding(.top,100)
                        }
                    }.padding(.horizontal,25).padding(.bottom,24).frame(maxWidth:.infinity,alignment:.leading)
                }
            }.frame(maxWidth:.infinity,maxHeight:.infinity)
                .background(Color(nsColor:.windowBackgroundColor))
        }.frame(minWidth:800,minHeight:562)
            .sheet(isPresented:$model.editing, onDismiss:{ model.preselectNode = nil }) { LaneEditor().environmentObject(model) }
            .sheet(isPresented:$model.importing) { ImportSubscription().environmentObject(model) }
    }
    var subtitle: String {
        switch model.section {
        case .apps: return "选择每个应用的固定出口，其他应用沿用系统网络。"
        case .global: return "为使用 macOS 系统代理的应用选择统一出口。"
        case .lanes: return "查看转发路径、固定 IP，测量整条线路的延迟。"
        case .subscriptions: return "将节点设为独立出口，或用它中转到家宽。"
        case .mcp: return "管理本机 AI 客户端对 RouteBar 的访问权限。"
        case .health: return "检查本机分流、断网保护与办公网络状态。"
        }
    }
}

private struct FirstConnection: View {
    @EnvironmentObject var model: Model
    let state: Snapshot

    var body: some View {
        Surface {
            VStack(alignment: .leading, spacing: 15) {
                if !state.bridgeOK {
                    Label("允许 ProxyBridge 管理应用连接", systemImage: "shield.lefthalf.filled")
                        .font(.headline)
                    Text("打开系统设置中的「通用 → 登录项与扩展 → 网络扩展」，启用 ProxyBridge，并在系统提示添加网络配置时点「允许」。请保持 ProxyBridge 主窗口关闭。")
                    Text("如果已授权，请检查后台项目是否允许运行。RouteBar 会自动刷新状态。")
                        .foregroundStyle(.secondary)
                    HStack {
                        Button("打开系统设置") {
                            if let url = URL(string: "x-apple.systempreferences:com.apple.LoginItems-Settings.extension") {
                                NSWorkspace.shared.open(url)
                            }
                        }.buttonStyle(.borderedProminent)
                        Button("重新检查") { model.sync() }
                    }
                } else {
                    Label("设置第一条出口线路", systemImage: "point.3.connected.trianglepath.dotted")
                        .font(.headline)
                    Text("已有家宽代理时，直接填写服务器和预期公网 IP。需要中转时，先导入订阅，找到节点并选择「用作中转…」。")
                    Text("线路核验通过后，在这里添加应用。未分配的应用继续使用系统网络。")
                        .foregroundStyle(.secondary)
                    HStack {
                        Button("导入订阅…") { model.section = .subscriptions; model.importing = true }
                            .buttonStyle(.borderedProminent)
                        Button("手动添加线路…") { model.section = .lanes; model.editing = true }
                    }
                }
            }.fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading).padding(22)
        }
    }
}
