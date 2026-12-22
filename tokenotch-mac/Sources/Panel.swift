import AppKit
import SwiftUI
import ServiceManagement

let claudeAppURL = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.anthropic.claudefordesktop")

/// The spark artwork is read from the installed Claude app, not bundled.
let sparkImage: NSImage? = claudeAppURL.flatMap {
    NSImage(contentsOf: $0.appendingPathComponent("Contents/Resources/TrayIconTemplate@3x.png"))
} ?? NSImage(systemSymbolName: "sparkle", accessibilityDescription: nil)

let french = Locale(identifier: "fr_FR")

@MainActor final class PanelState: ObservableObject {
    @Published var open = false
    @Published var notch = CGSize(width: 190, height: 32)
}

/// Le socle : une surface mate et opaque, dont le relief vient de ses pièces.
struct PanelBackground: View {
    let open: Bool
    private let shape = RoundedRectangle(cornerRadius: 24, style: .continuous)
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        let t = Relief.of(scheme)
        shape.fill(t.background.shadow(.inner(color: t.highlight, radius: 1, x: 1, y: 1)))
            .shadow(color: .black.opacity(open ? 0.4 : 0), radius: 12, y: 5)
    }
}

struct Meter: View {
    let title: String, detail: String
    let percent: Double?
    let open: Bool, warning: Double, critical: Double
    var caption: String? = nil
    /// How much of the period has passed, 0 to 1. Usage left of the mark is on pace.
    var pace: Double? = nil
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        let t = Relief.of(scheme), v = percent ?? 0
        let level = v >= critical ? t.alert : v >= warning ? t.sand : nil
        VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .firstTextBaseline, spacing: 7) {
                Text(title).font(.system(size: 12, weight: .semibold))
                Text(detail).font(.system(size: 11)).foregroundStyle(t.muted).lineLimit(1)
                Spacer(minLength: 6)
                Text(percent.map { "\(Int($0.rounded())) %" } ?? "–")
                    .font(.system(size: 14, weight: .semibold)).monospacedDigit().contentTransition(.numericText())
                    .foregroundStyle(level ?? t.text).fixedSize()
            }
            GeometryReader { g in
                ZStack(alignment: .leading) {
                    Recessed(shape: Capsule(), depth: 0.6)
                    Capsule().fill(LinearGradient(colors: level.map { [$0, $0] } ?? [t.green, t.greenEnd], startPoint: .top, endPoint: .bottom))
                        .frame(width: open && v > 0 ? max(9, g.size.width * min(v, 100) / 100) : 0)
                    if let pace {
                        Capsule().fill(t.text).frame(width: 2, height: 13)
                            .offset(x: min(max(0, g.size.width * pace - 1), g.size.width - 2).rounded())
                            .opacity(open ? 0.9 : 0)
                            .frame(height: 9) // overhang without thickening the bar
                    }
                }
            }
            .frame(height: 9)
            .animation(.spring(response: 0.8, dampingFraction: 0.85).delay(0.15), value: open)
            .animation(.spring(response: 0.6), value: v)
            if let caption {
                Text(caption).font(.system(size: 11)).foregroundStyle(t.muted).monospacedDigit().lineLimit(2)
            }
        }
        .padding(.horizontal, 13).padding(.vertical, 11)
        .background(Raised(shape: RoundedRectangle(cornerRadius: 16, style: .continuous)))
        .accessibilityElement(children: .combine)
    }
}

/// The Claude spark: turns when the panel opens or syncs, and breathes while open.
struct Spark: View {
    let open: Bool, refreshing: Bool
    @State private var angle = 0.0
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        spark.background(Recessed(shape: Circle(), depth: 0.8).frame(width: 34, height: 34))
            .frame(width: 42, height: 42)
            .background(Raised(shape: Circle(), depth: 0.8))
            .accessibilityHidden(true)
    }
    private var spark: some View {
        TimelineView(.animation(minimumInterval: 1 / 30, paused: !open || reduceMotion)) { t in
            let wave = reduceMotion ? 0 : sin(t.date.timeIntervalSinceReferenceDate * 2.2)
            Image(nsImage: sparkImage ?? NSImage()).renderingMode(.template).resizable().interpolation(.high)
                .foregroundStyle(Relief.of(scheme).greenText)
                .scaleEffect(1 + 0.07 * wave)
        }
        .frame(width: 32, height: 32)
        .rotationEffect(.degrees(angle))
        .scaleEffect(open || reduceMotion ? 1 : 0.3)
        .animation(.spring(response: 0.6, dampingFraction: 0.55), value: open)
        .onChange(of: open) { _, on in if on { turn() } }
        .onChange(of: refreshing) { _, on in if on && open { turn() } }
    }
    private func turn() {
        guard !reduceMotion else { return }
        withAnimation(.easeInOut(duration: 1.1)) { angle += 360 }
    }
}

