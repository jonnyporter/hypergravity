import SwiftUI

// The small drawings and controls that the chooser of agents and models is made of.

// MARK: - Signs

struct SearchSign: Shape {
    func path(in rect: CGRect) -> Path {
        let side = min(rect.width, rect.height)
        let lens = side * 0.72
        var path = Path(ellipseIn: CGRect(x: rect.minX, y: rect.minY, width: lens, height: lens))
        let edge = lens / 2 + lens / 2 * 0.707
        path.move(to: CGPoint(x: rect.minX + edge, y: rect.minY + edge))
        path.addLine(to: CGPoint(x: rect.minX + side, y: rect.minY + side))
        return path
    }
}

/// This one is chosen.
struct CheckSign: View {
    var width: CGFloat = 11
    var lineWidth: CGFloat = 1.7

    var body: some View {
        Path { path in
            path.move(to: CGPoint(x: 0, y: width * 0.4))
            path.addLine(to: CGPoint(x: width * 0.36, y: width * 0.74))
            path.addLine(to: CGPoint(x: width, y: 0))
        }
        .stroke(HG.accentText, style: StrokeStyle(lineWidth: lineWidth, lineCap: .round, lineJoin: .round))
        .frame(width: width, height: width * 0.74)
        .accessibilityHidden(true)
    }
}

/// Used a short while ago.
struct RecentSign: View {
    let size: CGFloat
    let lineWidth: CGFloat

