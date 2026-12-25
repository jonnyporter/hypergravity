import SwiftUI

/// Distances the screens share.
enum Space {
    /// From the edge of the screen to the text.
    static let side: CGFloat = 20
    /// Under the last button of a screen, added to the safe area.
    static let bottom: CGFloat = 6
    static let cardRadius: CGFloat = 14
    static let card: CGFloat = 16
}

/// A thin line between rows.
struct Rule: View {
    var body: some View {
        HG.rule.frame(height: 1).accessibilityHidden(true)
    }
}

/// The quiet line above a group.
struct SectionLabel: View {
    let text: String
    var trailing: String?

    init(_ text: String, trailing: String? = nil) {
        self.text = text
        self.trailing = trailing
    }

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(text).accessibilityAddTraits(.isHeader)
            if let trailing {
                Spacer(minLength: 12)
                Text(trailing)
            }
        }
        .type(.label)
        .foregroundStyle(HG.dim)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Title, a quieter line below it, something at the right.
struct RowText: View {
    let title: String
    var note: String?
    var isStrong = false
    var titleColor: Color = HG.ink
    var noteColor: Color = HG.muted

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(title)
                .type(isStrong ? .rowStrong : .row)
                .foregroundStyle(titleColor)
            if let note, !note.isEmpty {
                Text(note)
                    .type(.label)
                    .foregroundStyle(noteColor)
            }
        }
        .multilineTextAlignment(.leading)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// One of several, with a mark that fills when it is chosen.
struct ChoiceRow: View {
    let title: String
    var note: String?
    let isOn: Bool
    var trailing: String?
    var minHeight: CGFloat = 58
    /// Off for the first row of a group.
    var hasRule = true
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 14) {
                ChoiceMark(isOn: isOn)
                RowText(title: title, note: note, isStrong: isOn)
                if let trailing {
                    Text(trailing).type(.monoSmall).foregroundStyle(HG.dim)
                }
            }
            .padding(.vertical, 8)
            .frame(minHeight: minHeight)
            .overlay(alignment: .top) { if hasRule { Rule() } }
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isOn ? [.isButton, .isSelected] : .isButton)
    }
}

/// Leads somewhere: a title, what is set there now, an arrow. Use it as a button's label or a
/// link's.
struct LinkRowLabel: View {
    let title: String
    var note: String?
    var minHeight: CGFloat = 62
    var titleColor: Color = HG.ink
    var hasRule = true

    var body: some View {
        HStack(spacing: 14) {
            RowText(title: title, note: note, titleColor: titleColor)
            Chevron().foregroundStyle(HG.dim)
        }
        .padding(.vertical, 8)
        .frame(minHeight: minHeight)
        .overlay(alignment: .top) { if hasRule { Rule() } }
        .contentShape(Rectangle())
    }
}

/// A few short choices side by side.
struct SegmentRow<Value: Hashable>: View {
    let label: String
    let options: [Value]
    @Binding var selection: Value
    var isMono = false
    let title: (Value) -> String

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(spacing: 4))
            : AnyLayout(HStackLayout(spacing: 4))
        layout {
            ForEach(options, id: \.self) { option in
                let isOn = option == selection
                Button { selection = option } label: {
                    Text(title(option))
                        .type(isMono ? .mono : .label)
                        .lineLimit(1)
                        .minimumScaleFactor(0.75)
                        .foregroundStyle(isOn ? HG.ink : HG.muted)
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .background {
                            if isOn { RoundedRectangle(cornerRadius: 10).fill(HG.accentSoft) }
                        }
                        .contentShape(Rectangle())
                }
                .buttonStyle(.row)
                .accessibilityAddTraits(isOn ? .isSelected : [])
            }
        }
        .padding(3)
        .background { RoundedRectangle(cornerRadius: 13).fill(HG.raised) }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(label)
    }
}

/// How far it may go alone: four stops on one line, from asking to working by itself.
struct ReachPicker: View {
    let mode: AgentMode
    /// Called with the stop that was tapped. Whoever owns the value decides whether to take it.
    let onChoose: (AgentMode) -> Void

