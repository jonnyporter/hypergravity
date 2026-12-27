import Foundation
import Testing
@testable import Shared

/// Presets and colors of one's own at the edges: black, white, grey, the pure ones, and the
/// app's own warning and background colors.
private let extremes: [UInt32] = [
    0x000000, 0xffffff, 0x808080, 0x0a0a0e, 0x14171c, 0xff0000, 0x00ff00, 0x0000ff, 0xffff00,
    0x00ffff, 0xff00ff, 0xff7a60, 0xffb545, 0xff86c8, 0x3b191b, 0x11301f, 0x200000, 0x000020,
]

private func allSettings() -> [ColorSettings] {
    var result: [ColorSettings] = []
    for background in ColorSettings.Background.allCases {
        for lines in ColorSettings.ChangedLines.allCases {
            for accent in ColorSettings.Accent.allCases where accent != .own {
                var settings = ColorSettings()
                settings.background = background
                settings.changedLines = lines
                settings.accent = accent
                result.append(settings)
            }
            for (index, own) in extremes.enumerated() {
                var settings = ColorSettings()
                settings.background = background
                settings.changedLines = lines
                settings.accent = .own
                settings.ownAccent = RGB(own)
                settings.ownAdded = RGB(own)
                settings.ownRemoved = RGB(extremes[(index + 7) % extremes.count])
                result.append(settings)
            }
        }
    }
    return result
}

