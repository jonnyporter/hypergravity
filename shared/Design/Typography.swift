import CoreText
import SwiftUI

/// Geist for everything, Geist Mono for file names, code and numbers that count, Newsreader
/// for the app's own name. All sizes follow the text size setting.
enum HGFonts {
    /// Makes the bundled fonts available to the running app. No Info.plist entry is needed, so
    /// the phone and the Mac do it the same way.
    static let register: Void = {
        let names = ["Geist-Regular", "GeistMono-Regular", "Newsreader-Regular", "Newsreader-Italic"]
        for name in names {
            guard let url = Bundle.main.url(forResource: name, withExtension: "ttf") else { continue }
            CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
        }
    }()
}

/// A size with the line height and spacing that belong to it.
struct TypeStyle: Sendable {
    enum Face: Sendable { case sans, mono, serif }

    let face: Face
    let size: CGFloat
    var weight: Font.Weight = .regular
    /// As a multiple of the size.
    var lineHeight: CGFloat = 1.4
    var tracking: CGFloat = 0

    #if HG_TESTING
    // macOS does not scale custom fonts with the iOS Dynamic Type environment.
    private static let bookScale: CGFloat = ProcessInfo.processInfo.environment["HG_BOOK_VARIANT"] == "large" ? 1.35 : 1
    #endif

    var font: Font {
        #if HG_TESTING
        let size = self.size * Self.bookScale
        #endif
        _ = HGFonts.register
        let name: String
        switch face {
        case .sans: name = "Geist-Regular"
        case .mono: name = "GeistMono-Regular"
        case .serif: name = "Newsreader16pt-Regular"
        }
        let font = Font.custom(name, size: size, relativeTo: textStyle)
        return weight == .regular ? font : font.weight(weight)
    }

    /// The system style whose growth this size follows.
    var textStyle: Font.TextStyle {
        switch size {
        case 32...: return .largeTitle
        case 25...: return .title
        case 21...: return .title2
        case 18...: return .title3
        case 17...: return .body
        case 15.5...: return .callout
        case 14.5...: return .subheadline
        default: return .footnote
        }
    }

    /// What has to be added between lines, since the fonts bring a line height of their own.
    var lineSpacing: CGFloat { max(0, (lineHeight - (face == .serif ? 1.0 : 1.3)) * size) }

    // The app's name.
    static let brand = TypeStyle(face: .serif, size: 28, lineHeight: 1.2, tracking: -0.42)
    static let brandLarge = TypeStyle(face: .serif, size: 46, lineHeight: 1.05, tracking: -0.92)
    static let serifTitle = TypeStyle(face: .serif, size: 36, lineHeight: 1.1, tracking: -0.72)

    /// The one big sentence of a screen: a question, what changed.
    static let headline = TypeStyle(face: .sans, size: 28, weight: .medium, lineHeight: 1.2, tracking: -0.56)
    static let sheetTitle = TypeStyle(face: .sans, size: 26, weight: .medium, lineHeight: 1.2, tracking: -0.52)
    static let title = TypeStyle(face: .sans, size: 24, weight: .medium, lineHeight: 1.25, tracking: -0.36)
    static let heading = TypeStyle(face: .sans, size: 21, weight: .medium, lineHeight: 1.25, tracking: -0.21)
    static let name = TypeStyle(face: .sans, size: 19, weight: .medium, lineHeight: 1.3)
    static let bar = TypeStyle(face: .sans, size: 17, weight: .medium, lineHeight: 1.3)
    static let lead = TypeStyle(face: .sans, size: 17, lineHeight: 1.5)
    static let body = TypeStyle(face: .sans, size: 16, lineHeight: 1.5)
    static let row = TypeStyle(face: .sans, size: 16, lineHeight: 1.35)
    static let rowStrong = TypeStyle(face: .sans, size: 16, weight: .medium, lineHeight: 1.35)
    static let button = TypeStyle(face: .sans, size: 16, weight: .medium, lineHeight: 1.3)
    static let small = TypeStyle(face: .sans, size: 15, lineHeight: 1.45)
    static let smallStrong = TypeStyle(face: .sans, size: 15, weight: .medium, lineHeight: 1.45)
    static let label = TypeStyle(face: .sans, size: 14, lineHeight: 1.4)

    static let mono = TypeStyle(face: .mono, size: 14, lineHeight: 1.4)
    /// Inside a sentence, where the mono face looks a little larger than the text around it.
    static let monoInline = TypeStyle(face: .mono, size: 13.5, lineHeight: 1.4)
    static let monoSmall = TypeStyle(face: .mono, size: 13, lineHeight: 1.4)
}

extension View {
    func type(_ style: TypeStyle) -> some View {
        font(style.font)
            .tracking(style.tracking)
            .lineSpacing(style.lineSpacing)
    }
}

extension Text {
    /// For a piece of a sentence that differs from the rest of it. The color has no default:
    /// without it this would be taken for whole texts too, and they would lose their line height.
    func type(_ style: TypeStyle, _ color: Color) -> Text {
        font(style.font).tracking(style.tracking).foregroundStyle(color)
    }

    /// A file name, a command or a path inside a sentence.
    static func code(_ string: String, _ color: Color = HG.ink) -> Text {
        Text(verbatim: string).type(.monoInline, color)
    }

    /// A sentence of the Mac, with its code between backticks.
    static func marked(_ line: String, code: TypeStyle = .monoInline, _ color: Color = HG.ink) -> Text {
        let parts = line.split(separator: "`", omittingEmptySubsequences: false)
        // A mark without a second one is only a character.
        guard parts.count > 1, parts.count % 2 == 1 else { return Text(verbatim: line) }
        return parts.enumerated().reduce(Text(verbatim: "")) { text, part in
            let words = Text(verbatim: String(part.element))
            return text + (part.offset % 2 == 1 ? words.type(code, color) : words)
        }
    }
}
