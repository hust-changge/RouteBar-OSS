import AppKit
import ServiceManagement
import SwiftUI

@main
struct RouteBar {
    @MainActor static func main() {
        if CommandLine.arguments.contains("--check") {
            let r = RPC.call(["action":"status"])
            guard let d = r.data, r.ok else { print("status unavailable"); exit(2) }
            print("apps=\(d.apps.count) routes=\(d.routes.count) feeds=\(d.feeds.count) nodes=\(d.feeds.reduce(0) { $0 + $1.nodes.count }) global=\(d.globalProxy.enabled) owned=\(d.globalProxy.owned) mcp=\(d.mcp.summary) mcp_clients=\(d.mcp.configured) independent=\(d.engineReady) ready=\(d.healthy) extension=\(d.extensionReady) bridge=\(d.bridge) corp=\(d.corp)")
            exit(d.healthy ? 0 : 1)
        }
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let delegate = Delegate()
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}

@MainActor
final class Delegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let model = Model()
    var item: NSStatusItem!
    let popup = NSPopover()
    var window: NSWindow?
    var timer: Timer?
    var terminationPending = false
    func applicationDidFinishLaunching(_ notification: Notification) {
        #if PREVIEW
        preview()
        #else
        configureMenu()
        item = NSStatusBar.system.statusItem(withLength:NSStatusItem.variableLength)
        item.autosaveName = "RouteBarStatus"
        item.button?.target = self
        item.button?.action = #selector(toggle)
        item.button?.setAccessibilityLabel("RouteBar 应用出口管理")
        popup.behavior = .transient
        popup.contentViewController = NSHostingController(rootView:PopoverView().environmentObject(model))
        model.dismissPanel = { [weak self] in self?.popup.performClose(nil) }
        model.show = { [weak self] page in self?.showWindow(page) }
        model.didChange = { [weak self] in self?.updateButton() }
        updateButton()
        model.sync()
        timer = Timer.scheduledTimer(withTimeInterval:12,repeats:true) { [weak self] _ in
            DispatchQueue.main.async { self?.model.sync() }
        }
        NSWorkspace.shared.notificationCenter.addObserver(self,selector:#selector(refresh),name:NSWorkspace.didWakeNotification,object:nil)
        let openMCP = CommandLine.arguments.contains("--mcp-settings")
        if openMCP || !UserDefaults.standard.bool(forKey:"openedOnce") || CommandLine.arguments.contains("--manage") {
            showWindow(openMCP ? .mcp : .apps)
            UserDefaults.standard.set(true,forKey:"openedOnce")
        }
        #endif
    }
    func configureMenu() {
        let main = NSMenu()
        let application = NSMenuItem()
        let appActions = NSMenu()
        appActions.addItem(withTitle:"退出 RouteBar",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        application.submenu = appActions
        main.addItem(application)
        let edit = NSMenuItem()
        let commands = NSMenu(title:"编辑")
        for (title,selector,key) in [("撤销","undo:","z"), ("重做","redo:","Z"), ("剪切","cut:","x"),
                                     ("复制","copy:","c"), ("粘贴","paste:","v"), ("全选","selectAll:","a")] {
            commands.addItem(withTitle:title,action:NSSelectorFromString(selector),keyEquivalent:key)
        }
        edit.submenu = commands
        main.addItem(edit)
        NSApp.mainMenu = main
    }
    func updateButton() {
        let warning = model.data?.healthy == false || (model.data == nil && model.failure)
        let icon = warning ? "exclamationmark.shield" : "arrow.triangle.branch"
        let image = NSImage(systemSymbolName:icon, accessibilityDescription:"RouteBar")
            ?? NSImage(systemSymbolName:"shield",accessibilityDescription:"RouteBar")
        image?.isTemplate = true
        item.button?.image = image
        item.button?.toolTip = "RouteBar · " + (model.data?.headline ?? "检查分流状态")
        if terminationPending && model.busy == nil { NSApp.reply(toApplicationShouldTerminate:true) }
    }
    @objc func refresh() { model.sync() }
    @objc func toggle() {
        if popup.isShown { popup.performClose(nil); return }
        if model.importing { showWindow(.subscriptions); return }
        if model.editing { showWindow(.lanes); return }
        guard let button = item.button else { return }
        model.sync()
        NSApp.activate(ignoringOtherApps:true)
        popup.show(relativeTo:button.bounds,of:button,preferredEdge:.minY)
        popup.contentViewController?.view.window?.makeKey()
    }
    func showWindow(_ page: SectionID) {
        popup.performClose(nil)
        model.section = page
        if window == nil {
            let host = NSHostingController(rootView:Manager().environmentObject(model))
            let w = NSWindow(contentViewController:host)
            w.title = "RouteBar"
            w.styleMask = [.titled,.closable,.miniaturizable,.resizable]
            w.titlebarAppearsTransparent = true
            w.titleVisibility = .hidden
            w.isReleasedWhenClosed = false
            w.setContentSize(NSSize(width:840,height:595))
            w.contentMinSize = NSSize(width:800,height:562)
            w.center()
            w.setFrameAutosaveName("RouteBarMain")
            w.delegate = self
            window = w
        }
        NSApp.activate(ignoringOtherApps:true)
        window?.makeKeyAndOrderFront(nil)
    }
    func applicationDidBecomeActive(_ notification: Notification) {
        model.login = SMAppService.mainApp.status == .enabled
    }
    func windowShouldClose(_ sender:NSWindow) -> Bool { model.busy == nil }
    func applicationShouldHandleReopen(_ sender:NSApplication, hasVisibleWindows flag:Bool) -> Bool {
        showWindow(model.section)
        return true
    }
    func applicationShouldTerminate(_ sender:NSApplication) -> NSApplication.TerminateReply {
        if model.busy != nil { terminationPending = true; return .terminateLater }
        return .terminateNow
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication) -> Bool { false }
}
