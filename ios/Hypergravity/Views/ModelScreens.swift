import SwiftUI

/// Balances `watch()` and `leave()` while a model screen is active and on top.
struct ModelsWorkWatcher: View {
    let work: ModelsWork
    let isActive: Bool

    @State private var watching: ModelsWork?

    var body: some View {
        Color.clear
            .frame(width: 0, height: 0)
            .accessibilityHidden(true)
            .onAppear { sync(isActive: isActive, work: work) }
            .onChange(of: isActive) { _, next in sync(isActive: next, work: work) }
            .onChange(of: ObjectIdentifier(work)) { _, _ in sync(isActive: isActive, work: work) }
            .onDisappear { stop() }
    }

    private func sync(isActive: Bool, work: ModelsWork) {
        if let current = watching, current !== work {
            current.leave()
            watching = nil
        }
        if isActive {
            if watching == nil {
                work.watch()
                watching = work
            }
        } else {
            stop()
        }
    }

    private func stop() {
        watching?.leave()
        watching = nil
    }
}

/// Drops offers that only work inside macOS System Settings.
func phoneOffers(_ offers: [ModelsWork.Offer]) -> [ModelsWork.Offer] {
    offers.filter {
        if case .openAccessSetting = $0 { return false }
        return true
    }
}

/// Asks before unloading while any session is actively using the loaded model.
struct UnloadConfirmation: ViewModifier {
    @ObservedObject var appState: AppState
    @Binding var pendingOffer: ModelsWork.Offer?

    func body(content: Content) -> some View {
        let workingCount = appState.sessions.filter(\.usesLoadedModel).count
        let loadedCount = appState.models.filter(\.loaded).count
        content.sheet(isPresented: Binding(
            get: { pendingOffer != nil }, set: { if !$0 { pendingOffer = nil } }
        )) {
            if let offer = pendingOffer {
                SureLocal(Sure(title: Copy.Unload.question(sessions: workingCount),
                               action: Copy.Unload.action(models: max(loadedCount, 1)),
                               facts: [Copy.Unload.note(sessions: workingCount)], undo: Copy.Sure.loadAgain,
                               reversible: false, destructive: false)) {
                    pendingOffer = nil
                    Task { await appState.performModelOffer(offer) }
                }
            }
        }
    }
}

// MARK: - One model

/// Everything known about one model on the Mac, with conversation length, helper model,
/// loading or unloading, and moving to the Trash.
struct ModelPageScreen: View {
    let modelID: String

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var context = 0
    @State private var changedContextHere = false
    @State private var isReloadingHere = false
    @State private var failedReloadHere = false
    @State private var initializedModelID: String?
    @State private var isConfirmingTrash = false
    @State private var pendingUnload: ModelsWork.Offer?
    @State private var trackedDownloadID: String?
    @State private var trackedRepo: String?
    @State private var trackedFolder: String?

    private var work: ModelsWork? { appState.modelsWork }
    private var isOnTop: Bool { navigator.path.last == .model(modelID) }

    private var model: ModelInfo? {
        if let work, work.hasLoaded {
            return work.rows.first { $0.id == modelID }
        }
        return work?.rows.first { $0.id == modelID } ?? appState.models.first { $0.id == modelID }
    }

