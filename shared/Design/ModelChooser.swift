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
    /// From the edge to what lights up behind a line.
    let inset: CGFloat
    let corner: CGFloat
    /// The mark at the chosen one.
    let check: CGFloat
    /// The column of agents, where there is one.
    var who: CGFloat = 0
    /// How high the levels are, and a line with a switch.
    let level: CGFloat
    let setting: CGFloat
    /// Behind the line that somebody points at.
    var here = HG.raised

    #if os(macOS)
    static let popover = ChooserLook(
        isSheet: false, name: .macRow, strong: .macRowStrong, note: .macNote, digits: .macMonoSmall,
        row: 30, ring: 14, ringLine: 2, side: 14, inset: 6, corner: 7, check: 16, who: 190, level: 48, setting: 36
    )
    #endif

    static let sheet = ChooserLook(
        isSheet: true, name: .row, strong: .rowStrong, note: .label, digits: .monoSmall,
        row: 46, ring: 20, ringLine: 2.6, side: Space.side, inset: 8, corner: 11, check: 20, level: 100, setting: 50
    )
}

/// What else can be done from here than to choose.
struct ChooserDesk {
    struct Extra: Identifiable {
        let title: String
        /// Below the rings, for one that stands under everybody.
        var icon: Icon?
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
    /// Asks for all of them again, where a list can be pulled down.
    var refresh: (@MainActor () async -> Void)?
    /// Quiet lines at the end of a list.
    var extras: (ModelChoices.Who) -> [Extra] = { _ in [] }
    /// A quiet line below everybody.
    var below: Extra?
    /// Explicit handoff only. Typing in this picker stays local.
    var browse: ((String) -> Void)?
}

#if os(macOS)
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
    @State private var height: CGFloat
    @State private var aim = PointerAim()
    @State private var pointed: ModelChoices.Who?
    @State private var turn: Task<Void, Never>?
    /// Where the pointer was at the last key. Rows that move below it are not pointed at.
    @State private var rest: CGPoint?

    init(
        _ choices: ModelChoices, dials: ModelDials = ModelDials(), desk: ChooserDesk = ChooserDesk(), look: ChooserLook = .popover,
        state: ModelChooserState? = nil, onTake: @escaping (Worker) -> Void, onClose: @escaping () -> Void
    ) {
        self.choices = choices
        self.dials = dials
        self.desk = desk
        self.look = look
        self.onTake = onTake
        self.onClose = onClose
        let state = state ?? .opened(choices)
        _state = State(initialValue: state)
        _height = State(initialValue: Self.height(choices, state: state, dials: dials, desk: desk, look: look))
    }

