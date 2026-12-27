import SwiftUI

extension EnvironmentValues {
    /// A surrounding column may already have provided the page margins.
    @Entry var pageSide: CGFloat = Sized.side

    /// Between the last button and the bottom safe area. Phones without a home bar need more.
    @Entry var bottomSpace: CGFloat = Space.bottom
}

/// The window inside its safe area, before the keyboard takes space.
struct WindowFit: Equatable {
    var size: CGSize = .zero
    /// The strip that a partly closed display keeps free between its halves, in the same place
    /// as `size`. The system says where it is: upright in a wide window, level in a tall one.
    var fold: CGRect?
    var largeText = false

    /// The halves lie one above the other.
    var across: Bool { fold.map { $0.width > $0.height } ?? false }
    /// Between the halves, or the line between two columns.
    var gap: CGFloat { fold.map { across ? $0.height : $0.width } ?? 1 }

    /// The room after an upright fold.
    var pageWidth: CGFloat? { across ? nil : fold.map { max(0, size.width - $0.maxX) } }
    /// The room above a level fold.
    var above: CGFloat? { across ? fold.map { max(0, $0.minY) } : nil }
    /// The room below it.
    var below: CGFloat? { across ? fold.map { max(0, size.height - $0.maxY) } : nil }

    var sidebar: CGFloat? {
        guard !largeText, !across, size.width >= 640, size.height >= 500 else { return nil }
        return fold.map { max(0, $0.minX) } ?? min(320, (size.width * 0.33).rounded())
    }

    /// Nothing stands above the fold on its own while the keyboard covers most of the rest.
    func readingHeight(available: CGFloat) -> CGFloat? {
        guard let above, let fold, available > fold.maxY + 76 else { return nil }
        return above
    }
}

extension EnvironmentValues {
    @Entry var windowFit = WindowFit()
}

/// Keep the detail in the same position in the view tree through every resize.
struct ReadingColumns<Index: View, Detail: View>: View {
    @Environment(\.windowFit) private var fit
    @ViewBuilder let index: () -> Index
    @ViewBuilder let detail: () -> Detail

    var body: some View {
        HStack(spacing: 0) {
            if let width = fit.sidebar {
                index().frame(width: width).clipped()
                // The fold itself parts the halves.
                (fit.fold == nil ? HG.rule : Color.clear)
                    .frame(width: fit.gap)
                    .ignoresSafeArea(.container, edges: .vertical)
            }
            detail().frame(maxWidth: .infinity)
        }
    }
}

/// A single page uses one side of a partially open display. If a keyboard
/// covers the lower half, keep its controls just above the hinge.
struct FoldPage: ViewModifier {
    var columns = false
    var splitVertically = false
    var readsAbove = false
    @Environment(\.windowFit) private var fit

    func body(content: Content) -> some View {
        GeometryReader { area in
            let width = columns && fit.sidebar != nil ? nil : fit.pageWidth
            let split = splitVertically && fit.readingHeight(available: area.size.height) != nil
            let lower = fit.across && !readsAbove && !splitVertically && area.size.height >= fit.size.height - fit.gap / 2
            content
                .frame(maxWidth: width, maxHeight: split ? nil : (lower ? fit.below : fit.above))
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: lower ? .bottom : (width == nil ? .top : .topTrailing))
        }
        .background(HG.background.ignoresSafeArea())
    }
}

enum ScreenWidth {
    /// Text does not get wider than this on an iPad or a phone held sideways.
    static let column: CGFloat = 640
}

/// Sizes for what both apps show: for a finger on the phone, for a pointer on the Mac.
enum Sized {
    /// Separate blocks of content more than the lines or items within one block.
    static let blockGap: CGFloat = 18
    static let itemGap: CGFloat = 8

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
    func pageMargins() -> some View {
        modifier(PageMargins())
    }
}

private struct PageMargins: ViewModifier {
    @Environment(\.pageSide) private var side
    func body(content: Content) -> some View {
        content.environment(\.pageSide, 0).padding(.horizontal, side)
    }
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
