import SwiftUI

extension EnvironmentValues {
    /// Between the last button and the bottom safe area. Phones without a home bar need more.
    @Entry var bottomSpace: CGFloat = Space.bottom
}

enum ScreenWidth {
    /// Text does not get wider than this on an iPad or a phone held sideways.
    static let column: CGFloat = 640
}

/// Sizes for what both apps show: for a finger on the phone, for a pointer on the Mac.
enum Sized {
    #if os(macOS)
    static let title = TypeStyle.macTitle
    static let text = TypeStyle.macBody
    /// Letters to be typed somewhere else.
    static let code = TypeStyle(face: .mono, size: 24, weight: .medium, lineHeight: 1.3, tracking: 1)
    static let row = TypeStyle.macRow
    static let strong = TypeStyle.macRowStrong
    static let note = TypeStyle.macNote
    static let mono = TypeStyle.macMono
    static let rowHeight: CGFloat = 32
    static let side: CGFloat = 20
    /// A sign that can be clicked, such as the eye beside a key.
    static let sign: CGFloat = 30
    /// Above and below the letters of a field.
    static let fieldPadding: CGFloat = 5
    /// Above the title of a page.
    static let top: CGFloat = 20
    static let lineHeight: CGFloat = 40
    static let column: CGFloat = .infinity
    /// The line with the facts.
    static let fact = TypeStyle.macMono
    static let factHeight: CGFloat = 22
    static let factLines: CGFloat = 0
    static let factReach: CGFloat = -3
    #else
    static let title = TypeStyle.headline
    static let text = TypeStyle.body
    static let code = TypeStyle(face: .mono, size: 30, weight: .medium, lineHeight: 1.3, tracking: 1)
    static let row = TypeStyle.small
    static let strong = TypeStyle.smallStrong
    static let note = TypeStyle.label
    static let mono = TypeStyle.monoInline
    static let rowHeight: CGFloat = 44
    static let sign: CGFloat = 44
    static let fieldPadding: CGFloat = 11
    static let side = Space.side
    static let top: CGFloat = 12
    static let lineHeight: CGFloat = 48
    static let column = ScreenWidth.column
    static let fact = TypeStyle.monoSmall
    static let factHeight: CGFloat = 36
    /// Two lines of them stand closer together than what a finger may touch around each.
    static let factLines: CGFloat = -13
    static let factReach: CGFloat = -4
    #endif
}

/// How much room a button takes on the phone. On the Mac all are the same.
enum MainButtonSize {
    /// At the bottom of a page.
    case page
    /// In the row above the message field.
    case row
    /// As wide as its words.
    case small
}

extension View {
    /// The button for the thing to do, or an outlined one beside it.
    func mainButton(isFilled: Bool = true, size: MainButtonSize = .page) -> some View {
        #if os(macOS)
        buttonStyle(.macPill(isFilled: isFilled))
        #else
        buttonStyle(.pill(isFilled ? .filled : .outlined, height: size == .page ? 52 : 44, fillsWidth: size != .small))
        #endif
    }

    /// Words that can be pressed.
    func plainButton(_ color: Color = HG.muted, isStrong: Bool = false) -> some View {
        #if os(macOS)
        buttonStyle(.macQuiet(color, isStrong ? .macRowStrong : .macRow, height: 32))
        #else
        buttonStyle(.quiet(color, isStrong ? .smallStrong : .small))
        #endif
    }
}
