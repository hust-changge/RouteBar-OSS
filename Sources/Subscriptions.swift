import SwiftUI
import AppKit
import UniformTypeIdentifiers

/// Feed metadata is supplied by an external service. Only show public labels.
func publicRouteLabel(_ value: String, fallback: String = "已隐藏名称") -> String {
    let clean = value.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !clean.isEmpty, !clean.contains(where: { $0.isNewline || $0 == "\t" }),
          !["://", "@", "token=", "password=", "passwd=", "secret=", "uuid=", "auth=", "key="]
            .contains(where: { clean.localizedCaseInsensitiveContains($0) }) else { return fallback }
    return clean
}

private func matches(_ node: RelayNode, feed: Feed, query: String) -> Bool {
    query.isEmpty || [feed.name, node.name, node.kind].contains {
        publicRouteLabel($0).localizedCaseInsensitiveContains(query)
    }
}

private struct RelayLabel: View {
    let node: RelayNode

    var body: some View {
        HStack(spacing: 10) {
            Text(publicRouteLabel(node.kind, fallback: "节点").uppercased())
                .font(.system(size: 10, weight: .semibold, design: .rounded))
                .lineLimit(1).frame(width: 70).padding(.vertical, 4)
                .foregroundStyle(teal).background(teal.opacity(0.09), in: RoundedRectangle(cornerRadius: 5))
            Text(publicRouteLabel(node.name)).lineLimit(1).truncationMode(.middle)
            if node.insecure {
                Label("跳过证书校验", systemImage: "exclamationmark.triangle")
                    .font(.caption).foregroundStyle(.orange).fixedSize()
            }
        }
    }
}

struct SubscriptionsView: View {
    @EnvironmentObject var model: Model
    let state: Snapshot
    @State private var query = ""
    @State private var feedID = ""

    private var visible: [(feed: Feed, nodes: [RelayNode])] {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return state.feeds.compactMap { feed in
            guard feedID.isEmpty || feedID == feed.id else { return nil }
            let nodes = feed.nodes.filter { matches($0, feed: feed, query: term) }
            return !term.isEmpty && nodes.isEmpty ? nil : (feed, nodes)
        }
    }

    var body: some View {
        if state.feeds.isEmpty {
            Surface {
                VStack(spacing: 12) {
                    Image(systemName: "dot.radiowaves.left.and.right")
                        .font(.system(size: 32, weight: .medium)).foregroundStyle(teal)
                    Text("导入订阅节点").font(.headline)
                    Text("使用 HTTPS 订阅链接、本地文件或剪贴板内容。\n节点可直接用作出口，也可作为家宽线路的中转。")
                        .font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                    Button("导入订阅…") { model.importing = true }.controlSize(.large)
                }.frame(maxWidth: .infinity).padding(36)
            }
        } else {
            HStack(spacing: 12) {
                NodeSearch(query: $query)
                if state.feeds.count > 1 {
                    Picker("订阅", selection: $feedID) {
                        Text("全部订阅").tag("")
                        ForEach(state.feeds) { feed in Text(publicRouteLabel(feed.name)).tag(feed.id) }
                    }.labelsHidden().frame(width: 170)
                }
            }
            .onChange(of: state.feeds.map(\.id)) { _, ids in
                if !ids.contains(feedID) { feedID = "" }
            }
            let results = visible
            if results.isEmpty {
                VStack(spacing: 9) {
                    Text("没有匹配的节点").foregroundStyle(.secondary)
                    Button("清除筛选") { query = ""; feedID = "" }
                }.padding(30).frame(maxWidth: .infinity)
            }
            ForEach(results, id: \.feed.id) { item in
                FeedCard(feed: item.feed, nodes: item.nodes)
            }
            Text("刷新只更新可选节点。新线路核验通过后，可在「全局代理」或「应用分流」手动选择。")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }
}

private struct NodeSearch: View {
    @Binding var query: String
    var autofocus = false
    @FocusState private var focused: Bool
    var body: some View {
        HStack(spacing: 7) {
            Button { focused = true } label: { Image(systemName: "magnifyingglass") }
                .buttonStyle(.plain).foregroundStyle(.secondary).keyboardShortcut("f")
                .accessibilityLabel("搜索节点").help("搜索节点 (⌘F)")
            TextField("搜索节点、订阅或协议", text: $query)
                .textFieldStyle(.plain).focused($focused).onAppear { if autofocus { focused = true } }
            if !query.isEmpty {
                Button { query = "" } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.plain).foregroundStyle(.secondary).accessibilityLabel("清除搜索")
            }
        }.padding(.vertical, 8).padding(.horizontal, 10)
            .background(Color.primary.opacity(0.055), in: RoundedRectangle(cornerRadius: 9))
    }
}

