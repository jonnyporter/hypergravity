import SwiftUI

/// Rules list on iPhone, backed by the shared `RulesListView` and `RulesListModel`.
struct RulesScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @State private var listModel: RulesListModel?
    @State private var loadedGeneration: Int?
    @State private var enteredBackground = false
    @State private var dismissedOfflineKey: String?
    @State private var waitingProblem: String?
    @State private var cancellingWaitingIDs: Set<String> = []
    @State private var macOnlySuggestion: RuleSuggestion?
    @State private var fileSheet: RuleFileSheetTarget?

    private var isOnTop: Bool { navigator.path.last == .rules }

    private var offlineIssue: ConnectionIssue? {
        guard RulesPhoneEntry.isOfflineReadOnly(
            isConnected: appState.isConnected,
            hasConnectionIssue: appState.connectionIssue != nil
        ) else {
            return nil
        }
        return appState.connectionIssue
    }

    private var hasCachedRules: Bool {
        RulesPhoneEntry.hasItems(in: listModel?.response ?? appState.rulesOverview)
    }

    private func isListBusy(_ model: RulesListModel) -> Bool {
        model.isTogglingAll
            || !model.togglingRuleIDs.isEmpty
            || !model.busySuggestionIDs.isEmpty
            || !cancellingWaitingIDs.isEmpty
    }

    var body: some View {
        Group {
            if let issue = offlineIssue, !hasCachedRules {
                VStack(spacing: 0) {
                    ScreenHead(title: Copy.Rules.title)
                    OutOfReach(issue: issue)
                }
            } else if let listModel {
                let isOffline = offlineIssue != nil
                VStack(spacing: 0) {
                    if let issue = offlineIssue {
                        ScreenHead(title: Copy.Rules.title)
                        OfflineProjectBanner(
                            issue: issue,
                            lastUpdated: appState.lastHeardAt,
                            isRetrying: appState.isRefreshing,
                            dismissedKey: $dismissedOfflineKey,
                            onRetry: {
                                dismissedOfflineKey = nil
                                Task {
                                    await appState.refreshAll()
                                    guard appState.isConnected, !isListBusy(listModel) else { return }
                                    await loadAndSync(listModel)
                                }
                            }
                        )
                    }
                    if let waitingProblem {
                        NoticeLine(text: waitingProblem, isProblem: true) {
                            self.waitingProblem = nil
                        }
                        .padding(.horizontal, Space.side)
                        .frame(maxWidth: ScreenWidth.column)
                    }
                    RulesListView(
                        model: listModel,
                        onBack: isOffline ? nil : { navigator.back() },
                        onNewRule: { navigator.open(.newRule()) },
                        onSelectRule: { navigator.open(.ruleDetail($0)) },
                        onReviewWaiting: { item in
                            guard !item.ruleID.isEmpty else { return }
                            navigator.open(.ruleDetail(item.ruleID))
                        },
                        onCancelWaiting: { item in
                            cancelWaiting(item)
                        },
                        onReviewSuggestion: { item in
                            reviewSuggestion(item)
                        },
                        onOpenFile: { rawPath in
                            guard let projectPath = RulesPhoneEntry.uniqueProjectPath(
                                forFilePath: rawPath,
                                in: listModel.response.rules
                            ) else {
                                fileSheet = RuleFileSheetTarget(projectPath: "", relativePath: nil)
                                return
                            }
                            openRuleFile(
                                rawPath,
                                projectPath: projectPath,
                                appState: appState,
                                tipJar: tipJar,
                                navigator: navigator,
                                fallbackSheet: $fileSheet
                            )
                        }
                    )
                    .id(appState.pairingGeneration)
                    .opacity(isOffline ? 0.6 : 1)
                    .disabled(isOffline)
                    .refreshable {
                        guard !isListBusy(listModel) else { return }
                        await loadAndSync(listModel)
                    }
                }
            } else {
                VStack(spacing: 0) {
                    ScreenHead(title: Copy.Rules.title)
                    ScreenPage {
                        if appState.apiClient == nil {
                            NoteBox(text: Copy.Rules.macNotReachable)
                                .padding(.horizontal, Space.side)
                                .padding(.top, 16)
                        } else {
                            HStack(spacing: 12) {
                                OrbitRing(size: 18)
                                Text(Copy.Rules.loading)
                                    .type(.body)
                                    .foregroundStyle(HG.muted)
                            }
                            .padding(.horizontal, Space.side)
                            .padding(.vertical, 32)
                        }
                    }
                }
            }
        }
        .screen()
        .task(id: "\(isOnTop)-\(appState.pairingGeneration)") {
            guard let client = appState.apiClient else { return }
            let generation = appState.pairingGeneration
            if listModel == nil || loadedGeneration != generation {
                loadedGeneration = generation
                enteredBackground = false
                dismissedOfflineKey = nil
                waitingProblem = nil
                cancellingWaitingIDs = []
                macOnlySuggestion = nil
                fileSheet = nil
                let created = RulesListModel(
                    client: client,
                    device: .phone,
                    cached: appState.rulesOverview ?? RulesOverviewResponse()
                )
                listModel = created
                guard isOnTop else { return }
                await loadAndSync(created)
                return
            }
            guard isOnTop, let listModel, !isListBusy(listModel) else { return }
            await loadAndSync(listModel)
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .background {
                enteredBackground = true
            } else if phase == .active, enteredBackground {
                enteredBackground = false
                guard let listModel,
                      RulesPhoneEntry.shouldReloadDetail(
                          wasInBackground: true,
                          isOnTop: isOnTop,
                          isBusy: isListBusy(listModel)
                      ) else { return }
                Task { await loadAndSync(listModel) }
            }
        }
        .onChange(of: appState.isConnected) { _, isConnected in
            guard isConnected else { return }
            dismissedOfflineKey = nil
            guard isOnTop, let listModel, !isListBusy(listModel) else { return }
            Task { await loadAndSync(listModel) }
        }
        .onDisappear {
            if appState.supportsRules {
                Task { await appState.refreshRules() }
            }
        }
        .sheet(item: $macOnlySuggestion) { suggestion in
            RuleSuggestionSheet(
                suggestion: suggestion,
                onSnooze: {
                    let id = suggestion.id
                    macOnlySuggestion = nil
                    Task {
                        guard let listModel else { return }
                        await listModel.snoozeSuggestion(id: id)
                        if listModel.problem == nil {
                            await loadAndSync(listModel)
                        }
                    }
                },
                onNever: {
                    let id = suggestion.id
                    macOnlySuggestion = nil
                    Task {
                        guard let listModel else { return }
                        await listModel.neverSuggestion(id: id)
                        if listModel.problem == nil {
                            await loadAndSync(listModel)
                        }
                    }
                }
            )
        }
        .sheet(item: $fileSheet) { target in
            RuleFileSheet(target: target)
                .environmentObject(appState)
        }
    }

    private func loadAndSync(_ model: RulesListModel) async {
        let expectedGeneration = appState.pairingGeneration
        await model.load()
        guard appState.pairingGeneration == expectedGeneration, model === listModel else { return }
        if !model.isSupported {
            appState.markRulesUnsupported()
        } else if model.isReachable && model.hasLoaded && model.problem == nil {
            appState.takeRulesOverview(model.response)
        }
    }

    private func reviewSuggestion(_ item: RuleSuggestion) {
        switch RulesPhoneEntry.suggestionTap(for: item) {
        case let .openDraft(sentence, projectPath):
            let resolvedProject = projectPath.trimmingCharacters(in: .whitespacesAndNewlines)
            navigator.open(.newRule(
                prefilledSentence: sentence,
                projectPath: resolvedProject.isEmpty ? nil : resolvedProject
            ))
        case .showMacOnlySheet:
            macOnlySuggestion = item
        }
    }

    private func cancelWaiting(_ item: RuleWaitingItem) {
        switch RulesPhoneEntry.waitingCancelAction(for: item) {
        case let .openDetail(ruleID):
            guard !ruleID.isEmpty else { return }
            navigator.open(.ruleDetail(ruleID))
        case let .cancelStep(ruleID, stepRunID, effect, isUncertain, payloadSHA256):
            guard let client = appState.apiClient, !cancellingWaitingIDs.contains(item.id) else { return }
            let expectedGeneration = appState.pairingGeneration
            cancellingWaitingIDs.insert(item.id)
            waitingProblem = nil
            Task {
                defer { cancellingWaitingIDs.remove(item.id) }
                let helper = RuleDetailModel(client: client, ruleID: ruleID, device: .phone)
                let step = RuleStepRun(
                    stepRunID: stepRunID,
                    effect: effect,
                    state: isUncertain ? .uncertain : .waitingApproval,
                    payloadSHA256: payloadSHA256
                )
                let cancelled = await helper.decide(step: step, decision: .cancel)
                guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
                if !cancelled {
                    waitingProblem = helper.problem ?? Copy.Rules.validationError
                    return
                }
                if let listModel {
                    await loadAndSync(listModel)
                } else {
                    await appState.refreshRules()
                }
            }
        }
    }
}

