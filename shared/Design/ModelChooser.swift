import SwiftUI

/// The sizes of the chooser: in a popover on the Mac, or in a sheet on the phone.
struct ChooserLook: Sendable {
    let isSheet: Bool
    let name: TypeStyle
    let strong: TypeStyle
    let note: TypeStyle
    let digits: TypeStyle
    let row: CGFloat
    let ring: CGFloat
    let ringLine: CGFloat
    /// From the edge to the text.
    let side: CGFloat

    #if os(macOS)
    static let popover = ChooserLook(
        isSheet: false, name: .macRow, strong: .macRowStrong, note: .macNote, digits: .macMonoSmall,
        row: 30, ring: 14, ringLine: 2, side: 14
    )
    #endif
}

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

/// What else can be done from here than to choose.
struct ChooserDesk {
    struct Extra: Identifiable {
        let title: String
        var isAble = true
        let action: () -> Void

        var id: String { title }
    }

    var client: APIClient?
    var signIn: (AgentInfo) async -> String? = { _ in nil }
    var stopSigningIn: (AgentInfo) async -> String? = { _ in nil }
    var lookAgain: () async -> Void = {}
    /// Folders with models that can't be read right now, and the way to let the Mac read them.
    var notice: ModelListNotice?
    var openPrivacy: (() -> Void)?
    /// Quiet lines at the end of a list.
    var extras: (ModelChoices.Who) -> [Extra] = { _ in [] }
    /// A quiet line below everybody.
    var below: Extra?
}

/// Chooses who does the work, with which model, and how hard it thinks. Everything is there at once: who on one side, the
/// models on the other, the level below. A click chooses, and it stays open.
struct ModelChooser: View {
    let choices: ModelChoices
    let dials: ModelDials
    let desk: ChooserDesk
    let look: ChooserLook
    let onTake: (Worker) -> Void
    let onClose: () -> Void

    @State private var state: ModelChooserState
    /// Where the knob of the levels is held.
    @State private var held: Double?
    @State private var height: CGFloat
    @State private var aim = PointerAim()
    @State private var pointed: ModelChoices.Who?
    @State private var turn: Task<Void, Never>?
    /// Where the pointer was at the last key. Rows that move below it are not pointed at.
    @State private var rest: CGPoint?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    init(
        _ choices: ModelChoices, dials: ModelDials = ModelDials(), desk: ChooserDesk = ChooserDesk(), look: ChooserLook,
        state: ModelChooserState? = nil, onTake: @escaping (Worker) -> Void, onClose: @escaping () -> Void
    ) {
        self.choices = choices
        self.dials = dials
        self.desk = desk
        self.look = look
        self.onTake = onTake
        self.onClose = onClose
        let state = state ?? {
            var state = ModelChooserState()
            state.open(choices)
            return state
        }()
        _state = State(initialValue: state)
        _height = State(initialValue: Self.height(choices, state: state, dials: dials, desk: desk, look: look))
    }

    var body: some View {
        popover
            .onChange(of: choices) { _, choices in
                state.fill(choices)
                // It may grow when more has become known. It never shrinks below somebody's pointer.
                height = max(height, Self.height(choices, state: state, dials: dials, desk: desk, look: look))
            }
            .onDisappear { turn?.cancel() }
    }

    // MARK: - In a popover

    static let width: CGFloat = 540
    private static let mostHeight: CGFloat = 460
    private static let searchHeight: CGFloat = 42
    private static let whoWidth: CGFloat = 190
    private static let lineHeight: CGFloat = 32

    private static func height(
        _ choices: ModelChoices, state: ModelChooserState, dials: ModelDials, desk: ChooserDesk, look: ChooserLook
    ) -> CGFloat {
        let who = state.rows(choices)
        var left = CGFloat(who.able.count + who.others.count + (who.hidden > 0 ? 1 : 0)) * look.row
        left += (who.others.isEmpty ? 0 : 12) + (desk.below == nil ? 0 : look.row + 9) + 12
        let right = who.able.map { row -> CGFloat in
            let page = choices.page(row.who)
            let lines = page.lines + desk.extras(row.who).count + (state.isUnfolded(row.who) ? page.folded.count : 0)
            return lineHeight + CGFloat(lines) * look.row + CGFloat(page.hints.count) * 44 + 14
        }.max() ?? 0
        let around = searchHeight + 1 + bottomHeight(dials)
        return min(max(left, right, 190) + around, mostHeight)
    }