private struct FeedCard: View {
    @EnvironmentObject var model: Model
    let feed: Feed
    let nodes: [RelayNode]
    @State private var limit = 10
    @State private var exitNode: RelayNode?

    private func update(remove: Bool) {
        let title = publicRouteLabel(feed.name)
        let body = remove
            ? "将移除本机保存的订阅及其节点。已创建的线路和应用绑定会保留。"
            : "将重新下载并替换这份订阅的节点列表。已创建的线路和应用绑定会保留。"
        guard model.confirm((remove ? "移除" : "刷新") + "「\(title)」？", body,
                            remove ? "移除订阅" : "刷新订阅", dangerous: remove) else { return }
        model.sync(["action": remove ? "unsubscribe" : "refresh", "id": feed.id],
                   remove ? "正在移除订阅…" : "正在刷新订阅…")
    }

    var body: some View {
        Surface {
            HStack(spacing: 12) {
                Image(systemName: feed.refreshable ? "dot.radiowaves.left.and.right" : "doc.text")
                    .font(.system(size: 18, weight: .medium)).foregroundStyle(teal)
                    .frame(width: 38, height: 38).background(teal.opacity(0.10), in: RoundedRectangle(cornerRadius: 10))
                VStack(alignment: .leading, spacing: 4) {
                    Text(publicRouteLabel(feed.name)).font(.headline).lineLimit(1)
                    let count = nodes.count == feed.nodes.count ? "\(nodes.count)" : "\(nodes.count) / \(feed.nodes.count)"
                    let date = Date(timeIntervalSince1970: TimeInterval(feed.updated))
                    Text("\(count) 个节点 · \(feed.refreshable ? "更新" : "本地导入")于 \(date.formatted(date: .abbreviated, time: .shortened))")
                        .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer(minLength: 2)
                if feed.refreshable {
                    Button("刷新…") { update(remove: false) }
                }
                Button("移除…", role: .destructive) { update(remove: true) }
            }.padding(16)
            if nodes.prefix(limit).contains(where: { $0.insecure }) {
                Text("跳过证书校验的节点不能直接用作出口，也不能用来自动切换中转。")
                    .font(.caption).foregroundStyle(.orange).frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 16).padding(.bottom, 12)
            }
            ForEach(nodes.prefix(limit)) { node in
                Divider().padding(.leading, 16)
                HStack(spacing: 8) {
                    RelayLabel(node: node)
                    Spacer(minLength: 4)
                    Button("用作中转…") {
                        model.preselectNode = node.id
                        model.section = .lanes
                        model.editing = true
                    }.accessibilityLabel("使用 \(publicRouteLabel(node.name)) 作为中转")
                    Button("用作出口…") { exitNode = node }
                        .disabled(node.insecure)
                        .help(node.insecure ? "请改选验证证书的节点" : "直接使用此节点，不经过家宽")
                        .accessibilityLabel("使用 \(publicRouteLabel(node.name)) 作为独立出口")
                }.padding(.horizontal, 16).padding(.vertical, 10)
            }
            if nodes.isEmpty {
                Divider()
                Text("这份订阅暂无可用节点").foregroundStyle(.secondary).padding()
            } else if nodes.count > limit {
                Divider()
                Button("再显示 \(min(20, nodes.count - limit)) 个节点") { limit += 20 }
                    .buttonStyle(.link).padding(12)
            }
        }.sheet(item: $exitNode) { node in
            NodeExitEditor(node: node).environmentObject(model)
        }
    }
}

