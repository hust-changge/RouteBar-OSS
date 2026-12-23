import SwiftUI
import AppKit

struct Mark: View {
    var size: CGFloat
    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius:size*0.26).fill(LinearGradient(colors:[Color(red:0.07,green:0.72,blue:0.64),
                Color(red:0,green:0.37,blue:0.42)],startPoint:.topLeading,endPoint:.bottomTrailing))
            Image(systemName:"arrow.triangle.branch").font(.system(size:size*0.53,weight:.semibold)).foregroundStyle(.white)
        }.frame(width:size,height:size).accessibilityHidden(true)
    }
}

struct AppIcon: View {
    let path: String
    var size: CGFloat = 38
    var body: some View {
        Image(nsImage:NSWorkspace.shared.icon(forFile:path)).resizable().interpolation(.high)
            .frame(width:size,height:size).accessibilityHidden(true)
    }
}

struct StatusLabel: View {
    var ok: Bool
    var text: String
    var body: some View {
        Label(text,systemImage:ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
            .font(.system(size:12,weight:.medium))
            .foregroundStyle(ok ? teal : .orange)
            .padding(.horizontal,9).padding(.vertical,5)
            .background((ok ? teal : Color.orange).opacity(0.10),in:Capsule())
    }
}

struct Feedback: View {
    @EnvironmentObject var model: Model
    var body: some View {
        if let busy = model.busy {
            HStack(spacing:10) {
                ProgressView().controlSize(.small)
                Text(busy).font(.callout)
                Spacer()
            }.padding(12).background(teal.opacity(0.08),in:RoundedRectangle(cornerRadius:10))
        } else if !model.notice.isEmpty {
            HStack(alignment:.top,spacing:9) {
                Image(systemName:model.failure ? "exclamationmark.circle.fill" : "checkmark.circle.fill")
                    .foregroundStyle(model.failure ? .orange : teal)
                Text(model.notice).font(.callout).fixedSize(horizontal:false,vertical:true)
                Spacer(minLength:0)
                Button { model.notice = "" } label:{Image(systemName:"xmark").font(.caption)}
                    .buttonStyle(.plain).accessibilityLabel("关闭提示")
            }.padding(12).background((model.failure ? Color.orange : teal).opacity(0.09),in:RoundedRectangle(cornerRadius:10))
        }
    }
}

struct Choice: View {
    @EnvironmentObject var model: Model
    let app: Bound
    let state: Snapshot
    var compact = false
    var body: some View {
        Menu {
            ForEach(state.routes) { r in
                Button {
                    model.change(app,path:app.path,port:r.port)
                } label: {
                    if family(app.port) == r.port { Label(r.name,systemImage:"checkmark") }
                    else { Text(r.name + (r.online ? "" : "（待核验）")) }
                }.disabled(!r.online)
            }
            Divider()
            Button("新增出口…") { model.show?(.lanes); model.editing = true }
            Button("使用系统网络…",role:.destructive) { model.change(app,path:app.path,port:0) }
        } label: {
            Text(state.route(app.port)?.name ?? "未知入口").lineLimit(1).truncationMode(.middle)
        }
        .menuStyle(.borderlessButton)
        .controlSize(compact ? .small : .regular)
        .frame(width:compact ? 105 : 153)
        .padding(.vertical,5).padding(.horizontal,7)
        .background(Color.primary.opacity(0.055),in:RoundedRectangle(cornerRadius:7))
        .overlay(RoundedRectangle(cornerRadius:7).stroke(Color.primary.opacity(0.09),lineWidth:0.7))
        .help("为 \(app.name) 选择出口，或解除绑定")
        .accessibilityLabel("\(app.name) 的出口")
    }
}

struct PopoverView: View {
    @EnvironmentObject var model: Model
    var body: some View {
        VStack(spacing:0) {
            HStack(spacing:10) {
                Mark(size:32)
                VStack(alignment:.leading,spacing:2) {
                    Text("RouteBar").font(.system(size:15,weight:.bold))
                    Text(model.data?.headline ?? "正在读取状态").font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button { model.sync(["action":"status"],"刷新状态…") } label:{ Image(systemName:"arrow.clockwise") }
                    .buttonStyle(.plain).help("刷新本机状态").disabled(model.busy != nil)
            }.padding(.horizontal,18).padding(.vertical,15)
            if let state = model.data {
                GlobalProxyControl(state:state,compact:true)
                    .padding(12).background((state.globalProblem ? Color.orange : teal).opacity(0.09),in:RoundedRectangle(cornerRadius:12))
                    .padding(.horizontal,14)
                MCPSwitch(state:state.mcp,compact:true)
                    .padding(.horizontal,26).padding(.top,12).padding(.bottom,10)
                Divider().padding(.horizontal,18)
                HStack {
                    Text("应用分流").font(.caption).fontWeight(.medium).foregroundStyle(.secondary)
                    Spacer()
                    Text("\(state.apps.count) 个应用").font(.caption).foregroundStyle(.secondary)
                }.padding(.horizontal,19).padding(.top,14).padding(.bottom,4)
                ScrollView {
                    VStack(spacing:0) {
                        ForEach(state.apps) { app in
                            HStack(spacing:9) {
                                AppIcon(path:app.path,size:32)
                                VStack(alignment:.leading,spacing:2) {
                                    Text(app.name).lineLimit(1).fontWeight(.medium)
                                    Text(state.ready(app) ? app.activity : "需要检查").font(.caption)
                                        .foregroundStyle(state.ready(app) ? Color.secondary : .orange)
                                }
                                Spacer(minLength:2)
                                Choice(app:app,state:state,compact:true)
                                Button { model.launch(app) } label: {Image(systemName:"arrow.up.forward.app").font(.system(size:15))}
                                    .buttonStyle(.plain).help("打开 \(app.name)").accessibilityLabel("打开 \(app.name)")
                                    .disabled(!state.ready(app))
                            }.padding(.horizontal,17).frame(height:50)
                        }
                        if state.apps.isEmpty { Text("在管理窗口添加应用").foregroundStyle(.secondary).padding() }
                    }.disabled(model.busy != nil)
                }.frame(height:CGFloat(max(1,min(state.apps.count,model.busy != nil || !model.notice.isEmpty ? 4 : 5)))*50)
            }
            if model.busy != nil || !model.notice.isEmpty { Feedback().padding(.horizontal,12).padding(.vertical,6).frame(maxHeight:100) }
            Divider().padding(.top,8)
            HStack(spacing:15) {
                Button("管理分流…") { model.show?(.apps) }.keyboardShortcut(",",modifiers:.command)
                Button("出口线路") { model.show?(.lanes) }
                Button("机场订阅") { model.show?(.subscriptions) }
                Spacer()
                Button { NSApp.terminate(nil) } label:{Image(systemName:"power")}
                    .accessibilityLabel("退出菜单栏").help("退出菜单栏，保留后台保护和系统代理设置").disabled(model.busy != nil)
            }.buttonStyle(.plain).padding(.horizontal,18).padding(.vertical,13)
        }.frame(width:370).fixedSize(horizontal:false,vertical:true)
            .background(Color(nsColor:.windowBackgroundColor))
    }
}

struct Surface<C: View>: View {
    @ViewBuilder let content: () -> C
    var body: some View {
        VStack(spacing:0,content:content)
            .frame(maxWidth:.infinity)
            .background(Color(nsColor:.controlBackgroundColor),in:RoundedRectangle(cornerRadius:14))
            .overlay(RoundedRectangle(cornerRadius:14).stroke(Color.primary.opacity(0.10),lineWidth:0.8))
    }
}

struct LatencyRow: View {
    @EnvironmentObject var model: Model
    let route: Lane
    var compact = false

