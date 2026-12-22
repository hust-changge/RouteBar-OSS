import SwiftUI

struct MCPState: Decodable {
    let enabled: Bool
    let mode: String
    let clients: [String]

    static let supported = ["Codex", "Claude Desktop", "Claude Code"]
    var canControl: Bool { enabled && mode == "control" }
    var status: String { !enabled ? "已关闭" : canControl ? "可操作" : "只读" }
    var sidebarStatus: String { !enabled ? "关闭" : canControl ? "操作" : "只读" }
    var accent: Color { !enabled ? .secondary : canControl ? .orange : teal }
    var configured: Int { Self.supported.filter(clients.contains).count }
    var summary: String { !enabled ? "off" : canControl ? "control" : "read" }
}

extension Model {
    func setMCP(enabled: Bool, control: Bool = false) {
        guard let current = data?.mcp, busy == nil else { return }
        // The menu bar switch never elevates access. Reopening starts read-only.
        let grant = enabled && current.enabled && control
        guard enabled != current.enabled || grant != current.canControl else { return }
        if grant {
            guard confirm("允许 MCP 客户端操作 RouteBar？",
                          "所有获准启动此服务的本机客户端都能切换已分流应用的线路、开关全局代理和刷新订阅。这些操作可能影响其他软件的联网。\n\nMCP 工具不会提供代理凭据，也不能执行任意命令。",
                          "允许操作", dangerous: true) else { return }
        }
        let mode = grant ? "control" : "read"
        sync(["action": "mcp_settings", "enabled": enabled, "mode": mode], "正在更新 MCP 权限…") { reply in
            // Do not display a guessed permission level if the write was interrupted.
            if reply.data == nil {
                self.data = nil
                self.sync()
            }
        }
    }
}

struct MCPSwitch: View {
    @EnvironmentObject var model: Model
    let state: MCPState
    var compact = false

    var body: some View {
        HStack(spacing: 9) {
            if compact {
                Button { model.show?(.mcp) } label: {
                    HStack(spacing: 6) {
                        Image(systemName: SectionID.mcp.icon).foregroundStyle(teal)
                        Text("MCP 接入").fontWeight(.semibold)
                        Image(systemName: "chevron.right").font(.caption2).foregroundStyle(.secondary)
                    }.contentShape(Rectangle())
                }.buttonStyle(.plain).help("查看客户端配置和访问权限")
            } else {
                Label("本机 MCP 服务", systemImage: SectionID.mcp.icon).font(.headline)
            }
            Text(state.status).font(.callout).foregroundStyle(state.accent)
            Spacer(minLength: 4)
            Toggle("启用本机 MCP 服务", isOn: Binding(
                get: { state.enabled }, set: { model.setMCP(enabled: $0) }
            )).labelsHidden().toggleStyle(.switch).tint(teal)
                .accessibilityValue(state.status)
                .help(state.enabled ? "停止接受新的 MCP 工具调用" : "以只读模式开启 MCP")
        }.controlSize(compact ? .small : .regular).disabled(model.busy != nil)
    }
}

struct MCPSettingsView: View {
    @EnvironmentObject var model: Model
    let state: MCPState

    private var scope: String {
        if !state.enabled { return "已关闭 MCP。重新开启后默认使用只读模式。" }
        if state.canControl { return "除查询外，客户端还能切换已分流应用的线路、开关全局代理和刷新订阅。" }
        return "客户端可以查看应用分流、线路和保护状态，按需核验出口 IP。"
    }

    private func icon(_ name: String) -> String {
        switch name {
        case "Codex": return "chevron.left.forwardslash.chevron.right"
        case "Claude Desktop": return "macwindow"
        default: return "terminal"
        }
    }

    var body: some View {
        Surface {
            VStack(alignment: .leading, spacing: 6) {
                MCPSwitch(state: state)
                Text("客户端通过标准输入输出（stdio）在本机调用，不监听网络端口。")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }.padding(16)
            Divider()
            VStack(alignment: .leading, spacing: 9) {
                HStack {
                    Text("访问权限").fontWeight(.medium)
                    Spacer()
                    Picker("访问权限", selection: Binding(
                        get: { state.canControl },
                        set: { model.setMCP(enabled: true, control: $0) }
                    )) {
                        Text("只读").tag(false)
                        Text("可操作").tag(true)
                    }.pickerStyle(.segmented).labelsHidden().frame(width: 185)
                        .disabled(!state.enabled || model.busy != nil)
                }
                Text(scope).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }.padding(16)
        }
        HStack {
            Text("客户端配置").font(.headline)
            Spacer()
            Text("已配置 \(state.configured) / \(MCPState.supported.count)").monospacedDigit()
                .font(.callout).foregroundStyle(.secondary)
        }
        Surface {
            ForEach(MCPState.supported, id: \.self) { name in
                let configured = state.clients.contains(name)
                HStack(spacing: 12) {
                    Image(systemName: icon(name)).font(.system(size: 16)).frame(width: 22)
                        .foregroundStyle(.secondary).accessibilityHidden(true)
                    Text(name).fontWeight(.medium)
                    Spacer(minLength: 10)
                    Label(configured ? "已配置" : "未检测到", systemImage: configured ? "checkmark.circle.fill" : "minus.circle")
                        .font(.callout).foregroundStyle(configured ? teal : .secondary)
                }.padding(.horizontal, 16).padding(.vertical, 13)
                if name != MCPState.supported.last { Divider().padding(.leading, 50) }
            }
        }
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "info.circle").accessibilityHidden(true)
            Text("“已配置”仅说明本机已添加服务，连接状态请在客户端查看。关闭服务或改为只读后，新调用立即受限。重新连接或新建会话可刷新工具列表。")
                .fixedSize(horizontal: false, vertical: true)
        }.font(.callout).foregroundStyle(.secondary)
    }
}