private struct NodeExitEditor: View {
    @EnvironmentObject var model: Model
    @Environment(\.dismiss) private var dismiss
    let node: RelayNode
    @State private var name: String
    @State private var issue = ""

    init(node: RelayNode) {
        self.node = node
        let location = publicRouteLabel(node.name, fallback: "机场节点")
        let kind = publicRouteLabel(node.kind, fallback: "节点").uppercased()
        let suffix = " · " + String(kind.prefix(10))
        let budget = 24 - suffix.unicodeScalars.count
        var base = ""
        for character in location {
            guard base.unicodeScalars.count + character.unicodeScalars.count <= budget else { break }
            base.append(character)
        }
        let label = base.trimmingCharacters(in: .whitespaces)
        _name = State(initialValue: (label.isEmpty ? "机场节点" : label) + suffix)
    }

    private var title: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var validation: String? {
        guard !node.insecure else { return "请改选验证证书的节点。" }
        guard let data = model.data, data.feeds.contains(where: { feed in
            feed.nodes.contains { $0.id == node.id && !$0.insecure && $0.name == node.name && $0.kind == node.kind }
        }) else { return "节点已变化，请关闭窗口后重新选择。" }
        guard !title.isEmpty, title.unicodeScalars.count <= 24, publicRouteLabel(title, fallback: "") == title else {
            return "请输入 1 至 24 个字符的名称，勿包含链接或凭据。"
        }
        if data.routes.contains(where: { $0.name == title }) { return "已有同名线路，请修改名称。" }
        return nil
    }

    private func create() {
        guard validation == nil, model.busy == nil else { return }
        let spec = ["name": title, "exitNodeID": node.id]
        issue = ""
        model.sync(["action": "create", "spec": spec], "正在实测并核验节点的公网 IP…") { reply in
            if reply.ok {
                dismiss()
                model.section = .global
                model.report("已创建「\(title)」。如需使用，请在全局出口中选择这条线路。")
                if reply.data == nil { model.sync() }
            } else {
                issue = publicRouteLabel(reply.message, fallback: "核验失败，请检查节点或更换线路。")
            }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 15) {
            Text("添加节点出口").font(.title2).fontWeight(.bold)
            RelayLabel(node: node).padding(12).frame(maxWidth: .infinity, alignment: .leading)
                .background(teal.opacity(0.09), in: RoundedRectangle(cornerRadius: 10))
            VStack(alignment: .leading, spacing: 7) {
                Text("线路名称").font(.headline)
                TextField("1 至 24 个字符", text: $name).accessibilityLabel("线路名称")
                    .onChange(of: name) { _, _ in issue = "" }
            }
            Text("这条线路直接使用机场节点，不经过家宽。首次核验会锁定实测的公网 IP，之后若检测到 IP 变化，将阻断这条线路的连接。")
                .fixedSize(horizontal: false, vertical: true)
            Text("创建后不会自动开启或切换全局代理，也不会更改应用分流。")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if let busy = model.busy {
                HStack { ProgressView().controlSize(.small); Text(busy).font(.callout) }
            } else if let problem = validation ?? (issue.isEmpty ? nil : issue) {
                Text(problem).foregroundStyle(.orange).font(.callout).fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("核验并创建", action: create).keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent).tint(teal).disabled(validation != nil)
            }
        }.padding(24).frame(width: 488).textFieldStyle(.roundedBorder).controlSize(.large)
            .background(Color(nsColor: .windowBackgroundColor))
            .disabled(model.busy != nil).interactiveDismissDisabled(model.busy != nil)
    }
}

struct RelayNodePicker: View {
    let feeds: [Feed]
    @Binding var selection: String
    var placeholder = "搜索并选择订阅节点"
    @State private var showing = false
    @State private var query = ""

    private var selectedLabel: String {
        for feed in feeds {
            if let node = feed.nodes.first(where: { $0.id == selection }) {
                return publicRouteLabel(feed.name) + " · " + publicRouteLabel(node.name)
            }
        }
        return placeholder
    }
    private var results: [(feed: Feed, nodes: [RelayNode])] {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return feeds.compactMap { feed in
            let nodes = feed.nodes.filter { matches($0, feed: feed, query: term) }
            return nodes.isEmpty ? nil : (feed, nodes)
        }
    }