/// Detail and history view for one rule on iPhone, enforcing fresh non-cached Face ID for external steps.
struct RuleDetailScreen: View {
    let ruleID: String

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @State private var detailModel: RuleDetailModel?
    @State private var loadedKey: String?
    @State private var enteredBackground = false
    @State private var dismissedOfflineKey: String?
    @State private var authProblem: String?
    @State private var fileSheet: RuleFileSheetTarget?

    private var isOnTop: Bool { navigator.path.last == .ruleDetail(ruleID) }
    private var modelKey: String { "\(ruleID):\(appState.pairingGeneration)" }

    private var offlineIssue: ConnectionIssue? {
        guard RulesPhoneEntry.isOfflineReadOnly(
            isConnected: appState.isConnected,
            hasConnectionIssue: appState.connectionIssue != nil
        ) else {
            return nil
        }
        return appState.connectionIssue
    }

    var body: some View {
        Group {
            if let issue = offlineIssue, detailModel?.rule == nil {
                VStack(spacing: 0) {
                    ScreenHead(title: Copy.Rules.title, isQuiet: true)
                    OutOfReach(issue: issue)
                }
            } else if let detailModel {
                let expectedGeneration = appState.pairingGeneration
                let isOffline = offlineIssue != nil
                VStack(spacing: 0) {
                    if let issue = offlineIssue {
                        ScreenHead(title: detailModel.rule?.spec?.name ?? Copy.Rules.title, isQuiet: true)
                        OfflineProjectBanner(
                            issue: issue,
                            lastUpdated: appState.lastHeardAt,
                            isRetrying: appState.isRefreshing,
                            dismissedKey: $dismissedOfflineKey,
                            onRetry: {
                                dismissedOfflineKey = nil
                                Task {
                                    await appState.refreshAll()
                                    guard appState.isConnected, !detailModel.isBusy else { return }
                                    await loadDetail(detailModel)
                                }
                            }
                        )
                    }
                    if let authProblem {
                        NoticeLine(text: authProblem, isProblem: true) {
                            self.authProblem = nil
                        }
                        .padding(.horizontal, Space.side)
                        .frame(maxWidth: ScreenWidth.column)
                    }
                    RuleDetailView(
                        model: detailModel,
                        onBack: { navigator.back() },
                        onEdit: { detail in
                            navigator.open(.newRule(editingID: detail.id, projectPath: detail.projectPath))
                        },
                        onOpenFile: { rawPath in
                            openRuleFile(
                                rawPath,
                                projectPath: detailModel.rule?.projectPath ?? "",
                                appState: appState,
                                tipJar: tipJar,
                                navigator: navigator,
                                fallbackSheet: $fileSheet
                            )
                        },
                        onOpenProject: { projectPath in
                            navigator.open(.project(projectPath))
                        },
                        onCopy: nil,
                        onRequireFreshAuth: {
                            await requireFreshFaceID(expectedGeneration: expectedGeneration)
                        },
                        onDeleted: {
                            Task { await appState.refreshRules() }
                            navigator.back()
                        }
                    )
                    .id(modelKey)
                    .opacity(isOffline ? 0.6 : 1)
                    .disabled(isOffline)
                    .refreshable {
                        guard !detailModel.isBusy else { return }
                        await loadDetail(detailModel)
                    }
                    .onChange(of: detailModel.isSupported) { _, supported in
                        if !supported {
                            appState.markRulesUnsupported()
                        }
                    }
                }
            } else {
                VStack(spacing: 0) {
                    ScreenHead(title: Copy.Rules.title, isQuiet: true)
                    ScreenPage {
                        if appState.apiClient == nil {
                            NoteBox(text: Copy.Rules.macNotReachable)
                                .padding(.horizontal, Space.side)
                                .padding(.top, 16)
                        } else {
                            HStack(spacing: 12) {
                                OrbitRing(size: 18)
                                Text(Copy.Rules.loading)
                                    .type(.body)
                                    .foregroundStyle(HG.muted)
                            }
                            .padding(.horizontal, Space.side)
                            .padding(.vertical, 32)
                        }
                    }
                }
            }
        }
        .screen()
        // Key only on route visibility and pairing so Face ID's `.inactive` bounce never reloads mid-decision.
        .task(id: "\(isOnTop)-\(modelKey)") {
            guard let client = appState.apiClient else { return }
            let key = modelKey
            if detailModel == nil || loadedKey != key {
                loadedKey = key
                enteredBackground = false
                dismissedOfflineKey = nil
                authProblem = nil
                fileSheet = nil
                detailModel = RuleDetailModel(client: client, ruleID: ruleID, device: .phone)
                return
            }
            guard isOnTop, let detailModel, !detailModel.isBusy else { return }
            await loadDetail(detailModel)
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .background {
                enteredBackground = true
            } else if phase == .active, enteredBackground {
                enteredBackground = false
                guard let detailModel,
                      RulesPhoneEntry.shouldReloadDetail(
                          wasInBackground: true,
                          isOnTop: isOnTop,
                          isBusy: detailModel.isBusy
                      ) else { return }
                Task { await loadDetail(detailModel) }
            }
        }
        .onChange(of: appState.isConnected) { _, isConnected in
            guard isConnected else { return }
            dismissedOfflineKey = nil
            guard isOnTop, let detailModel, !detailModel.isBusy else { return }
            Task { await loadDetail(detailModel) }
        }
        .onDisappear {
            if appState.supportsRules {
                Task { await appState.refreshRules() }
            }
        }
        .sheet(item: $fileSheet) { target in
            RuleFileSheet(target: target)
                .environmentObject(appState)
        }
    }

