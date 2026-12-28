import SwiftUI

/// A page about the work of a session: what there is to see, and below it what can be done.
struct WorkPage<Content: View, Foot: View>: View {
    /// Off where a part of the content scrolls by itself.
    var scrolls = true
    @ViewBuilder let content: Content
    @ViewBuilder let foot: Foot

    @Environment(\.bottomSpace) private var bottomSpace
    @State private var goesOn = false

    var body: some View {
        VStack(spacing: 0) {
            if scrolls {
                ScrollView {
                    page.padding(.bottom, 24).goesOnBelow($goesOn, room: 24)
                }
                .scrollBounceBehavior(.basedOnSize)
            } else {
                page.frame(maxHeight: .infinity, alignment: .top)
            }
            // Without buttons a page that does not scroll keeps its distance to the edge.
            FootSpace(bottom: max(bottomSpace, 12), empty: scrolls ? 0 : max(bottomSpace, Sized.side)) {
                foot
                    .pageMargins()
                    .frame(maxWidth: Sized.column)
            }
            .ruledOff(goesOn)
        }
    }

    private var page: some View {
        content
            .frame(maxWidth: Sized.column, alignment: .leading)
            .frame(maxWidth: .infinity)
    }
}

extension View {
    /// `goesOn` is true while there is more of this below the lower edge of what it scrolls in.
    /// Its last `room` points are empty.
    func goesOnBelow(_ goesOn: Binding<Bool>, room: CGFloat = 0) -> some View {
        onGeometryChange(for: Bool.self) { proxy in
            guard let seen = proxy.bounds(of: .scrollView(axis: .vertical)) else { return false }
            return seen.maxY < proxy.size.height - room - 1
        } action: { goesOn.wrappedValue = $0 }
    }

    /// A line above the foot of a page, as long as the page goes on behind it.
    func ruledOff(_ goesOn: Bool) -> some View {
        background(alignment: .top) {
            GeometryReader { proxy in
                if goesOn, proxy.size.height > 0 { Rule() }
            }
        }
    }
}

/// Room around what stands at the foot of a page. Without anything there the page goes on to the
/// edge of the screen.
private struct FootSpace: Layout {
    let top: CGFloat = 12
    let bottom: CGFloat
    let empty: CGFloat

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let height = subviews.map { $0.sizeThatFits(ProposedViewSize(width: proposal.width, height: nil)).height }.max() ?? 0
        return CGSize(width: proposal.replacingUnspecifiedDimensions().width, height: height > 0 ? top + height + bottom : empty)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        for subview in subviews {
            subview.place(
                at: CGPoint(x: bounds.midX, y: bounds.minY + (bounds.height > 0 ? top : 0)), anchor: .top,
                proposal: ProposedViewSize(width: bounds.width, height: nil)
            )
        }
    }
}

/// The title of such a page and a quieter sentence below it.
struct WorkHead: View {
    let title: String
    var note: String?
    var since: Date?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text.marked(title, code: Sized.mono)
                    .type(Sized.title)
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
                if let since { RunningClock(since: since, color: HG.muted) }
            }
            if let note, !note.isEmpty {
                Text.marked(note, code: Sized.mono)
                    .type(Sized.row)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .pageMargins()
        .padding(.top, Sized.top)
    }
}

/// One line of such a page: how it stands, what it is, and something at the right.
struct WorkLine: View {
    var mark: StatusMark.Kind?
    let title: String
    var note: String?
    var isNoteCode = false
    var trailing: String?
    var isStrong = false
    var hasRule = true
    @Environment(\.dynamicTypeSize) private var typeSize

    /// Where the words begin behind a mark.
    static let indent: CGFloat = 25

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            if let mark {
                StatusMark(kind: mark, size: 13).alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1 }
            }
            VStack(alignment: .leading, spacing: 2) {
                Text.marked(title, code: Sized.mono)
                    .type(isStrong ? Sized.strong : Sized.row)
                    .foregroundStyle(mark == .done ? HG.muted : HG.ink)
                if let note, !note.isEmpty {
                    Text(verbatim: note)
                        .type(isNoteCode ? Sized.mono : Sized.note)
                        .foregroundStyle(HG.muted)
                }
                if typeSize.isAccessibilitySize, let trailing, !trailing.isEmpty {
                    Text(trailing).type(Sized.note).foregroundStyle(HG.muted)
                }
            }
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            if !typeSize.isAccessibilitySize, let trailing {
                Text(trailing).type(Sized.note).foregroundStyle(HG.muted).fixedSize()
            }
        }
        .padding(.vertical, 8)
        .frame(minHeight: Sized.lineHeight)
        .overlay(alignment: .top) { if hasRule { Rule() } }
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }
}

/// Something that did not work, above the buttons of such a page.
struct WorkProblem: View {
    let text: String

    var body: some View {
        Text(text)
            .type(Sized.note)
            .foregroundStyle(HG.bad)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .textSelection(.enabled)
    }
}

/// A few lines of code or output in full.
struct CodeLines: View {
    let text: String

    var body: some View {
        Text(FileSpot.linked(text))
            .type(.monoSmall)
            .foregroundStyle(HG.ink)
            .tint(HG.ink)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .codeSurface()
    }
}

/// The button of such a page, with plain words beside it. On the phone it takes the room that
/// is left, on the Mac it is as wide as its words.
struct WorkButtons<Plain: View, Main: View>: View {
    @ViewBuilder let plain: Plain
    @ViewBuilder let main: Main

    var body: some View {
        #if os(macOS)
        Flow(spacing: 16, lineSpacing: 4) {
            main
            plain.plainButton(isStrong: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        #else
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 18) {
                plain.plainButton(isStrong: true)
                main
            }
            VStack(spacing: 2) {
                main
                plain.plainButton(isStrong: true)
            }
        }
        #endif
    }
}

extension View {
    /// On or off, at the size of each app.
    func switchLook() -> some View {
        #if os(macOS)
        toggleStyle(MacSwitchStyle())
        #else
        toggleStyle(SwitchStyle())
        #endif
    }
}
