import SwiftUI

struct GlobalProxyState: Decodable {
    let enabled: Bool, owned: Bool, port: Int, available: Bool, note: String

    var selectedPort: Int { port > 0 ? family(port) : homePort }
    var needsRestore: Bool { owned && !enabled }
    func uses(_ lane: Lane) -> Bool { (enabled || owned) && selectedPort == lane.port }
}

extension Snapshot {
    var globalLane: Lane? { route(globalProxy.selectedPort) }
    var globalProblem: Bool {
        globalProxy.needsRestore || (globalProxy.enabled && (!globalProxy.available || globalLane?.online != true))
    }
    var globalStatus: String {
        if globalProxy.needsRestore { return "待恢复" }
        if globalProxy.enabled { return globalProblem ? "已开启 · 需检查" : "已开启" }
        if systemProxy { return "外部代理" }
        return globalProxy.available ? "已关闭" : "暂不可用"
    }
    var globalNote: String {
        if routes.isEmpty { return "请先添加并核验一条出口线路。" }
        if !globalProxy.note.isEmpty { return globalProxy.note }
        if globalProxy.needsRestore { return "网络或代理设置已变化，请先恢复原设置。" }
        if !globalProxy.enabled && systemProxy { return "检测到其他系统代理，请先检查代理来源。" }
        if !globalProxy.available { return "当前无法开启或切换系统代理，请检查网络服务。" }
        if globalLane?.online != true { return "所选线路未通过核验，请检查或更换线路。" }
        return ""
    }
    var canSelectGlobal: Bool {
        !globalProxy.needsRestore && (!globalProxy.enabled || globalProxy.available)
    }
    var canEnableGlobal: Bool {
        !globalProxy.owned && !globalProxy.enabled && globalProxy.available && globalLane?.online == true
    }
}

extension Model {
    // Selection while off only updates the saved preference. Restoration is an explicit, separate action.
    func selectGlobal(_ lane: Lane) {
        guard let data, busy == nil, lane.port != data.globalProxy.selectedPort else { return }
        guard data.canSelectGlobal, data.route(lane.port)?.online == true else {
            report("当前不能选择这条线路，请刷新网络状态和线路核验结果。", error: true)
            return
        }
        let active = data.globalProxy.enabled
        applyGlobal(active, port: lane.port, title: active ? "正在核验出口并切换全局代理…" : "正在保存全局出口…")
    }

    func enableGlobal(_ lane: Lane) {
        guard let data, busy == nil else { return }
        guard data.canEnableGlobal, data.globalLane?.port == lane.port, data.globalLane?.name == lane.name else {
            report("网络或出口状态已变化，请刷新后再开启。", error: true)
            return
        }
        applyGlobal(true, port: lane.port, title: "正在核验出口并开启全局代理…")
    }

    func restoreGlobal() {
        guard let proxy = data?.globalProxy, busy == nil, proxy.owned || proxy.enabled else { return }
        applyGlobal(false, port: proxy.selectedPort, title: "正在恢复原系统代理设置…")
    }

    private func applyGlobal(_ enabled: Bool, port: Int, title: String) {
        sync(["action": "global", "enabled": enabled, "port": port, "previouslyOwned": data?.globalProxy.owned ?? false], title) { reply in
            // Never infer the actual system state from a requested toggle, including after a partial failure.
            if reply.data == nil {
                self.data = nil
                self.sync()
            }
        }
    }
}

struct GlobalProxyControl: View {
    @EnvironmentObject var model: Model
    let state: Snapshot
    var compact = false
    @State private var pending: Lane?

    private var proxy: GlobalProxyState { state.globalProxy }
    private var lane: Lane? { state.globalLane }
    private var attention: Bool {
        state.globalProblem || !proxy.available || (!proxy.enabled && state.systemProxy) || lane?.online != true
    }
    private var accent: Color { attention ? .orange : (proxy.enabled ? teal : .secondary) }

    @ViewBuilder private var heading: some View {
        if compact {
            Button { model.show?(.global) } label: {
                HStack(spacing: 6) {
                    Image(systemName: "globe").foregroundStyle(teal)
                    Text("全局代理").fontWeight(.semibold)
                    Image(systemName: "chevron.right").font(.caption2).foregroundStyle(.secondary)
                }.contentShape(Rectangle())
            }.buttonStyle(.plain).help("查看全局代理设置和生效范围")
        } else {
            Label("系统代理", systemImage: "globe").font(.headline)
        }
        Text(state.globalStatus).font(.callout).foregroundStyle(accent).lineLimit(1)
        Spacer(minLength: 3)
        if proxy.needsRestore {
            Button("恢复设置") { model.restoreGlobal() }
                .help("尝试恢复 RouteBar 开启前的系统代理设置")
        } else {
            Toggle("全局代理", isOn: Binding(
                get: { proxy.enabled },
                set: { value in
                    if value { pending = lane }
                    else { model.restoreGlobal() }
                }
            )).labelsHidden().toggleStyle(.switch).tint(teal)
                .disabled(!proxy.enabled && !state.canEnableGlobal)
                .help(proxy.enabled ? "关闭并恢复原代理设置" : "先核验出口 IP，再开启系统代理")
        }
    }