    private func loadDetail(_ model: RuleDetailModel) async {
        await model.load()
        if !model.isSupported {
            appState.markRulesUnsupported()
        }
    }

    // Build a fresh non-cached FaceCheck per approval so external steps never reuse an earlier prompt.
    private func requireFreshFaceID(expectedGeneration: Int) async -> Bool {
        authProblem = nil
        let checker = FaceCheck(
            reason: RulesPhoneEntry.approvalFaceReason,
            noPasscode: RulesPhoneEntry.approvalNoPasscode,
            cachesResult: RulesPhoneEntry.approvalCachesResult
        )
        let passed: Bool
        do {
            passed = try await checker.ask()
        } catch {
            if !Task.isCancelled,
               appState.pairingGeneration == expectedGeneration,
               navigator.path.last == .ruleDetail(ruleID) {
                authProblem = error.localizedDescription
            }
            return false
        }
        guard passed,
              !Task.isCancelled,
              appState.pairingGeneration == expectedGeneration,
              navigator.path.last == .ruleDetail(ruleID) else {
            return false
        }
        return true
    }
}

/// Rule editor screen on iPhone for creating rules or editing non-restricted fields on existing ones.
struct NewRuleScreen: View {
    var editingID: String?
    var prefilledSentence: String?
    var projectPath: String?

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator

