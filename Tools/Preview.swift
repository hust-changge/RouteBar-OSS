#if PREVIEW
import AppKit
import SwiftUI

extension Delegate {
    func preview() {
        // A preview must never copy the current user's routes or subscription names.
        let now = Int(Date().timeIntervalSince1970)
        let lane = Lane(port:17900, name:"示例家宽", ip:"203.0.*.*",
                        chain:"示例中转 · ANYTLS → SOCKS5", online:true, checked:now, nodeExit:false)
        let feed = Feed(id:"demo", name:"示例订阅", updated:now, refreshable:false, nodes:[
            RelayNode(id:"relay", name:"示例中转", kind:"anytls", insecure:false)])
        let app = Bound(id:"com.example.demo", name:"示例应用", path:"/Applications/Example.app",
                        port:lane.port, entry:lane.port, running:false, active:0, explicit:false, warning:"")
        model.login = false
        model.timings[lane.port] = (LaneTiming(port:lane.port, activeRelay:nil, ms:321,
                                                samples:[321, 349, 306]), .now)
        model.data = Snapshot(fresh:true, feeds:[feed], engineReady:true, routes:[lane], apps:[app],
                              bridge:true, extensionReady:true, front:false,
                              globalProxy:GlobalProxyState(enabled:false, owned:false, port:lane.port,
                                                           available:true, note:""),
                              mcp:MCPState(enabled:false, mode:"read", clients:[]),
                              systemProxy:false, tun:false, corp:false, issue:"", time:now)
        let base = Bundle.main.bundleURL.deletingLastPathComponent().appendingPathComponent("preview")
        try! FileManager.default.createDirectory(at:base, withIntermediateDirectories:true)
        func capture<C:View>(_ view:C, name:String, size:NSSize?, dark:Bool=false) {
            let hosting = NSHostingView(rootView:view.environmentObject(model))
            let w = NSWindow(contentRect:NSRect(x:0,y:0,width:840,height:595),styleMask:[.borderless],backing:.buffered,defer:false)
            w.backgroundColor = .windowBackgroundColor
            w.appearance = NSAppearance(named:dark ? .darkAqua : .aqua)
            w.contentView = hosting
            let dims = size ?? hosting.fittingSize
            w.setContentSize(dims)
            hosting.frame = NSRect(origin:.zero,size:dims)
            hosting.layoutSubtreeIfNeeded()
            w.displayIfNeeded()
            let bounds = hosting.bounds
            guard let bmp = hosting.bitmapImageRepForCachingDisplay(in:bounds) else { exit(3) }
            hosting.cacheDisplay(in:bounds,to:bmp)
            try! bmp.representation(using:.png,properties:[:])!.write(to:base.appendingPathComponent(name+".png"))
            print(name,Int(bounds.width),Int(bounds.height))
        }
        capture(Manager(),name:"apps",size:NSSize(width:840,height:595))
        model.section = .global
        capture(Manager(),name:"global",size:NSSize(width:840,height:595))
        model.section = .lanes
        capture(Manager(),name:"lanes",size:NSSize(width:840,height:595))
        model.section = .subscriptions
        capture(Manager(),name:"subscriptions",size:NSSize(width:840,height:595))
        capture(ImportSubscription(),name:"import",size:nil)
        model.section = .mcp
        capture(Manager(),name:"mcp",size:NSSize(width:840,height:595))
        capture(Manager(),name:"mcp-dark",size:NSSize(width:800,height:562),dark:true)
        model.section = .health
        capture(Manager(),name:"health",size:NSSize(width:840,height:595),dark:true)
        capture(PopoverView(),name:"menu",size:nil)
        capture(LaneEditor(),name:"form",size:nil)
        model.preselectNode = feed.nodes.first?.id
        capture(LaneEditor(),name:"selected",size:nil)
        exit(0)
    }
}
#endif
