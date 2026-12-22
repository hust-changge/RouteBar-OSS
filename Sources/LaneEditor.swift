import SwiftUI
import AppKit

struct LaneEditor: View {
    @EnvironmentObject var model: Model
    @State private var name = ""
    @State private var ip = ""
    @State private var kind = "socks5"
    @State private var host = ""
    @State private var port = ""
    @State private var user = ""
    @State private var password = ""
    @State private var relay = "none"
    @State private var relayHost = ""
    @State private var relayPort = ""
    @State private var relayUser = ""
    @State private var relayPassword = ""
    @State private var nodeID = ""
    @State private var backupNodeIDs: [String] = []
    @State private var useSaved = false
    @State private var exitPort = homePort
    @State private var issue = ""

    private var routes: [Lane] { model.data?.routes ?? [] }
    private var reusable: [Lane] { routes.filter { $0.nodeExit != true } }
    private var feeds: [Feed] { model.data?.feeds ?? [] }
    private var custom: Bool { ["socks5", "http"].contains(relay) }
    private var selectedNode: RelayNode? {
        feeds.lazy.compactMap { $0.nodes.first { $0.id == nodeID } }.first
    }
    private var primaryInsecure: Bool {
        relay == "node" ? selectedNode?.insecure == true : (relay == "home" && model.data?.security?.homeInsecure == true)
    }
    private var backupChoices: BackupRelays {
        let excluded = relay == "home" ? model.data?.security?.homePrimaryIDs ?? [] : (relay == "node" ? [nodeID] : [])
        return BackupRelays(feeds, excluding: excluded)
    }

    private var saved: Lane? { reusable.first { $0.port == exitPort } }
    private var relayName: String {
        switch relay {
        case "home": return "已有中转 · AnyTLS"
        case "node": return selectedNode.map { publicRouteLabel($0.name) } ?? "待选节点"
        default: return relay.uppercased() + " 中转"
        }
    }
    private var exitName: String {
        if !useSaved { return kind.uppercased() + " 出口" }
        return saved.map { publicRouteLabel($0.name) } ?? "待选出口"
    }

    private func prepare() {
        relay = routes.contains(where: { $0.isHome }) ? "home" : "none"
        exitPort = reusable.first(where: { $0.isHome })?.port ?? reusable.first?.port ?? homePort
        if let id = model.preselectNode {
            nodeID = id
            relay = "node"
            useSaved = saved != nil
            model.preselectNode = nil
        }
    }

    private func clearCredentials() {
        user = ""
        password = ""
        relayUser = ""
        relayPassword = ""
    }

    private func save() {
        func clean(_ s: String) -> String { s.trimmingCharacters(in: .whitespacesAndNewlines) }
        func validPort(_ s: String) -> Int? {
            guard let number = Int(clean(s)), (1...65535).contains(number) else { return nil }
            return number
        }
        let title = clean(name)
        guard !title.isEmpty, title.unicodeScalars.count <= 24, publicRouteLabel(title, fallback: "") == title else {
            issue = "请填写 1 至 24 个字符的线路名称，勿包含链接或凭据。"
            return
        }
        guard !routes.contains(where: { $0.name == title }) else {
            issue = "已有同名线路，请为新线路换个名称。"
            return
        }
        // Construct a fresh request so switching a picker never sends hidden credentials.
        var spec: [String: Any] = ["name": title, "relay": relay]
        if relay == "node" {
            guard let node = selectedNode else { issue = "请选择可用的订阅节点。"; return }
            spec["nodeID"] = node.id
        } else if custom {
            guard !clean(relayHost).isEmpty, let number = validPort(relayPort) else {
                issue = "请填写中转服务器地址和端口，端口范围为 1 至 65535。"
                return
            }
            guard relayPassword.isEmpty || !relayUser.isEmpty else {
                issue = "请为中转密码填写对应的用户名。"
                return
            }
            spec["relayHost"] = clean(relayHost)
            spec["relayPort"] = number
            spec["relayUser"] = relayUser
            spec["relayPassword"] = relayPassword
        }
        if relay != "none" && !backupNodeIDs.isEmpty {
            guard !primaryInsecure, backupChoices.accepts(backupNodeIDs) else {
                issue = "中转节点已变化，请重新选择符合要求的节点。"
                return
            }
            spec["backupNodeIDs"] = backupNodeIDs
        }
        if useSaved {
            guard let lane = saved else { issue = "请重新选择已保存的出口。"; return }
            spec["exitPort"] = lane.port
        } else {
            guard !clean(host).isEmpty, let number = validPort(port), !clean(ip).isEmpty else {
                issue = "请填写出口服务器地址、端口（1 至 65535）和预期的公网 IP。"
                return
            }
            guard password.isEmpty || !user.isEmpty else {
                issue = "请为出口密码填写对应的用户名。"
                return
            }
            spec["host"] = clean(host)
            spec["port"] = number
            spec["ip"] = clean(ip)
            spec["kind"] = kind
            spec["user"] = user
            spec["password"] = password
        }
        issue = ""
        model.sync(["action": "create", "spec": spec], "正在核验新线路的固定 IP…") { reply in
            if reply.ok {
                clearCredentials()
                model.editing = false
            } else {
                issue = publicRouteLabel(reply.message, fallback: "核验失败，请检查中转和出口设置。")
            }
        }
    }

