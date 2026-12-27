import SwiftUI

/// Who works: local models, built-in agents, accounts, ACP agents, and custom endpoints.
/// Uses `SegmentRow` up to 4 total choices, then switches to a grouped scrollable list with search above 6.
struct WorkerPicker: View {
    let worker: Worker?
    /// While it works, only a model of the same agent can take over.
    var isWorking = false
    /// Existing sessions switch computers via Move to place, not this picker.
    var allowsPlaceSwitch = true
    @Binding var effort: ReasoningEffort
    @Binding var context: Int
    let onChooseLocal: (ModelInfo) -> Void
    let onChooseAgent: (Worker) -> Void

    @EnvironmentObject private var appState: AppState
    @Environment(\.dynamicTypeSize) private var typeSize
    /// Whose models are shown in segment mode.
    @State private var shown: String?
    /// Search query in grouped mode.
    @State private var search = ""
    /// Expanded entry ID in grouped mode.
    @State private var expandedID: String?
    /// Narrow-search entries the person explicitly collapsed before changing the query.
    @State private var collapsedDuringSearch: Set<String> = []
    @State private var didInitExpansion = false
    @State private var selectedPlaceID: String?
    @State private var placeSearch = ""
    @State private var placesExpanded = false
    @FocusState private var searchHasFocus: Bool

    private var localModels: [ModelInfo] {
        appState.modelsWork?.rows ?? appState.models
    }

    private var showsRemotePlaces: Bool {
        WorkerPlaceSelection.shouldShowPlaces(support: appState.placesSupport, places: appState.places)
    }

    private var orderedPlaces: [PlaceInfo] {
        PlacesScreenState.orderedPlaces(
            appState.places,
            localModelName: appState.loadedModelDisplayName
        )
    }

    private var placePicker: PlacePickerModel {
        PlacePickerModel(
            places: orderedPlaces,
            device: .phone,
            query: placeSearch,
            selectedPlaceID: activePlaceID,
            isExpanded: placesExpanded
        )
    }

    private var activePlaceID: String {
        WorkerPlaceSelection.resolvedSelectedPlaceID(
            requested: selectedPlaceID,
            worker: worker,
            places: orderedPlaces
        )
    }

    private var picker: WorkerPickerModel {
        WorkerPickerModel(
            agents: appState.agents,
            models: localModels,
            device: .phone,
            query: search
        )
    }

    var body: some View {
        let model = picker
        let place = Copy.Agents.resolvedSelection(requested: shown, currentWorker: worker, agents: appState.agents)
        let currentPlaceID = activePlaceID
        let currentRemotePlace = orderedPlaces.first { $0.id == currentPlaceID && !$0.isLocal }
        VStack(alignment: .leading, spacing: 0) {
            if showsRemotePlaces {
                placesSection(placePicker, activePlaceID: currentPlaceID)
                    .padding(.bottom, 16)
            }
            if showsRemotePlaces, !placePicker.trimmedQuery.isEmpty {
                matchingRemoteModelsSection(placePicker)
            } else if let remotePlace = currentRemotePlace {
                remotePlaceContent(remotePlace, picker: placePicker)
            } else if model.usesSegments {
                segmentContent(model, place: place)
            } else {
                groupedContent(model)
            }
        }
        .task {
            if appState.placesSupport == .unknown {
                await appState.refreshPlaces()
            }
        }
        .onAppear {
            guard !didInitExpansion else { return }
            didInitExpansion = true
            if !model.usesSegments && (isWorking || model.totalCount <= 12) {
                expandedID = place
            }
        }
        .onChange(of: search) { _, _ in
            if !collapsedDuringSearch.isEmpty { collapsedDuringSearch.removeAll() }
        }
        .onChange(of: appState.agents) { _, updated in
            if let current = expandedID,
               current != Worker.local,
               !updated.contains(where: { $0.id == current }) {
                expandedID = nil
            }
        }
        .onChange(of: model.usesSegments) { _, usesSegments in
            if usesSegments {
                search = ""
                searchHasFocus = false
            } else if expandedID == nil && (isWorking || model.totalCount <= 12) {
                expandedID = place
            }
        }
    }

    // MARK: - Remote places