    private var currentNow: ModelNow? {
        work != nil ? work?.now : appState.serverStatus?.model
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: appState.activeComputerTitle, isQuiet: true)
            if let model {
                page(model)
            } else {
                Spacer(minLength: 0)
            }
        }
        .screen()
        .background {
            if let work {
                ModelsWorkWatcher(work: work, isActive: scenePhase == .active && isOnTop)
            }
        }
        .task(id: scenePhase == .active && isOnTop) {
            guard scenePhase == .active, isOnTop else { return }
            await appState.refreshModelsAndStatus()
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(3500))
                guard !Task.isCancelled else { return }
                await appState.refreshLiveSilently()
            }
        }
        .onAppear {
            rememberIdentity()
            syncInitialContext()
            if model == nil { followOrClose() }
        }
        .onChange(of: isOnTop) { _, onTop in
            if onTop && model == nil { followOrClose() }
        }
        .onChange(of: model?.downloadID) { _, _ in rememberIdentity() }
        .onChange(of: model?.repo) { _, _ in rememberIdentity() }
        .onChange(of: model?.folder) { _, _ in rememberIdentity() }
        .onChange(of: model?.state) { old, new in
            if old != .loaded && new == .loading && !isReloadingHere {
                failedReloadHere = false
            }
            if new == .loaded && old != .loaded && !isReloadingHere && !failedReloadHere {
                syncInitialContext(force: true)
            }
            if old != nil && new == nil {
                followOrClose()
            }
        }
        .onChange(of: work?.rows.map(\.id)) { _, _ in
            if model == nil { followOrClose() }
        }
        .onChange(of: model.flatMap { currentLoadedContext(for: $0) }) { _, _ in
            if !changedContextHere { syncInitialContext(force: true) }
        }
        .sheet(isPresented: trashSheetPresented, onDismiss: {
            if !isConfirmingTrash { work?.cancelTrash() }
        }) {
            if let question = work?.question, question.modelID == modelID {
                let prompt = TrashPrompt(question)
                SureForm(client: appState.apiClient, path: ModelIDBody.trashPath,
                         request: ModelIDBody(modelID: modelID, confirmed: true), title: prompt.title,
                         action: Copy.Models.moveToTrash, working: isConfirmingTrash, allowed: true) {
                    Text(verbatim: question.question)
                } submit: {
                    isConfirmingTrash = true
                    defer { isConfirmingTrash = false }
                    await appState.confirmTrashModel()
                    if model == nil && work?.problem(for: modelID) == nil && isOnTop {
                        navigator.back()
                    }
                }
            }
        }
        .modifier(UnloadConfirmation(appState: appState, pendingOffer: $pendingUnload))
    }

    private var trashSheetPresented: Binding<Bool> {
        Binding(
            get: { work?.question?.modelID == modelID && !isConfirmingTrash },
            set: { isPresented in
                if !isPresented && !isConfirmingTrash { work?.cancelTrash() }
            }
        )
    }

    @ViewBuilder
    private func page(_ model: ModelInfo) -> some View {
        let download = work?.download(for: model)
        let loadedContext = currentLoadedContext(for: model)
        let offers = phoneOffers(work?.offers(for: model) ?? fallbackOffers(for: model))
        let buttons = ModelPageButtons.make(
            for: model,
            offers: offers,
            chosenContext: context,
            loadedContext: loadedContext,
            supportsLocalModels: work?.supportsLocalModels ?? false,
            changedContextHere: changedContextHere,
            device: .phone
        )

        ScreenPage {
            VStack(alignment: .leading, spacing: 0) {
                header(model, download: download)

                let facts = ModelPageModel.facts(
                    for: model,
                    now: currentNow,
                    supportsLocalModels: work?.supportsLocalModels ?? false,
                    device: .phone
                )
                if !facts.isEmpty {
                    ModelFactsList(facts: facts)
                        .padding(.top, 20)
                }

                if ModelPageModel.showsContextChooser(for: model) {
                    ContextChooser(context: chosenContextBinding, scale: ContextScale(model))
                        .disabled(model.state == .loading || (work?.isBusy(model) ?? false))
                        .padding(.top, 24)
                }

                if let helper = model.helper {
                    helperSection(model: model, helper: helper)
                        .padding(.top, 24)
                }
            }
            .padding(.horizontal, Space.side)
            .padding(.top, 8)
        } bottom: {
            if buttons.main != nil || buttons.secondary != nil || buttons.showsTrash {
                footer(model: model, buttons: buttons)
            }
        }
        .pullForNews { await appState.refreshModelsAndStatus() }
    }

    private func header(_ model: ModelInfo, download: ModelDownload?) -> some View {
        let stateLine = ModelRowWords.stateLine(for: model, download: download)
        let identity = ModelRowWords.identity(for: model)
        let progress = ModelRowWords.progress(for: model, download: download)
        return VStack(alignment: .leading, spacing: 4) {
            Text(model.displayName)
                .type(.title)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            if !stateLine.isEmpty {
                Text(stateLine)
                    .type(.body)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if model.state == .noAccess {
                Text(Copy.Models.noAccessOnMac)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 4)
            }
            if !identity.isEmpty {
                Text(identity)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let progress {
                ModelProgressLine(progress: progress)
                    .padding(.top, 6)
            }
            if let problem = modelProblem(for: model) {
                NoticeLine(text: problem, isProblem: true) { dismissProblem(for: model) }
                    .padding(.top, 8)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private func helperSection(model: ModelInfo, helper: ModelHelper) -> some View {
        let helperDownload = work?.helperDownload(for: model)
        let line = ModelRowWords.helperLine(for: helper, download: helperDownload)
        let offers = phoneOffers(work?.helperOffer(for: model) ?? [])

        VStack(alignment: .leading, spacing: 6) {
            SectionLabel(Copy.Models.helperHeading)
            Text(Copy.Models.helperNote)
                .type(.label)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)

            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    if !line.isEmpty {
                        Text(line)
                            .type(.row)
                            .foregroundStyle(HG.ink)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    helperButtons(offers, helper: helper)
                }
                .padding(.top, 4)
            } else {
                VStack(alignment: .leading, spacing: 2) {
                    if !line.isEmpty {
                        Text(line)
                            .type(.row)
                            .foregroundStyle(HG.ink)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    helperButtons(offers, helper: helper)
                }
                .padding(.top, 4)
            }

            if helper.state == .downloading {
                ModelProgressLine(progress: helperDownload?.progress ?? 0)
                    .padding(.top, 2)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private func helperButtons(_ offers: [ModelsWork.Offer], helper: ModelHelper) -> some View {
        if !offers.isEmpty {
            HStack(spacing: 18) {
                ForEach(offers, id: \.self) { offer in
                    Button(ModelRowWords.offerTitle(offer, helperBytes: helper.sizeBytes), ModelRowWords.offerIcon(offer)) {
                        run(offer)
                    }
                    .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
                    .disabled(!(work?.canRun(offer) ?? false))
                    .fixedSize()
                }
            }
        }
    }

    private func footer(model: ModelInfo, buttons: ModelPageButtons) -> some View {
        let isBusy = work?.isBusy(model) ?? false
        return VStack(spacing: 10) {
            if let main = buttons.main {
                Button(main.title) { run(main.offer) }
                    .buttonStyle(.pill(main.isFilled ? .filled : .outlined))
                    .disabled(!canRun(main.offer))
            }
            if let secondary = buttons.secondary {
                Button(secondary.title) { run(secondary.offer) }
                    .buttonStyle(.pill(.outlined))
                    .disabled(!canRun(secondary.offer))
            }
            if buttons.showsTrash {
                Button {
                    Task {
                        await work?.trash(model.id)
                        appState.syncModelsFromWork()
                    }
                } label: {
                    Text(Copy.Models.moveToTrash).frame(maxWidth: .infinity)
                }
                .buttonStyle(.quiet(HG.bad, .body))
                .disabled(isBusy)
            }
        }
    }

    private var chosenContextBinding: Binding<Int> {
        Binding(
            get: { context },
            set: { next in
                guard context != next else { return }
                context = next
                changedContextHere = true
            }
        )
    }

    private func canRun(_ offer: ModelsWork.Offer) -> Bool {
        if case .load = offer, appState.isLegacyLoad { return false }
        if let work { return work.canRun(offer) }
        if case .cancelLoad = offer { return true }
        return !appState.isLegacyLoad
    }

    private func modelProblem(for model: ModelInfo) -> String? {
        work?.problem(for: model) ?? work?.problem
    }

    private func dismissProblem(for model: ModelInfo) {
        if work?.problem(for: model) != nil {
            work?.dismissProblem(for: model.id)
        } else {
            work?.dismissProblem()
        }
    }

    private func currentLoadedContext(for model: ModelInfo) -> Int? {
        work?.currentLoadedContext(for: model.id) ?? appState.loadedContext(of: model.id)
    }

    private func fallbackOffers(for model: ModelInfo) -> [ModelsWork.Offer] {
        if model.loaded { return [.unload(modelID: model.id)] }
        if model.fitsInMemory { return [.load(modelID: model.id, contextLength: 0)] }
        return []
    }

    private func syncInitialContext(force: Bool = false) {
        guard let model else { return }
        guard force || initializedModelID != model.id else { return }
        initializedModelID = model.id
        context = ModelPageModel.initialContext(
            for: model,
            now: currentNow,
            fallbackLoaded: appState.loadedContext(of: model.id)
        )
        changedContextHere = false
    }

    private func rememberIdentity() {
        if let id = model?.downloadID, !id.isEmpty {
            trackedDownloadID = id
        } else if trackedDownloadID == nil, modelID.hasPrefix("download:") {
            let suffix = String(modelID.dropFirst("download:".count))
            if !suffix.isEmpty { trackedDownloadID = suffix }
        }
        if let repo = model?.repo, !repo.isEmpty { trackedRepo = repo }
        if let folder = model?.folder, !folder.isEmpty { trackedFolder = folder }
    }

    private func followOrClose() {
        guard let work, isOnTop else { return }
        switch ModelPageModel.followTarget(
            for: modelID,
            trackedDownloadID: trackedDownloadID,
            trackedRepo: trackedRepo,
            trackedFolder: trackedFolder,
            rows: work.rows,
            downloads: work.downloads,
            hasLoaded: work.hasLoaded
        ) {
        case .stay:
            break
        case let .open(nextID):
            navigator.replaceTop(with: .model(nextID))
        case .close:
            navigator.back()
        }
    }

    private func run(_ offer: ModelsWork.Offer) {
        if case .unload = offer, appState.sessions.contains(where: \.usesLoadedModel) {
            pendingUnload = offer
            return
        }
        let resolved: ModelsWork.Offer
        if case let .load(id, _) = offer {
            resolved = .load(modelID: id, contextLength: context)
        } else {
            resolved = offer
        }
        Task {
            if case .load = resolved {
                let wasLoaded = model?.state == .loaded
                isReloadingHere = wasLoaded
                failedReloadHere = false
                let outcome = await appState.performModelOffer(resolved)
                if outcome == .succeeded {
                    syncInitialContext(force: true)
                    changedContextHere = false
                } else if wasLoaded && (outcome == .failed || outcome == .cancelled) {
                    failedReloadHere = true
                }
                isReloadingHere = false
            } else {
                await appState.performModelOffer(resolved)
            }
        }
    }
}

// MARK: - Search models

/// Search public models and inspect a model before starting a download.
struct GetModelScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.openURL) private var openURL

    @FocusState private var searchFocused: Bool

    @State private var pendingUnload: ModelsWork.Offer?

    private var work: ModelsWork? { appState.modelsWork }
    private var isOnTop: Bool { navigator.path.last == .getModel }

    private var searchBinding: Binding<String> {
        Binding(
            get: { work?.query ?? "" },
            set: { next in
                guard let work, next != work.query else { return }
                work.search(next)
            }
        )
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: BrowserWords.search)
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    searchField
                        .padding(.top, 8)
                        .padding(.bottom, 8)
                    Text(Copy.Chooser.phoneCatalog).type(.small).foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true).padding(.bottom, 16)

                    if let problem = work?.problem {
                        NoticeLine(text: problem, isProblem: true) {
                            work?.dismissProblem()
                        }
                        .padding(.bottom, 14)
                    }

                    if let work {
                        offersSection(work)
                    }
                }
                .padding(.horizontal, Space.side)
            }
            .pullForNews {
                appState.openGetModel()
                await appState.refreshModelsAndStatus()
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .screen()
        .background {
            if let work {
                ModelsWorkWatcher(work: work, isActive: scenePhase == .active && isOnTop)
            }
        }
        .onAppear {
            appState.openGetModel()
            Task { await appState.refreshModelsAndStatus() }
        }
        .onChange(of: work != nil) { _, ready in
            if ready { appState.openGetModel() }
        }
        .onChange(of: scenePhase) { oldPhase, newPhase in
            if oldPhase != .active && newPhase == .active && isOnTop {
                appState.retryModelOffersIfNeeded()
            }
        }
        .onChange(of: appState.isConnected) { wasConnected, nowConnected in
            if !wasConnected && nowConnected && isOnTop {
                appState.retryModelOffersIfNeeded()
            }
        }
        .modifier(UnloadConfirmation(appState: appState, pendingOffer: $pendingUnload))
    }

    private var searchField: some View {
        let query = work?.query ?? ""
        return HStack(spacing: 8) {
            Image(systemName: "magnifyingglass").foregroundStyle(HG.muted)
            TextField(
                "",
                text: searchBinding,
                prompt: Text(Copy.Models.searchHubPrompt).foregroundStyle(HG.dim)
            )
            .textFieldStyle(.plain)
            .type(.body)
            .foregroundStyle(HG.ink)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .submitLabel(.search)
            .focused($searchFocused)
            .onSubmit { work?.searchNow() }
            .accessibilityLabel(Copy.Models.searchHubLabel)

            if !query.isEmpty {
                IconButton(.close, Copy.Models.clear, size: Sized.iconSmall) {
                    work?.search("")
                    searchFocused = true
                }
            }
        }
        .padding(.leading, 14)
        .padding(.trailing, query.isEmpty ? 14 : 4)
        .frame(minHeight: 48)
        .background {
            RoundedRectangle(cornerRadius: 12).fill(HG.raised)
        }
        .overlay {
            RoundedRectangle(cornerRadius: 12)
                .strokeBorder(searchFocused ? HG.accent : HG.rule, lineWidth: 1)
                .allowsHitTesting(false)
        }
    }

    private func offersSection(_ work: ModelsWork) -> some View {
        ModelBrowser(work: work, device: .phone, canRun: canRun, run: run,
                     open: { navigator.open(.model($0)) }, perform: perform)
    }

    private func canRun(_ offer: ModelsWork.Offer) -> Bool {
        if case .load = offer, appState.isLegacyLoad { return false }
        if let work { return work.canRun(offer) }
        if case .cancelLoad = offer { return true }
        return !appState.isLegacyLoad
    }

    private func perform(_ action: OfferAction) {
        switch action {
        case let .openPage(url):
            openURL(url)
        case let .get(repo, variant):
            Task { _ = await appState.downloadModel(repo: repo, variant: variant) }
        }
    }

    private func run(_ offer: ModelsWork.Offer) {
        if case .unload = offer, appState.sessions.contains(where: \.usesLoadedModel) {
            pendingUnload = offer
            return
        }
        Task { await appState.performModelOffer(offer) }
    }
}
