import Foundation

/// Runs the official Claude Code CLI. It handles all sign-in and credentials;
/// this app never sees a password or token.
@MainActor enum ClaudeCLI {
    static var path: String?
    private(set) static var searched = false

    static func locate(_ done: @escaping @MainActor () -> Void) {
        let home = NSHomeDirectory()
        let known = ["\(home)/.local/bin", "\(home)/.claude/local", "/opt/homebrew/bin", "/usr/local/bin",
                     "\(home)/.bun/bin", "\(home)/.volta/bin", "\(home)/.npm-global/bin"].map { $0 + "/claude" }
        if path == nil { path = known.first(where: FileManager.default.isExecutableFile) }
        if path != nil { searched = true; return done() }
        // Version managers such as nvm add their folder in the shell profile, so ask the login shell.
        let p = Process(), out = Pipe()
        p.executableURL = URL(fileURLWithPath: ProcessInfo.processInfo.environment["SHELL"] ?? "/bin/zsh")
        p.arguments = ["-lic", "echo \"@@$(command -v claude)@@\""]
        p.standardInput = FileHandle.nullDevice; p.standardOutput = out; p.standardError = FileHandle.nullDevice
        p.terminationHandler = { _ in
            let text = String(decoding: out.fileHandleForReading.availableData, as: UTF8.self)
            let parts = text.components(separatedBy: "@@")
            DispatchQueue.main.async { MainActor.assumeIsolated {
                if parts.count >= 3, FileManager.default.isExecutableFile(atPath: parts[1]) { path = parts[1] }
                searched = true; done()
            } }
        }
        do { try p.run() } catch { searched = true; return done() }
        DispatchQueue.global().asyncAfter(deadline: .now() + 10) { if p.isRunning { p.terminate() } }
    }

    /// `configDir` selects the account: Claude Code keeps a separate login per config folder.
    @discardableResult
    static func run(_ args: [String], configDir: URL?, input: Pipe? = nil, timeout: Double = 30,
                    output: (@MainActor (String) -> Void)? = nil,
                    done: @escaping @MainActor (Int32) -> Void) -> Process? {
        // Forget a path that has gone, for example after a Node version change, so it is looked up again.
        if let old = path, !FileManager.default.isExecutableFile(atPath: old) { self.path = nil }
        guard let path else { return nil }
        signal(SIGPIPE, SIG_IGN) // writing to a sign-in that just ended must not kill the app
        let home = NSHomeDirectory(), p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = args
        let bin = (path as NSString).deletingLastPathComponent
        var env = ["HOME": home, "USER": NSUserName(), "TMPDIR": NSTemporaryDirectory(),
                   "PATH": "\(bin):\(home)/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"]
        if let configDir { env["CLAUDE_CONFIG_DIR"] = configDir.path }
        p.environment = env
        let work = FileManager.default.temporaryDirectory.appendingPathComponent("Tokenotch")
        try? FileManager.default.createDirectory(at: work, withIntermediateDirectories: true)
        p.currentDirectoryURL = work
        p.standardInput = input ?? FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        let pipe = output == nil ? nil : Pipe()
        p.standardOutput = pipe ?? FileHandle.nullDevice
        pipe?.fileHandleForReading.readabilityHandler = { h in
            let d = h.availableData
            if d.isEmpty { h.readabilityHandler = nil; return }
            DispatchQueue.main.async { MainActor.assumeIsolated { output?(String(decoding: d, as: UTF8.self)) } }
        }
        p.terminationHandler = { proc in
            let status = proc.terminationStatus
            // A short wait lets the last output arrive first.
            DispatchQueue.main.asyncAfter(deadline: .now() + (pipe == nil ? 0 : 0.1)) { MainActor.assumeIsolated { done(status) } }
        }
        do { try p.run() } catch { return nil }
        DispatchQueue.global().asyncAfter(deadline: .now() + timeout) { if p.isRunning { p.terminate() } }
        return p
    }
}