    @State private var editorModel: RuleEditorModel?
    @State private var loadedKey: String?
    @State private var dismissedOfflineKey: String?
    @State private var isLoadingEdit = false
    @State private var editUnsupported = false
    @State private var editProblem: String?
    @State private var showsProjectPicker = false

    private var modelKey: String {
        "\(editingID ?? "new"):\(prefilledSentence ?? ""):\(projectPath ?? ""):\(appState.pairingGeneration)"
    }

    private var title: String {
        editingID == nil ? Copy.Rules.newRule : Copy.Rules.editRule
    }

    private var offlineIssue: ConnectionIssue? {
        guard RulesPhoneEntry.isOfflineReadOnly(
            isConnected: appState.isConnected,
            hasConnectionIssue: appState.connectionIssue != nil
        ) else {
            return nil
        }
        return appState.connectionIssue
    }

    var body: some View {
        Group {
            if editingID == nil && appState.hasCheckedRules && !appState.supportsRules {
                VStack(spacing: 0) {
                    ScreenHead(title: title, isQuiet: true)
                    ScreenPage {
                        VStack(alignment: .leading, spacing: 14) {
                            NoteBox(text: Copy.Rules.updateMac)
                            Button(Copy.Rules.tryAgain) {
                                Task {
                                    await appState.refreshRules()
                                    if appState.supportsRules {
                                        await configureModel(forceReload: true)
                                    }
                                }
                            }
                            .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
                        }
                        .padding(.horizontal, Space.side)
                        .padding(.top, 16)
                    }
                }
            } else if editUnsupported {
                VStack(spacing: 0) {
                    ScreenHead(title: title, isQuiet: true)
                    ScreenPage {
                        NoteBox(text: Copy.Rules.updateMac)
                            .padding(.horizontal, Space.side)
                            .padding(.top, 16)
                    }
                }
            } else if let issue = offlineIssue, editorModel == nil {
                VStack(spacing: 0) {
                    ScreenHead(title: title, isQuiet: true)
                    OutOfReach(issue: issue)
                }
            } else if let editorModel,
                      editingID == nil && !RulesPhoneEntry.canCreateRule(projectPath: editorModel.projectPath) {
                VStack(spacing: 0) {
                    ScreenHead(title: title, isQuiet: true)
                    if let issue = offlineIssue {
                        offlineBanner(issue) {
                            await configureModel(forceReload: true)
                        }
                    }
                    ScreenPage {
                        VStack(alignment: .leading, spacing: 14) {
                            NoteBox(text: Copy.Rules.noProjectYet)
                            if !appState.projects.isEmpty {
                                Button(Copy.Rules.selectProject) {
                                    showsProjectPicker = true
                                }
                                .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
                                .disabled(offlineIssue != nil)
                            } else {
                                Button(Copy.Rules.tryAgain) {
                                    Task {
                                        await appState.refreshProjects()
                                        fillMissingProjectPath()
                                    }
                                }
                                .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
                                .disabled(offlineIssue != nil)
                            }
                        }
                        .padding(.horizontal, Space.side)
                        .padding(.top, 16)
                    }
                }
            } else if let editorModel {
                let isOffline = offlineIssue != nil
                VStack(spacing: 0) {
                    if let issue = offlineIssue {
                        ScreenHead(title: title, isQuiet: true)
                        offlineBanner(issue) {
                            if self.editorModel == nil {
                                await configureModel(forceReload: true)
                            }
                        }
                    }
                    if editingID == nil {
                        projectRow(for: editorModel)
                            .opacity(isOffline ? 0.6 : 1)
                            .disabled(isOffline)
                    }
                    RuleEditorView(
                        model: editorModel,
                        onBack: { navigator.back() },
                        onSaved: { saved in
                            Task { await appState.refreshRules() }
                            if editingID != nil {
                                navigator.back()
                            } else {
                                navigator.replaceTop(with: .ruleDetail(saved.rule.id))
                            }
                        }
                    )
                    .id(modelKey)
                    .opacity(isOffline ? 0.6 : 1)
                    .disabled(isOffline)
                }
            } else if let editProblem {
                VStack(spacing: 0) {
                    ScreenHead(title: title, isQuiet: true)
                    ScreenPage {
                        VStack(alignment: .leading, spacing: 14) {
                            Text(editProblem)
                                .type(.small)
                                .foregroundStyle(HG.bad)
                            Button(Copy.Rules.tryAgain) {
                                Task { await configureModel(forceReload: true) }
                            }
                            .buttonStyle(.pill(.filled, height: 44, fillsWidth: false))
                        }
                        .padding(.horizontal, Space.side)
                        .padding(.top, 16)
                    }
                }
            } else {
                VStack(spacing: 0) {
                    ScreenHead(title: title, isQuiet: true)
                    ScreenPage {
                        if appState.apiClient == nil {
                            NoteBox(text: Copy.Rules.macNotReachable)
                                .padding(.horizontal, Space.side)
                                .padding(.top, 16)
                        } else if isLoadingEdit || editingID != nil {
                            HStack(spacing: 12) {
                                OrbitRing(size: 18)
                                Text(Copy.Rules.loading)
                                    .type(.body)
                                    .foregroundStyle(HG.muted)
                            }
                            .padding(.horizontal, Space.side)
                            .padding(.vertical, 32)
                        }
                    }
                }
            }
        }
        .screen()
        .task(id: modelKey) {
            await configureModel(forceReload: false)
        }
        .onChange(of: appState.projects) { _, _ in
            fillMissingProjectPath()
        }
        .onChange(of: appState.sessions) { _, _ in
            fillMissingProjectPath()
        }
        .onChange(of: appState.isConnected) { _, isConnected in
            guard isConnected else { return }
            dismissedOfflineKey = nil
            if editorModel == nil {
                Task { await configureModel(forceReload: true) }
            } else {
                fillMissingProjectPath()
            }
        }
        .sheet(isPresented: $showsProjectPicker) {
            if let editorModel {
                RuleProjectPickerSheet(selectedPath: editorModel.projectPath, projects: appState.projects) { chosen in
                    editorModel.projectPath = chosen
                    showsProjectPicker = false
                }
            }
        }
    }

