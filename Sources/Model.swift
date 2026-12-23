import SwiftUI
import AppKit
import ServiceManagement
import UniformTypeIdentifiers

let homePort = 17897
let frontPort = 17896
let teal = Color(nsColor:NSColor(name:"RouteTeal") { appearance in
    appearance.bestMatch(from:[.darkAqua,.aqua]) == .darkAqua
        ? NSColor(srgbRed:0.22,green:0.81,blue:0.73,alpha:1)
        : NSColor(srgbRed:0.01,green:0.45,blue:0.42,alpha:1)
})
let specialIDs = ["com.anthropic.claudefordesktop", "com.google.chrome"]
func family(_ port: Int) -> Int { port == frontPort ? homePort : port }

struct Lane: Decodable, Identifiable {
    let port: Int, name: String, ip: String, chain: String, online: Bool, checked: Int
    let nodeExit: Bool?
    var relayCount: Int?
    var activeRelay: Int?
    var interval: Int?
    var encrypted: Bool?
    var id: Int { port }
    var isHome: Bool { port == homePort }
    var relayStatus: String? {
        guard let count = relayCount, count > 1 else { return nil }
        let total = "\(count - 1) 个备用"
        guard online, let current = activeRelay, (0..<count).contains(current) else { return total }
        return total + (current == 0 ? " · 使用主中转" : " · 使用备用 \(current)")
    }
    var cadence: String {
        if let interval, interval > 0 {
            return "约每 \(interval) 秒复核" + (interval == 15 ? " · 失败后 5 秒重试" : "")
        }
        return isHome ? "已有线路 · 约每 5 分钟复查" : "独立守护 · 约每分钟复查"
    }
    var checkedLabel: String {
        guard checked > 0 else { return "尚无记录" }
        let date = Date(timeIntervalSince1970: TimeInterval(checked))
        return date.formatted(date: Calendar.current.isDateInToday(date) ? .omitted : .abbreviated, time: .standard)
    }
}
struct Bound: Decodable, Identifiable {
    let id: String, name: String, path: String, port: Int, entry: Int
    let running: Bool, active: Int, explicit: Bool, warning: String
    var specialized: Bool { specialIDs.contains(id.lowercased()) }
    var activity: String {
        if !warning.isEmpty { return "代理冲突" }
        if !running { return "未运行" }
        if active > 0 { return "已连接 · \(active) TCP" }
        if explicit { return "已指定代理" }
        return "运行中 · 透明分流"
    }
}
struct Feed: Decodable, Identifiable {
    let id: String, name: String, updated: Int, refreshable: Bool, nodes: [RelayNode]
}
struct RelayNode: Decodable, Identifiable {
    let id: String, name: String, kind: String, insecure: Bool
    var relayEligible: Bool?
}
struct Snapshot: Decodable {
    let fresh: Bool?
    var security: SecurityState?
    var isNewSetup: Bool { fresh == true }
    let feeds: [Feed], engineReady: Bool
    let routes: [Lane], apps: [Bound], bridge: Bool, extensionReady: Bool, front: Bool
    let globalProxy: GlobalProxyState
    let mcp: MCPState
    let systemProxy: Bool, tun: Bool?, corp: Bool, issue: String, time: Int
    func route(_ port: Int) -> Lane? { routes.first(where: { $0.port == family(port) }) }
    var bridgeOK: Bool { bridge && extensionReady && issue.isEmpty }
    func ready(_ app: Bound) -> Bool {
        bridgeOK && app.warning.isEmpty && route(app.port)?.online == true &&
            (app.entry != frontPort || front) && tun != true
    }
    var problems: Int { apps.filter { !ready($0) }.count }
    var healthy: Bool { engineReady && bridgeOK && problems == 0 && tun != true && !globalProblem }
    var headline: String {
        if !engineReady { return "独立内核需要检查" }
        if !bridgeOK { return "分流保护未就绪" }
        if tun == true { return "检测到虚拟网卡" }
        if globalProxy.needsRestore { return "系统代理待恢复" }
        if globalProblem { return "全局代理需要检查" }
        if problems > 0 { return "\(problems) 个应用需要检查" }
        return apps.isEmpty ? "尚未分配应用" : "分流保护已就绪"
    }
}
struct LaneTiming: Decodable {
    let port: Int, activeRelay: Int?, ms: Int, samples: [Int]

