import SwiftUI

struct SecurityState: Decodable {
    let protectedFeeds: Int
    let plainFeeds: Int
    let homeUpgraded: Bool
    let backupNodeIDs: [String]
    var homeEncrypted: Bool?
    var homePrimaryIDs: [String]?
    var homeInsecure: Bool?
    var homePending: Bool?
}

// A refreshed feed may have removed a node or changed its TLS settings. Never
// silently replace a missing selection with a different node from the same feed.
struct BackupRelays {
    static let limit = 2
    let feeds: [Feed]

    init(_ feeds: [Feed], excluding primaryIDs: [String]) {
        let excluded = Set(primaryIDs)
        self.feeds = feeds.compactMap { feed in
            let nodes = feed.nodes.filter { $0.relayEligible == true && !$0.insecure && !excluded.contains($0.id) }
            guard !nodes.isEmpty else { return nil }
            return Feed(id: feed.id, name: feed.name, updated: feed.updated, refreshable: feed.refreshable, nodes: nodes)
        }
    }

    func accepts(_ ids: [String]) -> Bool {
        ids.count <= Self.limit && Set(ids).count == ids.count &&
            ids.allSatisfy { id in feeds.contains { $0.nodes.contains { $0.id == id } } }
    }
}

struct BackupRelayPicker: View {
    let choices: BackupRelays
    @Binding var ids: [String]

    private func selection(at index: Int) -> Binding<String> {
        Binding(get: { ids.indices.contains(index) ? ids[index] : "" }, set: { id in
            if ids.indices.contains(index) { ids[index] = id }
            else if index == ids.count && ids.count < BackupRelays.limit { ids.append(id) }
        })
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            if choices.feeds.isEmpty && ids.isEmpty {
                Text("暂无可用备用节点。请导入开启 TLS 且校验证书的其他节点。")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            } else {
                let rows = min(BackupRelays.limit, ids.count + 1)
                ForEach(0..<rows, id: \.self) { index in
                    let filled = ids.indices.contains(index)
                    let otherIDs = ids.enumerated().compactMap { $0.offset == index ? nil : $0.element }
                    let available = BackupRelays(choices.feeds, excluding: otherIDs)
                    if filled || !available.feeds.isEmpty {
                        HStack(spacing: 9) {
                            Text("备用 \(index + 1)").font(.callout).foregroundStyle(.secondary).fixedSize()
                            RelayNodePicker(feeds: available.feeds, selection: selection(at: index),
                                            placeholder: filled ? "节点已失效，请重新选择" : "选择备用节点（可选）")
                            if filled {
                                Button {
                                    if ids.indices.contains(index) { ids.remove(at: index) }
                                } label: {
                                    Image(systemName: "minus.circle").foregroundStyle(.secondary)
                                }.buttonStyle(.plain).accessibilityLabel("移除备用 \(index + 1)")
                                    .help("移除此备用节点")
                            }
                        }.controlSize(.regular)
                    }
                }
                if !choices.accepts(ids) {
                    Text("请移除失效的备用节点，或改选其他通过 TLS 证书校验的节点。")
                        .font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }
}

struct KeychainAuthorization: View {
    @EnvironmentObject var model: Model

    var body: some View {
        Button("重新授权钥匙串…") {
            guard model.confirm("允许 RouteBar 读取加密密钥？",
                                "仅在升级后 macOS 要求重新授权，或钥匙串访问失败时使用。请在系统提示中确认访问，不要将密码粘贴到 RouteBar。",
                                "继续") else { return }
            model.sync(["action": "authorizeVault"], "正在请求钥匙串访问权限…")
        }.help("升级或读取失败时，重新允许 RouteBar 访问已有密钥")
    }
}

struct ProtectionSettings: View {
    @EnvironmentObject var model: Model
    let state: Snapshot
    let security: SecurityState
    @State private var draft: [String]?

    private var home: Lane? { state.route(homePort) }
    private var hasHome: Bool { !state.isNewSetup && home != nil }
    private var needsEncryption: Bool {
        security.plainFeeds > 0 || (hasHome && security.homeEncrypted == false)
    }
    private var encryptionStatus: String {
        let total = security.protectedFeeds + security.plainFeeds
        var parts = [total == 0 ? "暂无订阅" : "订阅已加密 \(security.protectedFeeds) / \(total)"]
        if hasHome, let encrypted = security.homeEncrypted {
            parts.append(encrypted ? "原家宽已加密" : "原家宽待加密")
        }
        return parts.joined(separator: "  ·  ")
    }

    private func migrate() {
        guard needsEncryption, model.confirm("加密现有配置？",
            "将旧订阅和受支持的原家宽配置加密保存在本机，密钥由 macOS 钥匙串保管。不会改动已有独立线路或历史备份。请妥善保留服务商提供的原始参数，丢失密钥后无法解密。",
            "加密配置") else { return }
        model.sync(["action": "secureStorage"], "正在加密本机配置…")
    }

    private var keychain: some View {
        Surface {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 10) {
                    Image(systemName: "key.fill").foregroundStyle(teal).font(.title3).frame(width: 22)
                    VStack(alignment: .leading, spacing: 4) {
                        Text("钥匙串保护").font(.headline)
                        Text(encryptionStatus).font(.callout).foregroundStyle(needsEncryption ? Color.orange : .secondary)
                    }
                    Spacer()
                    if needsEncryption { Button("加密旧配置…", action: migrate).fixedSize() }
                }
                HStack(spacing: 10) {
                    Text("新订阅和新线路在本机加密。升级后若无法读取密钥，可重新授权。")
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    KeychainAuthorization().buttonStyle(.link).foregroundStyle(teal).fixedSize()
                }.font(.callout).foregroundStyle(.secondary)
                if state.routes.contains(where: { !$0.isHome && $0.encrypted == false }) {
                    Text("旧版独立线路仍使用原配置。需要加密时，请新建线路并核验后再切换应用。")
                        .font(.callout).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
                }
            }.padding(16)
        }
    }