    var body: some View {
        Button {
            query = ""
            showing = true
        } label: {
            HStack {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                Text(selectedLabel).lineLimit(1).truncationMode(.middle)
                Spacer()
                Image(systemName: "chevron.up.chevron.down").font(.caption).foregroundStyle(.secondary)
            }
        }.disabled(feeds.allSatisfy { $0.nodes.isEmpty })
            .popover(isPresented: $showing, arrowEdge: .bottom) {
                VStack(spacing: 10) {
                    NodeSearch(query: $query, autofocus: true)
                    Divider()
                    let groups = results
                    if groups.isEmpty {
                        Text("没有匹配的节点").foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                    } else {
                        ScrollView {
                            LazyVStack(alignment: .leading, spacing: 4) {
                                ForEach(groups, id: \.feed.id) { group in
                                    Text(publicRouteLabel(group.feed.name)).font(.caption)
                                        .foregroundStyle(.secondary).lineLimit(1).padding(.top, 4)
                                    ForEach(group.nodes) { node in
                                        let chosen = node.id == selection
                                        Button {
                                            selection = node.id
                                            showing = false
                                        } label: {
                                            HStack {
                                                RelayLabel(node: node)
                                                Spacer()
                                                if chosen { Image(systemName: "checkmark").foregroundStyle(teal) }
                                            }.padding(8).contentShape(Rectangle())
                                                .background(chosen ? teal.opacity(0.10) : Color.clear,
                                                            in: RoundedRectangle(cornerRadius: 7))
                                        }.buttonStyle(.plain)
                                    }
                                }
                            }
                        }
                    }
                }.padding(14).frame(width: 425, height: 320).controlSize(.regular)
            }
    }
}

struct ImportSubscription: View {
    @EnvironmentObject var model: Model
    private enum Source: String, CaseIterable { case url = "HTTPS 链接", file = "本地文件", paste = "粘贴内容" }
    private static let maxBytes = 4 * 1024 * 1024
    @State private var source = Source.url
    @State private var name = ""
    @State private var url = ""
    @State private var text = ""
    @State private var issue = ""

