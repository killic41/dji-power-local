import AppKit
import SwiftUI

struct Limit: Equatable {
    var percent: Double         // the whole number Claude itself shows (it rounds up)
    var precise: Double         // unrounded, for adding up the month
    var resetsAt: Date?
    /// Once the reset time passes the old number no longer applies.
    func current(_ now: Date = Date()) -> Limit {
        guard let r = resetsAt, r <= now else { return self }
        return Limit(percent: 0, precise: 0, resetsAt: nil)
    }
}
struct Share: Equatable, Identifiable { var id: String; var name: String; var percentOfLimit: Double }
struct Account: Equatable { var name = "Utilisateur Claude"; var email = ""; var plan = "Claude"; var since: Date? }

/// Claude publishes no monthly plan limit, so this adds up weekly usage as it is
/// observed and compares it with the weekly allowances that fit in the calendar month.
struct MonthTracker: Codable, Equatable {
    var month = ""
    var points = 0.0            // 100 points = one full weekly allowance
    var lastPercent: Double?
    var lastReset: Date?
    var trackedSince = Date()
    var account = ""

    static func key(_ d: Date) -> String {
        let c = Calendar.current.dateComponents([.year, .month], from: d)
        return "\(c.year!)-\(c.month!)"
    }
    mutating func record(_ percent: Double, reset: Date?, account id: String, now: Date = Date()) {
        if account != id { self = MonthTracker(); account = id; trackedSince = now }
        let delta: Double
        if let last = lastPercent {
            let sameWindow = abs((reset ?? now).timeIntervalSince(lastReset ?? now)) < 3600
            // A clear fall inside one window means the limit was reset early; small ones are rounding.
            delta = (!sameWindow || percent < last - 3) ? percent : max(0, percent - last)
        } else { delta = percent }
        let k = Self.key(now)
        if month != k { month = k; points = 0 }
        points += delta
        // Ignore small downward jitter so it isn't counted twice on the way back up.
        if let last = lastPercent, delta == 0 { lastPercent = max(last, percent) } else { lastPercent = percent }
        lastReset = reset
    }
    /// Start of the period the estimate covers.
    func since(now: Date = Date()) -> Date {
        max(trackedSince, Calendar.current.dateInterval(of: .month, for: now)?.start ?? trackedSince)
    }
    func percent(now: Date = Date()) -> Double {
        guard month == Self.key(now) else { return 0 } // nothing recorded yet this month
        let days = Double(Calendar.current.range(of: .day, in: .month, for: now)?.count ?? 30)
        return min(100, points / (days / 7))
    }
}

func parseDate(_ v: Any?) -> Date? {
    guard let s = v as? String else { return nil }
    let f = ISO8601DateFormatter()
    if let d = f.date(from: s) { return d }
    f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return f.date(from: s)
}
/// Numbers from Claude Code's files. Absurd values count as missing, so they can't overflow later.
func num(_ v: Any?) -> Double? {
    guard let d = (v as? NSNumber)?.doubleValue, d.isFinite, abs(d) < 1e14 else { return nil }
    return d
}
func percentage(_ v: Any?) -> Double? { num(v).map { min(max($0, 0), 999) } }

@MainActor final class UsageStore: ObservableObject {
    @Published var session: Limit?
    @Published var weekly: Limit?
    @Published var credits: Limit?
    @Published var shares: [Share] = []
    @Published var account = Account()
    @Published var month = MonthTracker()
    @Published var fetchedAt: Date?
    @Published var refreshing = false
    @Published var error: String?
    @Published var claudeRunning = false
    @Published var warning = 75.0
    @Published var critical = 90.0

    /// No Claude login in this config folder.
    @Published var signedOut = false
    /// There was a login, but Claude Code says it no longer works.
    @Published var expired = false

    let id: String
    /// Claude Code config folder, or nil for Claude Code's own default login.
    let dir: URL?
    var retired = false
    var identity = ""
    var monthKey: String { dir == nil ? "month" : "month-\(id)" }
    private let config: URL
    private let defaults: UserDefaults
    private var lastModified: Date?
    private(set) var lastTry: Date?
    private(set) var failures = 0
    private var cacheStamp: Date?
    private var checked: (session: Limit?, weekly: Limit?) = (nil, nil)
    private var live: [LiveSample] = []
    private var liveAt: Date?
    /// Live numbers arrived recently, so Claude Code is in use and pushing updates.
    var isLive: Bool { liveAt.map { Date().timeIntervalSince($0) < 300 } ?? false }

