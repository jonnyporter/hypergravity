import Observation
import SwiftUI

// MARK: - One colour

/// An opaque sRGB colour that can be measured, mixed and stored.
struct RGB: Hashable, Sendable {
    var red: Double
    var green: Double
    var blue: Double

    init(red: Double, green: Double, blue: Double) {
        self.red = min(max(red, 0), 1)
        self.green = min(max(green, 0), 1)
        self.blue = min(max(blue, 0), 1)
    }

    init(_ hex: UInt32) {
        self.init(
            red: Double((hex >> 16) & 0xff) / 255,
            green: Double((hex >> 8) & 0xff) / 255,
            blue: Double(hex & 0xff) / 255
        )
    }

    init(_ color: Color) {
        let resolved = color.resolve(in: EnvironmentValues())
        self.init(red: Double(resolved.red), green: Double(resolved.green), blue: Double(resolved.blue))
    }

    var hex: UInt32 {
        let parts = [red, green, blue].map { UInt32(($0 * 255).rounded()) }
        return parts[0] << 16 | parts[1] << 8 | parts[2]
    }

    var color: Color { Color(.sRGB, red: red, green: green, blue: blue, opacity: 1) }

    private var linear: SIMD3<Double> {
        func open(_ v: Double) -> Double { v <= 0.04045 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4) }
        return SIMD3(open(red), open(green), open(blue))
    }

    var luminance: Double {
        let l = linear
        return 0.2126 * l.x + 0.7152 * l.y + 0.0722 * l.z
    }

    /// The WCAG contrast ratio, 1...21.
    func contrast(with other: RGB) -> Double {
        let a = luminance, b = other.luminance
        return (max(a, b) + 0.05) / (min(a, b) + 0.05)
    }

    func mixed(with other: RGB, _ amount: Double) -> RGB {
        RGB(
            red: red + (other.red - red) * amount,
            green: green + (other.green - green) * amount,
            blue: blue + (other.blue - blue) * amount
        )
    }

    /// This colour, moved as little as possible toward white or black until it reads on all of
    /// the given backgrounds.
    func readable(on backgrounds: [RGB], ratio: Double = 4.5) -> RGB {
        func passes(_ c: RGB) -> Bool { backgrounds.allSatisfy { c.contrast(with: $0) >= ratio } }
        if passes(self) { return self }
        for step in 1...50 {
            let amount = Double(step) / 50
            for end in [RGB(0xffffff), RGB(0x000000)] {
                // Rounded to what a screen shows, so the measured value is the shown one.
                let moved = RGB(mixed(with: end, amount).hex)
                if passes(moved) { return moved }
            }
        }
        return luminanceIsHigh(backgrounds) ? RGB(0x000000) : RGB(0xffffff)
    }

    private func luminanceIsHigh(_ backgrounds: [RGB]) -> Bool {
        (backgrounds.map(\.luminance).max() ?? 0) > 0.18
    }

    /// How different two colours look, in OKLab. Around 0.02 is just visible.
    func distance(to other: RGB) -> Double {
        let d = oklab - other.oklab
        return (d * d).sum().squareRoot()
    }

    private var oklab: SIMD3<Double> {
        let c = linear
        let l = cbrt(0.4122214708 * c.x + 0.5363325363 * c.y + 0.0514459929 * c.z)
        let m = cbrt(0.2119034982 * c.x + 0.6806995451 * c.y + 0.1073969566 * c.z)
        let s = cbrt(0.0883024619 * c.x + 0.2817188376 * c.y + 0.6299787005 * c.z)
        return SIMD3(
            0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
        )
    }
}

extension RGB: Codable {
    init(from decoder: Decoder) throws {
        self.init(try decoder.singleValueContainer().decode(UInt32.self))
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(hex)
    }
}

// MARK: - What the person chose

/// The choices on the Colors screen. Everything else is worked out from them.
struct ColorSettings: Codable, Equatable, Sendable {
    enum Accent: String, Codable, CaseIterable, Identifiable, Sendable {
        case indigo, blue, teal, green, amber, rose, own

        var id: String { rawValue }

        var name: String {
            switch self {
            case .indigo: return GlanceCopy.labelIndigo
            case .blue: return GlanceCopy.labelBlue
            case .teal: return GlanceCopy.labelTeal
            case .green: return GlanceCopy.labelGreen
            case .amber: return GlanceCopy.labelAmber
            case .rose: return GlanceCopy.labelRose
            case .own: return GlanceCopy.labelCustom2
            }
        }

