import SwiftUI

/// What can be set for the chosen model, beside which one it is.
struct ModelDials {
    var levels: [ReasoningEffort] = []
    var effort: Binding<ReasoningEffort> = .constant(.medium)
    /// What the faster service of the plan costs, as its maker says it. `nil` where there is none.
    var fastPrice: String?
    var isFast: Binding<Bool> = .constant(false)
    /// The service stays as it is while something is running.
    var canChangeSpeed = true
    /// How much a model on this Mac can keep in mind. `nil` for all others, who look after that themselves.
    var scale: ContextScale?
    var length: Binding<Int> = .constant(0)

    var line: EffortLine { EffortLine(levels: levels, effort: effort.wrappedValue) }

    init() {}

    init(
        _ worker: Worker?, models: [ModelInfo], agents: [AgentInfo], localEfforts: [String: [ReasoningEffort]],
        effort: Binding<ReasoningEffort>, length: Binding<Int>, isFast: Binding<Bool>, isWorking: Bool = false
    ) {
        guard let worker else { return }
        levels = worker.levels(models: models, agents: agents, localEfforts: localEfforts)
        self.effort = effort
        fastPrice = worker.fastPrice(agents: agents)
        self.isFast = isFast
        canChangeSpeed = !isWorking
        // The other agents look after their own memory.
        if worker.isLocal { scale = ContextScale(models.first { $0.id == worker.modelID }) }
        self.length = length
    }
}

/// The lower part of the chooser: the level, the faster service, and how much a model on this Mac can keep in mind.
struct ModelDialsArea: View {
    let dials: ModelDials
    /// The model that is set here.
    let name: String
    let look: ChooserLook
    @Binding var showsLength: Bool

