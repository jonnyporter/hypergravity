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
    var isTrailingMono = true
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
                    Text(trailing)
                        .type(isTrailingMono ? .monoSmall : .label)
                        .foregroundStyle(HG.dim)
                        .fixedSize()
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
    /// Off where the row only tells something.
    var hasArrow = true

    var body: some View {
        HStack(spacing: 14) {
            RowText(title: title, note: note, titleColor: titleColor)
            if hasArrow { Chevron().foregroundStyle(HG.dim) }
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
    var minHeight: CGFloat = 44
    let title: (Value) -> String

    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.accessibilityShowBorders) private var showBorders

    var body: some View {
        Group {
            if typeSize.isAccessibilitySize {
                ViewThatFits(in: .horizontal) {
                    SegmentLayout { choices }
                    VStack(spacing: 4) { choices }
                }
            } else {
                SegmentLayout { choices }
            }
        }
        .sensoryFeedback(.selection, trigger: selection)
        .padding(3)
        .background { RoundedRectangle(cornerRadius: 13).fill(HG.raised) }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(label)
    }

    private var choices: some View {
        ForEach(options, id: \.self) { option in
            let isOn = option == selection
            Button { selection = option } label: {
                Text(title(option))
                    .type(isMono ? .mono : .label)
                    .lineLimit(typeSize.isAccessibilitySize ? nil : 1)
                    .minimumScaleFactor(typeSize.isAccessibilitySize ? 1 : 0.75)
                    .foregroundStyle(isOn ? HG.ink : HG.muted)
                    .padding(.horizontal, 5)
                    .frame(maxWidth: .infinity, minHeight: minHeight)
                    .background {
                        if isOn { RoundedRectangle(cornerRadius: 10).fill(HG.accentSoft) }
                    }
                    .overlay {
                        if showBorders || contrast == .increased {
                            RoundedRectangle(cornerRadius: 10)
                                .strokeBorder(isOn ? HG.ink : HG.muted, lineWidth: isOn ? 2 : 1)
                                .allowsHitTesting(false)
                                .accessibilityHidden(true)
                        }
                    }
                    .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .accessibilityAddTraits(isOn ? .isSelected : [])
        }
    }
}

/// Side by side at the same width. Where a word is too long for that, all have the same room
/// beside their words, and no word gets smaller before that room is gone.
struct SegmentLayout: Layout {
    var spacing: CGFloat = 4

    /// What each word has at least beside it where all have the same width.
    private static let least: CGFloat = 8

    /// What each gets of `room`, given what its words need.
    static func widths(_ needs: [CGFloat], in room: CGFloat) -> [CGFloat] {
        guard !needs.isEmpty else { return [] }
        let total = needs.reduce(0, +)
        guard total < room else { return needs.map { total > 0 ? $0 / total * room : room / CGFloat(needs.count) } }
        let share = room / CGFloat(needs.count)
        if needs.allSatisfy({ $0 + least <= share }) { return needs.map { _ in share } }
        let beside = (room - total) / CGFloat(needs.count)
        return needs.map { $0 + beside }
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let needs = subviews.map { $0.sizeThatFits(.unspecified) }
        let gaps = spacing * CGFloat(max(0, subviews.count - 1))
        let ideal = (needs.map(\.width).max() ?? 0) * CGFloat(subviews.count) + gaps
        let width = proposal.width.map { $0.isFinite ? $0 : ideal } ?? ideal
        let heights = zip(subviews, Self.widths(needs.map(\.width), in: max(0, width - gaps))).map {
            $0.sizeThatFits(ProposedViewSize(width: $1, height: nil)).height
        }
        return CGSize(width: width, height: heights.max() ?? 0)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let gaps = spacing * CGFloat(max(0, subviews.count - 1))
        let widths = Self.widths(subviews.map { $0.sizeThatFits(.unspecified).width }, in: max(0, bounds.width - gaps))
        var x = bounds.minX
        for (view, width) in zip(subviews, widths) {
            view.place(at: CGPoint(x: x, y: bounds.minY), proposal: ProposedViewSize(width: width, height: bounds.height))
            x += width + spacing
        }
    }
}

struct PhoneModeLabel: View {
    let mode: AgentMode

    var body: some View {
        HStack(spacing: 6) {
            Text(mode.label)
            Chevron(direction: .down, width: 7, lineWidth: 1.5)
        }
        .foregroundStyle(mode == .bypass ? HG.bad : HG.muted)
        .fixedSize()
    }
}

struct SessionHeading: View {
    let title: String
    let mode: AgentMode

    var body: some View {
        HStack(spacing: 6) {
            Text(title).foregroundStyle(HG.ink)
            if mode == .bypass {
                Text(mode.label).fixedSize().foregroundStyle(HG.bad)
            }
        }
        #if os(macOS)
        .type(.macBar)
        #endif
    }
}

struct ReachPicker: View {
    let mode: AgentMode
    var bypassModes = false
    var label = Copy.Screen.labelAgentMode2
    /// Off when changes to files need no answer.
    var asksForFiles = true
    /// Called with the stop it was let go on. Whoever owns the value decides whether to take
    /// it; the knob goes back if not.
    let onChoose: (AgentMode) -> Void

    @ScaledMetric(relativeTo: .subheadline) private var labelHeight: CGFloat = 24
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    /// Where the finger holds the knob, 0...1 along the line.
    @State private var held: Double?

    private var stops: [AgentMode] { AgentMode.offered(bypass: bypassModes || mode == .bypass) }
    private var last: Double { Double(stops.count - 1) }
    private static let inset: CGFloat = 18

    /// The stop that would be taken now.
    private var nearest: AgentMode {
        held.map { stops[Int(($0 * last).rounded())] } ?? mode
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            line
            // Room for the longest one, so that nothing below moves while it is dragged.
            ZStack(alignment: .topLeading) {
                ForEach(stops, id: \.self) { stop in
                    Text(stop.explanation(asksForFiles: asksForFiles))
                        .opacity(stop == nearest ? 1 : 0)
                        .accessibilityHidden(stop != nearest)
                }
            }
            .type(Sized.row)
            .foregroundStyle(HG.muted)
            .frame(maxWidth: .infinity, alignment: .leading)
            .fixedSize(horizontal: false, vertical: true)
        }
        .sensoryFeedback(trigger: nearest) { _, _ in
            // Only what a finger does is felt, not what the Mac says.
            held == nil ? nil : .selection
        }
        .sensoryFeedback(trigger: held == nil) { _, isFree in isFree ? .impact(weight: .light) : nil }
    }

    private var line: some View {
        GeometryReader { proxy in
            let length = proxy.size.width - 2 * Self.inset
            let place = held ?? Double(stops.firstIndex(of: mode) ?? 0) / last
            let knob = Self.inset + length * place
            ZStack(alignment: .topLeading) {
                HG.rule
                    .frame(width: length, height: 2)
                    .offset(x: Self.inset, y: 21)
                HG.muted
                    .frame(width: length * place, height: 2)
                    .offset(x: Self.inset, y: 21)
                ForEach(Array(stops.enumerated()), id: \.element) { position, stop in
                    mark(stop, at: position, place: place, length: length, width: proxy.size.width)
                }
                Circle()
                    .fill(nearest == .bypass ? HG.bad : HG.accent)
                    .frame(width: 22, height: 22)
                    .scaleEffect(held == nil ? 1 : 1.25)
                    .position(x: knob, y: 22)
                SlideArea(inset: Self.inset, grip: .knob(place)) { held = $0 } onEnd: { isTaken in
                    let stop = nearest
                    held = nil
                    if isTaken { onChoose(stop) }
                }
            }
            .animation(reduceMotion || held != nil ? nil : .snappy(duration: 0.24), value: place)
            .animation(reduceMotion ? nil : .snappy(duration: 0.16), value: held == nil)
        }
        .frame(height: 42 + labelHeight)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(label)
        .accessibilityValue(mode.label)
        .accessibilityAdjustableAction { direction in
            step(direction == .increment ? 1 : -1)
        }
        #if os(macOS)
        .focusable(interactions: .activate)
        .onMoveCommand { direction in
            switch direction {
            case .right: step(1)
            case .left: step(-1)
            default: break
            }
        }
        #endif
    }

    @ViewBuilder
    private func mark(_ stop: AgentMode, at position: Int, place: Double, length: CGFloat, width: CGFloat) -> some View {
        let step = length / last
        let x = Self.inset + step * CGFloat(position)
        let isPassed = Double(position) / last <= place
        let isOn = stop == nearest
        let isFirst = position == 0
        let isLast = position == stops.count - 1
        // The outer labels start at the edge, so they get less than the inner ones.
        let room = min(isFirst || isLast ? step * 0.68 + 6 : step * 0.78, 120)
        Circle()
            .fill(isPassed ? HG.muted : HG.background)
            .overlay {
                if !isPassed { Circle().strokeBorder(HG.dim, lineWidth: 1.5) }
            }
            .frame(width: 12, height: 12)
            .position(x: x, y: 22)
        Text(stop.label)
            .type(isOn ? .smallStrong : .small)
            .foregroundStyle(stop == .bypass ? HG.bad : (isOn ? HG.ink : HG.muted))
            .lineLimit(1)
            .minimumScaleFactor(0.6)
            .frame(width: room, alignment: isFirst ? .leading : (isLast ? .trailing : .center))
            .position(x: isFirst ? room / 2 : (isLast ? width - room / 2 : x), y: 41 + labelHeight / 2)
    }

    private func step(_ by: Int) {
        guard let index = stops.firstIndex(of: mode), stops.indices.contains(index + by) else { return }
        onChoose(stops[index + by])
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
/// The Mac runs a helper that is too old for this. Nothing failed, so it is not red.
struct UpdateNote: View {
    let text: String
    let retry: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            NoteBox(text: text)
            Button(Copy.Files.tryAgain, action: retry)
                .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
        }
        .padding(.horizontal, Space.side)
        .padding(.top, 16)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    static func isOne(_ problem: String) -> Bool {
        [Copy.Docs.updateMacForFiles, Copy.Docs.updateMacForEnv, Copy.Transport.updateMac].contains(problem)
    }
}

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

/// The line under the title of a session: why it stands where it stands, then its folder, which
/// is the first to go where there is no room.
struct SessionReason: View {
    let line: SessionLine
    /// For the code in it.
    let code: TypeStyle
    /// `nil` for as many as it takes. In a single line the folder is left out where it would be
    /// cut.
    var lines: Int?
    var folder = HG.dim

    private func withFolder(_ text: Text, separator: String) -> Text {
        guard let name = line.folder, !name.isEmpty else { return text }
        return text + Text(verbatim: separator + name).foregroundStyle(folder)
    }

    var body: some View {
        let reason = Text.marked(line.reason, code: code, HG.muted)
        let stacked = line.stackedReason.map { Text.marked($0, code: code, HG.muted) } ?? reason
        ViewThatFits(in: .horizontal) {
            withFolder(reason, separator: ", ").lineLimit(1)
            if lines == 1 {
                reason.lineLimit(1)
                // The folder can go, but not the end of the reason.
                stacked.lineLimit(2)
            } else {
                withFolder(stacked, separator: "\n").lineLimit(lines)
            }
        }
        .foregroundStyle(HG.muted)
        .truncationMode(.tail)
        .fixedSize(horizontal: false, vertical: true)
    }
}

/// How much of each plan is used, and when it starts over. The numbers stand right under each other.
struct PlanLimitsTable: View {
    let limits: PlanLimits
    var text: TypeStyle
    var note: TypeStyle
    /// Without the second lines, as in the menu bar.
    var isShort = false
    /// A phone or the menu bar, where the heading is shorter.
    var isNarrow = false
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        // Read again every minute, so that a time that has passed does not stay as a claim.
        TimelineView(.periodic(from: .now, by: 60)) { context in
            table(now: context.date)
        }
    }

    private var stacks: Bool { typeSize.isAccessibilitySize }

    @ViewBuilder private func table(now: Date) -> some View {
        if stacks {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(limits.rows) { row in
                    stacked(row, now: now)
                        .padding(.vertical, 8)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .overlay(alignment: .top) { Rule() }
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel(spoken(row, now: now))
                }
            }
            .fixedSize(horizontal: false, vertical: true)
        } else {
            columns(now: now)
        }
    }

    /// The two columns of numbers are as wide as the widest thing that stands in them, and the name takes what is left.
    private func columns(now: Date) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .lastTextBaseline, spacing: 10) {
                Spacer(minLength: 0)
                usedColumn { heading }
                if limits.showsResetTimes { resetsColumn(now: now) { Text(Copy.Limits.resets).type(note) } }
            }
            .foregroundStyle(HG.dim)
            .padding(.bottom, 6)
            .accessibilityHidden(true)
            ForEach(limits.rows) { row in
                VStack(alignment: .leading, spacing: 2) {
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        Text(verbatim: row.name).type(text).foregroundStyle(HG.ink)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        if hasNoNumber(row) {
                            // A few words run over both columns.
                            ZStack(alignment: .leading) {
                                HStack(spacing: 10) {
                                    usedColumn { EmptyView() }
                                    if limits.showsResetTimes { resetsColumn(now: now) { EmptyView() } }
                                }
                                value(row).fixedSize()
                            }
                        } else {
                            usedColumn { value(row) }
                            if limits.showsResetTimes { resetsColumn(now: now) { time(row, now: now) } }
                        }
                    }
                    ForEach(Array((isShort ? [] : PlanLimits.notes(row, now: now)).enumerated()), id: \.offset) { _, item in
                        Text(verbatim: item).type(note).foregroundStyle(HG.muted)
                    }
                }
                .padding(.vertical, 8)
                .frame(maxWidth: .infinity, alignment: .leading)
                .overlay(alignment: .top) { Rule() }
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(spoken(row, now: now))
            }
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    private var heading: some View {
        Text(isNarrow ? Copy.Limits.thisWeek : Copy.Limits.usedThisWeek).type(note)
    }

    private func hasNoNumber(_ row: PlanLimits.Row) -> Bool {
        row.main.amount == .startedOver || row.main.amount == .noNumbers
    }

    private func time(_ row: PlanLimits.Row, now: Date) -> some View {
        Text(verbatim: row.main.resetsAt.map { PlanLimits.moment($0, now: now) } ?? "")
            .type(note).monospacedDigit().foregroundStyle(HG.ink)
    }

    /// Everything that could stand in the column lies unseen under what does, so all rows get one width.
    private func usedColumn(@ViewBuilder _ content: () -> some View) -> some View {
        ZStack(alignment: .trailing) {
            heading.hidden()
            ForEach(limits.rows.filter { !hasNoNumber($0) }) { value($0).hidden() }
            content()
        }
        .fixedSize()
    }

    private func resetsColumn(now: Date, @ViewBuilder _ content: () -> some View) -> some View {
        ZStack(alignment: .leading) {
            Text(Copy.Limits.resets).type(note).hidden()
            ForEach(limits.rows) { time($0, now: now).hidden() }
            content()
        }
        .fixedSize()
    }

    private func value(_ row: PlanLimits.Row) -> some View {
        Text(verbatim: PlanLimits.column(row.main)).type(text).monospacedDigit()
            .foregroundStyle(row.main.amount == .usedUp ? HG.bad : HG.ink)
    }

    private func stacked(_ row: PlanLimits.Row, now: Date) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    Text(verbatim: row.name).type(text).foregroundStyle(HG.ink).fixedSize()
                    Spacer(minLength: 0)
                    value(row).fixedSize()
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(verbatim: row.name).type(text).foregroundStyle(HG.ink)
                    value(row).frame(maxWidth: .infinity, alignment: .trailing)
                }
            }
            if let resets = row.main.resetsAt {
                Text(verbatim: Copy.Limits.resetsAfter(Copy.Limits.usedThisWeek, PlanLimits.moment(resets, now: now, form: .sentence)))
                    .type(note).foregroundStyle(HG.muted)
            }
            ForEach(Array((isShort ? [] : PlanLimits.notes(row, now: now)).enumerated()), id: \.offset) { _, item in
                Text(verbatim: item).type(note).foregroundStyle(HG.muted)
            }
        }
    }

    private func spoken(_ row: PlanLimits.Row, now: Date) -> String {
        var parts = [row.name]
        parts.append(row.main.isWeek && row.main.amount != .noNumbers ? Copy.Limits.named(Copy.Limits.usedThisWeek, PlanLimits.column(row.main)) : PlanLimits.column(row.main))
        if let resets = row.main.resetsAt { parts.append(Copy.Limits.named(Copy.Limits.resets, PlanLimits.moment(resets, now: now))) }
        if !isShort { parts += PlanLimits.notes(row, now: now) }
        return parts.joined(separator: ". ")
    }
}
