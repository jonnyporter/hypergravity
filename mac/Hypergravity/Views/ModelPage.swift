import SwiftUI

/// Everything known about one model on this Mac, with conversation length, helper model,
/// loading or unloading, and moving to the Trash.
struct ModelPage: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize

    let modelID: String

    @State private var context = 0
    @State private var changedContextHere = false
    @State private var initializedModelID: String?
    @State private var isConfirmingTrash = false
    @State private var trackedDownloadID: String?
    @State private var trackedRepo: String?
    @State private var trackedFolder: String?
    @State private var fieldArea = LengthFieldArea()

    private var work: ModelsWork? { app.modelsWork }

    private var model: ModelInfo? {
        if let work, work.hasLoaded {
            return work.rows.first { $0.id == modelID }
        }
        return work?.rows.first { $0.id == modelID } ?? app.models.first { $0.id == modelID }
    }

    private var currentNow: ModelNow? {
        work != nil ? work?.now : app.status?.model
    }

    var body: some View {
        VStack(spacing: 0) {
            TopBar(hasRule: false) {
                BackBarButton(title: Copy.Models.back) { window.backFromModelPage() }
                    .ignoresLengthFieldCommit()
                Spacer()
            }
            if let model {
                content(model)
            } else {
                Spacer()
            }
        }
        .lengthFieldScope(fieldArea)
        .onAppear {
            rememberIdentity()
            syncInitialContext()
            if model == nil { followOrClose() }
            if let work, work.supportsLocalModels, work.settings == nil, !work.settingsUnsupported {
                Task { await work.loadSettings() }
            }
        }
        .onChange(of: model?.downloadID) { _, _ in rememberIdentity() }
        .onChange(of: model?.repo) { _, _ in rememberIdentity() }
        .onChange(of: model?.folder) { _, _ in rememberIdentity() }
        .onChange(of: model?.state) { old, new in
            if new == .loaded && old != .loaded {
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
                let words = TrashPrompt(question)
                SureForm(client: app.client, path: ModelIDBody.trashPath,
                         request: ModelIDBody(modelID: modelID, confirmed: true),
                         title: words.title, action: Copy.Models.moveToTrash, working: isConfirmingTrash, allowed: true) {
                    Text(verbatim: question.question)
                } submit: {
                    isConfirmingTrash = true
                    defer { isConfirmingTrash = false }
                    await app.confirmTrashModel()
                    if model == nil && work?.problem(for: modelID) == nil {
                        window.backFromModelPage()
                    }
                }
            }
        }
    }

    private var trashSheetPresented: Binding<Bool> {
        Binding(
            get: { work?.question?.modelID == modelID && !isConfirmingTrash },
            set: { isPresented in
                if !isPresented && !isConfirmingTrash { work?.cancelTrash() }
            }
        )
    }

    // MARK: - Body

    @ViewBuilder
    private func content(_ model: ModelInfo) -> some View {
        let download = work?.download(for: model)
        let now = currentNow
        let loadedContext = currentLoadedContext(for: model)
        let buttons = ModelPageButtons.make(
            for: model,
            offers: work?.offers(for: model) ?? fallbackOffers(for: model),
            chosenContext: context,
            loadedContext: loadedContext,
            supportsLocalModels: work?.supportsLocalModels ?? false,
            changedContextHere: changedContextHere
        )

        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                header(model, download: download)

                let facts = ModelPageModel.facts(
                    for: model,
                    now: now,
                    supportsLocalModels: work?.supportsLocalModels ?? false,
                    device: .mac
                )
                if !facts.isEmpty {
                    ModelFactsList(facts: facts) {
                        Task { await app.revealModel(model) }
                    }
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
            .frame(maxWidth: 560, alignment: .leading)
            .padding(.horizontal, 24)
            .padding(.top, 8)
            .padding(.bottom, 32)
            .frame(maxWidth: .infinity)
        }
        .scrollBounceBehavior(.basedOnSize)

        if buttons.main != nil || buttons.secondary != nil || buttons.showsTrash {
            footer(model: model, buttons: buttons)
        }
    }

    private func header(_ model: ModelInfo, download: ModelDownload?) -> some View {
        let stateLine = ModelRowWords.stateLine(for: model, download: download)
        let identity = ModelRowWords.identity(for: model)
        let progress = ModelRowWords.progress(for: model, download: download)
        return VStack(alignment: .leading, spacing: 4) {
            Text(model.displayName)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            if !stateLine.isEmpty {
                Text(stateLine)
                    .type(.macBody)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !identity.isEmpty {
                Text(identity)
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let progress {
                ModelProgressLine(progress: progress)
                    .padding(.top, 6)
            }
            if let problem = modelProblem(for: model) {
                ProblemLine(text: problem) { dismissProblem(for: model) }
                    .padding(.top, 10)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private func helperSection(model: ModelInfo, helper: ModelHelper) -> some View {
        let helperDownload = work?.helperDownload(for: model)
        let line = ModelRowWords.helperLine(for: helper, download: helperDownload)
        let offers = work?.helperOffer(for: model) ?? []
        let canToggle = (work?.supportsLocalModels ?? false) && work?.settings != nil

        VStack(alignment: .leading, spacing: 6) {
            MacLabel(Copy.Models.helperHeading)
            Text(Copy.Models.helperNote)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)

            if canToggle {
                SwitchRow(
                    title: Copy.Models.useHelperModel,
                    note: line.isEmpty ? nil : line,
                    hasRule: false,
                    isOn: Binding(
                        get: { work?.settings?.useHelperModels ?? false },
                        set: { enabled in
                            Task { await app.setHelperModels(enabled: enabled, for: model.id) }
                        }
                    )
                )
                .disabled(work?.isBusy(model) ?? false)
                .padding(.top, 2)

                if !offers.isEmpty {
                    helperButtons(offers, helper: helper)
                }

                if let problem = work?.settingsProblem(for: .useHelperModels) {
                    ProblemLine(text: problem) { work?.dismissSettingsProblem(for: .useHelperModels) }
                        .padding(.top, 4)
                }
            } else if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    if !line.isEmpty {
                        Text(line)
                            .type(.macRow)
                            .foregroundStyle(HG.ink)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    helperButtons(offers, helper: helper)
                }
                .padding(.top, 4)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 14) {
                    if !line.isEmpty {
                        Text(line)
                            .type(.macRow)
                            .foregroundStyle(HG.ink)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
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
            HStack(spacing: 14) {
                ForEach(offers, id: \.self) { offer in
                    Button(ModelRowWords.offerTitle(offer, helperBytes: helper.sizeBytes), ModelRowWords.offerIcon(offer)) {
                        run(offer)
                    }
                    .buttonStyle(.macQuiet(HG.accentText, .macRow))
                    .disabled(!(work?.canRun(offer) ?? false))
                    .fixedSize()
                }
            }
        }
    }

    @ViewBuilder
    private func footer(model: ModelInfo, buttons: ModelPageButtons) -> some View {
        let isBusy = work?.isBusy(model) ?? false
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    if let main = buttons.main { mainActionButton(main) }
                    if let secondary = buttons.secondary { secondaryActionButton(secondary) }
                    if buttons.showsTrash { trashButton(model, isBusy: isBusy) }
                }
            } else {
                HStack(spacing: 16) {
                    if let main = buttons.main { mainActionButton(main) }
                    if let secondary = buttons.secondary { secondaryActionButton(secondary) }
                    Spacer(minLength: 8)
                    if buttons.showsTrash { trashButton(model, isBusy: isBusy) }
                }
            }
        }
        .frame(maxWidth: 560, alignment: .leading)
        .padding(.horizontal, 24)
        .padding(.vertical, 14)
        .frame(maxWidth: .infinity)
        .overlay(alignment: .top) { Rule() }
    }

    @ViewBuilder
    private func mainActionButton(_ choice: ModelPageButtons.Choice) -> some View {
        let button = Button(choice.title) { run(choice.offer) }
            .buttonStyle(.macPill(isFilled: choice.isFilled))
            .disabled(!canRun(choice.offer))
        if case .load = choice.offer {
            button
        } else {
            button.ignoresLengthFieldCommit()
        }
    }

    private func secondaryActionButton(_ choice: ModelPageButtons.Choice) -> some View {
        Button(choice.title) { run(choice.offer) }
            .buttonStyle(.macQuiet(HG.accentText, .macRow))
            .disabled(!canRun(choice.offer))
            .ignoresLengthFieldCommit()
    }

    private func trashButton(_ model: ModelInfo, isBusy: Bool) -> some View {
        Button(Copy.Models.moveToTrash) {
            Task {
                await work?.trash(model.id)
                app.syncModelsFromWork()
            }
        }
        .buttonStyle(.macQuiet(HG.bad, .macRow))
        .disabled(isBusy)
        .ignoresLengthFieldCommit()
    }

    // MARK: - Actions and state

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
        if case .load = offer, app.loading != nil { return false }
        if let work { return work.canRun(offer) }
        if case .cancelLoad = offer { return true }
        return app.loading == nil
    }

    private func modelProblem(for model: ModelInfo) -> String? {
        work?.problem(for: model) ?? work?.problem ?? app.problem
    }

    private func dismissProblem(for model: ModelInfo) {
        if work?.problem(for: model) != nil {
            work?.dismissProblem(for: model.id)
        } else if work?.problem != nil {
            work?.dismissProblem()
        } else {
            app.problem = nil
        }
    }

    private func currentLoadedContext(for model: ModelInfo) -> Int? {
        work?.currentLoadedContext(for: model.id) ?? app.loadedContext(of: model.id)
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
            fallbackLoaded: app.loadedContext(of: model.id)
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
        guard let work else { return }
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
            window.macPage = .model(nextID)
        case .close:
            window.backFromModelPage()
        }
    }

    private func run(_ offer: ModelsWork.Offer) {
        if case .unload = offer, app.sessions.contains(where: \.usesLoadedModel) {
            window.ask = .unload
            return
        }
        // Read the live context state in case MacLengthField just committed on mouse-down.
        let resolved: ModelsWork.Offer
        if case let .load(id, _) = offer {
            resolved = .load(modelID: id, contextLength: context)
        } else {
            resolved = offer
        }
        if app.modelsWork != nil {
            Task {
                await app.performModelOffer(resolved)
                if case .load = resolved, model?.state == .loaded {
                    changedContextHere = false
                }
            }
            return
        }
        switch resolved {
        case let .load(id, length):
            Task {
                await app.load(id, contextLength: length, reloading: model?.state == .loaded)
                changedContextHere = false
            }
        case .unload:
            Task { await app.unloadModels() }
        case .cancelLoad:
            Task { await app.cancelLoading() }
        default:
            break
        }
    }
}
