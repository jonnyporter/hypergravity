import SwiftUI

#if os(macOS)
/// Inline pickers can change the width of their own labels. Keep the anchor
/// steady but let a multi-selection field add its rows as usual.
struct PickerAnchor: ViewModifier {
    let isOpen: Bool
    @State private var width: CGFloat?

    func body(content: Content) -> some View {
        content
            .frame(width: isOpen ? width : nil, alignment: .leading)
            .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { value in
                if !isOpen, value > 0 { width = value }
            }
    }
}
#endif

/// What an app knows about who could do the work, and what it can do about it.
struct ChooserSource {
    var known = ModelChoices.Known()
    /// The levels of the models on the Mac itself.
    var localEfforts: [String: [ReasoningEffort]] = [:]
    var desk = ChooserDesk()
    /// Asks for what may have changed, once when the chooser opens.
    var refresh: @MainActor () async -> Void = {}
    /// Follows a sign in for as long as the chooser is open.
    var watch: @MainActor () async -> Void = {}
}

/// Opens the chooser: in a popover on the Mac, in a sheet on the phone. What it looks like says the one who uses it.
struct ChooserButton<Label: View>: View {
    let source: ChooserSource
    let chosen: [Worker]
    var rules = ModelChoices.Rules()
    /// Given where the level can be chosen as well.
    var effort: Binding<ReasoningEffort>?
    /// All that are chosen from now on.
    let onChoose: ([Worker]) -> Void
    @ViewBuilder let label: () -> Label

    @State private var isOpen = false

    var body: some View {
        Button { isOpen.toggle() } label: { label() }
            #if os(macOS)
            .lineLimit(1)
            .modifier(PickerAnchor(isOpen: isOpen))
            .popover(isPresented: $isOpen, arrowEdge: .bottom) { page }
            #else
            .sheet(isPresented: $isOpen) { page }
            #endif
    }

    private var page: some View {
        let choices = ModelChoices(source.known, chosen: chosen, rules: rules)
        #if os(macOS)
        return ModelChooser(choices, dials: dials(choices), desk: source.desk) { onChoose(choices.taking($0)) } onClose: { isOpen = false }
            .foregroundStyle(HG.ink)
            .background(HG.background)
            .tint(HG.accent)
            .preferredColorScheme(.dark)
            .task { await source.refresh() }
            .task { await source.watch() }
        #else
        return ChooserSheetPage(choices: choices, dials: dials(choices), source: source) { onChoose(choices.taking($0)) }
        #endif
    }

    /// Only the level. What else a message box offers belongs to a session.
    private func dials(_ choices: ModelChoices) -> ModelDials {
        var dials = ModelDials()
        if let effort {
            dials.levels = choices.levels(source.localEfforts)
            dials.effort = effort
        }
        return dials
    }
}

/// Who does it, as a field of a form: how much each of them has left, the model, whose it is, and how hard it thinks.
struct ChooserField: View {
    let label: String
    let source: ChooserSource
    let chosen: [Worker]
    var rules = ModelChoices.Rules()
    var effort: Binding<ReasoningEffort>?
    /// Among fields that have a line below them and no box.
    var isOnLine = false
    #if os(macOS)
    var look = ChooserLook.popover
    #else
    var look = ChooserLook.sheet
    #endif
    let onChoose: ([Worker]) -> Void

    @Environment(\.isEnabled) private var isEnabled

    var body: some View {
        let picked = ModelChoices(source.known, chosen: chosen, rules: rules).picked
        ChooserButton(source: source, chosen: chosen, rules: rules, effort: effort, onChoose: onChoose) {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 0) {
                    if picked.isEmpty {
                        Text(Copy.Screen.labelChoose).type(look.name).foregroundStyle(HG.dim).frame(minHeight: lineHeight)
                    }
                    ForEach(picked) { line($0) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                Chevron(direction: .down, width: look.isSheet ? 9 : 7, lineWidth: 1.4).foregroundStyle(HG.dim)
            }
            .padding(.horizontal, isOnLine ? 0 : look.isSheet ? 14 : 10)
            .padding(.vertical, isOnLine ? 0 : look.isSheet ? 4 : 2)
            .background { if !isOnLine { shape.fill(look.isSheet ? HG.raised : HG.code) } }
            .overlay { if !isOnLine, !look.isSheet { shape.strokeBorder(HG.rule, lineWidth: 1) } }
            .overlay(alignment: .bottom) { if isOnLine { Rule() } }
            .opacity(isEnabled ? 1 : 0.5)
        }
        .buttonStyle(.row)
        .accessibilityLabel(label)
        .accessibilityValue(picked.map { spoken($0) }.joined(separator: "; "))
    }

    private var shape: RoundedRectangle { RoundedRectangle(cornerRadius: look.isSheet ? Space.cardRadius : 8) }
    private var lineHeight: CGFloat { look.isSheet ? 44 : 28 }

    /// The level this one works at, which can be another one than somebody chose for several.
    private func level(_ worker: Worker) -> String? {
        guard let effort else { return nil }
        let levels = worker.levels(models: source.known.models, agents: source.known.agents, localEfforts: source.localEfforts)
        let line = EffortLine(levels: levels, effort: effort.wrappedValue)
        return line.isShown ? line.short : nil
    }

    private func spoken(_ one: ModelChoices.Picked) -> String {
        [one.spoken, level(one.worker)].compactMap { $0 }.joined(separator: ", ")
    }

    private func line(_ one: ModelChoices.Picked) -> some View {
        HStack(spacing: look.isSheet ? 12 : 9) {
            LeftRing(left: one.row.left, size: look.ring, lineWidth: look.ringLine, isAble: one.row.need == nil)
            ViewThatFits(in: .horizontal) {
                words(one, owner: one.owner)
                words(one, owner: nil)
            }
        }
        .frame(minHeight: lineHeight)
    }

    private func words(_ one: ModelChoices.Picked, owner: String?) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(one.name).type(look.name).foregroundStyle(HG.ink).truncationMode(.middle).layoutPriority(1)
            if let owner { Text(owner).type(look.note).foregroundStyle(HG.muted) }
            if let level = level(one.worker) { Text(level).type(look.note).foregroundStyle(HG.muted).fixedSize() }
        }
        .lineLimit(1)
    }
}

#if os(iOS)
/// The chooser in a sheet that is as high as it needs, and no higher.
struct ChooserSheetPage: View {
    let choices: ModelChoices
    var dials = ModelDials()
    let source: ChooserSource
    let onTake: (Worker) -> Void

    @Environment(\.scenePhase) private var scenePhase
    @State private var height: CGFloat = 0
    @ScaledMetric(relativeTo: .callout) private var scale: CGFloat = 1

    var body: some View {
        let wanted = ModelChooserSheet.height(choices, dials: dials, desk: source.desk, scale: min(scale, 1.6))
        ModelChooserSheet(choices, dials: dials, desk: source.desk, onTake: onTake)
            // It may grow when more has become known. It never shrinks below somebody's thumb.
            .onChange(of: wanted, initial: true) { _, wanted in height = max(height, wanted) }
            .presentationDetents([.height(max(height, wanted)), .large])
            .presentationDragIndicator(.visible)
            .presentationCornerRadius(28)
            .presentationBackground(HG.raised)
            .preferredColorScheme(.dark)
            .task { await source.refresh() }
            // Shows at once when somebody has signed in.
            .task(id: scenePhase) { if scenePhase == .active { await source.watch() } }
    }
}
#endif
