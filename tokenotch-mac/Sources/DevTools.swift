import AppKit
import ServiceManagement

/// Launch options for development: `--open`, and `--snapshot <folder>`, which saves images of the app's own views.
extension AppDelegate {
    func runDevTools() {
        // Sans ces options, l'app suit l'apparence du Mac.
        if CommandLine.arguments.contains("--dark") { NSApp.appearance = NSAppearance(named: .darkAqua) }
        if CommandLine.arguments.contains("--light") { NSApp.appearance = NSAppearance(named: .aqua) }
        if CommandLine.arguments.contains("--open") {
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { self.open() } }
        // Developer aid: write this app's own views to PNG files.
        if let i = CommandLine.arguments.firstIndex(of: "--snapshot"), CommandLine.arguments.count > i + 1 {
            let dir = URL(fileURLWithPath: CommandLine.arguments[i + 1])
            DispatchQueue.main.asyncAfter(deadline: .now() + 3) { if !self.state.open { self.open() } }
            DispatchQueue.main.asyncAfter(deadline: .now() + 4.5) {
                self.snapshot(self.panel.contentView!, dir.appendingPathComponent("panel.png"))
                self.snapshot(self.item.button!, dir.appendingPathComponent("menubar.png"))
                // Click the menu bar button twice and report what the panel does.
                var log = "login=\(SMAppService.mainApp.status == .enabled) icon=\(self.item.button!.window!.frame) frame=\(self.panel.frame) screens=\(NSScreen.screens.map { ($0.frame, $0.safeAreaInsets.top) })\n"
                for i in 0..<2 {
                    DispatchQueue.main.asyncAfter(deadline: .now() + Double(i)) {
                        log += "before \(i + 1): open=\(self.state.open)\n"; self.item.button?.performClick(nil)
                        log += "after \(i + 1): open=\(self.state.open)\n" }
                    DispatchQueue.main.asyncAfter(deadline: .now() + Double(i) + 0.9) {
                        log += "click \(i + 1): open=\(self.state.open) visible=\(self.panel.isVisible)\n"
                        try? log.write(to: dir.appendingPathComponent("check.txt"), atomically: true, encoding: .utf8)
                    }
                }
            }
        }
    }

    func snapshot(_ v: NSView, _ url: URL) {
        // Always render at 2x so the image is sharp whatever display is attached.
        guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(v.bounds.width * 2), pixelsHigh: Int(v.bounds.height * 2),
                                         bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                         colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return }
        rep.size = v.bounds.size
        v.cacheDisplay(in: v.bounds, to: rep)
        try? rep.representation(using: .png, properties: [:])?.write(to: url)
    }
}
