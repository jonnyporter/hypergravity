import SwiftUI

/// Who works: a model on this Mac, or Claude Code, Codex or Antigravity with one of theirs, how
/// long it thinks and how much it can keep in mind.
struct WorkerChoice: View {
    @Environment(AppModel.self) private var app

    let worker: Worker?
    /// While it works, only a model of the same agent can take over.
    var isWorking = false
    @Binding var effort: ReasoningEffort
    @Binding var context: Int
    var isGitRepo = false
    var onCleanHandOver: ((Worker) -> Void)? = nil
    var onStartRace: (() -> Void)? = nil
    let onChoose: (Worker) -> Void

    @State private var remotePlaces: [PlaceInfo] = []
    @State private var fieldArea = LengthFieldArea()

    var body: some View {
        ChoiceButton(
            choice: .worker, title: worker.map(app.name) ?? Copy.Screen.labelNoModel,
            short: worker.flatMap { $0.shortName(models: app.models, agents: app.agents) }, label: Copy.Box.worker, width: 400
        ) { close in
            VStack(alignment: .leading, spacing: 20) {
                if !remotePlaces.isEmpty {
                    Menu(Copy.Places.computersHeading) {
                        ForEach(remotePlaces) { place in
                            Section(place.name) {
                                if let reason = place.disabledReason { Text(reason) }
                                ForEach(place.models) { model in
                                    Text(model.displayLabel)
                                }
                            }
                        }
                    }
                }
                WorkerList(
                    worker: worker,
                    isWorking: isWorking,
                    close: close,
                    onCleanHandOver: onCleanHandOver
                ) { chosen in
                    onChoose(chosen)
                    close()
                }
                .ignoresLengthFieldCommit()
                let efforts = chosenEfforts
                if !efforts.isEmpty {
                    EffortChooser(options: efforts, effort: $effort)
                }
                // The other agents look after their own memory.
                if worker?.isLocal ?? true {
                    let model = worker.flatMap { chosen in app.models.first { $0.id == chosen.modelID } }
                    ContextChooser(context: $context, scale: ContextScale(model))
                }
                if app.workersSupported, isGitRepo, let onStartRace {
                    Rule()
                    Button(Copy.Workers.startRace) {
                        close()
                        onStartRace()
                    }
                    .buttonStyle(.macQuiet(HG.accentText))
                    .disabled(isWorking)
                }
            }
            .lengthFieldScope(fieldArea)
            .task {
                guard let api = app.client else { return }
                remotePlaces = (try? await api.fetchPlaces().filter { !$0.isLocal }) ?? []
            }
        }
    }

    private var chosenEfforts: [ReasoningEffort] {
        guard let worker else { return [] }
        if !worker.isLocal, app.agents.first(where: { $0.id == worker.agentID })?.problem != nil {
            return []
        }
        return worker.efforts(models: app.models, agents: app.agents, localEfforts: app.modelEfforts)
    }
}

