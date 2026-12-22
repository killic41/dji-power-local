import AppKit
import Combine
import SwiftUI
import ServiceManagement

final class NotchPanel: NSPanel {
    var onEscape: () -> Void = {}
    override var canBecomeKey: Bool { true }
    override func constrainFrameRect(_ r: NSRect, to screen: NSScreen?) -> NSRect { r } // may cover the menu bar
    override func cancelOperation(_ sender: Any?) { onEscape() }
}

@MainActor final class AppDelegate: NSObject, NSApplicationDelegate {
    let manager = AccountManager(), state = PanelState()
    var store: UsageStore { manager.selected }
    var item: NSStatusItem!
    var panel: NotchPanel!
    var bag = Set<AnyCancellable>()
    var monitor: Any?
    var appearance: NSKeyValueObservation?
    var drawn = ""
    var lastWeekly: String?
    var angle: CGFloat = 0
    var spin: Timer?

    func applicationDidFinishLaunching(_ n: Notification) {
        // Two copies, such as one from Homebrew and one built here, would show two icons.
        let me = NSRunningApplication.current
        if let id = Bundle.main.bundleIdentifier,
           NSRunningApplication.runningApplications(withBundleIdentifier: id).contains(where: { $0 != me && !$0.isTerminated }) {
            return NSApp.terminate(nil)
        }
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.autosaveName = "Tokenotch"
        item.button?.target = self
        item.button?.action = #selector(toggle)
        appearance = item.button?.observe(\.effectiveAppearance) { [weak self] _, _ in
            DispatchQueue.main.async { MainActor.assumeIsolated { self?.draw() } } }

        panel = NotchPanel(contentRect: .init(origin: .zero, size: PanelLayout.window),
                           styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.isOpaque = false; panel.backgroundColor = .clear; panel.hasShadow = false
        panel.level = .init(NSWindow.Level.mainMenu.rawValue + 3)
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        panel.hidesOnDeactivate = false
        panel.isReleasedWhenClosed = false
        panel.onEscape = { [weak self] in self?.close() }
        let host = NSHostingView(rootView: NotchView(manager: manager, state: state))
        host.sizingOptions = []; host.safeAreaRegions = []
        panel.contentView = host

        manager.objectWillChange.merge(with: NotificationCenter.default.publisher(for: UserDefaults.didChangeNotification).map { _ in }.eraseToAnyPublisher())
            .debounce(for: .milliseconds(50), scheduler: RunLoop.main)
            .sink { [weak self] in self?.draw() }.store(in: &bag)
        manager.start(); draw()

        NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.close() } } // its position belongs to the old layout