    private static func bottomHeight(_ dials: ModelDials) -> CGFloat {
        let line = dials.line
        var rows: [CGFloat] = []
        if line.isShown { rows.append(line.isSwitch ? 36 : 48) }
        if dials.fastPrice != nil { rows.append(36) }
        if dials.scale != nil { rows.append(36) }
        return rows.isEmpty ? 0 : rows.reduce(0, +) + 9
    }

    private var popover: some View {
        VStack(spacing: 0) {
            searchField
            Rule()
            ZStack(alignment: .topLeading) {
                if state.showsLength, let scale = dials.scale {
                    lengthPanel(scale)
                } else {
                    // Between who and which model, also while a search has put them together.
                    HG.rule.frame(width: 1).padding(.leading, Self.whoWidth)
                    if state.isSearching { results } else { columns }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            chosenPart
        }
        .frame(width: Self.width, height: height)
        .coordinateSpace(.named("chooser"))
    }

    private var searchField: some View {
        HStack(spacing: 10) {
            SearchSign()
                .stroke(HG.muted, style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
                .frame(width: 13, height: 13)
                .accessibilityHidden(true)
            #if os(macOS)
            ChooserSearchField(text: state.query, prompt: Copy.Chooser.search) { text in
                state.type(text, choices)
            } onKey: { key in
                press(key)
            }
            #endif
            if !state.query.isEmpty {
                Button(Copy.Agents.pickerClearSearch) { state.type("", choices) }
                    .buttonStyle(.chooserQuiet(look))
                    .fixedSize()
            }
        }
        .padding(.horizontal, look.side + 2)
        .frame(height: Self.searchHeight)
    }

    private var columns: some View {
        HStack(alignment: .top, spacing: 0) {
            whoColumn
                .frame(width: Self.whoWidth)
                .padding(.trailing, 1)
            if let who = state.who(choices) {
                pageColumn(choices.page(who))
                    // Every agent starts at the top of its own list.
                    .id(who)
            }
        }
    }

    // MARK: Who

    private var whoColumn: some View {
        let who = state.rows(choices)
        let shown = state.who(choices)
        return VStack(alignment: .leading, spacing: 0) {
            ListArea {
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(who.able) { row in whoRow(row, isShown: row.who == shown) }
                    if !who.others.isEmpty {
                        Color.clear.frame(height: 12)
                        ForEach(who.others) { row in whoRow(row, isShown: row.who == shown) }
                    }
                    if who.hidden > 0 {
                        Button { state.showsMissing = true } label: {
                            Text(Copy.Chooser.more(who.hidden))
                                .type(look.note)
                                .foregroundStyle(HG.dim)
                                .padding(.leading, 10 + look.ring + 9)
                                .frame(maxWidth: .infinity, minHeight: look.row, alignment: .leading)
                        }
                        .buttonStyle(.row)
                    }
                }
                .padding(6)
            }
            if let below = desk.below {
                Rule()
                extra(below).padding(.horizontal, 6).padding(.vertical, 4)
            }
        }
        #if os(macOS)
        .onContinuousHover(coordinateSpace: .named("chooser")) { phase in
            switch phase {
            case let .active(point): aim.moved(x: point.x, y: point.y, at: ProcessInfo.processInfo.systemUptime)
            case .ended: aim.left()
            }
        }
        #endif
    }

    private func whoRow(_ row: ModelChoices.Row, isShown: Bool) -> some View {
        Button { state.look(at: row.who, choices) } label: {
            WhoLine(row: row, look: look)
                .background { RoundedRectangle(cornerRadius: 7).fill(isShown ? HG.raised : .clear) }
        }
        .buttonStyle(.row)
        .help(row.left?.spoken ?? row.name)
        .accessibilityLabel(row.spoken)
        .accessibilityAddTraits(isShown ? .isSelected : [])
        #if os(macOS)
        .onHover { isOver in point(at: row.who, isOver) }
        #endif
    }

    #if os(macOS)
    /// Pointing at somebody shows their models. On the way over to the models the pointer crosses others, who aren't meant.
    private func point(at who: ModelChoices.Who, _ isOver: Bool) {
        guard isOver else {
            if pointed == who { pointed = nil }
            return
        }
        guard rest != NSEvent.mouseLocation else { return }
        pointed = who
        turn?.cancel()
        guard aim.isOnItsWay(to: Self.whoWidth, height: height) else {
            state.look(at: who, choices)
            return
        }
        turn = Task { @MainActor in
            try? await Task.sleep(for: PointerAim.rest)
            if !Task.isCancelled, pointed == who { state.look(at: who, choices) }
        }
    }
    #endif

    // MARK: Which model

    private func pageColumn(_ page: ModelChoices.Page) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            pageLine(page)
            if let agent = page.setup {
                ScrollView {
                    AgentSetup(
                        agent: agent, client: desk.client,
                        signIn: { await desk.signIn(agent) }, stop: { await desk.stopSigningIn(agent) },
                        lookAgain: desk.lookAgain
                    )
                    .padding(.horizontal, look.side)
                    .padding(.vertical, 14)
                }
                .scrollBounceBehavior(.basedOnSize)
            } else {
                list(page)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    @ViewBuilder
    private func pageLine(_ page: ModelChoices.Page) -> some View {
        if let line = page.line {
            let left = choices.row(page.who)?.left
            Text(line)
                .type(look.note)
                .foregroundStyle(left?.isLow == true && choices.hindrance(page.who) == nil ? HG.bad : HG.muted)
                .lineLimit(1)
                .minimumScaleFactor(0.85)
                .help(left?.spoken ?? line)
                .padding(.horizontal, look.side)
                .frame(maxWidth: .infinity, minHeight: Self.lineHeight, alignment: .leading)
                .padding(.top, 2)
        } else {
            Color.clear.frame(height: 6)
        }
    }

    private func list(_ page: ModelChoices.Page) -> some View {
        let isUnfolded = state.isUnfolded(page.who)
        let seen = page.choices + (isUnfolded ? page.folded : [])
        let columns = ChoiceColumns(seen)
        return ListArea(first: state.spot, spot: state.spot) {
            LazyVStack(alignment: .leading, spacing: 0) {
                if page.who == .thisMac, let notice = desk.notice, notice.hasPlaceIssues {
                    ModelPlacesNoticeView(notice: notice, onOpenSetting: desk.openPrivacy)
                        .padding(.horizontal, look.side)
                        .padding(.vertical, 8)
                }
                ForEach(page.choices) { choice in row(choice, columns) }
                if !page.folded.isEmpty {
                    foldRow(page, isUnfolded)
                    if isUnfolded { ForEach(page.folded) { choice in row(choice, columns) } }
                }
                if page.choices.isEmpty, page.folded.isEmpty { nothing(page) }
                ForEach(page.hints, id: \.self) { hint in
                    Text.marked(hint, code: look.digits, HG.muted)
                        .type(look.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, look.side)
                        .padding(.vertical, 8)
                }
                let extras = desk.extras(page.who)
                if !extras.isEmpty {
                    Rule().padding(.horizontal, look.side).padding(.vertical, 5)
                    ForEach(extras) { extra($0).padding(.horizontal, 6) }
                }
            }
            .padding(.bottom, 6)
        }
    }

    private func row(_ choice: ModelChoices.Choice, _ columns: ChoiceColumns) -> some View {
        let spot = ModelChooserState.Spot.model(choice.worker)
        return Button { take(choice.worker) } label: {
            ChoiceLine(choice: choice, columns: columns, look: look, isHere: state.spot == spot && choice.canTake)
        }
        .buttonStyle(.row)
        .disabled(!choice.canTake)
        .padding(.horizontal, 6)
        .help(choice.note.map { "\(choice.name)\n\($0)" } ?? choice.name)
        .accessibilityLabel(choice.spoken)
        .accessibilityAddTraits(choice.isChosen ? .isSelected : [])
        #if os(macOS)
        .onHover { isOver in
            if isOver, choice.canTake, rest != NSEvent.mouseLocation { state.stand(on: spot) }
        }
        #endif
        .id(spot)
    }

    private func foldRow(_ page: ModelChoices.Page, _ isUnfolded: Bool) -> some View {
        let spot = ModelChooserState.Spot.fold(page.who)
        return Button { state.toggle(page.who) } label: {
            HStack(spacing: 8) {
                Text(page.foldTitle).type(look.note).foregroundStyle(HG.muted).lineLimit(1)
                Chevron(direction: isUnfolded ? .up : .down, width: 8, lineWidth: 1.4).foregroundStyle(HG.dim)
                Spacer(minLength: 0)
            }
            .padding(.horizontal, look.side - 6)
            .frame(minHeight: look.row)
            .background { RoundedRectangle(cornerRadius: 7).fill(state.spot == spot ? HG.raised : .clear) }
        }
        .buttonStyle(.row)
        .padding(.horizontal, 6)
        .accessibilityLabel(page.foldTitle)
        .accessibilityValue(isUnfolded ? Copy.Files.isOpen : Copy.Files.isClosed)
        #if os(macOS)
        .onHover { isOver in if isOver, rest != NSEvent.mouseLocation { state.stand(on: spot) } }
        #endif
        .id(spot)
    }

    @ViewBuilder
    private func nothing(_ page: ModelChoices.Page) -> some View {
        if let empty = page.empty {
            Text(empty)
                .type(look.note)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, look.side)
                .padding(.vertical, 8)
        } else if page.isLooking {
            HStack(spacing: 10) {
                TurningArc(size: 14, lineWidth: 1.6)
                Text(Copy.Models.looking).type(look.note).foregroundStyle(HG.muted)
            }
            .padding(.horizontal, look.side)
            .frame(minHeight: look.row)
        }
    }

    private func extra(_ extra: ChooserDesk.Extra) -> some View {
        Button(action: extra.action) {
            Text(extra.title)
                .frame(maxWidth: .infinity, minHeight: look.row, alignment: .leading)
                .padding(.horizontal, look.side - 6)
        }
        .buttonStyle(.chooserQuiet(look))
        .disabled(!extra.isAble)
    }

    // MARK: What a search finds

    /// The same two sides: who stands beside the first of their models that was found.
    private var results: some View {
        let found = choices.search(state.query)
        let columns = ChoiceColumns(found.flatMap(\.choices))
        return Group {
            if found.isEmpty {
                Text(Copy.Agents.pickerNoMatch)
                    .type(look.note)
                    .foregroundStyle(HG.muted)
                    .padding(.leading, Self.whoWidth + 1 + look.side)
                    .frame(minHeight: look.row + 14)
            } else {
                ListArea(first: state.spot, spot: state.spot) {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(ChoiceFound.lines(found)) { line in
                            HStack(spacing: 0) {
                                Color.clear
                                    .overlay {
                                        if let row = line.row {
                                            Button { state.look(at: row.who, choices) } label: { WhoLine(row: row, look: look) }
                                                .buttonStyle(.row)
                                                .accessibilityLabel(row.spoken)
                                                .padding(.horizontal, 6)
                                        }
                                    }
                                    .frame(width: Self.whoWidth + 1, height: look.row)
                                if let choice = line.choice { row(choice, columns) } else { Spacer(minLength: 0) }
                            }
                            .frame(minHeight: look.row)
                            .padding(.top, line.isFirst && line.id != 0 ? 8 : 0)
                        }
                    }
                    .padding(.vertical, 6)
                }
            }
        }
    }

    // MARK: How hard it thinks, and what else can be set

    @ViewBuilder
    private var chosenPart: some View {
        let line = dials.line
        if line.isShown || dials.fastPrice != nil || dials.scale != nil {
            Rule()
            VStack(spacing: 0) {
                if line.isShown {
                    if line.isSwitch { thinkingRow(line) } else { levelRow(line) }
                }
                if let price = dials.fastPrice { fastRow(price) }
                if let scale = dials.scale { lengthRow(scale) }
            }
            .padding(.vertical, 4)
        }
    }

    private var chosenName: String {
        choices.chosen.first.map { $0.modelName(models: choices.known.models, agents: choices.known.agents) } ?? ""
    }

    private func levelRow(_ line: EffortLine) -> some View {
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 0) {
                Text(chosenName).type(look.note).foregroundStyle(HG.muted).truncationMode(.middle)
                Text(EffortLine.word(held.flatMap { line.level(at: $0) } ?? line.chosen))
                    .type(look.strong).foregroundStyle(HG.ink)
            }
            .lineLimit(1)
            .padding(.leading, look.side + 2)
            .padding(.trailing, 8)
            .frame(width: Self.whoWidth + 1, alignment: .leading)
            .accessibilityHidden(true)
            HStack(spacing: 8) {
                Text(Copy.Chooser.faster)
                EffortSlider(line: line, look: look, held: $held) { dials.effort.wrappedValue = $0 }
                Text(Copy.Chooser.deeper)
            }
            .type(look.note)
            .foregroundStyle(HG.dim)
            .lineLimit(1)
            .padding(.horizontal, look.side)
        }
        .frame(height: 48)
    }

    private func thinkingRow(_ line: EffortLine) -> some View {
        setting(Copy.Chooser.thinking, chosenName, isOn: Binding(
            get: { line.chosen == .on }, set: { dials.effort.wrappedValue = $0 ? .on : ReasoningEffort.none }
        ))
    }

    private func fastRow(_ price: String) -> some View {
        setting(Copy.Chooser.fast, price, isOn: dials.isFast).disabled(!dials.canChangeSpeed)
    }

    private func setting(_ title: String, _ note: String, isOn: Binding<Bool>) -> some View {
        Toggle(isOn: isOn) { settingWords(title, note) }
            .toggleStyle(ChooserSwitchStyle())
            .padding(.trailing, look.side)
            .frame(height: 36)
            .help(note)
    }

    private func settingWords(_ title: String, _ note: String) -> some View {
        HStack(spacing: 0) {
            Text(title).type(look.name).foregroundStyle(HG.ink)
                .padding(.leading, look.side + 2)
                .frame(width: Self.whoWidth + 1, alignment: .leading)
            Text(note).type(look.note).foregroundStyle(HG.muted)
                .truncationMode(.middle)
                .padding(.leading, look.side)
        }
        .lineLimit(1)
    }

    private func lengthRow(_ scale: ContextScale) -> some View {
        Button {
            withAnimation(reduceMotion ? nil : .snappy(duration: 0.18)) { state.showsLength.toggle() }
        } label: {
            HStack(spacing: 8) {
                settingWords(Copy.Length.title, scale.words(for: dials.length.wrappedValue))
                    .frame(maxWidth: .infinity, alignment: .leading)
                Chevron(direction: state.showsLength ? .down : .up, width: 9, lineWidth: 1.4)
                    .foregroundStyle(HG.dim)
                    .padding(.trailing, look.side + 2)
            }
            .frame(height: 36)
        }
        .buttonStyle(.row)
        .accessibilityLabel(Copy.Length.title)
        .accessibilityValue(scale.words(for: dials.length.wrappedValue))
    }

    private func lengthPanel(_ scale: ContextScale) -> some View {
        ScrollView {
            ContextChooser(context: dials.length, scale: scale)
                .padding(.horizontal, look.side + 2)
                .padding(.vertical, 14)
        }
        .scrollBounceBehavior(.basedOnSize)
    }

    // MARK: - What somebody does

    private func take(_ worker: Worker) {
        state.took(worker, choices)
        onTake(worker)
    }

    private func press(_ key: ModelChooserKey) -> Bool {
        #if os(macOS)
        rest = NSEvent.mouseLocation
        #endif
        switch key {
        case .up: state.move(-1, choices)
        case .down: state.move(1, choices)
        case .previousWho: state.moveWho(-1, choices)
        case .nextWho: state.moveWho(1, choices)
        case .left, .right:
            // In a word that somebody types these belong to the letters.
            guard state.query.isEmpty else { return false }
            if let level = dials.line.moved(by: key == .right ? 1 : -1) { dials.effort.wrappedValue = level }
        case .enter: follow(state.enter(choices))
        case .escape: follow(state.escape(choices))
        }
        return true
    }

    private func follow(_ outcome: ModelChooserState.Outcome) {
        switch outcome {
        case .nothing: break
        case let .take(worker): take(worker)
        case .close: onClose()
        }
    }
}