    private func offlineBanner(_ issue: ConnectionIssue, onConnected: @escaping () async -> Void) -> some View {
        OfflineProjectBanner(
            issue: issue,
            lastUpdated: appState.lastHeardAt,
            isRetrying: appState.isRefreshing,
            dismissedKey: $dismissedOfflineKey,
            onRetry: {
                dismissedOfflineKey = nil
                Task {
                    await appState.refreshAll()
                    guard appState.isConnected else { return }
                    await onConnected()
                }
            }
        )
    }

    @ViewBuilder
    private func projectRow(for editorModel: RuleEditorModel) -> some View {
        let name = PathWords.name(editorModel.projectPath)
        if appState.projects.count > 1 {
            Button {
                showsProjectPicker = true
            } label: {
                LinkRowLabel(
                    title: Copy.Rules.projectLabel,
                    note: name,
                    minHeight: 48,
                    hasRule: false
                )
            }
            .buttonStyle(.row)
            .padding(.horizontal, Space.side)
            .frame(maxWidth: ScreenWidth.column)
            .overlay(alignment: .bottom) { Rule() }
        } else {
            LinkRowLabel(
                title: Copy.Rules.projectLabel,
                note: name,
                minHeight: 48,
                hasRule: false,
                hasArrow: false
            )
            .padding(.horizontal, Space.side)
            .frame(maxWidth: ScreenWidth.column)
            .overlay(alignment: .bottom) { Rule() }
        }
    }