    private func fields(_ addr: Binding<String>, _ port: Binding<String>,
                        _ user: Binding<String>, _ pwd: Binding<String>) -> some View {
        VStack(spacing: 8) {
            HStack {
                TextField("服务器 IP 或域名", text: addr).accessibilityLabel("服务器地址")
                TextField("端口", text: port).frame(width: 105).accessibilityLabel("服务器端口")
            }
            HStack {
                SecureField("用户名（可选）", text: user)
                SecureField("密码（可选）", text: pwd)
            }.privacySensitive()
        }.controlSize(.regular)
    }

    private var relayFields: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                Text("中转节点").font(.headline)
                Spacer()
                Picker("中转方式", selection: $relay) {
                    if routes.contains(where: { $0.isHome }) { Text("复用已有 AnyTLS").tag("home") }
                    Text("从订阅选择").tag("node")
                    Text("不使用中转").tag("none")
                    Text("自定义 SOCKS5").tag("socks5")
                    Text("自定义 HTTP").tag("http")
                }.labelsHidden().frame(width: 220)
            }
            if custom {
                fields($relayHost, $relayPort, $relayUser, $relayPassword)
            } else if relay == "node" {
                if feeds.allSatisfy({ $0.nodes.isEmpty }) {
                    Text("请先到「机场订阅」导入节点。").foregroundStyle(.secondary).font(.callout)
                } else {
                    RelayNodePicker(feeds: feeds, selection: $nodeID)
                }
            }
            if primaryInsecure {
                Text("该中转跳过 TLS 证书校验，无法设置自动切换。请改选校验证书的节点。")
                    .font(.callout).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            } else if relay != "none" && (relay != "node" || selectedNode != nil) && !feeds.isEmpty {
                BackupRelayPicker(choices: backupChoices, ids: $backupNodeIDs)
                if !backupNodeIDs.isEmpty {
                    Text("故障时先阻断连接，再按顺序尝试备用中转。仅在最终出口 IP 匹配后恢复连接。")
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private var exitFields: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                Text("最终出口").font(.headline)
                Spacer()
                Picker("出口来源", selection: $useSaved) {
                    Text("复用已有").tag(true).disabled(reusable.isEmpty)
                    Text("手动填写").tag(false)
                }.labelsHidden().pickerStyle(.segmented).frame(width: 220)
            }
            if useSaved {
                Picker("已保存的出口", selection: $exitPort) {
                    if saved == nil { Text("请选择出口").tag(exitPort) }
                    ForEach(reusable) { lane in
                        Text(publicRouteLabel(lane.name) + (lane.isHome ? " · 原有家宽" : ""))
                            .tag(lane.port)
                    }
                }.labelsHidden().frame(maxWidth: .infinity)
                Text("沿用所选线路的出口和固定 IP，中转节点以上方选择为准。")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                HStack {
                    Picker("出口协议", selection: $kind) {
                        Text("SOCKS5").tag("socks5")
                        Text("HTTP").tag("http")
                    }.labelsHidden().pickerStyle(.segmented).frame(width: 180)
                    TextField("预期的公网 IP", text: $ip).accessibilityLabel("锁定公网 IP")
                }.controlSize(.regular)
                fields($host, $port, $user, $password)
                Text("请填写服务商提供的实际出口 IP，可能与服务器地址不同。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private var form: some View {
        VStack(alignment: .leading, spacing: 12) {
            TextField("线路名称（最多 24 个字符）", text: $name).accessibilityLabel("线路名称")
            Divider()
            relayFields
            Divider()
            exitFields
        }.padding(3)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("新增出口线路").font(.title2).fontWeight(.bold)
                Spacer()
                Label("断网保护", systemImage: "lock.shield.fill").font(.callout).foregroundStyle(teal)
            }
            HStack(spacing: 8) {
                Label("本机", systemImage: "macbook").fixedSize()
                if relay != "none" {
                    Image(systemName: "arrow.right").foregroundStyle(.secondary)
                    Text(relayName)
                }
                Image(systemName: "arrow.right").foregroundStyle(.secondary)
                Text(exitName)
                Spacer(minLength: 0)
            }.font(.callout).lineLimit(1).truncationMode(.middle)
                .padding(12).background(teal.opacity(0.09), in: RoundedRectangle(cornerRadius: 10))
            ViewThatFits(in: .vertical) {
                form.fixedSize(horizontal: false, vertical: true)
                ScrollView { form }
            }.frame(maxHeight: max(245, (NSScreen.main?.visibleFrame.height ?? 800) - 330))
            Text("只有固定 IP 核验通过才会保存新线路。现有线路继续工作，应用需到「应用分流」手动切换。")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if let busy = model.busy {
                HStack { ProgressView().controlSize(.small); Text(busy).font(.callout) }
            } else if !issue.isEmpty {
                Text(issue).foregroundStyle(.orange).font(.callout).fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                Spacer()
                Button("取消") { model.editing = false }.keyboardShortcut(.cancelAction)
                Button("核验并保存", action: save).keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent).tint(teal)
            }
        }.padding(24).frame(width: 548).textFieldStyle(.roundedBorder).controlSize(.large)
            .background(Color(nsColor: .windowBackgroundColor))
            .disabled(model.busy != nil).interactiveDismissDisabled(model.busy != nil)
            .onAppear(perform: prepare)
            .onChange(of: relay) { _, _ in backupNodeIDs = [] }
            .onChange(of: nodeID) { _, _ in backupNodeIDs.removeAll { $0 == nodeID } }
            .onChange(of: primaryInsecure) { _, insecure in
                if insecure { backupNodeIDs = [] }
            }
            .onDisappear(perform: clearCredentials)
    }
}