/// Bouton rond bombé, qui s'enfonce au clic.
struct RoundButton: ButtonStyle {
    @State private var hover = false
    @Environment(\.colorScheme) private var scheme
    func makeBody(configuration: Configuration) -> some View {
        let t = Relief.of(scheme)
        configuration.label.foregroundStyle(hover ? t.greenText : t.muted).frame(width: 28, height: 28)
            .background(Raised(shape: Circle(), depth: 0.6, pressed: configuration.isPressed))
            .contentShape(Circle()).onHover { hover = $0 }
    }
}

struct PillButton: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    @Environment(\.colorScheme) private var scheme
    @State private var hover = false
    func makeBody(configuration: Configuration) -> some View {
        let t = Relief.of(scheme)
        configuration.label.font(.system(size: 11, weight: .semibold)).fixedSize().padding(.horizontal, 11).padding(.vertical, 6)
            .foregroundStyle(hover && enabled ? t.greenText : t.text)
            .background(Raised(shape: Capsule(), depth: 0.6, pressed: configuration.isPressed))
            .opacity(enabled ? 1 : 0.5).contentShape(Capsule()).onHover { hover = $0 }
    }
}

struct NotchView: View {
    @ObservedObject var manager: AccountManager
    @ObservedObject var state: PanelState
    private var store: UsageStore { manager.selected }
    @AppStorage("secondBar") private var secondBar = "month"
    @State private var contentHeight: CGFloat = 420
    @Environment(\.colorScheme) private var scheme
    private var theme: Relief { .of(scheme) }
    @State private var atLogin = SMAppService.mainApp.status == .enabled
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let open = state.open
        ZStack(alignment: .top) {
            // Effects stay on the background only: applied to the text they rasterise and blur it.
            PanelBackground(open: open).opacity(open ? 1 : 0)
            content
                .frame(width: PanelLayout.panelWidth)
                .fixedSize(horizontal: false, vertical: true)
                .background(GeometryReader { g in
                    Color.clear.onAppear { contentHeight = g.size.height }
                        .onChange(of: g.size.height) { _, h in contentHeight = h }
                })
                .opacity(open ? 1 : 0)
                .frame(width: open ? PanelLayout.panelWidth : state.notch.width, height: open ? contentHeight : state.notch.height, alignment: .top)
                .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
        }
        .frame(width: open ? PanelLayout.panelWidth : state.notch.width + 10, height: open ? contentHeight : state.notch.height, alignment: .top)
        .animation(reduceMotion ? .easeOut(duration: 0.15) : .spring(response: 0.42, dampingFraction: 0.78), value: open)
        .animation(.spring(response: 0.35), value: contentHeight)
        .padding(.top, PanelLayout.menuBarGap)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .onChange(of: open) { _, on in if on { atLogin = SMAppService.mainApp.status == .enabled; manager.checkLive() } }
        .foregroundStyle(theme.text)
        .environment(\.locale, french)
        .ignoresSafeArea()
    }

    private func resets(_ l: Limit?) -> String {
        guard let d = l?.resetsAt else { return l == nil ? "en attente" : "pas commencée" }
        let s = d.timeIntervalSinceNow
        if s <= 0 { return "repart maintenant" }
        let m = Int(s / 60), h = m / 60
        let left = h >= 24 ? "\(h / 24) j \(h % 24) h" : h > 0 ? "\(h) h \(m % 60) min" : "\(m) min"
        return "repart dans \(left)"
    }

    private func elapsed(_ l: Limit?, _ length: TimeInterval) -> Double? {
        guard let r = l?.resetsAt else { return nil }
        return min(1, max(0, 1 - r.timeIntervalSinceNow / length))
    }
    private var monthElapsed: Double? {
        guard store.weekly != nil, let m = Calendar.current.dateInterval(of: .month, for: Date()) else { return nil }
        return Date().timeIntervalSince(m.start) / m.duration
    }

    private func meter(_ title: String, _ detail: String, _ p: Double?, caption: String? = nil, pace: Double? = nil) -> Meter {
        Meter(title: title, detail: detail, percent: p, open: state.open, warning: store.warning, critical: store.critical, caption: caption, pace: pace)
    }

    private var content: some View {
        TimelineView(.periodic(from: .now, by: state.open ? 1 : 3600)) { ctx in
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 10) {
                    Spark(open: state.open, refreshing: store.refreshing)
                    VStack(alignment: .leading, spacing: 1) {
                        HStack(alignment: .firstTextBaseline) {
                            accountMenu
                            Spacer(minLength: 8)
                            Text(store.signedOut ? "" : store.account.plan).font(.system(size: 11, weight: .semibold)).foregroundStyle(theme.greenText).fixedSize()
                                .help(store.account.since.map { "Abonnement depuis " + $0.formatted(.dateTime.month(.wide).year().locale(french)) } ?? "")
                        }
                        Text(store.signedOut ? "Non connecté" : store.account.email).font(.system(size: 11)).foregroundStyle(theme.muted)
                            .lineLimit(1).truncationMode(.middle)
                    }
                }
                if manager.signIn != nil { signInView }
                else if manager.cliMissing { prompt("Claude Code n'est pas installé", "Tokenotch s'en sert pour se connecter et lire ta consommation.") {
                    Button("Installer Claude Code") { NSWorkspace.shared.open(URL(string: "https://code.claude.com/docs/en/setup")!) } } }
                else if store.signedOut || store.expired { prompt(store.expired ? "Ta connexion a expiré" : "Connecte-toi pour voir ta consommation",
                    "Ouvre la page de connexion de Claude dans ton navigateur.") {
                    Button("Se connecter") { manager.beginSignIn(store) }
                    Button("Utiliser le SSO") { manager.beginSignIn(store, sso: true) } } }
                else { meters }

                HStack(spacing: 9) {
                    HStack(spacing: 6) {
                        Circle().fill(store.error != nil || manager.notice != nil ? theme.alert : store.claudeRunning ? theme.green : theme.muted.opacity(0.6)).frame(width: 6, height: 6)
                            .help(store.claudeRunning ? "Claude est ouvert" : "Claude est fermé")
                        Text(manager.notice ?? store.error ?? status(ctx.date)).monospacedDigit().lineLimit(2)
                    }
                    .font(.system(size: 11)).foregroundStyle(theme.muted)
                    Spacer()
                    Button { manager.refresh(.manual) } label: {
                        Image(systemName: "arrow.clockwise")
                            .rotationEffect(.degrees(store.refreshing && !reduceMotion ? 360 : 0))
                            .animation(store.refreshing ? .linear(duration: 0.9).repeatForever(autoreverses: false) : .default, value: store.refreshing)
                    }
                    .disabled(store.refreshing).help("Actualiser").accessibilityLabel("Actualiser")
                    Button { NSWorkspace.shared.open(claudeAppURL ?? URL(string: "https://claude.ai")!) } label: { Image(systemName: "arrow.up.forward.app") }
                        .help("Ouvrir Claude").accessibilityLabel("Ouvrir Claude")
                    Menu {
                        Picker("Deuxième jauge de la barre des menus", selection: $secondBar) {
                            Text("Mois").tag("month"); Text("Session en cours").tag("session")
                        }
                        Toggle("Suivi en direct avec Claude Code", isOn: Binding(get: { manager.liveOn }, set: { manager.setLive($0) }))
                        Toggle("Ouvrir au démarrage", isOn: Binding(get: { atLogin }, set: { on in
                            if on { try? SMAppService.mainApp.register() } else { try? SMAppService.mainApp.unregister() }
                            atLogin = SMAppService.mainApp.status == .enabled
                        }))
                        Divider()
                        Button("Quitter") { NSApp.terminate(nil) }
                    } label: { Image(systemName: "gearshape") }
                    .menuStyle(.button).menuIndicator(.hidden).fixedSize().help("Réglages").accessibilityLabel("Réglages")
                }
                .buttonStyle(RoundButton()).font(.system(size: 12))
            }
            .padding(16)
        }
    }

    @ViewBuilder private var meters: some View {
        meter("Semaine", resets(store.weekly), store.weekly?.percent,
              caption: store.shares.isEmpty ? nil
                : store.shares.map { "\($0.name) \(Int($0.percentOfLimit)) %" }.joined(separator: "  ·  "),
              pace: elapsed(store.weekly, 7 * 86400))
            .help("Le repère montre où en est la semaine.")
        meter("Mois", "estimé depuis le \(store.month.since().formatted(.dateTime.month(.abbreviated).day().locale(french)))",
              store.weekly == nil ? nil : store.month.percent(), pace: monthElapsed)
            .help("Claude n'a pas de limite mensuelle. L'app compare la consommation qu'elle a vue à un mois de quotas hebdomadaires.")
        meter("Session", resets(store.session), store.session?.percent, pace: elapsed(store.session, 5 * 3600))
            .help("Le repère montre où en est la session de 5 heures.")
        if let c = store.credits { meter("Crédits", "supplément ce mois-ci", c.percent) }
    }

    private func status(_ now: Date) -> String {
        if manager.signIn != nil { return "Connexion en attente" }
        if manager.cliMissing || store.signedOut || store.expired { return "Pas de suivi" }
        return store.fetchedAt.map { (store.isLive ? "En direct · " : "Actualisé ") + ago($0, now) } ?? "Actualisation…"
    }

    private func label(_ s: UsageStore) -> String {
        if s.signedOut { return s.dir == nil ? "Claude Code (déconnecté)" : "Déconnecté" }
        let who = s.account.email.isEmpty ? s.account.name : s.account.email
        return who + (s.weekly.map { "  ·  \(Int($0.percent.rounded())) % cette semaine" } ?? "")
    }

    private var accountMenu: some View {
        Menu {
            ForEach(manager.stores, id: \.id) { s in
                Toggle(label(s), isOn: Binding(get: { s === store }, set: { _ in manager.select(s) }))
            }
            Divider()
            Menu("Ajouter un compte") {
                Button("Abonnement Claude…") { manager.beginSignIn() }
                Button("Connexion d'entreprise (SSO)…") { manager.beginSignIn(sso: true) }
            }.disabled(manager.signIn != nil || manager.cliMissing)
            let added = manager.stores.filter { $0.dir != nil }
            if !added.isEmpty {
                Menu("Retirer un compte") {
                    ForEach(added, id: \.id) { s in Button(s.signedOut ? "Déconnecté" : s.account.email) { manager.remove(s) } }
                }
            }
        } label: {
            HStack(spacing: 4) {
                Text(store.signedOut ? "Claude" : store.account.name).font(.system(size: 13, weight: .semibold)).lineLimit(1)
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 8, weight: .bold)).opacity(0.7)
            }.contentShape(Rectangle())
        }
        .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden)
        .help("Changer de compte ou en ajouter un").accessibilityLabel("Compte : \(store.account.name)")
    }

    private func prompt(_ title: String, _ detail: String, @ViewBuilder buttons: () -> some View) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(title).font(.system(size: 12, weight: .semibold))
            Text(detail).font(.system(size: 11)).foregroundStyle(theme.muted).fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) { buttons() }.buttonStyle(PillButton()).padding(.top, 6)
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(13)
        .background(Raised(shape: RoundedRectangle(cornerRadius: 16, style: .continuous)))
    }

    private var signInView: some View {
        prompt("Termine la connexion dans ton navigateur",
               "C'est le compte Claude de ton navigateur qui sera utilisé. Pour un autre compte, ouvre le lien dans une fenêtre privée, puis colle le code affiché.") {
            Button("Copier le lien") {
                guard let u = manager.signIn?.url else { return }
                NSPasteboard.general.clearContents(); NSPasteboard.general.setString(u.absoluteString, forType: .string)
            }.disabled(manager.signIn?.url == nil)
            Button("Coller le code") { manager.submit(code: NSPasteboard.general.string(forType: .string) ?? "") }
            Button("Annuler") { manager.cancelSignIn() }
        }
    }

    private func ago(_ d: Date, _ now: Date) -> String {
        let s = max(0, Int(now.timeIntervalSince(d)))
        return s < 60 ? "il y a \(s) s" : s < 3600 ? "il y a \(s / 60) min" : "il y a \(s / 3600) h"
    }
}