    private func fillMissingProjectPath() {
        guard editingID == nil,
              let editorModel,
              !RulesPhoneEntry.canCreateRule(projectPath: editorModel.projectPath) else {
            return
        }
        if let resolved = RulesPhoneEntry.initialProjectPath(
            explicit: projectPath,
            projectPaths: appState.projects.map(\.path),
            fallbackSessionProjectPaths: appState.sessions.map(ProjectWork.projectPath(of:))
        ) {
            editorModel.projectPath = resolved
        }
    }

    private func configureModel(forceReload: Bool) async {
        guard let client = appState.apiClient else { return }
        let key = modelKey
        if !forceReload && loadedKey == key && editorModel != nil { return }
        let expectedGeneration = appState.pairingGeneration
        loadedKey = key
        dismissedOfflineKey = nil
        editUnsupported = false
        editProblem = nil

        guard let editingID else {
            let resolvedPath = RulesPhoneEntry.initialProjectPath(
                explicit: projectPath,
                projectPaths: appState.projects.map(\.path),
                fallbackSessionProjectPaths: appState.sessions.map(ProjectWork.projectPath(of:))
            ) ?? ""
            editorModel = RuleEditorModel(
                client: client,
                projectPath: resolvedPath,
                prefilledSentence: prefilledSentence,
                device: .phone
            )
            return
        }

        isLoadingEdit = true
        defer { isLoadingEdit = false }
        do {
            let detail = try await client.fetchRule(id: editingID)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  loadedKey == key else { return }
            editorModel = RuleEditorModel(
                client: client,
                projectPath: detail.projectPath,
                editing: detail,
                device: .phone
            )
        } catch let error as APIError where RulesError.isRouteMissing(error) {
            guard appState.pairingGeneration == expectedGeneration, loadedKey == key else { return }
            editUnsupported = true
            appState.markRulesUnsupported()
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  loadedKey == key else { return }
            editProblem = RulesError.message(for: error, confirmFilesSafe: true)
        }
    }
}