    init(id: String, dir: URL?, defaults: UserDefaults, config: URL? = nil) {
        self.id = id; self.dir = dir; self.defaults = defaults
        self.config = config ?? (dir ?? FileManager.default.homeDirectoryForCurrentUser).appendingPathComponent(".claude.json")
        if let d = defaults.data(forKey: monthKey), let m = try? JSONDecoder().decode(MonthTracker.self, from: d) { month = m }
    }

    func tick() {
        let running = !NSRunningApplication.runningApplications(withBundleIdentifier: "com.anthropic.claudefordesktop").isEmpty
        if running != claudeRunning { claudeRunning = running }
        let m = (try? FileManager.default.attributesOfItem(atPath: config.path))?[.modificationDate] as? Date
        // A limit just reset: redraw now and fetch the new window.
        let ended = [session, weekly].contains { ($0?.resetsAt).map { $0 <= Date() } ?? false }
        if ended { session = session?.current(); weekly = weekly?.current(); refresh(.opened) }
        guard m != lastModified || m == nil else { return }
        lastModified = m
        let was = signedOut
        load()
        if was && !signedOut { signedInAgain(); refresh(.opened) }
    }

    private func clear() {
        session = nil; weekly = nil; credits = nil; shares = []; fetchedAt = nil; cacheStamp = nil; live = []; liveAt = nil; checked = (nil, nil)
    }

    /// Takes the numbers Claude Code's sessions last received.
    func apply(_ samples: [LiveSample], now: Date = Date()) {
        let me = identity.split(separator: "/").first.map(String.init)
        let mine = samples.filter { $0.account == me }
        guard !signedOut, mine != live else { return }
        live = mine
        showLive(now)
    }

    /// Combines the last usage check with anything newer from Claude Code. Sessions left open can
    /// report old numbers, but usage only rises within a window, so the highest is the current one.
    private func showLive(_ now: Date = Date()) {
        let newer = live.filter { $0.at > cacheStamp ?? .distantPast }
        var seen: Date?
        func merge(_ base: Limit?, _ key: KeyPath<LiveSample, LiveSample.Window?>) -> Limit? {
            var best = base?.current(now)
            defer {
                // A reply that repeats the numbers on show still confirms them.
                for s in live {
                    guard let w = s[keyPath: key], let b = best, let r = w.resetsAt, let shown = b.resetsAt,
                          abs(r.timeIntervalSince(shown)) <= 60, abs(w.percent - b.precise) <= 1 else { continue }
                    seen = max(seen ?? .distantPast, s.seen ?? s.at)
                }
            }
            for s in newer {
                guard let w = s[keyPath: key], let reset = w.resetsAt, reset > now else { continue }
                let gap = best?.resetsAt.map { reset.timeIntervalSince($0) } ?? .infinity
                // Live numbers are whole percents, so allow for rounding when judging "same as shown".
                guard gap > 60 || (gap > -60 && w.percent > (best?.precise ?? 0) - 1) else { continue }
                if gap > 60 || w.percent > (best?.precise ?? 0) {
                    best = Limit(percent: Double(StatusLine.shown(w.percent)), precise: w.percent, resetsAt: reset)
                }
            }
            return best
        }
        let newSession = merge(checked.session, \.session), newWeekly = merge(checked.weekly, \.weekly)
        guard let seen else { return }
        session = newSession; weekly = newWeekly
        liveAt = seen; fetchedAt = max(seen, cacheStamp ?? seen); error = nil; expired = false
        guard let w = newWeekly, let r = w.resetsAt else { return }
        month.record(w.precise, reset: r, account: String(identity.prefix { $0 != "/" }), now: now)
        if !retired { defaults.set(try? JSONEncoder().encode(month), forKey: monthKey) }
    }

    func signedInAgain() { expired = false; error = nil; failures = 0; lastTry = nil }

