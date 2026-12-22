import AppKit
import Darwin
import Combine

/// The accounts shown in the app. The first is Claude Code's own login; each added one
/// has its own Claude Code config folder, so signing in never disturbs the others.
@MainActor final class AccountManager: ObservableObject {
    struct SignIn { var url: URL?; var target: UsageStore; var isNew: Bool }

    @Published private(set) var stores: [UsageStore] = []
    @Published private(set) var selected: UsageStore
    @Published private(set) var signIn: SignIn?
    @Published private(set) var notice: String?
    @Published private(set) var cliMissing = false

    private let defaults: UserDefaults
    private let root: URL
    private var links: [String: AnyCancellable] = [:]
    private var timers: [Timer] = []
    private var watcher: DispatchSourceFileSystemObject?
    private var liveChanged: Date?
    private var samples: [LiveSample] = []
    private let liveSetup = LiveSetup()
    @Published private(set) var liveOn = false
    private var process: Process?
    private var lastLocate = Date.distantPast
    private var input: Pipe?

    nonisolated static let supportDir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("Tokenotch/accounts")

    init(defaults: UserDefaults = .standard, root: URL = AccountManager.supportDir, primaryConfig: URL? = nil) {
        self.defaults = defaults
        self.root = root
        let primary = UsageStore(id: "default", dir: nil, defaults: defaults, config: primaryConfig)
        selected = primary
        add(primary)
        for id in defaults.stringArray(forKey: "accounts") ?? [] where UUID(uuidString: id) != nil {
            let dir = root.appendingPathComponent(id)
            if FileManager.default.fileExists(atPath: dir.path) { add(UsageStore(id: id, dir: dir, defaults: defaults)) }
        }
        if let id = defaults.string(forKey: "selected"), let s = stores.first(where: { $0.id == id }) { selected = s }
    }