    private var candidates: BackupRelays {
        BackupRelays(state.feeds, excluding: security.homePrimaryIDs ?? [])
    }
    private var selectedIDs: [String] { draft ?? security.backupNodeIDs }
    private var modified: Bool { selectedIDs != security.backupNodeIDs }
    private var canSave: Bool {
        (modified || !security.homeUpgraded) && candidates.accepts(selectedIDs) &&
            (selectedIDs.isEmpty || security.homeInsecure != true)
    }
    private var saveLabel: String {
        if !security.homeUpgraded && selectedIDs.isEmpty { return "启用快速复核" }
        if modified && selectedIDs.isEmpty { return "关闭自动切换" }
        return "保存中转设置"
    }

    private func configureHome() {
        let ids = selectedIDs
        let scope = ids.isEmpty ? "仅使用原家宽的主中转。" : "仅在故障时尝试选定的 \(ids.count) 个备用中转。"
        guard canSave, model.confirm(saveLabel + "？",
            scope + "最终出口和预期公网 IP 保持不变。切换时会断开这条线路的连接，核验通过后恢复。" +
                ((!security.homeUpgraded || security.homePending == true) ? "旧版后台将在故障阻断或下次启动时加载中转设置。" : ""),
            saveLabel) else { return }
        model.sync(["action": "homeRelays", "backupNodeIDs": ids], "正在更新原家宽的中转设置…") { reply in
            if reply.ok { draft = nil }
        }
    }

    private var homeSettings: some View {
        Surface {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Label("原家宽 · 自动切换中转", systemImage: "arrow.triangle.branch").font(.headline)
                    Spacer()
                    if !security.homeUpgraded {
                        StatusLabel(ok: false, text: "旧版守护")
                    } else if security.homePending == true {
                        Text("已保存 · 待后台加载").font(.callout).foregroundStyle(.secondary)
                    } else if security.backupNodeIDs.isEmpty {
                        Text("自动切换已关闭").font(.callout).foregroundStyle(.secondary)
                    } else {
                        Text(home?.relayStatus ?? "已设置备用").font(.callout).foregroundStyle(teal)
                    }
                }
                if !security.homeUpgraded {
                    Text("旧版后台仍在运行。保存后启用快速复核，备用中转在故障阻断或下次后台启动时生效。")
                        .foregroundStyle(.orange)
                } else if security.homePending == true {
                    Text("快速复核已启用。为保留现有连接，中转设置将在故障阻断或下次后台启动时生效。")
                        .foregroundStyle(.secondary)
                }
                if security.homeInsecure == true {
                    Text("原中转跳过 TLS 证书校验。请先改用校验证书的中转，才能启用自动切换。")
                        .foregroundStyle(.orange)
                }
                if security.homeInsecure != true || !selectedIDs.isEmpty {
                    BackupRelayPicker(choices: candidates, ids: Binding(get: { selectedIDs }, set: { draft = $0 }))
                }
                HStack(spacing: 10) {
                    Text("依次尝试最多两个备用中转，仅在原家宽 IP 匹配后放行。")
                        .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                    if modified { Button("还原") { draft = nil }.fixedSize() }
                    Button(saveLabel + "…", action: configureHome).fixedSize().disabled(!canSave)
                }
            }.font(.callout).fixedSize(horizontal: false, vertical: true).padding(16)
        }.onChange(of: security.backupNodeIDs) { _, _ in draft = nil }
    }

    var body: some View {
        keychain
        if hasHome { homeSettings }
    }
}