// MARK: - Rows

/// Who: a ring that shows what is left, the name, and the number or the one thing to do.
private struct WhoLine: View {
    let row: ModelChoices.Row
    let look: ChooserLook

    var body: some View {
        let isAble = row.need == nil
        HStack(spacing: 0) {
            Group {
                if row.isLooking {
                    TurningArc(size: look.ring, lineWidth: look.ringLine)
                } else if row.who == .recent {
                    RecentSign(size: look.ring, lineWidth: look.ringLine)
                } else {
                    LeftRing(left: row.left, size: look.ring, lineWidth: look.ringLine, isAble: isAble)
                }
            }
            .padding(.trailing, 9)
            Text(row.name)
                .type(!isAble ? look.note : row.holdsChosen ? look.strong : look.name)
                .foregroundStyle(!isAble ? HG.dim : row.holdsChosen ? HG.accentText : HG.ink)
                .lineLimit(1)
                // Two accounts of the same agent differ at the end.
                .truncationMode(.middle)
            Spacer(minLength: 7)
            if let need = row.need {
                Text(need.word).type(look.note).foregroundStyle(HG.muted).fixedSize()
            } else if let number = row.left?.number {
                Text(number).type(look.note).monospacedDigit()
                    .foregroundStyle(row.left?.isLow == true ? HG.bad : HG.muted).fixedSize()
            }
        }
        .padding(.horizontal, 10)
        .frame(minHeight: look.row)
        .contentShape(Rectangle())
    }
}