    func matches(_ lane: Lane?) -> Bool {
        guard let lane else { return false }
        return lane.online && port == lane.port && activeRelay == lane.activeRelay
    }
}

struct Reply: Decodable {
    let ok: Bool, message: String, data: Snapshot?
    var latency: LaneTiming?
}
enum SectionID: String, CaseIterable, Identifiable {
    case apps = "应用分流", global = "全局代理", lanes = "出口线路", subscriptions = "机场订阅", mcp = "MCP 接入", health = "保护状态"
    var id: String { rawValue }
    var icon: String { switch self {
        case .apps: return "square.grid.2x2"
        case .global: return "globe"
        case .lanes: return "point.3.connected.trianglepath.dotted"
        case .subscriptions: return "antenna.radiowaves.left.and.right"
        case .mcp: return "puzzlepiece.extension"
        case .health: return "shield.lefthalf.filled"
    } }
}

enum RPC {
    static func call(_ args: [String:Any]) -> Reply {
        let failure = Reply(ok:false, message:"未能读取本机服务，请核对 RouteBar 应用包和后台任务。", data:nil)
        guard let url = Bundle.main.resourceURL?.appendingPathComponent("Backend/control.py"),
              let input = try? JSONSerialization.data(withJSONObject: args), input.count < 30 * 1024 * 1024 else { return failure }
        let proc = Process(), stdin = Pipe(), stdout = Pipe()
        proc.executableURL = Bundle.main.resourceURL?.appendingPathComponent("Python/bin/python3")
        proc.arguments = ["-IB",url.path]
        proc.standardInput = stdin
        proc.standardOutput = stdout
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
            try stdin.fileHandleForWriting.write(contentsOf:input)
            try stdin.fileHandleForWriting.close()
            let out = stdout.fileHandleForReading.readDataToEndOfFile()
            proc.waitUntilExit()
            return try JSONDecoder().decode(Reply.self,from:out)
        } catch { return failure }
    }
}