    /// Where the knob of the levels is held.
    @State private var held: Double?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.dynamicTypeSize) private var typeSize

    static func height(_ dials: ModelDials, look: ChooserLook) -> CGFloat {
        let line = dials.line
        var rows: [CGFloat] = []
        if line.isShown { rows.append(line.isSwitch ? look.setting : look.level) }
        if dials.fastPrice != nil { rows.append(look.setting) }
        if dials.scale != nil { rows.append(look.setting) }
        return rows.isEmpty ? 0 : rows.reduce(0, +) + 9
    }

    var body: some View {
        let line = dials.line
        if line.isShown || dials.fastPrice != nil || dials.scale != nil {
            Rule()
            VStack(spacing: 0) {
                if line.isShown {
                    if line.isSwitch { thinkingRow(line) } else if look.isSheet { levelPart(line) } else { levelRow(line) }
                }
                if let price = dials.fastPrice {
                    setting(Copy.Chooser.fast, price, isOn: dials.isFast).disabled(!dials.canChangeSpeed)
                }
                if let scale = dials.scale { lengthRow(scale) }
            }
            .padding(.vertical, 4)
        }
    }

    private func word(_ line: EffortLine) -> Text {
        Text(EffortLine.word(held.flatMap { line.level(at: $0) } ?? line.chosen))
    }

    private func slider(_ line: EffortLine) -> some View {
        EffortSlider(line: line, look: look, held: $held) { dials.effort.wrappedValue = $0 }
    }

    /// In one line, below the two columns.
    private func levelRow(_ line: EffortLine) -> some View {
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 0) {
                Text(name).type(look.note).foregroundStyle(HG.muted).truncationMode(.middle)
                word(line).type(look.strong).foregroundStyle(HG.ink)
            }
            .lineLimit(1)
            .padding(.leading, look.side + 2)
            .padding(.trailing, 8)
            .frame(width: look.who + 1, alignment: .leading)
            .accessibilityHidden(true)
            HStack(spacing: 8) {
                Text(Copy.Chooser.faster)
                slider(line)
                Text(Copy.Chooser.deeper)
            }
            .type(look.note)
            .foregroundStyle(HG.dim)
            .lineLimit(1)
            .padding(.horizontal, look.side)
        }
        .frame(height: look.level)
    }

    /// As wide as the sheet, so that a thumb finds every stop.
    private func levelPart(_ line: EffortLine) -> some View {
        VStack(spacing: 0) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(name).type(look.note).foregroundStyle(HG.muted).truncationMode(.middle)
                Spacer(minLength: 0)
                word(line).type(look.strong).foregroundStyle(HG.ink).fixedSize()
            }
            .lineLimit(1)
            .padding(.top, 8)
            .accessibilityHidden(true)
            slider(line).padding(.horizontal, -5)
            HStack {
                Text(Copy.Chooser.faster)
                Spacer(minLength: 8)
                Text(Copy.Chooser.deeper)
            }
            .type(look.note)
            .foregroundStyle(HG.dim)
            .accessibilityHidden(true)
        }
        .padding(.horizontal, look.side)
        .padding(.bottom, 8)
    }

    private func thinkingRow(_ line: EffortLine) -> some View {
        setting(Copy.Chooser.thinking, name, isOn: Binding(
            get: { line.chosen == .on }, set: { dials.effort.wrappedValue = $0 ? .on : ReasoningEffort.none }
        ))
    }

    private func setting(_ title: String, _ note: String, isOn: Binding<Bool>) -> some View {
        Toggle(isOn: isOn) { words(title, note) }
            .toggleStyle(ChooserSwitchStyle())
            .padding(.trailing, look.side)
            .frame(minHeight: look.setting)
            .help(note)
    }

    @ViewBuilder
    private func words(_ title: String, _ note: String) -> some View {
        if look.isSheet {
            // What it costs is worth a second line, a price that ends in dots is none.
            let both = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2)) : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
            both {
                Text(title).type(look.name).foregroundStyle(HG.ink).fixedSize()
                Text(note).type(look.note).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
            }
            .padding(.leading, look.side)
            .padding(.vertical, 6)
        } else {
            HStack(spacing: 0) {
                Text(title).type(look.name).foregroundStyle(HG.ink)
                    .padding(.leading, look.side + 2)
                    .frame(width: look.who + 1, alignment: .leading)
                Text(note).type(look.note).foregroundStyle(HG.muted)
                    .truncationMode(.middle)
                    .padding(.leading, look.side)
            }
            .lineLimit(1)
        }
    }

    private func lengthRow(_ scale: ContextScale) -> some View {
        Button {
            withAnimation(reduceMotion ? nil : .snappy(duration: 0.18)) { showsLength.toggle() }
        } label: {
            HStack(spacing: 8) {
                words(Copy.Length.title, scale.words(for: dials.length.wrappedValue))
                    .frame(maxWidth: .infinity, alignment: .leading)
                Chevron(direction: showsLength ? .down : .up, width: look.isSheet ? 11 : 9, lineWidth: look.isSheet ? 1.6 : 1.4)
                    .foregroundStyle(HG.dim)
                    .padding(.trailing, look.side + 2)
            }
            .frame(minHeight: look.setting)
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .accessibilityLabel(Copy.Length.title)
        .accessibilityValue(scale.words(for: dials.length.wrappedValue))
    }
}

/// How much a model on this Mac can keep in mind, in the place of the list.
struct LengthPanel: View {
    let length: Binding<Int>
    let scale: ContextScale
    let look: ChooserLook

    var body: some View {
        ScrollView {
            ContextChooser(context: length, scale: scale)
                .padding(.horizontal, look.isSheet ? look.side : look.side + 2)
                .padding(.vertical, 14)
        }
        .scrollBounceBehavior(.basedOnSize)
    }
}

private struct ChooserSwitchStyle: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        #if os(macOS)
        MacSwitchStyle().makeBody(configuration: configuration)
        #else
        SwitchStyle().makeBody(configuration: configuration)
        #endif
    }
}

extension ContextScale {
    /// "Automatic, 64K", or the length that somebody chose.
    func words(for length: Int) -> String {
        guard length <= 0 else { return Self.label(length) }
        return [Copy.Length.automatic, automatic.map { Self.label($0) }].compactMap { $0 }.joined(separator: ", ")
    }
}
