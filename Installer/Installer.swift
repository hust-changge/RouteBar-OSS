import AppKit
import SwiftUI

struct Report: Decodable {
    let mode: String
    let message: String
    static func run(_ action: String) -> Report {
        let failure = Report(mode: "error", message: "无法运行安装程序。请核对镜像校验值，重新挂载并再试。")
        let contents = Bundle.main.bundleURL.appendingPathComponent("Contents")
        let task = Process(), out = Pipe()
        task.executableURL = contents.appendingPathComponent("Helpers/RouteBar.app/Contents/Resources/Python/bin/python3")
        task.arguments = ["-IBu", contents.appendingPathComponent("Resources/setup_mac.py").path, action]
        task.standardOutput = out
        task.standardInput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        do {
            try task.run()
            let json = out.fileHandleForReading.readDataToEndOfFile()
            task.waitUntilExit()
            return try JSONDecoder().decode(Report.self, from: json)
        } catch { return failure }
    }
}

@MainActor final class SetupModel: ObservableObject {
    @Published var state = Report(mode: "check", message: "")
    @Published var busy = false
    var done: Bool { state.mode == "done" }
    var button: String {
        switch state.mode {
        case "new": return "一键安装"
        case "upgrade": return "仅更新应用"
        case "resume": return "继续设置"
        case "installed", "done": return "打开 RouteBar"
        case "error": return "重新检查"
        default: return "正在检查…"
        }
    }
    func act() {
        guard !busy else { return }
        let action = state.mode == "error" ? "check" : state.mode
        if action == "done" || action == "installed" { launch(); return }
        busy = true
        DispatchQueue.global(qos: .userInitiated).async {
            let result = Report.run(action)
            DispatchQueue.main.async {
                self.state = result
                self.busy = false
                if self.done { self.launch() }
            }
        }
    }
    func launch() {
        let dest = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Applications/RouteBar.app")
        let options = NSWorkspace.OpenConfiguration()
        options.arguments = ["--manage"]
        NSWorkspace.shared.openApplication(at: dest, configuration: options) { _, err in
            DispatchQueue.main.async {
                if err == nil { NSApp.terminate(nil) }
                else { self.state = Report(mode:"error",message:"文件已就位。请从个人「应用程序」文件夹打开 RouteBar。") }
            }
        }
    }
}

struct InstallerView: View {
    @ObservedObject var model: SetupModel
    var mode: String { model.state.mode }

    func row(_ icon: String, _ title: String, _ detail: String) -> some View {
        HStack(alignment:.top, spacing:14) {
            Image(systemName: icon).font(.system(size:18,weight:.medium))
                .foregroundStyle(Color.teal).frame(width:26,height:23)
            VStack(alignment:.leading,spacing:4) {
                Text(title).fontWeight(.semibold)
                Text(detail).font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal:false,vertical:true)
            }
            Spacer(minLength:0)
        }
    }

    var body: some View {
        VStack(alignment:.leading,spacing:18) {
            HStack(spacing:14) {
                Image(nsImage:NSApp.applicationIconImage).resizable().frame(width:72,height:72)
                VStack(alignment:.leading,spacing:5) {
                    Text(mode == "upgrade" ? "更新 RouteBar" : "RouteBar").font(.system(size:25,weight:.bold))
                    Text("版本 2.4.0   ·   Apple 芯片   ·   仅当前用户").foregroundStyle(.secondary)
                }
            }
            if mode == "error" {
                row("exclamationmark.triangle","需要检查",model.state.message)
            } else if ["installed","done","upgrade"].contains(mode) {
                row("checkmark.shield","检测到已有安装","保留现有应用分流、订阅、MCP 权限和后台任务。")
                if mode == "upgrade" {
                    row("square.and.arrow.down","备份并更新菜单栏应用","请先退出旧版 RouteBar。安装器不会重装 ProxyBridge 或重启代理服务。")
                }
            } else if mode == "resume" {
                row("arrow.clockwise","继续完成上次安装","已检测到初始配置。继续登记后台服务，保留已有文件。")
            } else {
                row("menubar.rectangle","安装到个人应用程序文件夹","内含 Mihomo 和 Python 运行环境，无需另装 Clash。")
                row("network","配置 ProxyBridge 和登录服务","缺少 ProxyBridge 时会请求管理员授权。请按 macOS 提示允许网络扩展和网络配置。")
                row("shield","从空白配置开始","安装后添加自己的出口。系统代理、DNS 和虚拟网卡保持原样。")
            }
            Divider()
            HStack {
                if model.busy {
                    ProgressView().controlSize(.small)
                    Text(mode == "check" ? "正在检查安装环境…" : "正在处理，请留意系统授权提示…")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Button("退出") { NSApp.terminate(nil) }.keyboardShortcut(.cancelAction)
                Button(model.button) { model.act() }.keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
            }.disabled(model.busy)
        }.padding(26).frame(width:512)
    }
}

@main @MainActor final class Installer: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let model = SetupModel()
    var window: NSWindow?
    static func main() {
        if CommandLine.arguments.contains("--check") {
            let result = Report.run("check")
            print(result.mode)
            if result.mode == "error" { print(result.message); exit(1) }
            return
        }
        let app = NSApplication.shared
        let delegate = Installer()
        app.setActivationPolicy(.regular)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
    func applicationDidFinishLaunching(_ notification: Notification) {
        let content = NSHostingController(rootView: InstallerView(model:model))
        let w = NSWindow(contentViewController:content)
        w.styleMask = [.titled,.closable]
        w.title = "RouteBar 安装器"
        w.titlebarAppearsTransparent = true
        w.titleVisibility = .hidden
        w.isReleasedWhenClosed = false
        w.delegate = self
        w.center()
        w.makeKeyAndOrderFront(nil)
        window = w
        NSApp.activate(ignoringOtherApps:true)
        model.act()
    }
    func windowShouldClose(_ sender: NSWindow) -> Bool { !model.busy }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        model.busy ? .terminateCancel : .terminateNow
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