// MARK: - Supporting sheets and file opener

private struct RuleFileSheetTarget: Identifiable {
    let id: String
    let projectPath: String
    let relativePath: String?

    init(projectPath: String, relativePath: String?) {
        self.projectPath = projectPath
        self.relativePath = relativePath
        self.id = "\(projectPath)\u{1F}\(relativePath ?? "")"
    }
}

@MainActor
private func openRuleFile(
    _ rawFilePath: String,
    projectPath: String,
    appState: AppState,
    tipJar: TipJarManager,
    navigator: Navigator,
    fallbackSheet: Binding<RuleFileSheetTarget?>
) {
    guard let relative = RulesPhoneEntry.relativeFilePath(rawFilePath, projectPath: projectPath) else {
        fallbackSheet.wrappedValue = RuleFileSheetTarget(projectPath: projectPath, relativePath: nil)
        return
    }
    if !projectPath.isEmpty,
       let directSession = appState.sessions.first(where: { !$0.isInCopy && $0.workspacePath == projectPath }),
       let chat = ChatModel(session: directSession, appState: appState, tipJar: tipJar) {
        navigator.open(.chatFile(chat, path: relative))
        return
    }
    fallbackSheet.wrappedValue = RuleFileSheetTarget(projectPath: projectPath, relativePath: relative)
}

private struct RuleSuggestionSheet: View {
    let suggestion: RuleSuggestion
    let onSnooze: () -> Void
    let onNever: () -> Void

    @Environment(\.dismiss) private var dismiss

    private var targetLine: String {
        let target = suggestion.projectName.isEmpty
            ? suggestion.displayTargetFile
            : "\(suggestion.projectName) \(suggestion.displayTargetFile)"
        return Copy.Rules.addToFile(target)
    }