/// How much room the names of a list and their sizes take, the same in every row.
private struct ChoiceColumns {
    /// The longest ones. Which of them is the widest is only known when they are drawn.
    let names: [String]
    let notes: [String]
    let sizes: [String]

    init(_ choices: [ModelChoices.Choice]) {
        func longest(_ words: [String]) -> [String] { Array(Set(words).sorted { ($0.count, $0) > ($1.count, $1) }.prefix(4)) }
        // Where a size stands at the end, a name has all the room before it.
        names = longest(choices.filter { $0.size == nil }.map(\.name))
        notes = longest(choices.filter { $0.size == nil }.compactMap(\.note))
        sizes = longest(choices.compactMap(\.size))
    }
}

/// Takes as much room as the widest of these, and shows nothing.
private struct RoomFor: View {
    let words: [String]
    let style: TypeStyle

    var body: some View {
        ZStack(alignment: .leading) {
            ForEach(words.indices, id: \.self) { Text(words[$0]).type(style).monospacedDigit().lineLimit(1) }
        }
        .hidden()
        .accessibilityHidden(true)
    }
}

/// One model: its name, a few words about it, its size where that matters, and a check mark when it is chosen.
private struct ChoiceLine: View {
    let choice: ModelChoices.Choice
    let columns: ChoiceColumns
    let look: ChooserLook
    let isHere: Bool