    func start() {
        liveSetup.repair(); checkLive()
        stores.forEach { $0.tick() }
        ClaudeCLI.locate { self.cliMissing = ClaudeCLI.path == nil; self.removeLeftovers(); self.stores.forEach { $0.refresh(.opened) } }
        // Cheap modification check: shows Claude Code's own updates within 2 seconds.
        timers.append(.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.stores.forEach { $0.tick() }; self?.readLive() } })
        watchLive()
        // The account on show syncs every 5 minutes, the others every 15.
        timers.append(.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self else { return }
                if ClaudeCLI.path == nil { self.locateAgain() }
                for s in self.stores { s.refresh(.scheduled(every: s === self.selected && !s.isLive ? 300 : 900)) }
            } })
        timers.forEach { $0.tolerance = $0.timeInterval / 5 } // lets macOS group wake-ups to save battery
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.stores.forEach { $0.refresh(.opened) } } }
    }

    /// Reacts the moment Claude Code's status line leaves a new sample.
    private func watchLive() {
        try? FileManager.default.createDirectory(at: LiveFeed.folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let fd = open(LiveFeed.folder.path, O_EVTONLY)
        guard fd >= 0 else { return }
        let w = DispatchSource.makeFileSystemObjectSource(fileDescriptor: fd, eventMask: .write, queue: .main)
        w.setEventHandler { [weak self] in MainActor.assumeIsolated { self?.readLive() } }
        w.setCancelHandler { Darwin.close(fd) }
        w.resume()
        watcher = w
    }

    private func readLive() {
        // The folder's date changes with every new sample, so this is cheap when nothing happened.
        let changed = (try? FileManager.default.attributesOfItem(atPath: LiveFeed.folder.path))?[.modificationDate] as? Date
        if changed != liveChanged { liveChanged = changed; samples = LiveFeed.read() }
        // Offered every time, so an account that was just added or switched to gets them too.
        stores.forEach { $0.apply(samples) }
    }

    func setLive(_ on: Bool) {
        do { if on { try liveSetup.turnOn() } else { try liveSetup.turnOff() } }
        catch { show((error as? LiveSetup.Problem)?.message ?? "Impossible de modifier les réglages de Claude Code") }
        liveOn = liveSetup.isOn
        if on && liveOn { show("Activé. Mise à jour à la prochaine réponse de Claude Code.") }
    }
    func checkLive() { liveOn = liveSetup.isOn }

    private func locateAgain() {
        guard Date().timeIntervalSince(lastLocate) > 300 else { return }
        lastLocate = Date()
        ClaudeCLI.locate { self.cliMissing = ClaudeCLI.path == nil }
    }

    /// For the sync button and opening the panel: also notices a Claude Code installed since launch.
    func refresh(_ reason: UsageStore.Reason) {
        guard ClaudeCLI.path != nil else {
            return ClaudeCLI.locate { self.cliMissing = ClaudeCLI.path == nil; self.selected.refresh(reason) }
        }
        if case .manual = reason, !selected.signedOut, !selected.refreshing, !selected.mayRefresh(.manual) {
            let fresh = selected.fetchedAt.map { Date().timeIntervalSince($0) < 60 } ?? false
            return show(fresh ? "Déjà à jour" : "Vérifié à l'instant. Réessaie dans une minute.")
        }
        selected.refresh(reason)
    }

    func select(_ s: UsageStore) {
        selected = s
        defaults.set(s.id, forKey: "selected")
        s.refresh(.opened)
    }

    // MARK: Signing in

    /// Opens Claude's sign-in page. Pass a store to sign that account in again, or nil to add one.
    func beginSignIn(_ existing: UsageStore? = nil, sso: Bool = false) {
        guard signIn == nil, ClaudeCLI.path != nil else { return }
        notice = nil
        let id = UUID().uuidString
        let store = existing ?? UsageStore(id: id, dir: root.appendingPathComponent(id), defaults: defaults)
        if existing == nil {
            do { try FileManager.default.createDirectory(at: store.dir!, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700]) }
            catch { return show("Impossible de créer le dossier du compte") }
        }
        let pipe = Pipe()
        var text = ""
        input = pipe
        signIn = SignIn(url: nil, target: store, isNew: existing == nil)
        process = ClaudeCLI.run(["auth", "login", "--claudeai"] + (sso ? ["--sso"] : []), configDir: store.dir, input: pipe, timeout: 600,
            output: { [weak self] chunk in
                text += chunk
                guard let self, self.signIn?.target === store, self.signIn?.url == nil,
                      let r = text.range(of: #"https://\S+(?=\s)"#, options: .regularExpression) else { return }
                self.signIn?.url = URL(string: String(text[r]))
            },
            done: { [weak self] status in self?.finish(store, status) })
        if process == nil { finish(store, -1) }
    }

    /// Hands Claude Code the code its web page shows when the browser can't connect back.
    func submit(code: String) {
        let code = code.trimmingCharacters(in: .whitespacesAndNewlines)
        guard signIn != nil, let input else { return }
        guard (6...1000).contains(code.count), !code.contains(where: \.isWhitespace), !code.hasPrefix("http") else {
            return show("Le presse-papiers ne contient pas de code de connexion") }
        try? input.fileHandleForWriting.write(contentsOf: Data((code + "\n").utf8))
    }

    func cancelSignIn() {
        guard let s = signIn else { return }
        signIn = nil
        process?.terminate(); process = nil; input = nil
        if s.isNew { discard(s.target) }
    }

    private func finish(_ store: UsageStore, _ status: Int32) {
        guard let s = signIn, s.target === store else { return } // cancelled
        signIn = nil; process = nil; input = nil
        store.load()
        guard status == 0, !store.signedOut else {
            if s.isNew { discard(store) }
            return show("Connexion non terminée. Réessaie.")
        }
        if s.isNew {
            if let same = stores.first(where: { !$0.signedOut && $0.identity == store.identity }) {
                discard(store)
                select(same)
                return show("Ce compte est déjà ajouté")
            }
            add(store)
            save()
        }
        store.signedInAgain()
        select(store)
    }

    // MARK: Removing

    /// Signs an added account out and deletes its folder. Claude Code's own login is never removed.
    func remove(_ store: UsageStore) {
        guard store.dir != nil, signIn?.target !== store else { return }
        stores.removeAll { $0 === store }
        links[store.id] = nil
        defaults.removeObject(forKey: store.monthKey)
        save()
        if selected === store { select(stores[0]) }
        discard(store)
    }

    private func discard(_ store: UsageStore) {
        store.retired = true
        guard let dir = store.dir, dir.deletingLastPathComponent().standardizedFileURL == root.standardizedFileURL else { return }
        let delete: @MainActor (Int32) -> Void = { _ in try? FileManager.default.removeItem(at: dir) }
        // Sign out first, so no login is left behind in the keychain.
        if ClaudeCLI.run(["auth", "logout"], configDir: dir, done: delete) == nil { delete(0) }
    }

    /// Clears folders from sign-ins that were interrupted by quitting.
    func removeLeftovers() {
        guard ClaudeCLI.path != nil else { return }
        let known = Set(stores.map(\.id) + [signIn?.target.id].compactMap { $0 })
        for name in (try? FileManager.default.contentsOfDirectory(atPath: root.path)) ?? [] where UUID(uuidString: name) != nil && !known.contains(name) {
            discard(UsageStore(id: name, dir: root.appendingPathComponent(name), defaults: defaults))
        }
    }

    private func add(_ s: UsageStore) {
        stores.append(s)
        links[s.id] = s.objectWillChange.sink { [weak self] in self?.objectWillChange.send() }
    }
    private func save() { defaults.set(stores.filter { $0.dir != nil }.map(\.id), forKey: "accounts") }

    private func show(_ text: String) {
        notice = text
        DispatchQueue.main.asyncAfter(deadline: .now() + 6) { [weak self] in if self?.notice == text { self?.notice = nil } }
    }
}
