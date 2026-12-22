import Foundation

@MainActor func accountTests() {
    let fm = FileManager.default
    let tmp = fm.temporaryDirectory.appendingPathComponent("tokenotch-tests-\(UUID().uuidString)")
    let root = tmp.appendingPathComponent("accounts"), primary = tmp.appendingPathComponent("primary/.claude.json")
    let suite = "tokenotch-tests", defaults = cleanDefaults(suite)
    defer { try? fm.removeItem(at: tmp); defaults.removePersistentDomain(forName: suite) }
    try! fm.createDirectory(at: primary.deletingLastPathComponent(), withIntermediateDirectories: true)
    let cli = tmp.appendingPathComponent("claude")
    try! fm.copyItem(at: URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("fake-claude.sh"), to: cli)
    ClaudeCLI.path = cli.path

    func expect(_ n: String, _ ok: Bool) { check(n, ok ? 1 : 0, 1) }
    func mode(_ m: String) { try! m.write(to: tmp.appendingPathComponent("mode"), atomically: true, encoding: .utf8) }
    func wait(_ until: () -> Bool) -> Bool {
        let end = Date().addingTimeInterval(5)
        while !until() && Date() < end { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
        return until()
    }
    func folders() -> Int { (try? fm.contentsOfDirectory(atPath: root.path).count) ?? 0 }
    func log() -> String { (try? String(contentsOf: tmp.appendingPathComponent("log"), encoding: .utf8)) ?? "" }
    func write(_ json: String) { try! json.write(to: primary, atomically: true, encoding: .utf8) }
    func make() -> AccountManager { AccountManager(defaults: defaults, root: root, primaryConfig: primary) }

    // Reading Claude Code's file
    mode("fail")
    let m = make(), first = m.stores[0]
    first.load(); expect("missing file means signed out", first.signedOut)
    let reset = "2099-01-01T00:00:00Z"
    func primaryJSON(account: String, cache: String) -> String {
        """
        {"oauthAccount":{"accountUuid":"\(account)","organizationUuid":"org","displayName":"P","emailAddress":"p@example.com","organizationType":"claude_pro"},
         "cachedUsageUtilization":{"fetchedAtMs":\(Int(Date().timeIntervalSince1970 * 1000)),"accountUuid":"\(cache)","utilization":
          {"five_hour":null,"seven_day":{"utilization":12,"utilization_precise":11.2,"resets_at":"\(reset)"},"extra_usage":{"is_enabled":true,"utilization":7},
           "seven_day_breakdown":{"rows":[{"key":"chat","display_name":"Chats","percent_of_limit":12},{"key":"other","percent_of_limit":0}]}}}}
        """
    }
    write(primaryJSON(account: "p", cache: "p")); first.load()
    expect("reads account and usage", !first.signedOut && first.account.plan == "Claude Pro" && first.weekly?.percent == 12)
    expect("shows Claude's own rounded number, tracks the precise one", first.weekly?.percent == 12 && first.month.points == 11.2)
    expect("missing session is empty, credits and split shown", first.session == nil && first.credits?.percent == 7 && first.shares.count == 1)
    write("{\"oauthAcc"); first.load(); expect("half-written file keeps last numbers", first.weekly?.percent == 12)
    write(primaryJSON(account: "q", cache: "p")); first.load(); expect("other account's numbers are not shown", first.weekly == nil)
    write("{}"); first.load(); expect("signing out clears the numbers", first.signedOut && first.weekly == nil && first.account.email.isEmpty)
    write(primaryJSON(account: "p", cache: "p")); first.load()

    // Resets, new months and closed pipes
    let past = Date().addingTimeInterval(-60)
    expect("ended window shows 0", Limit(percent: 90, precise: 90, resetsAt: past).current().percent == 0)
    expect("running window is kept", Limit(percent: 90, precise: 90, resetsAt: Date().addingTimeInterval(60)).current().percent == 90)
    var old = MonthTracker(); let dec = parseDate("2026-12-28T10:00:00Z")!, jan = parseDate("2027-01-09T10:00:00Z")!
    old.record(60, reset: dec + 86400, account: "a", now: dec); old.trackedSince = dec
    expect("new month starts at 0", old.percent(now: jan) == 0 && old.percent(now: dec) > 0)
    expect("new month is dated from its first day", Calendar.current.component(.day, from: old.since(now: jan)) == 1)

    // Adding
    mode("ok:b"); m.beginSignIn(); expect("sign-in shows as pending", m.signIn != nil)
    expect("adds an account", wait { m.signIn == nil } && m.stores.count == 2 && m.selected.account.email == "b@example.com")
    expect("Max 20x plan name", m.selected.account.plan == "Claude Max 20x")
    expect("primary login untouched", first.account.email == "p@example.com" && first.weekly?.percent == 12)
    let attrs = try! fm.attributesOfItem(atPath: m.selected.dir!.path)
    expect("account folder is private", (attrs[.posixPermissions] as? Int) == 0o700)

    m.select(first); m.beginSignIn()
    expect("same account isn't added twice", wait { m.signIn == nil } && m.stores.count == 2 && m.selected !== first && m.notice != nil)
    expect("duplicate is signed out and deleted", wait { folders() == 1 } && log().contains("auth logout"))

    mode("fail"); m.beginSignIn()
    expect("failed sign-in leaves nothing", wait { m.signIn == nil && folders() == 1 } && m.stores.count == 2 && m.notice != nil)

    mode("code:c"); m.beginSignIn(sso: true)
    expect("offers the sign-in link", wait { m.signIn?.url != nil } && m.signIn!.url!.absoluteString == "https://claude.ai/oauth/authorize?x=1")
    expect("SSO option is passed on", log().contains("auth login --claudeai --sso"))
    m.submit(code: "not a code"); expect("rejects clipboard text that isn't a code", m.signIn != nil && m.notice != nil)
    m.submit(code: " GOODCODE\n")
    expect("pasted code completes sign-in", wait { m.signIn == nil } && m.stores.count == 3 && m.selected.account.email == "c@example.com")

    m.beginSignIn(); _ = wait { m.signIn?.url != nil }; m.cancelSignIn()
    expect("cancel cleans up", m.signIn == nil && wait { folders() == 2 } && m.stores.count == 3)

    let closed = Pipe(); try? closed.fileHandleForReading.close()
    try? closed.fileHandleForWriting.write(contentsOf: Data("x".utf8)); expect("late code doesn't crash the app", true)
    ClaudeCLI.path = "/nonexistent/claude"
    expect("a moved Claude Code is noticed", ClaudeCLI.run(["x"], configDir: nil, done: { _ in }) == nil && ClaudeCLI.path == nil)
    ClaudeCLI.path = cli.path

    // Remembering, expiry and removal
    let again = make()
    again.stores.forEach { $0.load() }
    expect("accounts and choice survive a restart", again.stores.count == 3 && again.selected.account.email == "c@example.com")
    expect("monthly totals kept per account", again.stores.map(\.month.account) == ["p", "b", "c"] && again.stores.allSatisfy { abs($0.month.points - ($0.weekly?.precise ?? -1)) < 0.001 })

    try! fm.createDirectory(at: root.appendingPathComponent(UUID().uuidString), withIntermediateDirectories: true)
    try! fm.createDirectory(at: root.appendingPathComponent("not-ours"), withIntermediateDirectories: true)
    again.removeLeftovers()
    expect("interrupted sign-in is cleaned, other folders kept", wait { folders() == 3 } && fm.fileExists(atPath: root.appendingPathComponent("not-ours").path))

    _ = wait { !m.selected.refreshing }
    mode("expired")
    let c = m.selected, file = c.dir!.appendingPathComponent(".claude.json")
    var saved = try! String(contentsOf: file, encoding: .utf8)
    saved = saved.replacingOccurrences(of: #""fetchedAtMs":\d+"#, with: "\"fetchedAtMs\":1000", options: .regularExpression)
    try! saved.write(to: file, atomically: true, encoding: .utf8)
    c.load(); c.signedInAgain()
    expect("sync allowed when data is old", c.mayRefresh(.scheduled(every: 300)))
    c.refresh(.manual); expect("expired login is detected", wait { c.expired } && !c.refreshing)
    let now = Date()
    expect("no second check within a minute", !c.mayRefresh(.manual, now: now) && !c.mayRefresh(.opened, now: now))
    expect("backs off after a refusal", !c.mayRefresh(.scheduled(every: 300), now: now + 400) && c.mayRefresh(.scheduled(every: 300), now: now + 601))
    expect("opening doesn't retry during back-off", !c.mayRefresh(.opened, now: now + 120) && c.mayRefresh(.manual, now: now + 120))
    mode("ok:c"); m.beginSignIn(c)
    expect("signing in again restores it", wait { m.signIn == nil && !c.expired } && m.stores.count == 3)

    let dir = c.dir!
    m.remove(c)
    expect("removing deletes the account", m.stores.count == 2 && m.selected === first && wait { !fm.fileExists(atPath: dir.path) })
    m.remove(first); expect("Claude Code's own login can't be removed", m.stores.count == 2 && fm.fileExists(atPath: primary.path))
}