        /// `nil` for a colour of one's own.
        var preset: RGB? {
            switch self {
            case .indigo: return RGB(0x9297ff)
            case .blue: return RGB(0x6fb1ff)
            case .teal: return RGB(0x4cc4b0)
            case .green: return RGB(0x7ccf7a)
            case .amber: return RGB(0xe6b155)
            case .rose: return RGB(0xf08bb0)
            case .own: return nil
            }
        }
    }

    enum Background: String, Codable, CaseIterable, Identifiable, Sendable {
        case night, black, slate

        var id: String { rawValue }

        var name: String {
            switch self {
            case .night: return GlanceCopy.labelNight
            case .black: return GlanceCopy.labelBlack
            case .slate: return GlanceCopy.labelSlate
            }
        }
    }

    enum ChangedLines: String, Codable, CaseIterable, Identifiable, Sendable {
        case greenAndRed, blueAndOrange, app, own

        var id: String { rawValue }

        var note: String? {
            switch self {
            case .blueAndOrange: return GlanceCopy.labelEasierForRedGreenColorBlindness
            case .greenAndRed, .app, .own: return nil
            }
        }
    }

    var accent: Accent = .indigo
    var ownAccent = RGB(0x9297ff)
    var editorBackground: RGB?
    var editorForeground: RGB?
    var background: Background = .night
    /// 0 is warm, about a half is white, 1 is blue.
    var holeBlueness: Double = 0
    var changedLines: ChangedLines = .greenAndRed
    var ownAdded = RGB(0x6fd394)
    var ownRemoved = RGB(0xff8a87)

    static let original = ColorSettings()

    init() {}

    /// A value this version does not know falls back on its own, so the other choices stay.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        func value<T: Decodable>(_ key: CodingKeys, _ fallback: T) -> T {
            (try? c.decodeIfPresent(T.self, forKey: key)) ?? fallback
        }
        accent = value(.accent, accent)
        ownAccent = value(.ownAccent, ownAccent)
        editorBackground = try? c.decode(RGB.self, forKey: .editorBackground)
        editorForeground = try? c.decode(RGB.self, forKey: .editorForeground)
        background = value(.background, background)
        holeBlueness = min(max(value(.holeBlueness, holeBlueness), 0), 1)
        changedLines = value(.changedLines, changedLines)
        ownAdded = value(.ownAdded, ownAdded)
        ownRemoved = value(.ownRemoved, ownRemoved)
    }

    var adjustsCustomContrast: Bool {
        let palette = Palette(self)
        return (accent == .own && palette.accentText != ownAccent)
            || (changedLines == .own && (palette.added.sign != ownAdded || palette.removed.sign != ownRemoved))
            || (editorForeground.map { $0 != palette.ink } ?? false)
    }

    var chosenAccent: RGB { accent.preset ?? ownAccent }

    /// Where the black hole's slider stands, in a word.
    var holeName: String {
        switch holeBlueness {
        case ..<0.3: return GlanceCopy.labelWarm
        case ...0.7: return GlanceCopy.labelWhite
        default: return GlanceCopy.labelBlue
        }
    }
}

// MARK: - The colours in use

/// Every colour the app draws with, worked out from the choices. Text colours reach 4.5:1 on
/// the surfaces they stand on, for every choice.
struct Palette: Equatable, Sendable {
    /// The colours of one kind of changed line.
    struct Line: Equatable, Sendable {
        /// Behind the line.
        let back: RGB
        /// The + or - sign, and counts like +12.
        let sign: RGB
    }

    let background: RGB
    let raised: RGB
    let rule: RGB
    let code: RGB

    let ink: RGB
    let muted: RGB
    let dim: RGB

    /// Fills: the main button, a chosen mark, the model's part of the memory ring.
    let accent: RGB
    /// The accent as text or a thin line.
    let accentText: RGB
    /// A chosen segment, your own messages.
    let accentSoft: RGB
    /// Text on the accent.
    let onAccent: RGB

    /// The dot that goes round while something works.
    let dot: RGB
    /// Stop, a failure, a warning.
    let bad: RGB
    let badName: String
    let badSoft: RGB

    let added: Line
    let removed: Line

    /// The colours of code. Quiet, because it is read for hours, and none so near another that it
    /// could be taken for it.
    struct Code: Equatable, Sendable {
        let keyword: RGB
        let string: RGB
        let number: RGB
        let key: RGB
        let comment: RGB

        var all: [RGB] { [keyword, string, number, key, comment] }
    }

    let codeParts: Code

    /// The black hole's temperature.
    let kelvin: Double