    @ScaledMetric(relativeTo: .subheadline) private var labelHeight: CGFloat = 24
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private let stops = AgentMode.allCases

    var body: some View {
        let index = stops.firstIndex(of: mode) ?? 0
        GeometryReader { proxy in
            let step = (proxy.size.width - 22) / CGFloat(stops.count - 1)
            ZStack(alignment: .topLeading) {
                HG.rule
                    .frame(width: proxy.size.width - 22, height: 2)
                    .offset(x: 11, y: 21)
                HG.muted
                    .frame(width: step * CGFloat(index), height: 2)
                    .offset(x: 11, y: 21)
                ForEach(Array(stops.enumerated()), id: \.element) { position, stop in
                    let isOn = position == index
                    let side: CGFloat = isOn ? 22 : 12
                    let x = 11 + step * CGFloat(position)
                    Circle()
                        .fill(isOn ? HG.accent : (position < index ? HG.muted : HG.background))
                        .overlay {
                            if position > index { Circle().strokeBorder(HG.dim, lineWidth: 1.5) }
                        }
                        .frame(width: side, height: side)
                        .position(x: x, y: 22)
                    let isFirst = position == 0
                    let isLast = position == stops.count - 1
                    // The outer labels start at the edge, so they get less than the inner ones.
                    let width = min(isFirst || isLast ? step * 0.6 + 5 : step * 0.8, 120)
                    Text(stop.label)
                        .type(isOn ? .smallStrong : .small)
                        .foregroundStyle(isOn ? HG.ink : HG.muted)
                        .lineLimit(1)
                        .minimumScaleFactor(0.6)
                        .frame(width: width, alignment: isFirst ? .leading : (isLast ? .trailing : .center))
                        .position(
                            x: isFirst ? width / 2 : (isLast ? proxy.size.width - width / 2 : x),
                            y: 41 + labelHeight / 2
                        )
                    Button { onChoose(stop) } label: { Color.clear.contentShape(Rectangle()) }
                        .buttonStyle(.plain)
                        .frame(width: min(step, 90), height: 42 + labelHeight)
                        .position(x: x, y: (42 + labelHeight) / 2)
                        .accessibilityLabel(stop.label)
                        .accessibilityHint(stop.explanation)
                        .accessibilityAddTraits(isOn ? .isSelected : [])
                }
            }
            .animation(reduceMotion ? nil : .snappy(duration: 0.22), value: mode)
        }
        .frame(height: 42 + labelHeight)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("How far it may go alone")
    }
}

/// On or off, drawn like the rest: an outline while off, filled while on.
struct SwitchStyle: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        SwitchBody(configuration: configuration)
    }

    private struct SwitchBody: View {
        let configuration: Configuration
        @Environment(\.accessibilityReduceMotion) private var reduceMotion

        var body: some View {
            Button { configuration.isOn.toggle() } label: {
                HStack(spacing: 16) {
                    configuration.label.frame(maxWidth: .infinity, alignment: .leading)
                    ZStack(alignment: configuration.isOn ? .trailing : .leading) {
                        Capsule()
                            .fill(configuration.isOn ? HG.accent : .clear)
                            .overlay {
                                if !configuration.isOn { Capsule().strokeBorder(HG.dim, lineWidth: 1.5) }
                            }
                        Circle()
                            .fill(configuration.isOn ? HG.onAccent : HG.muted)
                            .frame(width: 20, height: 20)
                            .padding(5)
                    }
                    .frame(width: 52, height: 30)
                    .frame(minHeight: 44)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .animation(reduceMotion ? nil : .snappy(duration: 0.2), value: configuration.isOn)
            .accessibilityRepresentation {
                Toggle(isOn: configuration.$isOn) { configuration.label }
            }
        }
    }
}

/// A raised box with a few plain sentences.
struct NoteBox: View {
    let text: String

    var body: some View {
        Text(text)
            .type(.small)
            .foregroundStyle(HG.muted)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 16)
            .padding(.vertical, 14)
            .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.raised) }
    }
}
