import AppKit
let folder = URL(fileURLWithPath:CommandLine.arguments[1])
let heights = [16,32,128,256,512]
for h in heights {
    for scale in [1,2] {
        let width = h * scale
        let rep = NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:width,pixelsHigh:width,bitsPerSample:8,
            samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep:rep)
        let t = NSAffineTransform()
        t.scale(by:CGFloat(width)/1024)
        t.concat()
        let frame = NSRect(x:100,y:100,width:824,height:824)
        let path = NSBezierPath(roundedRect:frame,xRadius:195,yRadius:195)
        NSGraphicsContext.saveGraphicsState()
        let shadow = NSShadow()
        shadow.shadowColor = NSColor.black.withAlphaComponent(0.22)
        shadow.shadowBlurRadius = 36
        shadow.shadowOffset = NSSize(width:0,height:-22)
        shadow.set()
        NSColor.systemTeal.setFill()
        path.fill()
        NSGraphicsContext.restoreGraphicsState()
        let colors = [NSColor(srgbRed:0.2,green:0.86,blue:0.76,alpha:1),
            NSColor(srgbRed:0.02,green:0.55,blue:0.55,alpha:1),
            NSColor(srgbRed:0.01,green:0.27,blue:0.39,alpha:1)]
        NSGradient(colors:colors)?.draw(in:path,angle:-62)
        NSColor.white.withAlphaComponent(0.3).setStroke()
        path.lineWidth = 7
        path.stroke()
        func paint(_ p:NSBezierPath, _ alpha:CGFloat, _ weight:CGFloat) {
            NSColor.white.withAlphaComponent(alpha).setStroke()
            p.lineWidth = weight
            p.lineCapStyle = .round
            p.lineJoinStyle = .round
            p.stroke()
        }
        let p = NSBezierPath()
        p.move(to:NSPoint(x:322,y:319))
        p.line(to:NSPoint(x:322,y:710))
        paint(p,0.53,75)
        let q = NSBezierPath()
        q.move(to:NSPoint(x:322,y:312))
        q.curve(to:NSPoint(x:701,y:691),controlPoint1:NSPoint(x:322,y:570),controlPoint2:NSPoint(x:701,y:455))
        paint(q,1,79)
        let a = NSBezierPath()
        a.move(to:NSPoint(x:550,y:713))
        a.line(to:NSPoint(x:712,y:713))
        a.line(to:NSPoint(x:712,y:551))
        paint(a,1,79)
        for (x,y,r) in [(322,312,82),(322,713,56)] {
            NSColor.white.setFill()
            NSBezierPath(ovalIn:NSRect(x:x-r,y:y-r,width:r*2,height:r*2)).fill()
        }
        NSGraphicsContext.restoreGraphicsState()
        let file = "icon_\(h)x\(h)" + (scale == 2 ? "@2x":"") + ".png"
        try rep.representation(using:.png,properties:[:])!.write(to:folder.appendingPathComponent(file))
    }
}
