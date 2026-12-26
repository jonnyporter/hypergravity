import SwiftUI

/// This Mac: how its memory is shared out, its models, and pages for each model.
struct MacView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    var body: some View {
        Group {
            switch window.macPage {
            case .overview:
                MacOverview()
            case let .model(id):
                ModelPage(modelID: id)
                    .id(id)
            case .getModel:
                GetModelView()
            }
        }
        .background {
            if let work = app.modelsWork {
                ModelsWorkWatcher(work: work)
            }
        }
    }
}

/// Balances `watch()` and `leave()` for one `ModelsWork` lifetime while This Mac is open.
private struct ModelsWorkWatcher: View {
    @Environment(AppModel.self) private var app
    let work: ModelsWork

    var body: some View {
        Color.clear
            .frame(width: 0, height: 0)
            .accessibilityHidden(true)
            .onAppear {
                work.watch()
                Task { await app.refreshModels() }
            }
            .onDisappear {
                work.leave()
            }
    }
}

private struct MacOverview: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var search = ""

    private var work: ModelsWork? { app.modelsWork }

    private var rows: [ModelInfo] {
        work?.rows ?? app.models
    }

    private var filtered: [ModelInfo] {
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty else { return rows }
        return rows.filter { model in
            [model.displayName, model.id, model.architecture, model.paramsLabel, model.quantFormat]
                .contains { $0.localizedStandardContains(query) }
        }
    }

    private var topProblem: String? {
        work?.problem ?? app.problem
    }

    var body: some View {
        VStack(spacing: 0) {
            TopBar(hasRule: false) {
                Text(Copy.Models.back).type(.macBar).foregroundStyle(HG.ink)
                Spacer()
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    VStack(spacing: 18) {
                        HoleOfThisMac(size: 250, touch: .turnAndRipple)
                        if let loading = app.loading {
                            loadingWords(loading)
                        } else {
                            legend
                            nowLine
                        }
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.bottom, 28)

                    if let work, work.hasLoaded, app.usesLMStudio, app.modelServer != .noModels {
                        ModelNotice().padding(.bottom, 20)
                    }
                    if let problem = topProblem {
                        ProblemLine(text: problem) {
                            work?.dismissProblem()
                            app.problem = nil
                        }
                        .padding(.bottom, 20)
                    }
                    modelsSection
                }
                .frame(maxWidth: 560)
                .padding(.horizontal, 24)
                .padding(.top, 8)
                .padding(.bottom, 40)
                .frame(maxWidth: .infinity)
            }
        }
        .onAppear { app.refresh(all: true) }
    }

    // MARK: - Memory and live status

    private var currentNow: ModelNow? {
        work != nil ? work?.now : app.status?.model
    }

    private var previousModel: LastModel? {
        work != nil ? work?.lastModel : app.status?.lastModel
    }

    @ViewBuilder
    private var legend: some View {
        if let share = app.memory {
            let memoryNote = currentNow?.memoryNote
            VStack(spacing: 14) {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 20) { parts(share, memoryNote: memoryNote) }
                    VStack(alignment: .leading, spacing: 6) { parts(share, memoryNote: memoryNote) }
                }
                .accessibilityHidden(true)
                if let note = MemoryWords.note(status: app.status, share: share) {
                    Text(note)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: 420)
                }
            }
        }
    }

    @ViewBuilder
    private func parts(_ share: MemoryShare, memoryNote: String?) -> some View {
        part("Model", share.modelText, HG.accent)
            .help(memoryNote ?? "")
        part("Apps", MemoryWords.gigabytes(share.apps), HG.dim)
        part("Free", MemoryWords.gigabytes(share.free), HG.rule)
    }

    private func part(_ name: String, _ amount: String, _ color: Color) -> some View {
        HStack(spacing: 8) {
            Circle().fill(color).frame(width: 8, height: 8)
            Text(name).type(.macRow).foregroundStyle(HG.muted)
            Text(amount).type(.macMono).foregroundStyle(HG.ink)
        }
        .fixedSize()
    }

    @ViewBuilder
    private var nowLine: some View {
        let current = currentNow
        let previous = previousModel
        if current != nil || previous != nil {
            TimelineView(.periodic(from: .now, by: 30)) { context in
                if let line = ModelNowLine.make(
                    now: current,
                    lastModel: previous,
                    readingProgress: app.readingProgress(for: current),
                    at: context.date
                ) {
                    ModelNowText(line: line)
                        .frame(maxWidth: 440)
                }
            }
        }
    }

    private func loadingWords(_ loading: ModelLoading) -> some View {
        VStack(spacing: 6) {
            Text("Loading \(app.modelName(loading.modelID))").type(.macTitle).foregroundStyle(HG.ink)
            Text(loading.progress > 0 ? "\(ModelRowWords.percent(loading.progress))%" : Copy.Models.preparing)
                .type(.macBody)
                .foregroundStyle(HG.muted)
            Button(Copy.Models.cancel) { Task { await app.cancelLoading() } }
                .buttonStyle(.macPill(isFilled: false))
                .padding(.top, 8)
        }
    }

    private var canGetModel: Bool {
        !(work?.hasLoaded == true && work?.supportsLocalModels == false)
    }

    // MARK: - Models

    private var listNotice: ModelListNotice {
        ModelListNotice.make(
            modelsCount: rows.count,
            places: app.modelPlaces,
            usesLMStudio: app.usesLMStudio,
            lmStudioOnline: app.status?.lmStudioOnline ?? true,
            isLooking: work?.isLooking ?? false,
            hasLoaded: work?.hasLoaded ?? false,
            device: .mac
        )
    }

    @ViewBuilder
    private var modelsSection: some View {
        let list = rows
        let found = filtered
        let notice = listNotice
        VStack(alignment: .leading, spacing: 0) {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    MacLabel(Copy.Models.listHeading(on: .mac))
                    if !list.isEmpty, canGetModel {
                        getModelLink
                    }
                }
                .padding(.bottom, 8)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    MacLabel(Copy.Models.listHeading(on: .mac))
                    if !list.isEmpty, canGetModel {
                        getModelLink
                    }
                }
                .padding(.bottom, 8)
            }

            if list.count > 6 {
                TextField("", text: $search, prompt: Text(Copy.Models.search).foregroundStyle(HG.dim))
                    .textFieldStyle(.plain)
                    .type(.macRow)
                    .foregroundStyle(HG.ink)
                    .padding(.vertical, 8)
                    .overlay(alignment: .top) { Rule() }
                    .accessibilityLabel(Copy.Models.searchLabel)
            }

            if notice.hasPlaceIssues {
                ModelPlacesNoticeView(notice: notice) {
                    Outside.openPrivacyFilesAndFolders()
                }
                .padding(.vertical, 12)
                .overlay(alignment: .top) { Rule() }
            }

            if list.isEmpty {
                if notice.hasPlaceIssues {
                    Rule()
                } else {
                    emptyModels(for: notice)
                }
            } else {
                ForEach(found) { model in
                    let offers = rowOffers(for: model)
                    ModelListRow(
                        model: model,
                        download: work?.download(for: model),
                        offers: offers,
                        disabledOffers: Set(offers.filter { !canRun($0) }),
                        problem: work?.problem(for: model),
                        onOpen: { window.macPage = .model(model.id) },
                        onOffer: { run($0) },
                        onDismissProblem: { work?.dismissProblem(for: model.id) }
                    )
                }
                if !found.isEmpty {
                    Rule()
                } else {
                    Text(Copy.Models.noMatch)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .padding(.vertical, 12)
                }
            }

            if let work, !work.places.isEmpty || work.supportsLocalModels {
                placesFooter(work.places)
                    .padding(.top, 14)
            }
        }
    }

    private var getModelLink: some View {
        Button(Copy.Models.getAModel) { window.macPage = .getModel }
            .buttonStyle(.macQuiet(HG.accentText))
            .fixedSize()
    }

    @ViewBuilder
    private func emptyModels(for notice: ModelListNotice) -> some View {
        let isWaitingForFirstScan = work?.hasLoaded != true || work?.isLooking == true
        if isWaitingForFirstScan {
            Text(Copy.Models.looking)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .padding(.vertical, 12)
                .overlay(alignment: .top) { Rule() }
        } else if let line = notice.emptyLine {
            VStack(alignment: .leading, spacing: 14) {
                Text(line)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                if canGetModel {
                    Button(Copy.Models.getAModel) { window.macPage = .getModel }
                        .buttonStyle(.macPill())
                }
            }
            .padding(.vertical, 16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
            .overlay(alignment: .bottom) { Rule() }
        }
    }

    @ViewBuilder
    private func placesFooter(_ places: [ModelPlace]) -> some View {
        let summary = ModelPlacesSummary.line(places: places)
        let foldersButton = Button(Copy.Models.folders) { Desk.shared.openSettings(.models) }
            .buttonStyle(.macQuiet(HG.accentText))
            .fixedSize()

        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 4) {
                if let summary {
                    Text(summary)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .fixedSize(horizontal: false, vertical: true)
                }
                foldersButton
            }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                if let summary {
                    Text(summary)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                } else {
                    Spacer(minLength: 0)
                }
                foldersButton
            }
        }
    }

    private func canRun(_ offer: ModelsWork.Offer) -> Bool {
        if case .load = offer, app.loading != nil { return false }
        if let work { return work.canRun(offer) }
        if case .cancelLoad = offer { return true }
        return app.loading == nil
    }

    private func rowOffers(for model: ModelInfo) -> [ModelsWork.Offer] {
        if let work { return work.offers(for: model) }
        if model.loaded { return [.unload(modelID: model.id)] }
        if model.fitsInMemory { return [.load(modelID: model.id, contextLength: 0)] }
        return []
    }

    private func run(_ offer: ModelsWork.Offer) {
        if case .unload = offer, app.sessions.contains(where: \.usesLoadedModel) {
            window.ask = .unload
            return
        }
        if app.modelsWork != nil {
            Task { await app.performModelOffer(offer) }
            return
        }
        switch offer {
        case let .load(modelID, contextLength):
            Task { await app.load(modelID, contextLength: contextLength) }
        case .unload:
            Task { await app.unloadModels() }
        case .cancelLoad:
            Task { await app.cancelLoading() }
        default:
            break
        }
    }
}