struct PaletteTests {
    @Test func importOnlyLiteralThemeColors() throws {
        let data = Data(#"""
        {
          // An extension can specify more things than we read.
          "include": "missing.json", "command": "ignored",
          "colors": {"focusBorder": "#abc", "editor.background":"#181820",
                     "editor.foreground":"#181821", "editorGutter.addedBackground":"#1248aaff",},
        }
        """#.utf8)
        let settings = try EditorTheme.read(data).applying(to: .original)
        #expect(settings.chosenAccent == RGB(0xaabbcc))
        #expect(settings.ownAdded == RGB(0x1248aa))
        let palette = Palette(settings)
        #expect(palette.background == RGB(0x181820))
        #expect(palette.ink.contrast(with: palette.background) >= 4.5)
        #expect(try JSONDecoder().decode(ColorSettings.self, from: JSONEncoder().encode(settings)) == settings)
        #expect(throws: Error.self) { try EditorTheme.read(Data(count: EditorTheme.limit + 1)) }
        #expect(throws: Error.self) {
            try EditorTheme.read(Data(#"{"colors":{"focusBorder":"command:test"}}"#.utf8)).applying(to: .original)
        }
    }

    @Test func theOriginalColorsAreTheOnesOnTheBoards() {
        let palette = Palette()
        #expect(palette.background.hex == 0x0a0a0e)
        #expect(palette.raised.hex == 0x15151b)
        #expect(palette.ink.hex == 0xeceae3)
        #expect(palette.muted.hex == 0xaba9b0)
        #expect(palette.dim.hex == 0x87858f)
        #expect(palette.accent.hex == 0x9297ff)
        #expect(palette.accentText.hex == 0x9297ff)
        #expect(palette.accentSoft.hex == 0x1f2040)
        #expect(palette.onAccent.hex == 0x0a0a0e)
        #expect(palette.bad.hex == 0xff7a60)
        #expect(palette.dot.hex == 0xff5a3c)
        #expect(palette.added.back.hex == 0x11301f)
        #expect(palette.added.sign.hex == 0x6fd394)
        #expect(palette.removed.back.hex == 0x3b191b)
        #expect(palette.removed.sign.hex == 0xff8a87)
        #expect(palette.kelvin == 5600)
    }

    @Test func keepsCustomColorsAndExplainsLowContrast() {
        var settings = ColorSettings()
        #expect(!settings.adjustsCustomContrast)
        settings.accent = .own
        settings.ownAccent = RGB(0xffffff)
        #expect(!settings.adjustsCustomContrast)
        settings.ownAccent = Palette().background
        #expect(settings.adjustsCustomContrast)
        #expect(settings.ownAccent == Palette().background)
        settings.accent = .indigo
        settings.changedLines = .own
        settings.ownRemoved = Palette().code
        #expect(settings.adjustsCustomContrast)
    }

    @Test func everyChoiceCanBeRead() {
        for settings in allSettings() {
            let p = Palette(settings)
            let surfaces = [p.background, p.raised, p.code]
            for text in [p.ink, p.muted, p.dim, p.bad] {
                for surface in surfaces { #expect(text.contrast(with: surface) >= 4.5, "\(settings)") }
            }
            #expect(p.accentText.contrast(with: p.background) >= 4.5, "\(settings)")
            #expect(p.accentText.contrast(with: p.raised) >= 4.5, "\(settings)")
            #expect(p.onAccent.contrast(with: p.accent) >= 4.5, "\(settings)")
            #expect(p.ink.contrast(with: p.accentSoft) >= 4.5, "\(settings)")
            #expect(p.accent.contrast(with: p.background) >= 3, "\(settings)")
            for ground in [p.background, p.raised, p.code] {
                #expect(p.dot.contrast(with: ground) >= 3, "Activity mark, \(settings)")
                #expect(p.accent.contrast(with: ground) >= 3, "Selection, \(settings)")
                #expect(p.accentText.contrast(with: ground) >= 4.5, "Link, \(settings)")
            }
            for ground in [p.badSoft, p.accentSoft] {
                #expect(p.muted.contrast(with: ground) >= 4.5, "Secondary text, \(settings)")
            }
            for line in [p.added, p.removed] {
                #expect(p.ink.contrast(with: line.back) >= 4.5, "\(settings)")
                #expect(p.muted.contrast(with: line.back) >= 4.5, "\(settings)")
                #expect(line.sign.contrast(with: line.back) >= 4.5, "\(settings)")
                for surface in surfaces { #expect(line.sign.contrast(with: surface) >= 4.5, "\(settings)") }
            }
        }
    }

    @Test func approveAndStopNeverLookAlike() {
        for settings in allSettings() {
            let p = Palette(settings)
            #expect(p.bad.distance(to: p.accent) >= Palette.apart, "\(settings)")
            #expect(p.dot.distance(to: p.accent) >= Palette.apart, "\(settings)")
        }
    }

    @Test func theBlackHoleGoesFromWarmToBlue() {
        var settings = ColorSettings()
        #expect(settings.holeName == "Warm")
        settings.holeBlueness = 0.5
        #expect(settings.holeName == "White")
        #expect((11000...13500).contains(Palette(settings).kelvin))
        settings.holeBlueness = 1
        #expect(settings.holeName == "Blue")
        #expect(abs(Palette(settings).kelvin - 26000) < 1)
    }
}

struct ColorStoreTests {
    private func withDefaults(_ body: (UserDefaults) throws -> Void) rethrows {
        try TestDefaults.with(body)
    }

    @Test func choicesAreKeptAndComeBack() {
        withDefaults { defaults in
            let store = ColorStore(defaults: defaults)
            store.settings.accent = .own
            store.settings.ownAccent = RGB(0x123456)
            store.settings.background = .slate
            store.settings.holeBlueness = 0.4
            store.settings.changedLines = .own
            store.settings.ownAdded = RGB(0x00aa55)
            store.settings.ownRemoved = RGB(0xaa0055)
            let again = ColorStore(defaults: defaults)
            #expect(again.settings == store.settings)
            #expect(again.palette == store.palette)
            #expect(again.settings.ownAccent.hex == 0x123456)
        }
    }

    @Test func resetForgetsEverything() {
        withDefaults { defaults in
            let store = ColorStore(defaults: defaults)
            store.settings.accent = .teal
            #expect(defaults.data(forKey: ColorStore.key) != nil)
            store.reset()
            #expect(store.palette == Palette())
            #expect(defaults.data(forKey: ColorStore.key) == nil)
            #expect(ColorStore(defaults: defaults).settings == .original)
        }
    }

    @Test func aBrokenOrNewerFileKeepsWhatItCan() {
        withDefaults { defaults in
            defaults.set(Data("not json".utf8), forKey: ColorStore.key)
            #expect(ColorStore(defaults: defaults).settings == .original)
            let newer = #"{"accent":"ultraviolet","background":"slate","holeBlueness":7,"later":true}"#
            defaults.set(Data(newer.utf8), forKey: ColorStore.key)
            let settings = ColorStore(defaults: defaults).settings
            #expect(settings.accent == .indigo)
            #expect(settings.background == .slate)
            #expect(settings.holeBlueness == 1)
        }
    }
}