    init(_ settings: ColorSettings = .original) {
        let night = RGB(0x0a0a0e)
        if let surface = settings.editorBackground {
            // Keep the app's dark surfaces, including when importing a light theme.
            let base = surface.luminance <= 0.045 ? surface : surface.mixed(with: night, 0.84)
            background = base
            code = base
            raised = base.mixed(with: RGB(0xffffff), 0.04)
            rule = base.mixed(with: RGB(0xffffff), 0.14)
        } else {
            switch settings.background {
            case .night:
                background = night
                raised = RGB(0x15151b)
                rule = RGB(0x26262d)
                code = RGB(0x101015)
            case .black:
                background = RGB(0x000000)
                raised = RGB(0x111116)
                rule = RGB(0x232329)
                code = RGB(0x0a0a0d)
            case .slate:
                background = RGB(0x14171c)
                raised = RGB(0x1f232a)
                rule = RGB(0x30353e)
                code = RGB(0x1a1e24)
            }
        }

        dim = RGB(0x87858f).readable(on: [background, raised, code])

        // A very dark colour would vanish on the background, so it is lifted until the button
        // stands out. The label on it is whichever of dark and light reads better.
        let accent = settings.chosenAccent.readable(on: [background, raised, code], ratio: 3)
        self.accent = accent
        accentText = accent.readable(on: [background, raised, code])
        onAccent = [night, RGB(0xffffff), RGB(0x000000)].first { $0.contrast(with: accent) >= 4.5 } ?? night
        let isOriginal = settings.editorBackground == nil && settings.accent == .indigo && settings.background == .night
        let accentSoft = isOriginal ? RGB(0x1f2040) : background.mixed(with: accent, 0.17)
        self.accentSoft = accentSoft

        // Stop and Approve must never look alike, so the warning colour gives way to an accent
        // that comes too close to it.
        func apart(_ candidates: [RGB]) -> RGB {
            candidates.first { $0.distance(to: accent) >= Self.apart } ?? candidates.max {
                $0.distance(to: accent) < $1.distance(to: accent)
            } ?? candidates[0]
        }
        let coral = RGB(0xff7a60), yellow = RGB(0xffb545), pink = RGB(0xff86c8)
        let warning = apart([coral, yellow, pink])
        badName = warning == yellow ? "yellow" : (warning == pink ? "pink" : "coral")
        let bad = warning.readable(on: [background, raised, code])
        self.bad = bad
        badSoft = bad == coral && settings.background == .night && settings.editorBackground == nil ? RGB(0x38201d) : code.mixed(with: bad, 0.17)
        dot = apart([RGB(0xff5a3c), RGB(0xffc53d), RGB(0xeceae3)])
            .readable(on: [background, raised, code], ratio: 3)

        let surfaces = [background, raised, code]
        muted = RGB(0xaba9b0).readable(on: surfaces + [accentSoft, badSoft])
        let muted = self.muted
        func line(from color: RGB) -> Line {
            // A fifth of the color, or less where the line numbers could no longer be read.
            let back = stride(from: 0.2, to: 0, by: -0.01)
                .lazy
                .map { RGB(surfaces[2].mixed(with: color, $0).hex) }
                .first { muted.contrast(with: $0) >= 4.5 } ?? surfaces[2]
            return Line(back: back, sign: color.readable(on: surfaces + [back]))
        }
        switch settings.changedLines {
        case .greenAndRed:
            added = Line(back: RGB(0x11301f), sign: RGB(0x6fd394))
            removed = Line(back: RGB(0x3b191b), sign: RGB(0xff8a87))
        case .blueAndOrange:
            added = line(from: RGB(0x7db4ff))
            removed = line(from: RGB(0xffb067))
        case .app:
            added = Line(back: accentSoft, sign: accentText.readable(on: surfaces + [accentSoft]))
            removed = Line(back: badSoft, sign: bad.readable(on: surfaces + [badSoft]))
        case .own:
            added = line(from: settings.ownAdded)
            removed = line(from: settings.ownRemoved)
        }

        // Code also stands on lines that were added or removed.
        ink = (settings.editorForeground ?? RGB(0xeceae3)).readable(
            on: surfaces + [added.back, removed.back, accentSoft, badSoft]
        )
        let fields = [code, added.back, removed.back], ink = self.ink
        var used = [ink, dim]
        func own(_ candidates: [UInt32]) -> RGB {
            let colors = candidates.map { RGB($0).readable(on: fields) }
            func room(_ color: RGB) -> Double { used.map { $0.distance(to: color) }.min() ?? 1 }
            let color = colors.first { room($0) >= Self.apartInCode } ?? colors.max { room($0) < room($1) } ?? ink
            used.append(color)
            return color
        }
        codeParts = Code(
            keyword: own([accentText.mixed(with: ink, 0.2).hex, 0xa9acf7, 0x8fb8f0]),
            string: own([0xdcb98a, 0xa5c99a, 0xd8a7a0]),
            number: own([0x86c9bd, 0xd3a4d6, 0xb9c97e]),
            key: own([0x93bfe6, 0xe0a9b8, 0xbfc58a]),
            comment: dim.readable(on: fields)
        )

        // Even steps to the eye are even steps in the logarithm of the temperature.
        kelvin = Self.warmest * pow(Self.bluest / Self.warmest, settings.holeBlueness)
    }