    var body: some View {
        VStack(spacing: 0) {
            searchField
            Rule()
            ZStack(alignment: .topLeading) {
                if state.showsLength, let scale = dials.scale {
                    LengthPanel(length: dials.length, scale: scale, look: look)
                } else {
                    // Between who and which model, also while a search has put them together.
                    if hasWho { HG.rule.frame(width: 1).padding(.leading, look.who) }
                    if state.isSearching { results } else { columns }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            ModelDialsArea(dials: dials, name: choices.chosenName, look: look, showsLength: $state.showsLength)
        }
        .frame(width: hasWho ? Self.width : Self.narrow, height: height)
        .coordinateSpace(.named("chooser"))
        .onChange(of: choices) { _, choices in
            state.fill(choices)
            // It may grow when more has become known. It never shrinks below somebody's pointer.
            height = max(height, Self.height(choices, state: state, dials: dials, desk: desk, look: look))
        }
        .onDisappear { turn?.cancel() }
    }

    static let width: CGFloat = 540
    /// With the models of one place only.
    static let narrow: CGFloat = 400

    /// With nobody but this Mac to choose from there is only the list of its models.
    private var hasWho: Bool { choices.rules.takesAgents }
    /// Where the models begin.
    private var edge: CGFloat { hasWho ? look.who + 1 : 0 }

    private static let mostHeight: CGFloat = 460
    private static let usualHeight: CGFloat = 400
    private static let searchHeight: CGFloat = 42
    private static let lineHeight: CGFloat = 32

    private static func height(
        _ choices: ModelChoices, state: ModelChooserState, dials: ModelDials, desk: ChooserDesk, look: ChooserLook
    ) -> CGFloat {
        // Before anything is known it has the height it will most likely need.
        if let who = state.who(choices), choices.page(who).isLooking { return usualHeight }
        let who = state.rows(choices)
        var left = CGFloat(who.able.count + who.others.count + (who.hidden > 0 ? 1 : 0)) * look.row
        left += (who.others.isEmpty ? 0 : 12) + (desk.below == nil ? 0 : look.row + 9) + 12
        let right = who.able.map { row -> CGFloat in
            let page = choices.page(row.who)
            let lines = page.lines + desk.extras(row.who).count + (state.isUnfolded(row.who) ? page.folded.count : 0)
            return lineHeight + CGFloat(lines) * look.row + CGFloat(page.hints.count) * 44 + 14
        }.max() ?? 0
        // Somebody who signs in here may be asked something.
        let asked: CGFloat = choices.known.agents.contains { $0.help() == .answer } ? 330 : 190
        let around = searchHeight + 1 + ModelDialsArea.height(dials, look: look)
        return min(max(left, right, asked) + around, mostHeight)
    }

    private var searchField: some View {
        HStack(spacing: 10) {
            IconView(.search, size: Sized.iconSmall)
            ChooserSearchField(text: state.query, prompt: Copy.Chooser.search) { text in
                state.type(text, choices)
            } onKey: { key in
                press(key)
            }
            if !state.query.isEmpty {
                IconButton(.close, Copy.Agents.pickerClearSearch, size: Sized.iconSmall) { state.type("", choices) }
                    .atEdge(.trailing, of: Sized.iconSmall)
            }
            if let browse = desk.browse {
                Button(Copy.Chooser.hub) { browse(state.query) }
                    .buttonStyle(.chooserQuiet(look))
                    .help(Copy.Models.searchHubLabel)
                    .accessibilityIdentifier("models.searchHub")
            }
        }
        .padding(.horizontal, look.side + 2)
        .frame(height: Self.searchHeight)
    }

    private var columns: some View {
        HStack(alignment: .top, spacing: 0) {
            if hasWho {
                whoColumn
                    .frame(width: look.who)
                    .padding(.trailing, 1)
            }
            if let who = state.who(choices) {
                let page = choices.page(who)
                VStack(alignment: .leading, spacing: 0) {
                    if page.line == nil {
                        Color.clear.frame(height: 6)
                    } else {
                        ChooserPageLine(page: page, choices: choices, look: look)
                            .padding(.horizontal, look.side)
                            .frame(minHeight: Self.lineHeight)
                            .padding(.top, 2)
                    }
                    ChooserPage(page: page, desk: desk, look: look, state: $state, onTake: take, onPoint: stand)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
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
                ChooserExtra(extra: below, look: look).padding(.horizontal, look.inset).padding(.vertical, 4)
            }
        }
        .onContinuousHover(coordinateSpace: .named("chooser")) { phase in
            switch phase {
            case let .active(point): aim.moved(x: point.x, y: point.y, at: ProcessInfo.processInfo.systemUptime)
            case .ended: aim.left()
            }
        }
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
        .onHover { isOver in point(at: row.who, isOver) }
    }

    /// Pointing at somebody shows their models. On the way over to the models the pointer crosses others, who aren't meant.
    private func point(at who: ModelChoices.Who, _ isOver: Bool) {
        guard isOver else {
            if pointed == who { pointed = nil }
            return
        }
        guard rest != NSEvent.mouseLocation else { return }
        pointed = who
        turn?.cancel()
        guard aim.isOnItsWay(to: look.who, height: height) else {
            state.look(at: who, choices)
            return
        }
        turn = Task { @MainActor in
            try? await Task.sleep(for: PointerAim.rest)
            if !Task.isCancelled, pointed == who { state.look(at: who, choices) }
        }
    }

    /// The pointer is on a line of the list. One that only slid below it isn't meant.
    private func stand(on spot: ModelChooserState.Spot) {
        if rest != NSEvent.mouseLocation { state.stand(on: spot) }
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
                    .padding(.leading, edge + look.side)
                    .frame(minHeight: look.row + 14)
            } else {
                ListArea(first: state.spot, spot: state.spot) {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(ChoiceFound.lines(found)) { line in
                            HStack(spacing: 0) {
                                Color.clear
                                    .overlay {
                                        if hasWho, let row = line.row {
                                            Button { state.look(at: row.who, choices) } label: { WhoLine(row: row, look: look) }
                                                .buttonStyle(.row)
                                                .accessibilityLabel(row.spoken)
                                                .padding(.horizontal, 6)
                                        }
                                    }
                                    .frame(width: edge, height: look.row)
                                if let choice = line.choice {
                                    ModelRow(choice: choice, columns: columns, look: look, spot: state.spot,
                                             owner: choices.row(.init(choice.worker))?.name, onTake: take, onPoint: stand)
                                } else {
                                    Spacer(minLength: 0)
                                }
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

    // MARK: What somebody does

    private func take(_ worker: Worker) {
        state.took(worker, choices)
        onTake(worker)
    }

    private func press(_ key: ModelChooserKey) -> Bool {
        rest = NSEvent.mouseLocation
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
#endif