    var body: some View {
        let testing = model.measuring == route.port
        let available = route.online && model.data?.tun == false
        let sample = model.timings[route.port]
        HStack(spacing: 8) {
            Image(systemName: "stopwatch").foregroundStyle(.secondary)
            Text(compact ? "延迟" : "首字节延迟").foregroundStyle(.secondary)
            if testing {
                Text("测量中…").foregroundStyle(.secondary)
            } else if let sample, available, sample.result.matches(route) {
                Text("\(String(sample.result.ms)) ms")
                    .fontWeight(.semibold).foregroundStyle(teal).monospacedDigit()
                if !compact {
                    Text("（" + sample.result.samples.map { String($0) }.joined(separator: " / ") + " ms）")
                        .foregroundStyle(.secondary).monospacedDigit()
                }
                Text(sample.date.formatted(date:.omitted, time:.standard))
                    .font(.caption).foregroundStyle(.secondary).monospacedDigit()
            } else {
                Text(available ? "未测量" : "暂不可测").foregroundStyle(.secondary)
            }
            Spacer(minLength: 3)
            Button(sample == nil ? "测延迟" : "重新测量") { model.measure(route) }
                .controlSize(compact ? .small : .regular)
                .disabled(!available || model.busy != nil)
                .accessibilityLabel("测量\(route.name)的链路延迟")
        }
        .font(compact ? .caption : .callout)
        .help("通过所选线路访问 Cloudflare 3 次，显示从建立连接到收到首字节的耗时中位数。每次都要匹配固定出口 IP。")
    }
}

struct RouteCard: View {
    @EnvironmentObject var model: Model
    let route: Lane
    let state: Snapshot
    var body: some View {
        let assigned = state.apps.filter { family($0.port) == route.port }
        let global = state.globalProxy.uses(route)
        Surface {
            VStack(alignment:.leading,spacing:13) {
                HStack(spacing:12) {
                    Image(systemName:route.isHome ? "house.fill" : "network")
                        .font(.system(size:19,weight:.medium)).foregroundStyle(teal)
                        .frame(width:42,height:42).background(teal.opacity(0.11),in:RoundedRectangle(cornerRadius:12))
                    VStack(alignment:.leading,spacing:4) {
                        Text(route.name).font(.system(size:16,weight:.semibold)).lineLimit(1)
                        Text(route.ip).font(.system(size:13,design:.monospaced)).foregroundStyle(.secondary)
                    }
                    Spacer()
                    StatusLabel(ok:route.online,text:route.online ? "IP 已匹配" : "未就绪")
                }
                HStack(spacing:6) {
                    Image(systemName:"arrow.triangle.branch").foregroundStyle(.secondary)
                    Text((route.relayStatus == nil ? "" : "主线路 · ") + route.chain).lineLimit(2)
                    Spacer()
                    Text("端口 \(String(route.port))").monospacedDigit().foregroundStyle(.secondary)
                }.font(.callout)
                if route.encrypted != nil || route.relayStatus != nil {
                    HStack(spacing: 12) {
                        if let encrypted = route.encrypted {
                            Label(encrypted ? "配置已加密" : "配置未加密", systemImage: encrypted ? "lock.fill" : "lock.open")
                                .foregroundStyle(encrypted ? teal : Color.orange)
                        }
                        if let status = route.relayStatus {
                            Label(status, systemImage: "arrow.triangle.branch").foregroundStyle(.secondary)
                        }
                    }.font(.caption)
                }
                LatencyRow(route: route)
                HStack {
                    if !assigned.isEmpty {
                        HStack(spacing:-4) { ForEach(assigned.prefix(7)) { app in AppIcon(path:app.path,size:24) } }
                    }
                    Text("\(assigned.count) 个应用").font(.callout).foregroundStyle(.secondary)
                    if global {
                        Label(state.globalProxy.enabled ? "全局出口" : "待恢复",systemImage:"globe")
                            .font(.caption).foregroundStyle(state.globalProxy.enabled ? teal : Color.orange)
                    }
                    Spacer()
                    Text("守护检查  \(route.checkedLabel)").font(.caption).foregroundStyle(.secondary).monospacedDigit()
                }
            }.padding(17)
            Divider()
            HStack(spacing:12) {
                if let last = model.checked[route.port] {
                    Text((last.1 ? "手动核验通过" : "核验未通过") + " · " + last.0.formatted(date:.omitted,time:.standard))
                        .font(.caption).foregroundStyle(last.1 ? teal : .orange)
                } else { Text(route.cadence).font(.caption).foregroundStyle(.secondary) }
                Spacer()
                if !route.isHome {
                    Button("删除",role:.destructive) { model.remove(route) }.disabled(global || !assigned.isEmpty)
                        .help(global ? "请先切换全局出口或恢复原系统代理" : (assigned.isEmpty ? "删除本机的线路与凭据" : "先移走已关联的应用"))
                }
                Button("立即核验") { model.verify(route) }
            }.controlSize(.regular).padding(.horizontal,16).padding(.vertical,11)
        }
    }
}