    var body: some View {
        HStack(spacing: 8) {
            NameAndNote(gap: 14, isNoteLast: choice.size != nil, spare: choice.isChosen || choice.size != nil ? 0 : 22) {
                RoomFor(words: choice.size == nil ? columns.names : [choice.name], style: look.strong)
                RoomFor(words: choice.size == nil ? columns.notes : [choice.note].compactMap { $0 }, style: look.note)
                name
                note
            }
            if let size = choice.size {
                RoomFor(words: columns.sizes, style: look.note)
                    .overlay(alignment: .trailing) {
                        Text(size).type(look.note).monospacedDigit().foregroundStyle(HG.dim).lineLimit(1).fixedSize()
                    }
            }
            // Sizes stand in one column, so there the room for the sign is kept.
            if choice.isChosen || choice.size != nil {
                ZStack { if choice.isChosen { CheckSign() } }.frame(width: 14)
            }
        }
        .padding(.leading, look.side - 6)
        .padding(.trailing, 8)
        .frame(minHeight: look.row)
        .background { RoundedRectangle(cornerRadius: 7).fill(choice.isChosen ? HG.accentSoft : isHere ? HG.raised : .clear) }
        .overlay {
            // Keys can stand on the chosen one too.
            if choice.isChosen, isHere { RoundedRectangle(cornerRadius: 7).strokeBorder(HG.accent.opacity(0.45), lineWidth: 1) }
        }
        .opacity(choice.canTake ? 1 : 0.45)
    }