    func load() {
        guard let data = try? Data(contentsOf: config) else {
            if !signedOut { signedOut = true; account = Account(); identity = ""; clear() }
            return
        }
        // Unreadable JSON is a write in progress: keep what is shown and wait for the next change.
        guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
        guard let o = root["oauthAccount"] as? [String: Any] else {
            signedOut = true; account = Account(); identity = ""; clear()
            return
        }
        signedOut = false
        let newIdentity = "\(o["accountUuid"] as? String ?? "")/\(o["organizationUuid"] as? String ?? "")"
        if newIdentity != identity { identity = newIdentity; clear() }
        let tier = (o["organizationRateLimitTier"] as? String ?? "") + (o["userRateLimitTier"] as? String ?? "")
        var plan = (o["organizationType"] as? String ?? "claude").split(separator: "_").map(\.capitalized).joined(separator: " ")
        if tier.contains("20x") { plan += " 20x" } else if tier.contains("5x") { plan += " 5x" }
        account = Account(name: o["displayName"] as? String ?? o["fullName"] as? String ?? "Utilisateur Claude",
                          email: o["emailAddress"] as? String ?? "", plan: plan,
                          since: parseDate(o["subscriptionCreatedAt"]))

        guard let cache = root["cachedUsageUtilization"] as? [String: Any],
              let u = cache["utilization"] as? [String: Any],
              let ms = num(cache["fetchedAtMs"]) else { return }
        let id = cache["accountUuid"] as? String ?? ""
        // After switching accounts the cache can still describe the old one.
        if let current = o["accountUuid"] as? String, current != id {
            clear()
            return
        }
        func limit(_ k: String) -> Limit? {
            guard let d = u[k] as? [String: Any], let p = percentage(d["utilization"]) ?? percentage(d["utilization_precise"])?.rounded(.up) else { return nil }
            return Limit(percent: p, precise: percentage(d["utilization_precise"]) ?? p, resetsAt: parseDate(d["resets_at"]))
        }
        let rawWeekly = limit("seven_day")
        session = limit("five_hour")?.current(); weekly = rawWeekly?.current()
        checked = (session, weekly)
        let extra = u["extra_usage"] as? [String: Any]
        credits = extra?["is_enabled"] as? Bool == true ? limit("extra_usage") : nil
        if let m = u["meter"] as? [String: Any] { warning = num(m["warning"]) ?? 75; critical = num(m["critical"]) ?? 90 }
        let rows = (u["seven_day_breakdown"] as? [String: Any])?["rows"] as? [[String: Any]] ?? []
        shares = rows.compactMap { r in
            guard let k = r["key"] as? String, let p = percentage(r["percent_of_limit"]), p > 0 else { return nil }
            return Share(id: k, name: r["display_name"] as? String ?? k, percentOfLimit: p)
        }
        let stamp = Date(timeIntervalSince1970: ms / 1000)
        defer { showLive() } // a live update can be newer than this file
        if stamp != cacheStamp {
            cacheStamp = stamp
            fetchedAt = stamp
            error = nil
            if let w = rawWeekly {
                month.record(w.precise, reset: w.resetsAt, account: id)
                if !retired { defaults.set(try? JSONEncoder().encode(month), forKey: monthKey) }
            }
        }
    }

    enum Reason { case scheduled(every: TimeInterval), opened, manual }

    /// Claude refuses usage checks that come too often, so space them out and back off after a refusal.
    func mayRefresh(_ reason: Reason, now: Date = Date()) -> Bool {
        let sinceTry = now.timeIntervalSince(lastTry ?? .distantPast)
        let age = now.timeIntervalSince(fetchedAt ?? .distantPast)
        switch reason {
        case .manual: return sinceTry >= 60 && age >= 60
        case .opened: return sinceTry >= 60 && age >= 60 && failures == 0
        case .scheduled(let every):
            // `age` also counts updates made by Claude Code itself.
            return min(sinceTry, age) >= every && sinceTry >= every * pow(2, Double(min(failures, 3)))
        }
    }

    /// Asks the Claude Code CLI for `/usage`. It makes no model call and uses no tokens,
    /// and this app never sees the login token.
    func refresh(_ reason: Reason) {
        guard !refreshing, !signedOut, !retired, mayRefresh(reason) else { return }
        let before = cacheStamp
        let started = ClaudeCLI.run(["-p", "/usage", "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config",
                                     "--output-format", "json"], configDir: dir) { [self] _ in
            load()
            if signedOut { refreshing = false; return }
            if let f = cacheStamp, f != before { failures = 0; refreshing = false; error = nil; expired = false; return }
            failures += 1
            checkLogin()
        }
        if started != nil { refreshing = true; lastTry = Date() }
    }

    /// Tells an expired login apart from being offline.
    private func checkLogin() {
        var text = ""
        let started = ClaudeCLI.run(["auth", "status", "--json"], configDir: dir, output: { text += $0 }) { [self] _ in
            refreshing = false
            let reply = try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any]
            expired = reply?["loggedIn"] as? Bool == false
            let age = fetchedAt.map { Date().timeIntervalSince($0) }
            // One refused check is normal; only mention it once the numbers are getting old.
            error = expired ? nil : age == nil ? "Pas encore de données. Nouvel essai bientôt." : age! > 900 ? "Pas à jour depuis \(Int(age! / 60)) min." : nil
        }
        if started == nil { refreshing = false }
    }
}