    private var previewText: String? {
        let candidate = suggestion.diffPreview ?? suggestion.draftContent
        let trimmed = candidate.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    var body: some View {
        BottomSheet(title: suggestion.displayTitle) {
            VStack(alignment: .leading, spacing: 12) {
                Text(targetLine)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                if !suggestion.sentence.isEmpty {
                    Text(suggestion.sentence)
                        .type(.small)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let previewText {
                    ScrollView([.horizontal, .vertical]) {
                        Text(verbatim: previewText)
                            .type(.monoSmall)
                            .foregroundStyle(HG.ink)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .frame(maxHeight: 200)
                    .padding(10)
                    .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.code) }
                }
                if let sources = suggestion.sourcesLine() {
                    Text(sources)
                        .type(.label)
                        .foregroundStyle(HG.dim)
                }
                NoteBox(text: Copy.Rules.finishOnMac)
                ButtonPair(spacing: 12) {
                    Button(Copy.Rules.notNow, action: onSnooze)
                        .buttonStyle(.pill(.outlined, height: 44, fillsWidth: true))
                    Button(Copy.Rules.neverForThis, action: onNever)
                        .buttonStyle(.quiet(HG.bad, .small, alignment: .center))
                }
                Button(Copy.Rules.cancel) { dismiss() }
                    .buttonStyle(.pill(.outlined, height: 44, fillsWidth: true))
            }
            .padding(.top, 12)
        }
    }
}

private struct RuleProjectPickerSheet: View {
    let selectedPath: String
    let projects: [ProjectRow]
    let onSelect: (String) -> Void

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        BottomSheet(title: Copy.Rules.selectProject) {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(projects.enumerated()), id: \.element.id) { index, project in
                    ChoiceRow(
                        title: project.name,
                        note: PathWords.short(project.path),
                        isOn: project.path == selectedPath,
                        hasRule: index > 0
                    ) {
                        onSelect(project.path)
                    }
                }
                Button(Copy.Rules.cancel) { dismiss() }
                    .buttonStyle(.pill(.outlined, height: 44, fillsWidth: true))
                    .padding(.top, 16)
            }
            .padding(.top, 8)
        }
    }
}

private struct RuleFileSheet: View {
    let target: RuleFileSheetTarget

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @State private var text: String?
    @State private var isLoading = false
    @State private var errorMessage: String?

    private var fileName: String {
        target.relativePath.map(PathWords.name) ?? Copy.Rules.openFile
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: fileName, onBack: { dismiss() })
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if let rel = target.relativePath {
                        Text(rel)
                            .type(.monoSmall)
                            .foregroundStyle(HG.dim)
                            .lineLimit(2)
                            .truncationMode(.middle)
                    }
                    if isLoading {
                        HStack(spacing: 12) {
                            OrbitRing(size: 18)
                            Text(Copy.Files.opening)
                                .type(.body)
                                .foregroundStyle(HG.muted)
                        }
                        .padding(.vertical, 16)
                    } else if let errorMessage {
                        Text(errorMessage)
                            .type(.small)
                            .foregroundStyle(HG.bad)
                    } else if let text {
                        ScrollView(.horizontal) {
                            Text(verbatim: text)
                                .type(.monoSmall)
                                .foregroundStyle(HG.ink)
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        .padding(12)
                        .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.code) }
                    } else {
                        Text(Copy.Files.noText)
                            .type(.small)
                            .foregroundStyle(HG.muted)
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.vertical, 16)
                .frame(maxWidth: ScreenWidth.column, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
        }
        .screen()
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .presentationBackground(HG.background)
        .preferredColorScheme(.dark)
        .task(id: target.id) {
            await load()
        }
    }

    private func load() async {
        guard let relative = target.relativePath, !target.projectPath.isEmpty else {
            errorMessage = Copy.Rules.fileNotFound
            return
        }
        guard let client = appState.apiClient else {
            errorMessage = Copy.Rules.macNotReachable
            return
        }
        let expectedGeneration = appState.pairingGeneration
        isLoading = true
        errorMessage = nil
        defer { isLoading = false }
        do {
            let opened = try await PhoneFiles.of(client).service.open(
                FileKey(place: .project(target.projectPath), path: relative),
                asText: false
            )
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            if opened.kind == .text, let content = opened.text {
                text = content
            } else {
                text = nil
            }
        } catch let error as APIError where error.statusCode == 404 {
            guard appState.pairingGeneration == expectedGeneration else { return }
            errorMessage = Copy.Rules.fileNotFound
        } catch {
            guard !error.isCancellation, appState.pairingGeneration == expectedGeneration else { return }
            errorMessage = appState.message(for: error) ?? Copy.Rules.fileNotFound
        }
    }
}