        // macOS runs a just-downloaded app from a temporary path; wait until it is in Applications.
        if !UserDefaults.standard.bool(forKey: "didSetLogin"), !Bundle.main.bundlePath.contains("/AppTranslocation/") {
            do { try SMAppService.mainApp.register(); UserDefaults.standard.set(true, forKey: "didSetLogin") }
            catch { NSLog("Open at login failed: \(error)") }
        }
        runDevTools()
    }

    func applicationWillTerminate(_ n: Notification) { manager.cancelSignIn() }

    func draw() {
        guard let button = item?.button else { return }
        let useSession = UserDefaults.standard.string(forKey: "secondBar") == "session"
        let known = store.weekly != nil
        let second = useSession ? store.session?.percent : known ? store.month.percent() : nil
        let rows: [(String, Double?)] = [("S", store.weekly?.percent), (useSession ? "5h" : "M", second)]
        let (warning, critical, icon) = (store.warning, store.critical, sparkImage)
        var ink = NSColor.white
        let isDark = button.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua, .vibrantLight, .vibrantDark]).map { $0 == .darkAqua || $0 == .vibrantDark } ?? true
        let theme = isDark ? Relief.dark : .light
        button.effectiveAppearance.performAsCurrentDrawingAppearance {
            ink = NSColor.labelColor.usingColorSpace(.sRGB) ?? .white }

        // Setting the image re-fires the appearance observer, so only draw real changes.
        let turn = angle
        let key = "\(manager.stores.count) \(store.identity) \(turn) \(rows) \(warning) \(critical) \(ink)"
        guard key != drawn else { return }
        drawn = key
        // Turn the spark when this account's weekly number changes.
        let now = "\(store.id) \(Int((store.weekly?.percent ?? 0).rounded()))"
        if let last = lastWeekly, last != now { spinIcon() }
        lastWeekly = now

        let img = NSImage(size: .init(width: 108, height: 22), flipped: false) { _ in
            if let icon {
                let r = NSRect(x: 0, y: 2, width: 18, height: 18)
                NSGraphicsContext.saveGraphicsState()
                let t = NSAffineTransform()
                t.translateX(by: r.midX, yBy: r.midY); t.rotate(byDegrees: -turn); t.translateX(by: -r.midX, yBy: -r.midY)
                t.concat()
                icon.draw(in: r)
                NSGraphicsContext.restoreGraphicsState()
                ink.set(); NSRect(x: 0, y: 0, width: 20, height: 22).fill(using: .sourceAtop)
            }
            for (i, row) in rows.enumerated() {
                let y: CGFloat = i == 0 ? 12 : 1
                let attrs: [NSAttributedString.Key: Any] = [
                    .font: NSFont.monospacedDigitSystemFont(ofSize: 9, weight: .semibold), .foregroundColor: ink]
                NSAttributedString(string: row.0, attributes: attrs).draw(at: .init(x: 22, y: y - 1))
                let track = NSRect(x: 34, y: y + 2, width: 40, height: 5)
                ink.withAlphaComponent(0.25).setFill()
                NSBezierPath(roundedRect: track, xRadius: 2.5, yRadius: 2.5).fill()
                if let p = row.1, p > 0 {
                    (NSColor(p >= critical ? theme.alert : p >= warning ? theme.sand : theme.green)).setFill()
                    let fill = NSRect(x: 34, y: y + 2, width: max(5, 40 * min(p, 100) / 100), height: 5)
                    NSBezierPath(roundedRect: fill, xRadius: 2.5, yRadius: 2.5).fill()
                }
                let t = NSAttributedString(string: row.1.map { "\(Int($0.rounded())) %" } ?? "–", attributes: attrs)
                t.draw(at: .init(x: (108 - t.size().width).rounded(.down), y: y - 1))
            }
            return true
        }
        button.image = img
        func spoken(_ p: Double?) -> String { p.map { "\(Int($0.rounded())) %" } ?? "inconnu" }
        let label = "Consommation Claude : semaine \(spoken(rows[0].1)), \(useSession ? "session" : "mois (estimé)") \(spoken(second))"
            + (manager.stores.count > 1 ? " (\(store.account.email))" : "")
        button.setAccessibilityLabel(label)
        button.toolTip = label
    }

    /// One turn of the menu bar spark, when opened or when the numbers change.
    func spinIcon() {
        guard spin == nil, !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else { return }
        let start = Date()
        spin = .scheduledTimer(withTimeInterval: 1 / 30, repeats: true) { [weak self] timer in
            MainActor.assumeIsolated {
                guard let self else { return }
                let p = min(1, Date().timeIntervalSince(start) / 0.9)
                self.angle = p >= 1 ? 0 : 360 * p * p * (3 - 2 * p)
                if p >= 1 { timer.invalidate(); self.spin = nil }
                self.draw()
            }
        }
    }

    @objc func toggle() { state.open ? close() : open() }

    func open() {
        let mouse = NSEvent.mouseLocation
        let icon = item.button?.window?.frame ?? .zero
        func menuBar(_ s: NSScreen) -> CGFloat {
            // With an auto-hidden menu bar visibleFrame fills the screen, so also use the icon and notch heights.
            max(NSStatusBar.system.thickness, s.frame.maxY - s.visibleFrame.maxY, icon.height, s.safeAreaInsets.top)
        }
        // Use the clicked display; when opened by keyboard or VoiceOver, use the one holding the icon.
        let clicked = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) && mouse.y >= $0.frame.maxY - menuBar($0) }
        guard let screen = clicked ?? NSScreen.screens.first(where: { $0.frame.intersects(icon) }) ?? NSScreen.main else { return }
        let anchor = screen.frame.intersects(icon) ? icon.midX : clicked != nil ? mouse.x : screen.frame.maxX
        state.notch = .init(width: max(60, icon.width), height: 0)
        panel.setFrame(PanelLayout.frame(screen: screen.frame, menuBar: menuBar(screen), anchorX: anchor), display: true)
        panel.makeKeyAndOrderFront(nil)
        DispatchQueue.main.async { self.state.open = true }
        manager.refresh(.opened)
        spinIcon()
        monitor = monitor ?? NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self else { return }
                // The menu bar button toggles by itself.
                if let f = self.item.button?.window?.frame, f.contains(NSEvent.mouseLocation) { return }
                self.close()
            }
        }
    }

    func close() {
        state.open = false
        if let m = monitor { NSEvent.removeMonitor(m); monitor = nil }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { if !self.state.open { self.panel.orderOut(nil) } }
    }
}
