import SwiftUI

/// The same chooser as a sheet on the phone: everybody in a row to swipe, their models below, and what can be set at the
/// bottom, where the thumb is. A tap chooses, and the sheet stays open.
struct ModelChooserSheet: View {
    let choices: ModelChoices
    let dials: ModelDials
    let desk: ChooserDesk
    let onTake: (Worker) -> Void

    @State private var state: ModelChooserState
    @State private var isFinding: Bool
    @FocusState private var isTyping: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private let look = ChooserLook.sheet

    init(
        _ choices: ModelChoices, dials: ModelDials = ModelDials(), desk: ChooserDesk = ChooserDesk(),
        state: ModelChooserState? = nil, onTake: @escaping (Worker) -> Void
    ) {
        self.choices = choices
        self.dials = dials
        self.desk = desk
        self.onTake = onTake
        let state = state ?? .opened(choices)
        _state = State(initialValue: state)
        _isFinding = State(initialValue: state.isSearching)
    }

    /// The same for everybody, so that nothing moves below the finger that goes from one to the next.
    static func height(_ choices: ModelChoices, dials: ModelDials, desk: ChooserDesk, scale: CGFloat = 1) -> CGFloat {
        let look = ChooserLook.sheet
        let state = ModelChooserState.opened(choices)
        // It does not grow under somebody's thumb when the rest arrives.
        if let who = state.who(choices), choices.page(who).isLooking { return usualHeight(scale: scale) }
        let lines = state.rows(choices).able.map { row in
            let page = choices.page(row.who)
            return page.lines + desk.extras(row.who).count + (state.isUnfolded(row.who) ? page.folded.count : 0) + 2 * page.hints.count
        }.max() ?? 0
        let list = min(max(CGFloat(lines), 4), 7.5) * look.row + 12
        return (headHeight + lineHeight + list + ModelDialsArea.height(dials, look: look)) * scale
    }

    /// The height before anything is known: that of an agent with a few models that has levels, which is what comes most often.
    static func usualHeight(scale: CGFloat = 1) -> CGFloat {
        let look = ChooserLook.sheet
        return (headHeight + lineHeight + 5 * look.row + 12 + look.level + 9) * scale
    }

    private static let headHeight: CGFloat = 129
    private static let lineHeight: CGFloat = 44
    /// With fewer models there is nothing to look for.
    private static let worthASearch = 9

    var body: some View {
        VStack(spacing: 0) {
            if isFinding { search } else { everybody }
            Rule()
            ZStack(alignment: .topLeading) {
                if state.showsLength, let scale = dials.scale {
                    LengthPanel(length: dials.length, scale: scale, look: look)
                } else if isFinding {
                    results
                } else if let who = state.who(choices) {
                    models(choices.page(who))
                        // Every agent starts at the top of its own list.
                        .id(who)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            // The letters to type with need the room.
            if !isFinding { ModelDialsArea(dials: dials, name: choices.chosenName, look: look, showsLength: $state.showsLength) }
        }
        .background(HG.raised)
        .onChange(of: choices) { _, choices in state.fill(choices) }
        .sensoryFeedback(.selection, trigger: choices.chosen)
    }

    // MARK: Who

    private var everybody: some View {
        let who = state.rows(choices)
        let shown = state.who(choices)
        return ScrollViewReader { reader in
            ScrollView(.horizontal) {
                HStack(alignment: .top, spacing: 2) {
                    ForEach(who.able + who.others) { row in
                        Button { state.look(at: row.who, choices) } label: { WhoTile(row: row, isShown: row.who == shown) }
                            .buttonStyle(.row)
                            .accessibilityLabel(row.spoken)
                            .accessibilityAddTraits(row.who == shown ? .isSelected : [])
                            .id(row.who)
                    }
                    if who.hidden > 0 {
                        Button { state.showsMissing = true } label: {
                            Text(Copy.Chooser.more(who.hidden))
                                .type(look.note)
                                .foregroundStyle(HG.muted)
                                .padding(.horizontal, 12)
                                .frame(minHeight: WhoTile.ring + 20)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.row)
                    }
                }
                .padding(.horizontal, look.inset)
            }
            .scrollIndicators(.hidden)
            .onAppear { if let shown { reader.scrollTo(shown, anchor: .center) } }
            .onChange(of: shown) { _, shown in
                guard let shown else { return }
                withAnimation(reduceMotion ? nil : .snappy(duration: 0.2)) { reader.scrollTo(shown, anchor: .center) }
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .padding(.top, 20)
        .padding(.bottom, 8)
    }

    // MARK: Which model

    private func models(_ page: ModelChoices.Page) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                ChooserPageLine(page: page, choices: choices, look: look)
                    .padding(.vertical, 6)
                Spacer(minLength: 0)
                if choices.count >= Self.worthASearch || desk.browse != nil {
                    IconButton(.search, Copy.Chooser.search) { isFinding = true }
                        .atEdge(.trailing)
                }
            }
            .padding(.horizontal, look.side)
            .frame(minHeight: page.line == nil && choices.count < Self.worthASearch && desk.browse == nil ? 8 : Self.lineHeight)
            ChooserPage(page: page, desk: desk, look: look, state: $state, onTake: take)
                .chooserRefresh(desk.refresh)
        }
    }

    // MARK: Search

    private var search: some View {
        HStack(spacing: 10) {
            IconView(.search, size: Sized.iconSmall)
            TextField(
                "", text: Binding(get: { state.query }, set: { state.type($0, choices) }),
                prompt: Text(Copy.Chooser.search).foregroundStyle(HG.dim)
            )
            .type(look.name)
            .foregroundStyle(HG.ink)
            .textFieldStyle(.plain)
            .autocorrectionDisabled()
            #if os(iOS)
            .textInputAutocapitalization(.never)
            #endif
            .focused($isTyping)
            .submitLabel(.done)
            .onSubmit {
                switch state.enter(choices) {
                case let .take(worker): take(worker)
                case .close: stopFinding()
                case .nothing: break
                }
            }
            .accessibilityLabel(Copy.Chooser.search)
            Button(Copy.Screen.labelCancel) { stopFinding() }
                .buttonStyle(.chooserQuiet(look))
                .frame(minHeight: 44)
        }
        .padding(.horizontal, look.side)
        .padding(.top, 20)
        .padding(.bottom, 6)
        .task { isTyping = true }
    }

    private func stopFinding() {
        state.type("", choices)
        isTyping = false
        isFinding = false
    }

    /// Who stands above those of their models that were found.
    private var results: some View {
        let found = choices.search(state.query)
        let columns = ChoiceColumns(found.flatMap(\.choices))
        return VStack(alignment: .leading, spacing: 0) {
            if let browse = desk.browse {
                Button(Copy.Chooser.hub) {
                    isTyping = false
                    browse(state.query)
                }
                .buttonStyle(.chooserQuiet(look))
                .frame(minHeight: 44)
                .padding(.horizontal, look.side)
                .accessibilityIdentifier("models.searchHub")
            }
            if found.isEmpty {
                if state.isSearching {
                    Text(Copy.Agents.pickerNoMatch).type(look.note).foregroundStyle(HG.muted).padding(look.side)
                }
            } else {
                ListArea {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(found) { group in
                            Button {
                                stopFinding()
                                state.look(at: group.row.who, choices)
                            } label: {
                                WhoLine(row: group.row, look: look)
                            }
                            .buttonStyle(.row)
                            .accessibilityLabel(group.row.spoken)
                            .padding(.horizontal, look.inset)
                            .padding(.top, group.id == found.first?.id ? 0 : 8)
                            ForEach(group.choices) { choice in
                                ModelRow(choice: choice, columns: columns, look: look, spot: nil, owner: group.row.name, onTake: take)
                            }
                        }
                    }
                    .padding(.vertical, 6)
                }
            }
        }
    }