    var body: some View {
        ZStack {
            Circle().strokeBorder(HG.muted, lineWidth: lineWidth * 0.8)
            Path { path in
                path.move(to: CGPoint(x: size / 2, y: size * 0.26))
                path.addLine(to: CGPoint(x: size / 2, y: size * 0.54))
                path.addLine(to: CGPoint(x: size * 0.68, y: size * 0.62))
            }
            .stroke(HG.muted, style: StrokeStyle(lineWidth: lineWidth * 0.8, lineCap: .round, lineJoin: .round))
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

/// What is left of a plan, drawn as the ring that also stands around the black hole.
struct LeftRing: View {
    let left: WhatIsLeft?
    let size: CGFloat
    let lineWidth: CGFloat
    /// Off for whoever has to be set up first.
    var isAble = true

    var body: some View {
        ZStack {
            if let share = left?.share {
                let isLow = left?.isLow == true
                Circle().strokeBorder(isLow ? HG.bad.opacity(0.35) : HG.rule, lineWidth: lineWidth)
                if share > 0 {
                    Circle()
                        .trim(from: 0, to: share)
                        .stroke(isLow ? HG.bad : HG.accent, style: StrokeStyle(lineWidth: lineWidth, lineCap: .round))
                        .rotationEffect(.degrees(-90))
                        .padding(lineWidth / 2)
                }
            } else if left != nil {
                // There is a limit, and nobody has said how much of it is used.
                Circle().inset(by: lineWidth / 2)
                    .stroke(HG.dim, style: StrokeStyle(lineWidth: lineWidth * 0.7, dash: [size * 0.13, size * 0.18]))
            } else {
                Circle().strokeBorder(isAble ? HG.dim : HG.rule, lineWidth: lineWidth * 0.7)
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

// MARK: - How hard it thinks

/// The levels of one model on a line, from the fastest to the deepest. It takes hold where it is let go.
struct EffortSlider: View {
    let line: EffortLine
    let look: ChooserLook
    /// Where the knob is held, 0...1. Whoever shows the word of the level needs it too.
    @Binding var held: Double?
    let onChoose: (ReasoningEffort) -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var knob: CGFloat { look.isSheet ? 26 : 16 }
    private var stop: CGFloat { look.isSheet ? 9 : 7 }
    private var height: CGFloat { look.isSheet ? 44 : 28 }

    var body: some View {
        GeometryReader { proxy in
            let inset = knob / 2 + 2
            let length = max(proxy.size.width - 2 * inset, 0)
            let place = held ?? line.place(of: line.index)
            let middle = proxy.size.height / 2
            ZStack(alignment: .topLeading) {
                Capsule().fill(HG.rule)
                    .frame(width: length, height: 2)
                    .offset(x: inset, y: middle - 1)
                Capsule().fill(HG.accent)
                    .frame(width: length * place, height: 2)
                    .offset(x: inset, y: middle - 1)
                ForEach(line.levels.indices, id: \.self) { index in
                    let isPassed = line.place(of: index) <= place
                    Circle()
                        .fill(isPassed ? HG.accent : HG.background)
                        .overlay { if !isPassed { Circle().strokeBorder(HG.dim, lineWidth: 1.3) } }
                        .frame(width: stop, height: stop)
                        .position(x: inset + length * line.place(of: index), y: middle)
                }
                Circle()
                    .fill(HG.background)
                    .overlay { Circle().strokeBorder(HG.accent, lineWidth: look.isSheet ? 4 : 3) }
                    .frame(width: knob, height: knob)
                    .scaleEffect(held == nil ? 1 : 1.18)
                    .position(x: inset + length * place, y: middle)
                SlideArea(inset: inset) { held = $0 } onEnd: { isTaken in
                    let level = held.flatMap { line.level(at: $0) }
                    held = nil
                    if isTaken, let level, level != line.chosen { onChoose(level) }
                }
            }
            .animation(reduceMotion || held != nil ? nil : .snappy(duration: 0.2), value: place)
            .animation(reduceMotion ? nil : .snappy(duration: 0.14), value: held == nil)
        }
        .frame(height: height)
        .sensoryFeedback(trigger: held.flatMap { line.level(at: $0) }) { _, level in level == nil ? nil : .selection }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Copy.Chooser.level)
        .accessibilityValue(line.word)
        .accessibilityAdjustableAction { direction in
            if let level = line.moved(by: direction == .increment ? 1 : -1) { onChoose(level) }
        }
        #if os(macOS)
        .focusable(interactions: .activate)
        .onMoveCommand { direction in
            let step = direction == .right ? 1 : direction == .left ? -1 : 0
            if step != 0, let level = line.moved(by: step) { onChoose(level) }
        }
        #endif
    }
}

// MARK: - Lines of the list

/// A name and what is said about it, side by side. All names of a list get the same room, as much as the longest needs,
/// so that what is said about them stands in one column. Both sides give way when there is not enough for both.
struct NameAndNote: Layout {
    var gap: CGFloat
    /// At the end of the line, before what stands there in every row.
    var isNoteLast = false
    /// How much more room this line has than the one with the check mark. The columns are the same in both.
    var spare: CGFloat = 0

    // The subviews: the widest name and the widest note of the list, which nobody sees, then this name and this note.

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        guard subviews.count == 4 else { return .zero }
        let ideal = subviews[0].sizeThatFits(.unspecified).width + gap + subviews[3].sizeThatFits(.unspecified).width
        let width = proposal.width.map { $0.isFinite ? $0 : ideal } ?? ideal
        let column = column(width, subviews)
        let name = subviews[2].sizeThatFits(ProposedViewSize(width: column, height: nil))
        let note = subviews[3].sizeThatFits(ProposedViewSize(width: max(width - column - gap, 0), height: nil))
        return CGSize(width: width, height: max(name.height, note.height))
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        guard subviews.count == 4 else { return }
        let column = column(bounds.width, subviews)
        for hidden in subviews[0...1] { hidden.place(at: bounds.origin, proposal: .zero) }
        subviews[2].place(
            at: CGPoint(x: bounds.minX, y: bounds.midY), anchor: .leading,
            proposal: ProposedViewSize(width: column, height: bounds.height)
        )
        subviews[3].place(
            at: CGPoint(x: isNoteLast ? bounds.maxX : bounds.minX + column + gap, y: bounds.midY),
            anchor: isNoteLast ? .trailing : .leading,
            proposal: ProposedViewSize(width: max(bounds.width - column - gap, 0), height: bounds.height)
        )
    }

    private func column(_ width: CGFloat, _ subviews: Subviews) -> CGFloat {
        Self.column(
            width, names: subviews[0].sizeThatFits(.unspecified).width.rounded(.up),
            notes: subviews[1].sizeThatFits(.unspecified).width.rounded(.up), gap: gap, spare: spare
        )
    }

    /// Notes can be said in fewer words, so they get what the names leave, but never less than two fifths when they need it.
    static func column(_ width: CGFloat, names: CGFloat, notes: CGFloat, gap: CGFloat, spare: CGFloat = 0) -> CGFloat {
        guard notes > 0 else { return width }
        let shared = width - spare
        return max(min(names, shared - gap - min(notes, shared * 0.4)), 0)
    }
}

/// A list that shows by itself that it goes on: it fades where something is hidden, and an arrow stands below.
struct ListArea<Content: View>: View {
    /// What is in view when it appears, in the middle if it can be.
    var first: ModelChooserState.Spot?
    /// Comes into view when it changes.
    var spot: ModelChooserState.Spot?
    @ViewBuilder let content: () -> Content

    @State private var hidden = Hidden()

    private struct Hidden: Equatable {
        var above = false, below = false
    }

    private static var fade: CGFloat { 36 }

    var body: some View {
        GeometryReader { outer in
            ScrollViewReader { reader in
                ScrollView {
                    content()
                        .background {
                            GeometryReader { inner in
                                let frame = inner.frame(in: .named("list"))
                                Color.clear.preference(
                                    key: HiddenKey.self,
                                    value: [frame.minY < -1, frame.maxY > outer.size.height + 1]
                                )
                            }
                        }
                }
                .coordinateSpace(.named("list"))
                .scrollBounceBehavior(.basedOnSize)
                .scrollIndicators(.automatic)
                .onAppear { if let first { reader.scrollTo(first, anchor: .center) } }
                .onChange(of: spot) { _, spot in if let spot { reader.scrollTo(spot) } }
            }
            .onPreferenceChange(HiddenKey.self) { ends in
                let next = Hidden(above: ends.first ?? false, below: ends.last ?? false)
                if hidden != next { hidden = next }
            }
            .mask {
                VStack(spacing: 0) {
                    LinearGradient(colors: [.black.opacity(hidden.above ? 0 : 1), .black], startPoint: .top, endPoint: .bottom)
                        .frame(height: Self.fade * 0.6)
                    Color.black
                    // The last bit is empty, so that the arrow does not stand on letters.
                    LinearGradient(
                        stops: [.init(color: .black, location: 0), .init(color: .black.opacity(hidden.below ? 0 : 1), location: 0.7)],
                        startPoint: .top, endPoint: .bottom
                    )
                    .frame(height: Self.fade)
                }
            }
            .overlay(alignment: .bottom) {
                if hidden.below {
                    Chevron(direction: .down, width: 9, lineWidth: 1.5)
                        .foregroundStyle(HG.muted)
                        .padding(.bottom, 3)
                        .allowsHitTesting(false)
                        .accessibilityHidden(true)
                }
            }
        }
    }
}

private struct HiddenKey: PreferenceKey {
    static let defaultValue: [Bool] = []
    static func reduce(value: inout [Bool], nextValue: () -> [Bool]) {
        let next = nextValue()
        if !next.isEmpty { value = next }
    }
}

// MARK: - Keys

/// What a key does while somebody types into the search field.
enum ModelChooserKey: Equatable, Sendable {
    case up, down, left, right
    /// From one agent to the next.
    case previousWho, nextWho
    case enter, escape

    #if os(macOS)
    init?(_ command: Selector) {
        switch command {
        case #selector(NSResponder.moveUp(_:)): self = .up
        case #selector(NSResponder.moveDown(_:)): self = .down
        case #selector(NSResponder.moveLeft(_:)): self = .left
        case #selector(NSResponder.moveRight(_:)): self = .right
        // With the option key.
        case #selector(NSResponder.moveToBeginningOfParagraph(_:)): self = .previousWho
        case #selector(NSResponder.moveToEndOfParagraph(_:)): self = .nextWho
        case #selector(NSResponder.insertNewline(_:)): self = .enter
        case #selector(NSResponder.cancelOperation(_:)): self = .escape
        default: return nil
        }
    }
    #endif
}

#if os(macOS)
/// The search field on the Mac. It has the keys as soon as it is on screen, and gives those away that move through the
/// list. AppKit's own field, so that letters that are put together from several keys work.
struct ChooserSearchField: NSViewRepresentable {
    let text: String
    let prompt: String
    let onType: (String) -> Void
    /// `false` leaves the key to the field.
    let onKey: (ModelChooserKey) -> Bool

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> Field {
        let field = Field()
        field.delegate = context.coordinator
        field.isBordered = false
        field.drawsBackground = false
        field.focusRingType = .none
        field.usesSingleLineMode = true
        field.lineBreakMode = .byTruncatingTail
        field.cell?.isScrollable = true
        field.setContentHuggingPriority(.defaultLow, for: .horizontal)
        field.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        update(field)
        return field
    }

    func updateNSView(_ field: Field, context: Context) {
        context.coordinator.parent = self
        update(field)
    }

    private func update(_ field: Field) {
        let font = NSFont(name: "Geist-Regular", size: TypeStyle.macRow.size) ?? .systemFont(ofSize: TypeStyle.macRow.size)
        field.font = font
        field.textColor = NSColor(HG.ink)
        field.placeholderAttributedString = NSAttributedString(
            string: prompt, attributes: [.font: font, .foregroundColor: NSColor(HG.dim)]
        )
        if field.stringValue != text { field.stringValue = text }
        field.setAccessibilityLabel(prompt)
    }

    final class Field: NSTextField {
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            guard window != nil else { return }
            // The popover becomes the key window only after this.
            DispatchQueue.main.async { [weak self] in
                guard let self, let window = self.window else { return }
                window.makeFirstResponder(self)
                // Coming back to a search, somebody goes on typing.
                self.currentEditor()?.selectedRange = NSRange(location: self.stringValue.utf16.count, length: 0)
            }
        }
    }

    @MainActor
    final class Coordinator: NSObject, NSTextFieldDelegate {
        var parent: ChooserSearchField

        init(_ parent: ChooserSearchField) { self.parent = parent }

        func controlTextDidChange(_ note: Notification) {
            guard let field = note.object as? NSTextField else { return }
            parent.onType(field.stringValue)
        }

        func control(_ control: NSControl, textView: NSTextView, doCommandBy command: Selector) -> Bool {
            // While a letter is still being put together the keys belong to that.
            guard !textView.hasMarkedText(), let key = ModelChooserKey(command) else { return false }
            return parent.onKey(key)
        }
    }
}
#endif
