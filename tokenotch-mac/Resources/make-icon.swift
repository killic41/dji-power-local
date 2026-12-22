// Draws the app icon. Usage: swift Resources/make-icon.swift  (writes Resources/AppIcon.icns)
import AppKit

func rgb(_ h: UInt32, _ a: CGFloat = 1) -> NSColor {
    NSColor(srgbRed: CGFloat(h >> 16 & 0xFF) / 255, green: CGFloat(h >> 8 & 0xFF) / 255, blue: CGFloat(h & 0xFF) / 255, alpha: a)
}
/// Les ombres ne suivent pas l'échelle du dessin, d'où `k`.
func shadow(_ c: NSColor, _ x: CGFloat, _ y: CGFloat, _ blur: CGFloat, _ k: CGFloat) {
    let s = NSShadow(); s.shadowColor = c; s.shadowOffset = .init(width: x * k, height: -y * k); s.shadowBlurRadius = blur * k; s.set()
}
func saved(_ body: () -> Void) { NSGraphicsContext.saveGraphicsState(); body(); NSGraphicsContext.restoreGraphicsState() }
/// Jauge creusée, remplie en vert.
func gauge(_ y: CGFloat, _ value: CGFloat, _ k: CGFloat) {
    let r = NSRect(x: 220, y: y, width: 584, height: 128), rail = NSBezierPath(roundedRect: r, xRadius: 64, yRadius: 64)
    rgb(0x161A23).setFill(); rail.fill()
    // Ombre intérieure : l'extérieur du rail projette son ombre dedans.
    func inner(_ c: NSColor, _ x: CGFloat, _ y: CGFloat, _ blur: CGFloat) {
        saved { rail.addClip(); shadow(c, x, y, blur, k)
            let out = NSBezierPath(rect: r.insetBy(dx: -200, dy: -200)); out.append(rail); out.windingRule = .evenOdd
            rgb(0x2A2F3C).setFill(); out.fill() }
    }
    inner(rgb(0x020308, 0.95), 16, 20, 34); inner(NSColor(white: 1, alpha: 0.14), -10, -10, 20)
    let fill = NSBezierPath(roundedRect: .init(x: r.minX, y: y, width: r.width * value, height: r.height), xRadius: 64, yRadius: 64)
    NSGradient(starting: rgb(0x97D64A), ending: rgb(0x6FB02C))!.draw(in: fill, angle: -90)
}
func render(_ px: Int) -> Data {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8, samplesPerPixel: 4,
                               hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let t = NSAffineTransform(); t.scale(by: CGFloat(px) / 1024); t.concat()
    let tile = NSBezierPath(roundedRect: .init(x: 100, y: 100, width: 824, height: 824), xRadius: 186, yRadius: 186)
    let k = CGFloat(px) / 1024
    NSGradient(starting: rgb(0x343A49), ending: rgb(0x1F232D))!.draw(in: tile, angle: -45)
    let plate = NSBezierPath(roundedRect: .init(x: 160, y: 250, width: 704, height: 524), xRadius: 130, yRadius: 130)
    saved { tile.addClip()
        saved { shadow(NSColor(white: 1, alpha: 0.13), -16, -16, 34, k); rgb(0x2A2F3C).setFill(); plate.fill() }
        saved { shadow(rgb(0x020308, 0.95), 20, 24, 44, k); rgb(0x2A2F3C).setFill(); plate.fill() }
        NSGradient(starting: rgb(0x343A49), ending: rgb(0x1F232D))!.draw(in: plate, angle: -45) }
    gauge(552, 0.72, k); gauge(344, 0.4, k)
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])!
}
let here = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let set = FileManager.default.temporaryDirectory.appendingPathComponent("AppIcon-\(UUID().uuidString).iconset")
try FileManager.default.createDirectory(at: set, withIntermediateDirectories: true)
for s in [16, 32, 128, 256, 512] {
    try render(s).write(to: set.appendingPathComponent("icon_\(s)x\(s).png"))
    try render(s * 2).write(to: set.appendingPathComponent("icon_\(s)x\(s)@2x.png"))
}
let p = try Process.run(URL(fileURLWithPath: "/usr/bin/iconutil"),
                        arguments: ["-c", "icns", set.path, "-o", here.appendingPathComponent("AppIcon.icns").path])
p.waitUntilExit()
try? FileManager.default.removeItem(at: set)
exit(p.terminationStatus)
