import Foundation

/// Usage that Claude Code received with its latest reply, passed on through its status line.
struct LiveSample: Codable, Equatable {
    struct Window: Codable, Equatable { var percent: Double; var resetsAt: Date? }
    var account: String
    var at: Date        // when these numbers were new
    var seen: Date?     // when they were last repeated
    var session: Window?
    var weekly: Window?
}

/// Runs as Claude Code's status line command: `Tokenotch --statusline`.
/// It gets JSON on stdin after each reply, so it makes no requests of its own.
enum StatusLine {
    static func run(input: Data, folder: URL = LiveFeed.folder, config: URL = defaultConfig(), now: Date = Date()) -> String {
        guard let root = try? JSONSerialization.jsonObject(with: input) as? [String: Any],
              let limits = root["rate_limits"] as? [String: Any],
              let id = root["session_id"] as? String, !id.isEmpty,
              id.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "-") }) else { return "" }
        func window(_ k: String) -> LiveSample.Window? {
            guard let d = limits[k] as? [String: Any], let p = percentage(d["used_percentage"]) else { return nil }
            return .init(percent: p, resetsAt: num(d["resets_at"]).map { Date(timeIntervalSince1970: $0) })
        }
        let five = window("five_hour"), seven = window("seven_day")
        guard five != nil || seven != nil else { return "" }
        let file = folder.appendingPathComponent(id + ".json")
        // Idle sessions repeat old numbers, so only a change counts as news.
        let last = (try? Data(contentsOf: file)).flatMap { try? JSONDecoder().decode(LiveSample.self, from: $0) }
        let repeated = last?.session == five && last?.weekly == seven
        if let account = repeated ? last?.account : accountID(config) {
            try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            try? JSONEncoder().encode(LiveSample(account: account, at: repeated ? last!.at : now, seen: now, session: five, weekly: seven)).write(to: file, options: .atomic)
        }
        return [five.map { "5 h : \(shown($0.percent)) %" }, seven.map { "semaine : \(shown($0.percent)) %" }].compactMap { $0 }.joined(separator: " · ")
    }

    /// Whole percent as Claude shows it: rounded up.
    static func shown(_ p: Double) -> Int { Int((p - 0.0001).rounded(.up)) }

    static func defaultConfig() -> URL {
        let dir = ProcessInfo.processInfo.environment["CLAUDE_CONFIG_DIR"].flatMap { $0.isEmpty ? nil : URL(fileURLWithPath: $0) }
        return (dir ?? FileManager.default.homeDirectoryForCurrentUser).appendingPathComponent(".claude.json")
    }
    private static func accountID(_ config: URL) -> String? {
        guard let d = try? Data(contentsOf: config), let r = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { return nil }
        return (r["oauthAccount"] as? [String: Any])?["accountUuid"] as? String
    }
}

/// The folder where the status line command leaves samples, one file per Claude Code session.
enum LiveFeed {
    static let folder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("Tokenotch/live")

    /// All recent samples. Files from sessions unused for a week are deleted.
    static func read(_ folder: URL = folder, now: Date = Date()) -> [LiveSample] {
        let files = (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
        return files.filter { $0.pathExtension == "json" }.compactMap { f in
            guard let d = try? Data(contentsOf: f), let s = try? JSONDecoder().decode(LiveSample.self, from: d) else { return nil }
            if now.timeIntervalSince(s.seen ?? s.at) > 7 * 86400 { try? FileManager.default.removeItem(at: f); return nil }
            return s
        }.sorted { $0.at < $1.at }
    }
}

/// Adds or removes the `statusLine` entry in Claude Code's settings.
struct LiveSetup {
    enum Problem: Error {
        case unreadable, changed, temporaryPath, hooksDisabled
        var message: String {
            switch self {
            case .unreadable: "Le fichier de réglages de Claude Code contient une erreur"
            case .changed: "Les réglages viennent de changer. Réessaie."
            case .temporaryPath: "Déplace d'abord Tokenotch dans Applications"
            case .hooksDisabled: "Les hooks sont désactivés dans Claude Code"
            }
        }
    }
    var settings = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".claude/settings.json")
    var support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Tokenotch")
    var binary = Bundle.main.executablePath ?? ""
    private var saved: URL { support.appendingPathComponent("previous-statusline.json") }

    private static func quote(_ s: String) -> String { "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'" }