    private func take(_ worker: Worker) {
        state.took(worker, choices)
        onTake(worker)
        // Whoever has found it wants to see how hard it thinks.
        if isFinding { stopFinding() }
    }
}

/// Who, to tap on: the ring with what is left, dark inside like the black hole, the name, and the number below.
private struct WhoTile: View {
    let row: ModelChoices.Row
    let isShown: Bool

    @ScaledMetric(relativeTo: .footnote) private var scale: CGFloat = 1

    static let ring: CGFloat = 40

    var body: some View {
        let isAble = row.need == nil
        let ring = Self.ring * min(scale, 1.5)
        VStack(spacing: 6) {
            Group {
                if row.isLooking {
                    TurningArc(size: ring, lineWidth: 3)
                } else if row.who == .recent {
                    IconView(.clock, size: Self.ring * 0.6).frame(width: ring, height: ring)
                } else {
                    LeftRing(left: row.left, size: ring, lineWidth: 4, isAble: isAble)
                }
            }
            .background { Circle().inset(by: 1).fill(HG.background) }
            VStack(spacing: 1) {
                Text(row.name)
                    .type(row.holdsChosen ? .labelStrong : .label)
                    .foregroundStyle(!isAble ? HG.muted : row.holdsChosen ? HG.accentText : HG.ink)
                    .truncationMode(.middle)
                Text(row.need?.word ?? row.left?.number ?? " ")
                    .type(.chooserNumber)
                    .monospacedDigit()
                    .foregroundStyle(row.left?.isLow == true ? HG.bad : HG.muted)
            }
            .lineLimit(1)
        }
        .padding(.horizontal, 6)
        .frame(minWidth: 76 * scale, maxWidth: 112 * scale)
        .padding(.vertical, 8)
        .background { RoundedRectangle(cornerRadius: 14).fill(isShown ? HG.background.opacity(0.55) : .clear) }
        .contentShape(Rectangle())
    }
}

private extension TypeStyle {
    static let labelStrong = TypeStyle(face: .sans, size: 14, weight: .medium, lineHeight: 1.4)
    static let chooserNumber = TypeStyle(face: .sans, size: 13, lineHeight: 1.3)
}

private extension View {
    /// Pulling the list down asks again.
    @ViewBuilder
    func chooserRefresh(_ refresh: (@MainActor () async -> Void)?) -> some View {
        if let refresh { pullForNews(refresh) } else { self }
    }
}