    private func clear() {
        url = ""
        text = ""
        issue = ""
    }
    private func load(_ content: String) {
        clear()
        guard content.utf8.count <= Self.maxBytes else { issue = "订阅内容不能超过 4 MB。"; return }
        guard !content.contains("\0"), !content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            issue = "没有可用文本，请选择 UTF-8 格式的订阅内容。"
            return
        }
        text = content.hasPrefix("\u{FEFF}") ? String(content.dropFirst()) : content
    }
    private func chooseFile() {
        let panel = NSOpenPanel()
        let extensions = ["txt", "yaml", "yml", "json", "conf"]
        panel.allowedContentTypes = extensions.compactMap { UTType(filenameExtension: $0) }
        panel.title = "选择本地订阅文件"
        panel.prompt = "导入文件"
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        panel.resolvesAliases = false
        guard panel.runModal() == .OK, let file = panel.url else { return }
        clear()
        do {
            guard file.isFileURL, extensions.contains(file.pathExtension.lowercased()) else {
                issue = "请选择本地 TXT、YAML、YML、JSON 或 CONF 文件。"; return
            }
            let values = try file.resourceValues(forKeys: [.volumeIsLocalKey, .isRegularFileKey, .isAliasFileKey,
                                                          .isSymbolicLinkKey, .fileSizeKey, .isUbiquitousItemKey])
            guard values.volumeIsLocal == true, values.isRegularFile == true,
                  values.isAliasFile != true, values.isSymbolicLink != true, values.isUbiquitousItem != true else {
                issue = "请选择已保存在本机的普通文件，不支持网络文件或链接。"; return
            }
            guard let size = values.fileSize, size > 0, size <= Self.maxBytes else {
                issue = "文件不能为空，大小不能超过 4 MB。"; return
            }
            let handle = try FileHandle(forReadingFrom: file)
            defer { try? handle.close() }
            guard let data = try handle.read(upToCount: Self.maxBytes + 1), data.count == size,
                  let value = String(data: data, encoding: .utf8) else {
                issue = "读取失败，请检查文件内容和 UTF-8 编码。"; return
            }
            load(value)
        } catch {
            issue = "无法读取文件，请检查访问权限后重试。"
        }
    }
    private func submit() {
        let title = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !title.isEmpty, title.unicodeScalars.count <= 24, publicRouteLabel(title, fallback: "") == title else {
            issue = "请填写 1 至 24 个字符的公开名称，勿包含链接或凭据。"; return
        }
        let link = source == .url ? url.trimmingCharacters(in: .whitespacesAndNewlines) : ""
        if source == .url {
            guard link.unicodeScalars.count <= 8192, !link.contains(where: { $0.isWhitespace }),
                  let parts = URLComponents(string: link),
                  parts.scheme?.lowercased() == "https", parts.host?.isEmpty == false,
                  parts.user == nil, parts.password == nil, parts.fragment == nil else {
                issue = "请输入完整的 HTTPS 订阅链接，勿在地址中嵌入用户名或密码。"; return
            }
        } else if text.isEmpty {
            issue = "请先选择文件或粘贴订阅内容。"; return
        }
        let request: [String: Any] = ["action": "subscribe", "name": title,
                                      "url": link, "text": source == .url ? "" : text]
        issue = ""
        model.sync(request, "正在解析订阅并检查节点…") { result in
            if result.ok { clear(); model.importing = false }
            else { issue = publicRouteLabel(result.message, fallback: "导入失败，请检查订阅来源和格式。") }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("导入订阅").font(.title2).fontWeight(.bold)
                Spacer()
                Label("钥匙串保护", systemImage: "lock.shield.fill").font(.callout).foregroundStyle(teal)
            }
            TextField("订阅名称（最多 24 个字符）", text: $name).accessibilityLabel("订阅名称")
            Picker("导入方式", selection: $source) {
                ForEach(Source.allCases, id: \.self) { item in Text(item.rawValue).tag(item) }
            }.pickerStyle(.segmented).labelsHidden().onChange(of: source) { _, _ in clear() }
            if source == .url {
                SecureField("HTTPS 订阅链接", text: $url)
                    .privacySensitive().accessibilityLabel("HTTPS 订阅链接")
                Text("本机会直接向订阅服务商请求节点。订阅链接和节点参数加密保存在本机，密钥由 macOS 钥匙串保管。")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            } else {
                HStack {
                    if source == .file {
                        Button(text.isEmpty ? "选择文件…" : "重新选择…", action: chooseFile)
                            .keyboardShortcut("o", modifiers: .command)
                    } else {
                        Button("从剪贴板粘贴") { load(NSPasteboard.general.string(forType: .string) ?? "") }
                    }
                    if !text.isEmpty {
                        Label("已读取 \(ByteCountFormatter.string(fromByteCount: Int64(text.utf8.count), countStyle: .file))",
                              systemImage: "checkmark.circle.fill").font(.callout).foregroundStyle(teal)
                        Spacer()
                        Button("清除", action: clear).buttonStyle(.link)
                    }
                }
                Text("支持 Clash YAML、JSON 和 Base64 订阅，最大 4 MB。仅导入本次内容，更新时请重新导入。")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Divider()
            Text("导入只会添加可选节点，现有线路和应用分配保持不变。")
                .font(.callout).foregroundStyle(.secondary)
            if let busy = model.busy {
                HStack { ProgressView().controlSize(.small); Text(busy) }.font(.callout)
            } else if !issue.isEmpty {
                Text(issue).foregroundStyle(.orange).font(.callout).fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                Spacer()
                Button("取消") { clear(); model.importing = false }.keyboardShortcut(.cancelAction)
                Button("导入订阅", action: submit).keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent).tint(teal)
            }
        }.padding(24).frame(width: 508).textFieldStyle(.roundedBorder).controlSize(.large)
            .background(Color(nsColor: .windowBackgroundColor))
            .disabled(model.busy != nil).interactiveDismissDisabled(model.busy != nil)
            .onDisappear { clear() }
    }
}