    private var picker: some View {
        Menu {
            ForEach(state.routes) { route in
                Button {
                    model.selectGlobal(route)
                } label: {
                    let name = route.name + (route.nodeExit == true ? " · 节点出口" : "") + (route.online ? "  ·  " + route.ip : "（待核验）")
                    if route.port == proxy.selectedPort { Label(name, systemImage: "checkmark") }
                    else { Text(name) }
                }.disabled(!route.online || !state.canSelectGlobal)
            }
            Divider()
            Button("添加节点出口…") {
                if compact { model.show?(.subscriptions) }
                else { model.section = .subscriptions }
            }
        } label: {
            Text(lane?.name ?? "请选择出口").lineLimit(1).truncationMode(.middle)
        }.menuStyle(.borderlessButton).frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 8).padding(.vertical, 5)
            .background(Color.primary.opacity(0.055), in: RoundedRectangle(cornerRadius: 7))
            .overlay(RoundedRectangle(cornerRadius: 7).stroke(Color.primary.opacity(0.09), lineWidth: 0.7))
            .accessibilityLabel("全局出口")
            .help(proxy.enabled ? "先核验固定 IP，再切换全局出口" : "仅保存选择，保持全局代理关闭")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: compact ? 8 : 13) {
            HStack(spacing: 8) { heading }
            HStack(spacing: 9) {
                if !compact { Text("全局出口").foregroundStyle(.secondary) }
                picker
                if let lane {
                    Text(lane.ip).font(.system(size: compact ? 11 : 12, design: .monospaced))
                        .foregroundStyle(lane.online ? Color.secondary : .orange)
                        .lineLimit(1).truncationMode(.middle).frame(maxWidth: compact ? 91 : 138)
                    Button(compact ? "核验" : "核验出口") { model.verify(lane) }
                        .help("核验 \(lane.name) 的实际公网 IP")
                }
            }
            if let lane {
                LatencyRow(route: lane, compact: compact)
            }
            if !state.globalNote.isEmpty {
                Text(state.globalNote).font(compact ? .caption : .callout)
                    .foregroundStyle(attention ? Color.orange : .secondary)
                    .lineLimit(compact ? 2 : nil).fixedSize(horizontal: false, vertical: true)
                    .help(state.globalNote)
            }
        }.controlSize(compact ? .small : .regular).disabled(model.busy != nil)
            .alert("开启全局代理？", isPresented: Binding(
                get: { pending != nil }, set: { if !$0 { pending = nil } }
            ), presenting: pending) { chosen in
                Button("核验并开启") { model.enableGlobal(chosen) }
                Button("取消", role: .cancel) {}
            } message: { chosen in
                Text("核验「\(chosen.name)」后，将修改当前物理网络的系统代理。遵循系统代理的软件将使用新出口，飞连和办公访问也可能受影响。退出菜单栏后设置仍保留，可在这里关闭并恢复。")
            }
    }
}

struct GlobalProxyView: View {
    @EnvironmentObject var model: Model
    let state: Snapshot

    private var selectionNote: String {
        if state.globalProxy.needsRestore { return "请先恢复原代理设置，再选择全局出口。" }
        if state.globalProxy.enabled {
            return state.globalProxy.available ? "切换前会重新核验出口 IP。" : "请先关闭全局代理，再检查当前网络。"
        }
        return "关闭时选择出口只保存偏好，开启前会核验 IP。"
    }

    private func detail(_ icon: String, _ name: String, _ note: String) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: icon).frame(width: 22).font(.system(size: 16)).foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 4) {
                Text(name).fontWeight(.medium)
                Text(note).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }.padding(.horizontal, 16).padding(.vertical, 13)
    }

    var body: some View {
        Surface {
            GlobalProxyControl(state: state).padding(17)
            Divider()
            HStack(spacing: 10) {
                Text(selectionNote)
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Spacer()
                Button("添加节点出口") { model.section = .subscriptions }
                Button("管理线路") { model.section = .lanes }
            }.padding(.horizontal, 16).padding(.vertical, 11)
        }
        Surface {
            detail("network", "生效范围", "仅设置当前物理网络的 HTTP、HTTPS 和 SOCKS 代理，处理 TCP 连接。遵循系统代理的软件会受影响，其他连接可能直连。")
            Divider().padding(.leading, 50)
            detail("building.2", state.corp ? "飞连正在运行" : "办公网络", "尽量绕过办公域名和局域网，可识别的飞连进程优先直连。若飞连或内网访问异常，请关闭全局代理。")
            Divider().padding(.leading, 50)
            detail("arrow.uturn.backward", "关闭与恢复", "退出菜单栏后设置仍保留。更换网络或调整应用分流前，请先关闭全局代理，恢复之前的系统设置。")
        }
    }
}
