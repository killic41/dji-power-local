import Foundation
var failures = 0
/// Fixed names, emptied first, so test runs don't pile up preference files.
func cleanDefaults(_ name: String) -> UserDefaults {
    let d = UserDefaults(suiteName: name)!
    d.removePersistentDomain(forName: name)
    return d
}
func check(_ n: String, _ a: Double, _ b: Double) { if abs(a - b) > 0.001 { failures += 1; print("FAIL", n, a, b) } else { print("ok  ", n) } }
let now = parseDate("2026-12-22T04:00:00Z")!, r1 = parseDate("2026-12-24T07:00:00+00:00")!, r2 = r1.addingTimeInterval(7*86400)
var m = MonthTracker()
m.record(14, reset: r1, account: "a", now: now); check("seed", m.points, 14)
m.record(20, reset: r1.addingTimeInterval(1), account: "a", now: now); check("growth", m.points, 20)
m.record(19.6, reset: r1, account: "a", now: now); m.record(20, reset: r1, account: "a", now: now); check("jitter", m.points, 20)
m.record(3, reset: r1, account: "a", now: now); check("early reset", m.points, 23)
m.record(5, reset: r2, account: "a", now: now); check("new week", m.points, 28)
check("percent", m.percent(now: now), 28/(31.0/7))
m.record(9, reset: r2, account: "a", now: now.addingTimeInterval(12*86400)); check("new month", m.points, 4)
m.record(7, reset: r2, account: "b", now: now); check("account switch", m.points, 7)
check("fractional date", parseDate("2026-03-26T21:25:55.379730Z") == nil ? 0 : 1, 1)

// name, width, height, menu bar height (points)
let screens: [(String, Double, Double, Double)] = [
    ("small scaled", 1024, 640, 24), ("Air 13 larger text", 1280, 832, 37), ("Air 13", 1470, 956, 37), ("Air 15", 1710, 1107, 37),
    ("Pro 14", 1512, 982, 37), ("Pro 16", 1728, 1117, 37), ("720p", 1280, 720, 24), ("1080p", 1920, 1080, 30),
    ("1440p", 2560, 1440, 30), ("4K native", 3840, 2160, 30), ("5K2K ultrawide", 5120, 2160, 30), ("portrait", 1080, 1920, 30)]
for (name, w, h, bar) in screens {
    var bad = 0.0
    for origin in [CGPoint.zero, CGPoint(x: -w, y: 0), CGPoint(x: 1920, y: -300)] {
        let s = CGRect(x: origin.x, y: origin.y, width: w, height: h)
        for a in stride(from: s.minX, through: s.maxX, by: 7) {
            let f = PanelLayout.frame(screen: s, menuBar: bar, anchorX: a)
            let left = f.midX - PanelLayout.panelWidth / 2, right = f.midX + PanelLayout.panelWidth / 2
            let room = a - s.minX > 160 && s.maxX - a > 160
            if left < s.minX || right > s.maxX || f.maxY != s.maxY - bar || f.minY < s.minY || (room && abs(f.midX - a) > 1) { bad += 1 }
        }
    }
    check("fits \(name) \(Int(w))x\(Int(h))", bad, 0)
}
MainActor.assumeIsolated { accountTests(); liveTests(); corruptDataTests() }
print(failures == 0 ? "All tests passed" : "\(failures) FAILED")
exit(failures == 0 ? 0 : 1)