    @ViewBuilder
    private func placesSection(_ model: PlacePickerModel, activePlaceID: String) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Places.title)
                .padding(.top, 8)
                .padding(.bottom, 6)
            if !allowsPlaceSwitch {
                Text(Copy.Places.switchPlaceInMove)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, 10)
            }
            if model.showsSearch {
                PlacesSearchField(text: $placeSearch, prompt: Copy.Places.placeSearch)
                    .padding(.bottom, 10)
            }
            if model.isEmpty {
                Text(Copy.Places.placeNoMatch)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, minHeight: 50, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
            } else {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(model.visiblePlaces.enumerated()), id: \.element.id) { index, place in
                        let isAllowed = WorkerPlaceSelection.canPickPlace(
                            place,
                            currentWorker: worker,
                            isWorking: isWorking,
                            allowsPlaceSwitch: allowsPlaceSwitch
                        )
                        let note = place.isReady
                            ? place.routeSummary
                            : (model.disabledReason(for: place) ?? place.state.label)
                        ChoiceRow(
                            title: place.name,
                            note: note,
                            isOn: activePlaceID == place.id,
                            hasRule: index > 0
                        ) {
                            selectedPlaceID = place.id
                            placeSearch = ""
                        }
                        .disabled(!isAllowed)
                        .opacity(isAllowed ? 1 : 0.5)
                    }
                    Rule()
                }
                if model.fold.canToggle, let title = model.fold.toggleTitle {
                    Button(title) { placesExpanded.toggle() }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                }
            }
        }
    }

    @ViewBuilder
    private func matchingRemoteModelsSection(_ model: PlacePickerModel) -> some View {
        let matches = model.matchingModels.filter { $0.placeID != PlaceInfo.localID }
        if !matches.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                SectionLabel(Copy.Places.modelsHeading)
                    .padding(.bottom, 6)
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(matches.enumerated()), id: \.element.pickerKey) { index, remoteModel in
                        let host = orderedPlaces.first { $0.id == remoteModel.placeID }
                        let canPick = host.map {
                            WorkerPlaceSelection.canPickRemoteModel(
                                on: $0,
                                currentWorker: worker,
                                isWorking: isWorking,
                                allowsPlaceSwitch: allowsPlaceSwitch
                            )
                        } ?? false
                        let isSelected = worker?.placeID == remoteModel.placeID
                            && worker?.isLocal == true
                            && worker?.modelID == remoteModel.id
                        ChoiceRow(
                            title: remoteModel.displayLabel,
                            note: remoteModel.isLoaded ? Copy.Places.modelLoaded : Copy.Places.modelNotLoaded,
                            isOn: isSelected,
                            hasRule: index > 0
                        ) {
                            if let host {
                                onChooseAgent(WorkerPlaceSelection.remoteModelWorker(model: remoteModel, on: host))
                            }
                        }
                        .disabled(!canPick)
                        .opacity(canPick ? 1 : 0.5)
                    }
                    Rule()
                }
            }
        }
    }

    @ViewBuilder
    private func remotePlaceContent(_ place: PlaceInfo, picker: PlacePickerModel) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            if !place.isReady {
                Text(place.disabledReason ?? place.state.label ?? Copy.Places.offline)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 10)
            }
            if isWorking {
                Text(Copy.Screen.labelYouCanSwitchAgentsAfterThisWork)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, 10)
            }
            if !place.models.isEmpty {
                let canPickModels = WorkerPlaceSelection.canPickRemoteModel(
                    on: place,
                    currentWorker: worker,
                    isWorking: isWorking,
                    allowsPlaceSwitch: allowsPlaceSwitch
                )
                SectionLabel(Copy.Places.modelsHeading)
                    .padding(.bottom, 6)
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(place.models.enumerated()), id: \.element.id) { index, remoteModel in
                        let isSelected = worker?.placeID == place.id
                            && worker?.isLocal == true
                            && worker?.modelID == remoteModel.id
                        ChoiceRow(
                            title: remoteModel.displayLabel,
                            note: remoteModel.isLoaded ? Copy.Places.modelLoaded : Copy.Places.modelNotLoaded,
                            isOn: isSelected,
                            hasRule: index > 0
                        ) {
                            onChooseAgent(WorkerPlaceSelection.remoteModelWorker(model: remoteModel, on: place))
                        }
                        .disabled(!canPickModels)
                        .opacity(canPickModels ? 1 : 0.5)
                    }
                    Rule()
                }
                .padding(.bottom, 16)
            }
            if !place.agents.isEmpty {
                SectionLabel(Copy.Places.agentsHeading)
                    .padding(.bottom, 6)
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(place.agents.enumerated()), id: \.element.id) { index, agent in
                        let canPick = WorkerPlaceSelection.canPickRemoteAgent(
                            agent,
                            on: place,
                            currentWorker: worker,
                            isWorking: isWorking,
                            allowsPlaceSwitch: allowsPlaceSwitch
                        )
                        let problem = picker.problem(for: agent, on: place)
                        let isCurrent = worker?.placeID == place.id && worker?.agentID == agent.id
                        let note = problem ?? agent.standing
                        ChoiceRow(
                            title: agent.displayName,
                            note: note,
                            isOn: isCurrent,
                            hasRule: index > 0
                        ) {
                            onChooseAgent(WorkerPlaceSelection.remoteAgentWorker(agent: agent, modelID: agent.defaultModel, on: place))
                        }
                        .disabled(!canPick)
                        .opacity(canPick ? 1 : 0.5)
                    }
                    Rule()
                }
            }
            if place.models.isEmpty && place.agents.isEmpty {
                Text(Copy.Places.noModelsReported)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 10)
            }
        }
    }

    // MARK: - 4 or fewer total choices

    @ViewBuilder
    private func segmentContent(_ model: WorkerPickerModel, place: String) -> some View {
        let agent = appState.agents.first { $0.id == place }
        let isBlocked = isWorking && place != worker?.agentID
        let levels = chosenEfforts

        if !appState.agents.isEmpty {
            SegmentRow(
                label: Copy.Screen.labelAgent,
                options: model.segmentIDs,
                selection: Binding(get: { place }, set: { shown = $0 })
            ) { id in
                id == Worker.local ? Copy.Places.local(on: .phone) : AgentInfo.name(of: id, in: appState.agents)
            }
            .padding(.top, 8)
            .padding(.bottom, 14)
        }
        if !levels.isEmpty {
            EffortChooser(options: levels, effort: $effort, keepsSlot: false)
                .padding(.bottom, 14)
        }
        if isBlocked {
            Text(Copy.Screen.labelYouCanSwitchAgentsAfterThisWork)
                .type(.small)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 14)
        }
        Group {
            if let agent {
                AgentModelList(
                    agent: agent,
                    worker: worker,
                    matchedModels: agent.models,
                    isFiltered: false,
                    isFilled: Copy.Agents.showsFilledSignIn(for: agent, on: .phone),
                    onChoose: onChooseAgent
                )
                .id(agent.id)
            } else {
                localSection(matchedModels: localModels, isFiltered: false, showsModelHeader: true)
            }
        }
        .disabled(isBlocked)
        .opacity(isBlocked ? 0.5 : 1)
    }

    // MARK: - 5 or more total choices

    @ViewBuilder
    private func groupedContent(_ model: WorkerPickerModel) -> some View {
        let isSearching = !model.trimmedQuery.isEmpty
        let groups = model.groups
        let autoExpand = isSearching && model.visibleEntries.count <= 3
        let expandedIDs = Set(groups.flatMap(\.entries).compactMap { entry -> String? in
            let isSelectable = model.canSelect(entryID: entry.id, currentWorker: worker, isWorking: isWorking)
            let isAutoExpanded = autoExpand && !collapsedDuringSearch.contains(entry.id)
            return isSelectable && (isAutoExpanded || expandedID == entry.id) ? entry.id : nil
        })
        let expandedAgents = groups.flatMap(\.entries).compactMap { entry -> AgentInfo? in
            guard expandedIDs.contains(entry.id), case let .agent(agent, _) = entry else { return nil }
            return agent
        }
        let levels = chosenEfforts

        if model.showsSearch {
            searchField
                .padding(.top, 8)
                .padding(.bottom, 14)
        }
        if isWorking {
            Text(Copy.Screen.labelYouCanSwitchAgentsAfterThisWork)
                .type(.small)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 12)
        }
        if groups.isEmpty {
            Text(Copy.Agents.pickerNoMatch)
                .type(.small)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, minHeight: 58, alignment: .leading)
                .overlay(alignment: .top) { Rule() }
        } else {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(groups) { group in
                    SectionLabel(group.title)
                        .padding(.top, group.id == groups.first?.id ? 4 : 18)
                        .padding(.bottom, 6)
                    ForEach(Array(group.entries.enumerated()), id: \.element.id) { index, entry in
                        let isSelectable = model.canSelect(entryID: entry.id, currentWorker: worker, isWorking: isWorking)
                        let isExpanded = expandedIDs.contains(entry.id)
                        let isCurrent = worker?.agentID == entry.id
                        groupedEntryRow(
                            entry,
                            isCurrent: isCurrent,
                            isExpanded: isExpanded,
                            isSelectable: isSelectable,
                            isSearching: isSearching,
                            hasRule: index > 0
                        ) {
                            searchHasFocus = false
                            if isExpanded {
                                if autoExpand { collapsedDuringSearch.insert(entry.id) }
                                if expandedID == entry.id { expandedID = nil }
                            } else {
                                collapsedDuringSearch.remove(entry.id)
                                expandedID = entry.id
                            }
                        }
                        if isExpanded {
                            VStack(alignment: .leading, spacing: 0) {
                                if isCurrent && !levels.isEmpty {
                                    EffortChooser(options: levels, effort: $effort)
                                        .padding(.bottom, 12)
                                }
                                switch entry {
                                case let .local(matchedModels):
                                    localSection(matchedModels: matchedModels, isFiltered: isSearching, showsModelHeader: false)
                                case let .agent(agent, matchedModels):
                                    AgentModelList(
                                        agent: agent,
                                        worker: worker,
                                        matchedModels: matchedModels,
                                        isFiltered: isSearching,
                                        isFilled: Copy.Agents.showsFilledSetup(in: expandedAgents, for: agent, on: .phone),
                                        onChoose: onChooseAgent
                                    )
                                    .id(agent.id)
                                }
                            }
                            .padding(.leading, typeSize.isAccessibilitySize ? 0 : 32)
                            .padding(.bottom, 12)
                        }
                    }
                }
                Rule()
            }
        }
    }

    private var searchField: some View {
        HStack(spacing: 8) {
            TextField(
                "",
                text: $search,
                prompt: Text(Copy.Agents.pickerSearch).foregroundStyle(HG.dim)
            )
            .textFieldStyle(.plain)
            .type(.body)
            .foregroundStyle(HG.ink)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .submitLabel(.search)
            .focused($searchHasFocus)
            .accessibilityLabel(Copy.Agents.pickerSearch)

            if !search.isEmpty {
                Button(Copy.Models.clear) {
                    search = ""
                    searchHasFocus = true
                }
                .buttonStyle(.quiet(HG.muted, .label))
                .fixedSize()
            }
        }
        .padding(.leading, 14)
        .padding(.trailing, search.isEmpty ? 14 : 4)
        .frame(minHeight: 48)
        .background {
            RoundedRectangle(cornerRadius: 12).fill(HG.raised)
        }
        .overlay {
            RoundedRectangle(cornerRadius: 12)
                .strokeBorder(searchHasFocus ? HG.accent : HG.rule, lineWidth: 1)
                .allowsHitTesting(false)
        }
    }

    private func groupedEntryRow(
        _ entry: WorkerPickerModel.Entry,
        isCurrent: Bool,
        isExpanded: Bool,
        isSelectable: Bool,
        isSearching: Bool,
        hasRule: Bool,
        onToggle: @escaping () -> Void
    ) -> some View {
        let title = entry.title(on: .phone)
        let note = Copy.Agents.pickerRowNote(for: entry, isSearching: isSearching)
        let trailing = Copy.Agents.pickerRowTrailing(for: entry)
        return Button(action: onToggle) {
            HStack(spacing: 14) {
                ChoiceMark(isOn: isCurrent)
                VStack(alignment: .leading, spacing: 1) {
                    Text(title)
                        .type(isCurrent ? .rowStrong : .row)
                        .foregroundStyle(HG.ink)
                        .lineLimit(typeSize.isAccessibilitySize ? 2 : 1)
                        .truncationMode(.tail)
                    if let note, !note.isEmpty {
                        Text(note)
                            .type(.label)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if let trailing, typeSize.isAccessibilitySize {
                        Text(trailing)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .multilineTextAlignment(.leading)
                .frame(maxWidth: .infinity, alignment: .leading)
                if let trailing, !typeSize.isAccessibilitySize {
                    Text(trailing)
                        .type(.label)
                        .foregroundStyle(HG.dim)
                        .fixedSize()
                }
                Chevron(direction: isExpanded ? .up : .down, width: 8, lineWidth: 1.5)
                    .foregroundStyle(HG.dim)
            }
            .padding(.vertical, 8)
            .frame(minHeight: 58)
            .overlay(alignment: .top) { if hasRule { Rule() } }
        }
        .buttonStyle(.row)
        .disabled(!isSelectable)
        .opacity(isSelectable ? 1 : 0.5)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isCurrent ? [.isButton, .isSelected] : .isButton)
        .accessibilityValue(isExpanded ? Copy.Files.isOpen : Copy.Files.isClosed)
    }

    @ViewBuilder
    private func localSection(matchedModels: [ModelInfo], isFiltered: Bool, showsModelHeader: Bool) -> some View {
        // Other agents manage their own memory.
        let model = worker?.isLocal == true ? localModels.first { $0.id == worker?.modelID } : nil
        LengthRow(context: $context, scale: ContextScale(model))
        if isFiltered {
            if matchedModels.isEmpty {
                Text(Copy.Models.noMatch)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
            } else {
                ForEach(matchedModels) { item in
                    let unavailable = isLocalUnavailable(item)
                    ChoiceRow(
                        title: item.displayName,
                        note: localSubtitle(for: item),
                        isOn: worker?.isLocal == true && worker?.modelID == item.id,
                        trailing: item.sizeText.isEmpty ? nil : item.sizeText,
                        hasRule: item.id != matchedModels.first?.id
                    ) { onChooseLocal(item) }
                    .disabled(unavailable)
                    .opacity(unavailable ? 0.6 : 1)
                }
            }
        } else {
            ModelList(
                selectedID: worker?.isLocal == true ? worker?.modelID : nil,
                disablesUnavailable: true,
                showsHeader: showsModelHeader,
                onChoose: onChooseLocal
            ) { _ in EmptyView() }
        }
    }

    private func isLocalUnavailable(_ model: ModelInfo) -> Bool {
        [.downloading, .incomplete, .driveMissing, .noAccess, .unsupported].contains(model.state)
    }

    private func localSubtitle(for model: ModelInfo) -> String {
        if model.state == .loaded,
           MemoryShare(status: appState.serverStatus, models: localModels)?.isModelMostlyOnDisk == true {
            return Copy.Screen.labelLoadedMostlyMovedToDisk
        }
        return ModelRowWords.subtitle(for: model, download: appState.modelsWork?.download(for: model))
    }

    private var chosenEfforts: [ReasoningEffort] {
        guard let worker else { return [] }
        if !worker.isLocal, appState.agents.first(where: { $0.id == worker.agentID })?.problem != nil {
            return []
        }
        return worker.efforts(models: localModels, agents: appState.agents, localEfforts: appState.modelEfforts)
    }
}

/// The models of one agent, or why it cannot work yet.
private struct AgentModelList: View {
    let agent: AgentInfo
    let worker: Worker?
    let matchedModels: [AgentInfo.Model]
    let isFiltered: Bool
    let isFilled: Bool
    let onChoose: (Worker) -> Void

    @EnvironmentObject private var appState: AppState
    @State private var showsOlder: Bool

    init(
        agent: AgentInfo,
        worker: Worker?,
        matchedModels: [AgentInfo.Model],
        isFiltered: Bool,
        isFilled: Bool,
        onChoose: @escaping (Worker) -> Void
    ) {
        self.agent = agent
        self.worker = worker
        self.matchedModels = matchedModels
        self.isFiltered = isFiltered
        self.isFilled = isFilled
        self.onChoose = onChoose
        _showsOlder = State(initialValue: agent.usesOlderModel(for: worker))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if agent.state == .checking && agent.signIn == nil {
                HStack(spacing: 12) {
                    StatusMark(kind: .working, size: 14)
                    Text(Copy.Agents.checking)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                }
                .padding(.vertical, 12)
            } else if agent.state != .ready {
                if Copy.Agents.showsSetup(for: agent) {
                    AgentSetup(
                        agent: agent,
                        client: appState.apiClient,
                        isFilled: isFilled,
                        signIn: { await appState.signIn(to: agent.id) },
                        stop: { await appState.stopSigningIn(to: agent.id) },
                        lookAgain: { await appState.lookForAgents(again: true) }
                    )
                    .padding(.top, 8)
                } else {
                    VStack(alignment: .leading, spacing: 8) {
                        if let problem = Copy.Agents.problemLine(for: agent) {
                            Text.marked(problem, code: Sized.mono, HG.ink)
                                .type(.small)
                                .foregroundStyle(HG.ink)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        if let footer = Copy.Agents.footerNote(for: agent) {
                            Text(footer)
                                .type(.label)
                                .foregroundStyle(HG.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Text(Copy.Agents.manageOnMac)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.top, 8)
                }
            } else if Copy.Agents.usesFlatModelList(
                isFiltered: isFiltered,
                matchedCount: matchedModels.count,
                totalCount: agent.models.count
            ) {
                ForEach(matchedModels) { model in
                    ChoiceRow(
                        title: model.name,
                        isOn: worker.map { agent.uses(model, for: $0) } ?? false,
                        trailing: agent.trailingWord(for: model),
                        isTrailingMono: false,
                        hasRule: model.id != matchedModels.first?.id
                    ) { onChoose(Worker(agentID: agent.id, modelID: model.id)) }
                }
                footerBlock
            } else {
                let sections = agent.modelSections
                ForEach(sections.current) { model in
                    ChoiceRow(
                        title: model.name,
                        isOn: worker.map { agent.uses(model, for: $0) } ?? false,
                        trailing: agent.trailingWord(for: model),
                        isTrailingMono: false,
                        hasRule: model.id != sections.current.first?.id
                    ) { onChoose(Worker(agentID: agent.id, modelID: model.id)) }
                }
                if sections.hasOlder {
                    Button { showsOlder.toggle() } label: {
                        HStack(spacing: 12) {
                            Text(Copy.Models.olderVersions)
                                .type(.label)
                                .foregroundStyle(HG.dim)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Chevron(direction: showsOlder ? .up : .down, width: 8, lineWidth: 1.5)
                                .foregroundStyle(HG.dim)
                        }
                        .padding(.vertical, 8)
                        .frame(minHeight: 44)
                        .overlay(alignment: .top) { if !sections.current.isEmpty { Rule() } }
                    }
                    .buttonStyle(.row)
                    .accessibilityElement(children: .combine)
                    .accessibilityValue(showsOlder ? Copy.Files.isOpen : Copy.Files.isClosed)
                    if showsOlder {
                        ForEach(sections.older) { model in
                            ChoiceRow(
                                title: model.name,
                                isOn: worker.map { agent.uses(model, for: $0) } ?? false,
                                trailing: agent.trailingWord(for: model),
                                isTrailingMono: false,
                                hasRule: true
                            ) { onChoose(Worker(agentID: agent.id, modelID: model.id)) }
                        }
                    }
                }
                footerBlock
            }
        }
        .onChange(of: worker) { _, next in
            if agent.usesOlderModel(for: next) { showsOlder = true }
        }
        .onChange(of: agent.models) { _, _ in
            if agent.usesOlderModel(for: worker) { showsOlder = true }
        }
    }

    private var footerBlock: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let footer = Copy.Agents.footerNote(for: agent) {
                Text(footer)
            } else {
                Text(Copy.Agents.manageOnMac)
            }
            ForEach(Array(agent.usage.enumerated()), id: \.offset) { _, usage in
                Text(usage.words()).foregroundStyle(HG.ink)
            }
            ForEach(Array(agent.notes.enumerated()), id: \.offset) { _, note in
                Text.marked(note, code: Sized.mono, HG.muted)
            }
        }
        .type(.small)
        .foregroundStyle(HG.muted)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.top, 16)
        .overlay(alignment: .top) { Rule() }
    }
}

private extension PlaceModel {
    var pickerKey: String { "\(placeID)\u{1F}\(id)" }
}

/// What the length is now. The choices, which are tall, open with a tap, so the models come first.
private struct LengthRow: View {
    @Binding var context: Int
    let scale: ContextScale
    @State private var isOpen = false

    var body: some View {
        if isOpen {
            ContextChooser(context: $context, scale: scale).padding(.bottom, 14)
        } else {
            Button { isOpen = true } label: {
                HStack(spacing: 8) {
                    Text(Copy.Length.title).type(.row).foregroundStyle(HG.ink)
                    Spacer(minLength: 8)
                    Text(context == 0 ? Copy.Length.automatic : ContextScale.label(context))
                        .type(.label)
                        .foregroundStyle(HG.muted)
                    Chevron(direction: .down, width: 8, lineWidth: 1.5).foregroundStyle(HG.dim)
                }
                .frame(minHeight: 54)
                .contentShape(Rectangle())
                .overlay(alignment: .top) { Rule() }
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityValue(Copy.Files.isClosed)
        }
    }
}