    static let apart = 0.1
    static let apartInCode = 0.055
    static let warmest = 5600.0
    static let bluest = 26000.0
}

// MARK: - Keeping them

/// Holds the choices, keeps them on this device and hands out the colours. A view that reads
/// a colour through `HG` is drawn again when the choice changes.
@Observable
final class ColorStore {
    nonisolated(unsafe) static let shared = ColorStore()

    var settings: ColorSettings {
        didSet {
            guard settings != oldValue else { return }
            palette = Palette(settings)
            save()
        }
    }
    private(set) var palette: Palette

    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let sharedDefaults: UserDefaults?
    static let key = "HypergravityColors"
    #if os(macOS)
    static let appGroup = "group.net.oovra.hypergravity.mac"
    #else
    static let appGroup = "group.net.oovra.hypergravity"
    #endif

    static var defaultSharedDefaults: UserDefaults? {
        #if os(iOS) || HYPERGRAVITY_WIDGETS
        UserDefaults(suiteName: appGroup)
        #else
        nil
        #endif
    }

    init(defaults: UserDefaults = .standard, sharedDefaults: UserDefaults? = ColorStore.defaultSharedDefaults) {
        self.defaults = defaults
        self.sharedDefaults = sharedDefaults
        let stored: ColorSettings
        var shouldMirror = false
        if let data = defaults.data(forKey: Self.key) {
            if let decoded = try? JSONDecoder().decode(ColorSettings.self, from: data) {
                stored = decoded
                shouldMirror = true
            } else {
                stored = .original
            }
        } else if let sharedDefaults, let data = sharedDefaults.data(forKey: Self.key) {
            stored = (try? JSONDecoder().decode(ColorSettings.self, from: data)) ?? .original
        } else {
            stored = .original
        }
        settings = stored
        palette = Palette(stored)
        if shouldMirror { mirror(stored) }
    }

    func reset() { settings = .original }

    private static func load(from store: UserDefaults) -> ColorSettings? {
        store.data(forKey: key)
            .flatMap { try? JSONDecoder().decode(ColorSettings.self, from: $0) }
    }

    private func save() {
        Self.write(settings, to: defaults)
        if let sharedDefaults {
            Self.write(settings, to: sharedDefaults)
        }
    }

    private func mirror(_ value: ColorSettings) {
        guard let sharedDefaults else { return }
        if value == .original {
            if sharedDefaults.object(forKey: Self.key) != nil {
                sharedDefaults.removeObject(forKey: Self.key)
            }
        } else if Self.load(from: sharedDefaults) != value {
            Self.write(value, to: sharedDefaults)
        }
    }

    private static func write(_ value: ColorSettings, to store: UserDefaults) {
        if value == .original {
            store.removeObject(forKey: key)
        } else if let data = try? JSONEncoder().encode(value) {
            store.set(data, forKey: key)
        }
    }
}

/// The colours, by the names the screens use.
enum HG {
    private static var palette: Palette { ColorStore.shared.palette }

    static var background: Color { palette.background.color }
    /// A card, the message box, a sheet.
    static var raised: Color { palette.raised.color }
    static var rule: Color { palette.rule.color }
    static var code: Color { palette.code.color }

    static var ink: Color { palette.ink.color }
    static var muted: Color { palette.muted.color }
    static var dim: Color { palette.dim.color }

    static var accent: Color { palette.accent.color }
    static var accentText: Color { palette.accentText.color }
    static var accentSoft: Color { palette.accentSoft.color }
    static var onAccent: Color { palette.onAccent.color }

    static var dot: Color { palette.dot.color }
    static var bad: Color { palette.bad.color }
    static var badSoft: Color { palette.badSoft.color }

    static var added: Color { palette.added.sign.color }
    static var addedBack: Color { palette.added.back.color }
    static var removed: Color { palette.removed.sign.color }
    static var removedBack: Color { palette.removed.back.color }

    static var holeKelvin: Double { palette.kelvin }
    /// All colours at once, for what mixes its own from them.
    static var shown: Palette { palette }
}