    private var name: some View {
        Text(choice.name)
            .type(choice.isChosen ? look.strong : look.name)
            .foregroundStyle(HG.ink)
            .lineLimit(1)
            .truncationMode(.middle)
    }

    @ViewBuilder
    private var note: some View {
        let notes = choice.notes
        if let shortest = notes.last {
            ViewThatFits(in: .horizontal) {
                ForEach(notes.indices, id: \.self) { Text(notes[$0]).lineLimit(1).fixedSize() }
                Text(shortest).lineLimit(1)
            }
            .type(look.note)
            .foregroundStyle(choice.isUsedUp ? HG.bad : choice.isInMemory ? HG.accentText : HG.muted)
        } else {
            Color.clear.frame(width: 0, height: 0)
        }
    }
}

/// One line of what a search found, with who it is on the first of theirs.
private struct ChoiceFound: Identifiable {
    let id: Int
    let row: ModelChoices.Row?
    let choice: ModelChoices.Choice?

    var isFirst: Bool { row != nil }

    static func lines(_ found: [ModelChoices.Found]) -> [ChoiceFound] {
        var lines: [ChoiceFound] = []
        for group in found {
            if group.choices.isEmpty { lines.append(ChoiceFound(id: lines.count, row: group.row, choice: nil)) }
            for (index, choice) in group.choices.enumerated() {
                lines.append(ChoiceFound(id: lines.count, row: index == 0 ? group.row : nil, choice: choice))
            }
        }
        return lines
    }
}

// MARK: - Styles

/// Quiet words that can be clicked, in the size of the list they stand in.
private struct ChooserQuietStyle: ButtonStyle {
    let look: ChooserLook

    func makeBody(configuration: Configuration) -> some View {
        Drawing(look: look, configuration: configuration)
    }

    private struct Drawing: View {
        let look: ChooserLook
        let configuration: Configuration
        @Environment(\.isEnabled) private var isEnabled
        @State private var isOver = false

        var body: some View {
            configuration.label
                .type(look.note)
                .foregroundStyle(isOver && isEnabled ? HG.ink : HG.muted)
                .contentShape(Rectangle())
                .opacity(isEnabled ? (configuration.isPressed ? 0.6 : 1) : 0.4)
                .onHover { isOver = $0 }
        }
    }
}

private extension ButtonStyle where Self == ChooserQuietStyle {
    static func chooserQuiet(_ look: ChooserLook) -> ChooserQuietStyle { ChooserQuietStyle(look: look) }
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