@MainActor
final class Model: ObservableObject {
    @Published var data: Snapshot?
    @Published var section: SectionID = .apps
    @Published var busy: String?
    @Published var notice: String = ""
    @Published var failure = false
    @Published var editing = false
    @Published var importing = false
    @Published var preselectNode: String?
    @Published var login = SMAppService.mainApp.status == .enabled
    @Published var activeCheck: Int?
    @Published var measuring: Int?
    @Published var timings = [Int: (result: LaneTiming, date: Date)]()
    @Published var checked = [Int: (Date,Bool)]()
    var show: ((SectionID) -> Void)?
    var dismissPanel: (() -> Void)?
    var didChange: (() -> Void)?
    var refreshing = false
    let queue = DispatchQueue(label:"local.routebar.backend",qos:.userInitiated)
    func report(_ message: String, error: Bool = false) {
        failure = error
        notice = message
    }
    func sync(_ args: [String:Any] = ["action":"status"], _ title: String? = nil, done: ((Reply) -> Void)? = nil) {
        guard busy == nil else { return }
        if title == nil && refreshing { return }
        if let title { busy = title; notice = "" }
        else { refreshing = true }
        queue.async {
            let reply = RPC.call(args)
            DispatchQueue.main.async {
                if title == nil { self.refreshing = false } else { self.busy = nil }
                if let data = reply.data { self.data = data }
                else if title == nil { self.data = nil }
                if !self.timings.isEmpty {
                    self.timings = self.timings.filter { port, sample in
                        self.data?.tun == false && sample.result.matches(self.data?.route(port))
                            && Calendar.current.isDateInToday(sample.date)
                    }
                }
                if !reply.message.isEmpty { self.report(reply.message,error:!reply.ok) }
                self.didChange?()
                done?(reply)
            }
        }
    }
    func measure(_ lane: Lane) {
        guard busy == nil, lane.online, data?.tun == false else { return }
        let port = lane.port
        measuring = port
        timings[port] = nil
        sync(["action":"latency", "port":port], "正在测量「\(lane.name)」的 HTTPS 首字节延迟，共 3 次…") { r in
            self.measuring = nil
            guard r.ok else { return }
            guard let result = r.latency, result.samples.count == 3, r.data?.tun == false,
                  result.matches(r.data?.route(port)) else {
                self.report("测速时线路状态发生变化，请重新测量。", error:true)
                return
            }
            self.timings[port] = (result, .now)
        }
    }
    func verify(_ lane: Lane) {
        guard busy == nil else { return }
        activeCheck = lane.port
        sync(["action":"verify","port":lane.port],"正在核对 \(lane.name) 的实际公网 IP…") { r in
            self.activeCheck = nil
            self.checked[lane.port] = (.now,r.ok)
        }
    }
    func loginToggle(_ enable: Bool) {
        do {
            if enable { try SMAppService.mainApp.register() }
            else { try SMAppService.mainApp.unregister() }
            if SMAppService.mainApp.status == .requiresApproval {
                report("需要在系统设置的登录项中允许 RouteBar。",error:true)
                SMAppService.openSystemSettingsLoginItems()
            } else { report(enable ? "已设置登录时打开菜单栏。" : "已关闭菜单栏自启，线路后台继续运行。") }
        } catch { report("登录项未更改。请在系统设置中检查 RouteBar 的权限。",error:true) }
        login = SMAppService.mainApp.status == .enabled
    }
    func confirm(_ headline: String, _ body: String, _ action: String, dangerous: Bool = false) -> Bool {
        dismissPanel?()
        NSApp.activate(ignoringOtherApps:true)
        let alert = NSAlert()
        alert.messageText = headline
        alert.informativeText = body
        alert.alertStyle = dangerous ? .warning : .informational
        let yes = alert.addButton(withTitle:action)
        yes.hasDestructiveAction = dangerous
        alert.addButton(withTitle:"取消").keyEquivalent = "\u{1b}"
        if dangerous { yes.keyEquivalent = "" }
        return alert.runModal() == .alertFirstButtonReturn
    }
    func addApp() {
        guard let data else { return }
        dismissPanel?()
        NSApp.activate(ignoringOtherApps:true)
        let panel = NSOpenPanel()
        panel.directoryURL = URL(fileURLWithPath:"/Applications")
        panel.allowedContentTypes = [.applicationBundle]
        panel.title = "选择需要独立出口的应用"
        panel.message = "请选择“应用程序”中的原版应用。飞连和网络组件不能加入。"
        panel.prompt = "选择应用"
        guard panel.runModal() == .OK, let url = panel.url?.resolvingSymlinksInPath() else { return }
        if data.apps.contains(where: { $0.path == url.path }) {
            report("已添加该应用，可直接在列表中切换出口。"); return
        }
        let items = data.routes.filter(\.online)
        guard !items.isEmpty else { report("没有通过核验的线路，请先添加或检查出口。",error:true); return }
        let picker = NSPopUpButton(frame:.init(x:0,y:0,width:290,height:28),pullsDown:false)
        items.forEach { picker.addItem(withTitle:"\($0.name)   ·   \($0.ip)") }
        let a = NSAlert()
        a.messageText = "为 \(url.deletingPathExtension().lastPathComponent) 选择出口"
        a.informativeText = "仅显示已通过核验的线路。请先退出目标应用，以便新连接按新规则处理。"
        a.accessoryView = picker
        a.addButton(withTitle:"继续"); a.addButton(withTitle:"取消")
        guard a.runModal() == .alertFirstButtonReturn, items.indices.contains(picker.indexOfSelectedItem) else { return }
        change(nil,path:url.path,port:items[picker.indexOfSelectedItem].port)
    }
    func change(_ row: Bound?, path: String, port: Int) {
        if let row, family(row.port) == port { return }
        show?(.apps)
        if row?.running == true {
            report("请先在 \(row!.name) 保存工作，按 ⌘Q 完全退出后再切换。",error:true); return
        }
        let name = URL(fileURLWithPath:path).deletingPathExtension().lastPathComponent
        let destination = data?.route(port)?.name ?? "系统网络"
        var body = port == 0 ? "该应用将不再使用独立出口和断网保护。系统代理仍按原设置生效。" :
            "只调整此应用的 TCP 线路。未通过固定 IP 校验时，线路将拒绝连接。UDP 功能可能受限。"
        if port != 0 && port != homePort {
            body += "新线路会阻止已知的办公域名和内网目标。"
        }
        body += "\n\n更新共享规则时，其他已分流应用可能短暂停顿。本次操作不会修改系统代理、飞连或 DNS 配置。"
        if specialIDs.contains(row?.id.lowercased() ?? "") || ["Claude","Google Chrome"].contains(name) {
            body += "\n\n请从 RouteBar 打开。旧「美国家宽」专用图标固定走原出口，会覆盖新选择。"
        }
        guard confirm("\(name) → \(destination)",body,port == 0 ? "解除分流" : "核验并应用",dangerous:port == 0) else { return }
        sync(["action":"bind","path":path,"port":port,"previous":row?.port ?? 0],"正在检查线路、备份并更新规则…")
    }
    func remove(_ lane: Lane) {
        guard data?.globalProxy.uses(lane) != true else {
            report("这条线路正用于全局代理，请先切换全局出口或恢复原代理设置。",error:true)
            return
        }
        guard confirm("删除「\(lane.name)」？","将停止这条未使用的线路，并删除本机保存的线路参数和凭据。","删除线路",dangerous:true) else { return }
        sync(["action":"remove","port":lane.port],"正在移除线路…")
    }
    func launch(_ app: Bound) {
        sync(["action":"launch","port":app.port,"path":app.path,"id":app.id],"检查 \(app.name) 的启动条件…") { reply in
            guard reply.ok, let snap = reply.data, let r = snap.apps.first(where: { $0.id == app.id }), snap.ready(r) else {
                if reply.ok { self.report("线路状态已改变，请先核验。",error:true) }
                self.show?(.apps); return
            }
            let url = URL(fileURLWithPath:r.path)
            guard Bundle(url:url)?.bundleIdentifier == r.id else {
                self.report("找不到匹配的原版应用。",error:true); self.show?(.apps); return
            }
            if r.specialized && r.running && !r.explicit {
                self.report("当前未从这一入口启动，请先保存并按 ⌘Q 退出 \(r.name)。",error:true)
                self.show?(.apps); return
            }
            let cfg = NSWorkspace.OpenConfiguration()
            if r.specialized && !r.running {
                let proxy = "http://127.0.0.1:\(r.entry)"
                let claude = r.id.lowercased().contains("anthropic")
                let bypass = claude ? "localhost;*.localhost;127.0.0.0/8;[::1]" : "<local>;localhost;*.localhost;*.local;127.0.0.0/8;[::1]"
                cfg.arguments = ["--proxy-server="+proxy,"--disable-quic","--proxy-bypass-list="+bypass]
                if claude {
                    cfg.arguments += ["--dns-prefetch-disable"]
                    var env: [String:String] = [:]
                    for key in ["HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","NO_PROXY"] {
                        let value = key == "NO_PROXY" ? "localhost,127.0.0.1,::1,.localhost" : proxy
                        env[key] = value; env[key.lowercased()] = value
                    }
                    cfg.environment = env
                }
            }
            self.dismissPanel?()
            NSWorkspace.shared.openApplication(at:url,configuration:cfg) { _,error in
                DispatchQueue.main.async {
                    if error != nil { self.report("启动失败，请检查应用是否仍安装在原路径。",error:true); self.show?(.apps) }
                    DispatchQueue.main.asyncAfter(deadline:.now()+2) { self.sync() }
                }
            }
        }
    }
}