    /// Any existing status line keeps running and keeps its output. If Tokenotch is deleted, the command does nothing extra.
    func command(wrapping old: String?) -> String {
        let b = Self.quote(binary)
        guard let old else { return "[ -x \(b) ] && \(b) --statusline || true" }
        return "i=$(cat); [ -x \(b) ] && printf %s \"$i\" | \(b) --statusline >/dev/null; printf %s \"$i\" | sh -c \(Self.quote(old))"
    }

    private func read() throws -> (Data, [String: Any]) {
        guard FileManager.default.fileExists(atPath: settings.path) else { return (Data("{}".utf8), [:]) }
        guard let d = try? Data(contentsOf: settings), let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { throw Problem.unreadable }
        return (d, o)
    }
    private func current(_ o: [String: Any]) -> String? { (o["statusLine"] as? [String: Any])?["command"] as? String }
    private func ours(_ c: String?) -> Bool { c?.contains("--statusline") == true && c?.contains("Tokenotch") == true }

    var isOn: Bool { (try? read()).map { ours(current($0.1)) } ?? false }

    func turnOn() throws {
        // macOS runs a just-downloaded app from a path that disappears later.
        guard !binary.contains("/AppTranslocation/") else { throw Problem.temporaryPath }
        var (data, o) = try read()
        guard o["disableAllHooks"] as? Bool != true else { throw Problem.hooksDisabled } // also turns status lines off
        let fm = FileManager.default
        try fm.createDirectory(at: support, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        var old = o["statusLine"] as? [String: Any]
        if ours(current(o)) { old = savedLine() } else {
            // Keep the exact original so it can be put back.
            try data.write(to: support.appendingPathComponent("settings-backup.json"), options: .atomic)
            try? fm.removeItem(at: saved)
            if let old { try JSONSerialization.data(withJSONObject: old).write(to: saved, options: .atomic) }
        }
        var line = old ?? ["type": "command"]
        line["command"] = command(wrapping: old?["command"] as? String)
        o["statusLine"] = line
        try write(o, original: data)
    }

    func turnOff() throws {
        var (data, o) = try read()
        guard ours(current(o)) else { return }
        o["statusLine"] = savedLine()
        try write(o, original: data)
        try? FileManager.default.removeItem(at: saved)
    }

    /// The app may have moved since Live sync was turned on.
    func repair() { if isOn, let c = (try? read()).flatMap({ current($0.1) }), !binary.contains("/AppTranslocation/"), !c.contains(Self.quote(binary)) { try? turnOn() } }

    private func savedLine() -> [String: Any]? {
        (try? Data(contentsOf: saved)).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
    }

    private func write(_ o: [String: Any], original: Data) throws {
        // Someone's settings may be a link into a dotfiles folder; write to the real file.
        let target = settings.resolvingSymlinksInPath()
        let out = try edited(o, original)
        if FileManager.default.fileExists(atPath: target.path), try Data(contentsOf: target) != original { throw Problem.changed }
        try FileManager.default.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
        let mode = try? FileManager.default.attributesOfItem(atPath: target.path)[.posixPermissions]
        try out.write(to: target, options: .atomic)
        if let mode { try? FileManager.default.setAttributes([.posixPermissions: mode], ofItemAtPath: target.path) }
    }

    /// Adds or removes only our own line where possible, leaving the rest of the file exactly as it was.
    private func edited(_ o: [String: Any], _ original: Data) throws -> Data {
        var text = String(decoding: original, as: UTF8.self)
        if let r = text.range(of: #"\n  "statusLine": \{[^\n]*\},?(?=\n)"#, options: .regularExpression) { text.removeSubrange(r) }
        func same(_ t: String) -> Bool {
            (try? JSONSerialization.jsonObject(with: Data(t.utf8)) as? NSDictionary)?.isEqual(o as NSDictionary) == true
        }
        if !text.contains("\"statusLine\"") {
            guard let line = o["statusLine"] else { if same(text) { return Data(text.utf8) }; return try pretty(o) }
            if let brace = text.firstIndex(of: "{") {
                let json = String(decoding: try JSONSerialization.data(withJSONObject: line, options: [.withoutEscapingSlashes, .sortedKeys]), as: UTF8.self)
                let rest = text[text.index(after: brace)...]
                let t = text[...brace] + "\n  \"statusLine\": \(json)" + (rest.drop(while: \.isWhitespace).first == "}" ? "\n" : ",") + rest
                if same(String(t)) { return Data(t.utf8) }
            }
        }
        return try pretty(o)
    }

    private func pretty(_ o: [String: Any]) throws -> Data {
        return try JSONSerialization.data(withJSONObject: o, options: [.prettyPrinted, .withoutEscapingSlashes, .sortedKeys])
    }
}
