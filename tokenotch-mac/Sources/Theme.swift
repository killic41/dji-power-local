import AppKit
import SwiftUI

/// Le thème « Relief liquide » : ce qui porte une information est bombé, seules les jauges et les
/// puits sont creusés. L'accent est vert, l'orange est réservé aux alertes.
struct Relief {
    let background, well, text, muted: Color
    let raisedTop, raisedBottom: Color          // dégradé des pièces bombées
    let green, greenEnd, greenText: Color       // jauge (début, fin) et texte ou icône
    let sand, alert: Color
    let highlight, shade: Color                 // lumière en haut à gauche, ombre en bas à droite

    static let dark = Relief(
        background: .init(hex: 0x232833), well: .init(hex: 0x161A23), text: .init(hex: 0xECEEF3), muted: .init(hex: 0xA3A9B6),
        raisedTop: .init(hex: 0x343A49), raisedBottom: .init(hex: 0x1F232D),
        green: .init(hex: 0x97D64A), greenEnd: .init(hex: 0x6FB02C), greenText: .init(hex: 0x97D64A),
        sand: .init(hex: 0xD9C58C), alert: .init(hex: 0xE8A46A),
        highlight: .white.opacity(0.12), shade: .init(hex: 0x020308).opacity(0.95))

    static let light = Relief(
        background: .init(hex: 0xE2E7E3), well: .init(hex: 0xCDD6D0), text: .init(hex: 0x1D2421), muted: .init(hex: 0x56625D),
        raisedTop: .init(hex: 0xEDF2EE), raisedBottom: .init(hex: 0xDBE2DD),
        green: .init(hex: 0x6DAF2B), greenEnd: .init(hex: 0x528A1B), greenText: .init(hex: 0x3F6F12),
        sand: .init(hex: 0x8A773E), alert: .init(hex: 0x9A5417),
        highlight: .white, shade: .init(hex: 0x5F766B).opacity(0.52))

    static func of(_ scheme: ColorScheme) -> Relief { scheme == .dark ? dark : light }
}

extension Color {
    init(hex: UInt32) {
        self.init(.sRGB, red: Double(hex >> 16 & 0xFF) / 255, green: Double(hex >> 8 & 0xFF) / 255, blue: Double(hex & 0xFF) / 255)
    }
}

/// Une pièce bombée, sans filet autour. `depth` règle la hauteur du relief, `pressed` l'enfonce.
struct Raised<S: Shape>: View {
    let shape: S
    var depth: CGFloat = 1
    var pressed = false
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        let t = Relief.of(scheme)
        if pressed { Recessed(shape: shape, depth: depth) } else {
            shape.fill(LinearGradient(colors: [t.raisedTop, t.raisedBottom], startPoint: .topLeading, endPoint: .bottomTrailing)
                    .shadow(.inner(color: t.highlight, radius: 0.5, x: 0.75, y: 0.75)))
                .shadow(color: t.highlight, radius: 3.5 * depth, x: -3 * depth, y: -3 * depth)
                .shadow(color: t.shade.opacity(0.8), radius: 4.5 * depth, x: 4 * depth, y: 4.5 * depth)
        }
    }
}

/// Un creux : rail de jauge ou logement d'icône.
struct Recessed<S: Shape>: View {
    let shape: S
    var depth: CGFloat = 1
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        let t = Relief.of(scheme)
        shape.fill(t.well
            .shadow(.inner(color: t.shade, radius: 3 * depth, x: 2.5 * depth, y: 3 * depth))
            .shadow(.inner(color: t.highlight, radius: 2 * depth, x: -1.5 * depth, y: -1.5 * depth)))
    }
}