private struct WorkerList: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let worker: Worker?
    let isWorking: Bool
    let close: () -> Void
    var onCleanHandOver: ((Worker) -> Void)? = nil
    let onChoose: (Worker) -> Void

    /// Whose models are shown. In segment mode, defaults to the current worker's agent.
    @State private var shown: String?
    @State private var query = ""
    @State private var highlightedID: String?
    @FocusState private var searchFocused: Bool
    @FocusState private var listFocused: Bool
    @FocusState private var drilledFocused: Bool

    var body: some View {
        let picker = WorkerPickerModel(agents: app.agents, models: app.models, device: .mac, query: query)
        VStack(alignment: .leading, spacing: 10) {
            if picker.usesSegments {
                segmentPicker(picker)
            } else {
                groupedPicker(picker)
            }
        }
        .modifier(WatchAgents())
        .onChange(of: picker.usesSegments) { _, usesSegments in
            if !usesSegments {
                highlightedID = picker.visibleEntries.first?.id
            }
        }
    }

    // MARK: - 4 or fewer choices

    @ViewBuilder
    private func segmentPicker(_ picker: WorkerPickerModel) -> some View {
        let place = shown ?? worker?.agentID ?? Worker.local
        if !app.agents.isEmpty {
            SegmentRow(
                label: Copy.Screen.labelAgent,
                options: picker.segmentIDs,
                selection: Binding(get: { place }, set: { shown = $0 })
            ) { id in id == Worker.local ? Copy.Places.local(on: .mac) : AgentInfo.name(of: id, in: app.agents) }
        }
        if isWorking, place != worker?.agentID {
            Text(Copy.Screen.labelYouCanSwitchAgentsAfterThisWork)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
        Group {
            if let agent = app.agents.first(where: { $0.id == place }) {
                AgentModels(
                    agent: agent,
                    models: agent.models,
                    worker: worker,
                    isWorking: isWorking,
                    onCleanHandOver: onCleanHandOver.map { action in
                        { target in
                            action(target)
                            close()
                        }
                    },
                    onChoose: onChoose
                )
                .id(agent.id)
            } else {
                local(app.models)
            }
        }
        .disabled(isWorking && place != worker?.agentID)
    }

    // MARK: - 5 or more choices

    @ViewBuilder
    private func groupedPicker(_ picker: WorkerPickerModel) -> some View {
        if let place = shown,
           let entry = picker.visibleEntries.first(where: { $0.id == place }) ?? fallbackEntry(for: place) {
            let goBack = {
                shown = nil
                highlightedID = place
                if picker.showsSearch {
                    searchFocused = true
                } else {
                    listFocused = true
                }
            }
            VStack(alignment: .leading, spacing: 10) {
                BackBarButton(title: Copy.Agents.pickerBack, action: goBack)
                if isWorking, place != worker?.agentID {
                    Text(Copy.Screen.labelYouCanSwitchAgentsAfterThisWork)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Group {
                    switch entry {
                    case let .local(models):
                        local(models)
                    case let .agent(agent, matchedModels):
                        AgentModels(
                            agent: agent,
                            models: matchedModels,
                            worker: worker,
                            isWorking: isWorking,
                            onCleanHandOver: onCleanHandOver.map { action in
                                { target in
                                    action(target)
                                    close()
                                }
                            },
                            onChoose: onChoose
                        )
                        .id(agent.id)
                    }
                }
                .disabled(isWorking && place != worker?.agentID)
            }
            .focusable()
            .focusEffectDisabled()
            .focused($drilledFocused)
            .onAppear { drilledFocused = true }
            .onKeyPress(.escape) {
                goBack()
                return .handled
            }
        } else {
            groupedList(picker)
        }
    }

    private func fallbackEntry(for id: String) -> WorkerPickerModel.Entry? {
        if id == Worker.local { return .local(models: app.models) }
        return app.agents.first(where: { $0.id == id }).map { .agent($0, matchedModels: $0.models) }
    }

    @ViewBuilder
    private func groupedList(_ picker: WorkerPickerModel) -> some View {
        let entries = picker.visibleEntries
        VStack(alignment: .leading, spacing: 10) {
            if picker.showsSearch {
                HStack(spacing: 8) {
                    TextField(
                        "",
                        text: $query,
                        prompt: Text(Copy.Agents.pickerSearch).foregroundStyle(HG.dim)
                    )
                    .textFieldStyle(.plain)
                    .type(.macRow)
                    .foregroundStyle(HG.ink)
                    .focused($searchFocused)
                    .accessibilityLabel(Copy.Agents.pickerSearch)
                    if !query.isEmpty {
                        Button(Copy.Agents.pickerClearSearch) {
                            query = ""
                            searchFocused = true
                        }
                        .buttonStyle(.macQuiet(HG.muted, .macNote, height: 22))
                        .fixedSize()
                    }
                }
                .padding(.horizontal, 10)
                .frame(minHeight: 34)
                .overlay {
                    RoundedRectangle(cornerRadius: 8)
                        .strokeBorder(searchFocused ? HG.accent : HG.rule, lineWidth: 1)
                        .allowsHitTesting(false)
                }
            }

            if isWorking {
                Text(Copy.Screen.labelYouCanSwitchAgentsAfterThisWork)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if picker.isEmpty {
                Text(Copy.Agents.pickerNoMatch)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 12)
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 0) {
                            ForEach(Array(picker.groups.enumerated()), id: \.element.id) { groupIndex, group in
                                MacLabel(group.title)
                                    .padding(.top, groupIndex == 0 ? 0 : 12)
                                    .padding(.bottom, 4)
                                ForEach(Array(group.entries.enumerated()), id: \.element.id) { index, entry in
                                    groupedEntryRow(
                                        entry,
                                        isHighlighted: highlightedID == entry.id,
                                        isSelectable: picker.canSelect(entryID: entry.id, currentWorker: worker, isWorking: isWorking),
                                        hasRule: index > 0
                                    )
                                    .id(entry.id)
                                }
                            }
                        }
                    }
                    .frame(maxHeight: 280)
                    .scrollBounceBehavior(.basedOnSize)
                    .onChange(of: highlightedID) { _, next in
                        if let next {
                            proxy.scrollTo(next)
                        }
                    }
                }
            }
        }
        .focusable(!picker.showsSearch)
        .focusEffectDisabled()
        .focused($listFocused)
        .onAppear {
            highlightedID = PickerNavigation.initialHighlight(
                current: highlightedID,
                workerAgentID: worker?.agentID,
                in: entries
            )
            if picker.showsSearch {
                searchFocused = true
            } else {
                listFocused = true
            }
        }
        .onChange(of: query) { _, _ in
            let current = WorkerPickerModel(agents: app.agents, models: app.models, device: .mac, query: query).visibleEntries
            if let highlightedID, current.contains(where: { $0.id == highlightedID }) {
                return
            }
            highlightedID = current.first?.id
        }
        .onKeyPress(.upArrow) {
            highlightedID = PickerNavigation.moveHighlight(current: highlightedID, in: entries, offset: -1)
            return .handled
        }
        .onKeyPress(.downArrow) {
            highlightedID = PickerNavigation.moveHighlight(current: highlightedID, in: entries, offset: 1)
            return .handled
        }
        .onKeyPress(.return) {
            guard let target = PickerNavigation.enterAction(
                entries: entries,
                highlightedID: highlightedID,
                currentWorker: worker,
                isWorking: isWorking
            ) else {
                return .handled
            }
            shown = target.id
            return .handled
        }
        .onKeyPress(.escape) {
            switch PickerNavigation.escapeAction(hasQuery: !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, isDrilledIn: false) {
            case .clearSearch:
                query = ""
            case .back:
                shown = nil
            case .close:
                close()
            }
            return .handled
        }
    }

    private func groupedEntryRow(
        _ entry: WorkerPickerModel.Entry,
        isHighlighted: Bool,
        isSelectable: Bool,
        hasRule: Bool
    ) -> some View {
        let isCurrent = worker.map { entry.id == $0.agentID } ?? entry.isLocal
        let title = entry.title(on: .mac)
        let note: String?
        let trailing: String?
        switch entry {
        case let .local(models):
            note = models.isEmpty ? nil : trPlural("CountWords.model", models.count, "{1} model", "{1} models", CountWords.number(models.count))
            trailing = nil
        case let .agent(agent, _):
            let summary = AgentRowSummary(agent)
            note = summary.endpointMeta ?? summary.endpointDetail ?? agent.problem
            trailing = summary.standing
        }

        return Button {
            highlightedID = entry.id
            shown = entry.id
        } label: {
            HStack(spacing: 12) {
                ChoiceMark(isOn: isCurrent, size: 14)
                VStack(alignment: .leading, spacing: 1) {
                    Text(verbatim: title)
                        .type(isCurrent ? .macRowStrong : .macRow)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    if let note, !note.isEmpty {
                        Text(verbatim: note)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .lineLimit(1)
                            .truncationMode(.tail)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if let trailing, !trailing.isEmpty {
                    Text(verbatim: trailing)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .lineLimit(1)
                        .fixedSize()
                }
                Chevron(direction: .forward, width: 5, lineWidth: 1.4)
                    .foregroundStyle(HG.dim)
            }
            .padding(.horizontal, 6)
            .padding(.vertical, 7)
            .frame(minHeight: note == nil ? 38 : 48)
            .background { RoundedRectangle(cornerRadius: 8).fill(isHighlighted ? HG.raised : .clear) }
            .overlay(alignment: .top) { if hasRule { Rule() } }
        }
        .buttonStyle(.row)
        .disabled(!isSelectable)
        .opacity(isSelectable ? 1 : 0.45)
        .help(title)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isCurrent ? [.isButton, .isSelected] : .isButton)
    }

    private var localNotice: ModelListNotice {
        ModelListNotice.make(
            modelsCount: app.models.count,
            places: app.modelPlaces,
            usesLMStudio: app.usesLMStudio,
            lmStudioOnline: app.status?.lmStudioOnline ?? true,
            isLooking: app.modelsWork?.isLooking ?? false,
            hasLoaded: app.modelsWork?.hasLoaded ?? false,
            device: .mac
        )
    }

    /// An empty list and a closed LM Studio need different things.
    private func emptyText(fallback: String) -> String {
        guard app.usesLMStudio else { return fallback }
        switch app.modelServer {
        case .notInstalled, .closed, .farAway:
            let words = MacSentence(app)
            return SentenceWords.joined([words.title, words.note])
        case .unknown, .noModels, .noneLoaded, .ready:
            return fallback
        }
    }

    @ViewBuilder
    private func local(_ models: [ModelInfo]) -> some View {
        let notice = localNotice
        if notice.hasPlaceIssues {
            ModelPlacesNoticeView(notice: notice) {
                Outside.openPrivacyFilesAndFolders()
            }
        }
        if models.isEmpty {
            if let empty = notice.emptyLine {
                Text(emptyText(fallback: empty))
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else {
            ScrollView {
                LazyVStack(spacing: 0) {
                    ForEach(models) { model in
                        MacChoiceRow(
                            title: model.displayName,
                            note: !model.loaded ? model.fitText
                                : app.memory?.isModelMostlyOnDisk == true ? Copy.Screen.labelLoadedFirstReplyTakesLonger : Copy.Screen.labelLoadedReadyNow,
                            isOn: worker?.isLocal == true && model.id == worker?.modelID,
                            trailing: model.sizeText,
                            hasRule: model.id != models.first?.id
                        ) { onChoose(Worker(modelID: model.id)) }
                        .disabled(!model.fitsInMemory && !model.loaded)
                    }
                }
            }
            .frame(maxHeight: 280)
            .scrollBounceBehavior(.basedOnSize)
        }
        if app.workersSupported,
           app.workers?.settings.suggestLocalWhenLow == true,
           let advice = app.workers?.advice,
           advice.worker == Worker.local,
           let line = advice.line, !line.isEmpty {
            Text(line)
                .type(.macNote)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
        }
        if app.workersSupported, let onCleanHandOver, worker != nil {
            let localTarget: Worker? = {
                if let worker, worker.isLocal { return worker }
                return (models.first(where: { $0.loaded }) ?? models.first(where: { $0.fitsInMemory }))
                    .map { Worker(modelID: $0.id) }
            }()
            if let localTarget {
                Rule()
                Button(Copy.Workers.cleanHandOver) {
                    onCleanHandOver(localTarget)
                    close()
                }
                .buttonStyle(.macQuiet(HG.accentText))
                .disabled(isWorking)
            }
        }
        if !window.isSingle {
            Rule()
            Button(Copy.Screen.labelModelsAndMemory) {
                close()
                window.showMac()
            }
            .buttonStyle(.macQuiet())
        }
    }
}

/// The models of one agent, or why it cannot work yet.
private struct AgentModels: View {
    @Environment(AppModel.self) private var app

    let agent: AgentInfo
    let models: [AgentInfo.Model]
    let worker: Worker?
    var isWorking = false
    var onCleanHandOver: ((Worker) -> Void)? = nil
    let onChoose: (Worker) -> Void

    @State private var showsOlder: Bool

    init(
        agent: AgentInfo,
        models: [AgentInfo.Model],
        worker: Worker?,
        isWorking: Bool = false,
        onCleanHandOver: ((Worker) -> Void)? = nil,
        onChoose: @escaping (Worker) -> Void
    ) {
        self.agent = agent
        self.models = models
        self.worker = worker
        self.isWorking = isWorking
        self.onCleanHandOver = onCleanHandOver
        self.onChoose = onChoose
        _showsOlder = State(initialValue: agent.usesOlderModel(for: worker))
    }

    var body: some View {
        let summary = AgentRowSummary(agent)
        Group {
            if agent.kind == .api {
                endpointModels(summary)
            } else if agent.state != .ready {
                AgentSetup(
                    agent: agent,
                    client: app.client,
                    signIn: { await app.signIn(to: agent.id) },
                    stop: { await app.stopSigningIn(to: agent.id) },
                    lookAgain: { await app.lookForAgents() }
                )
                .padding(.vertical, 8)
            } else {
                readyModels
            }
        }
        .onChange(of: worker) { _, next in
            if agent.usesOlderModel(for: next) { showsOlder = true }
        }
        .onChange(of: agent.models) { _, _ in
            if agent.usesOlderModel(for: worker) { showsOlder = true }
        }
    }

    @ViewBuilder
    private func endpointModels(_ summary: AgentRowSummary) -> some View {
        if agent.state != .ready {
            Text(verbatim: summary.endpointDetail ?? agent.problem ?? "")
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 8)
        } else if !models.isEmpty {
            ScrollView {
                LazyVStack(spacing: 0) {
                    ForEach(models) { model in
                        MacChoiceRow(
                            title: model.name,
                            isOn: worker.map { agent.uses(model, for: $0) } ?? false,
                            trailing: agent.trailingWord(for: model),
                            isTrailingMono: false,
                            hasRule: model.id != models.first?.id
                        ) { onChoose(Worker(agentID: agent.id, modelID: model.id)) }
                    }
                }
            }
            .frame(maxHeight: 280)
            .scrollBounceBehavior(.basedOnSize)
        }
        Rule()
        VStack(alignment: .leading, spacing: 4) {
            if let meta = summary.endpointMeta {
                Text(verbatim: meta).foregroundStyle(HG.ink)
            }
            Text(Copy.Agents.endpointKeyNote)
        }
        .type(.macNote)
        .foregroundStyle(HG.muted)
        .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder
    private var readyModels: some View {
        let current = models.filter { !$0.isOlder }
        let older = models.filter(\.isOlder)
        ScrollView {
            LazyVStack(spacing: 0) {
                ForEach(current) { model in
                    MacChoiceRow(
                        title: model.name,
                        isOn: worker.map { agent.uses(model, for: $0) } ?? false,
                        trailing: agent.trailingWord(for: model),
                        isTrailingMono: false,
                        hasRule: model.id != current.first?.id
                    ) { onChoose(Worker(agentID: agent.id, modelID: model.id)) }
                }
                if !older.isEmpty {
                    Button { showsOlder.toggle() } label: {
                        HStack(spacing: 8) {
                            Text(Copy.Models.olderVersions)
                                .type(.macNote)
                                .foregroundStyle(HG.dim)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Chevron(direction: showsOlder ? .up : .down, width: 7, lineWidth: 1.4)
                                .foregroundStyle(HG.dim)
                        }
                        .padding(.vertical, 7)
                        .frame(minHeight: 34)
                        .overlay(alignment: .top) { if !current.isEmpty { Rule() } }
                    }
                    .buttonStyle(.row)
                    .accessibilityElement(children: .combine)
                    .accessibilityValue(showsOlder ? Copy.Files.isOpen : Copy.Files.isClosed)
                    if showsOlder {
                        ForEach(older) { model in
                            MacChoiceRow(
                                title: model.name,
                                isOn: worker.map { agent.uses(model, for: $0) } ?? false,
                                trailing: agent.trailingWord(for: model),
                                isTrailingMono: false,
                                hasRule: true
                            ) { onChoose(Worker(agentID: agent.id, modelID: model.id)) }
                        }
                    }
                }
            }
        }
        .frame(maxHeight: 280)
        .scrollBounceBehavior(.basedOnSize)
        Rule()
        let workerEntry = app.workerEntry(for: agent.id)
        let advice = app.workers?.advice
        let routineLine: String? = {
            guard app.workersSupported,
                  app.workers?.settings.suggestLocalWhenLow == true,
                  let advice,
                  advice.plan == agent.id,
                  let line = advice.line, !line.isEmpty else {
                return nil
            }
            return line
        }()
        VStack(alignment: .leading, spacing: 4) {
            Text(AgentInfo.note(agent.displayName)).padding(.bottom, agent.usage.isEmpty ? 0 : 6)
            if app.workersSupported {
                if let usageLine = workerEntry?.usageLines().first {
                    Text(usageLine).foregroundStyle(HG.ink)
                } else {
                    ForEach(Array(agent.usage.enumerated()), id: \.offset) { _, usage in
                        Text(usage.words()).foregroundStyle(HG.ink)
                    }
                }
                if let outlook = workerEntry?.outlook {
                    Text(outlook.paceLine()).foregroundStyle(HG.muted)
                }
                if let routineLine {
                    Text(routineLine).foregroundStyle(HG.ink)
                }
                if let onCleanHandOver, worker != nil {
                    let target = (worker?.agentID == agent.id ? worker : nil) ?? agent.worker
                    Button(Copy.Workers.cleanHandOver) {
                        onCleanHandOver(target)
                    }
                    .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 24))
                    .disabled(isWorking)
                    .padding(.top, 4)
                }
            } else {
                ForEach(Array(agent.usage.enumerated()), id: \.offset) { _, usage in
                    Text(usage.words()).foregroundStyle(HG.ink)
                }
            }
            ForEach(Array(agent.notes.enumerated()), id: \.offset) { _, note in
                Text.marked(note, code: Sized.mono, HG.muted)
            }
        }
        .type(.macNote)
        .foregroundStyle(HG.muted)
        .fixedSize(horizontal: false, vertical: true)
    }
}
