import SwiftUI

/// Search public models and inspect a model before starting a download.
struct GetModelView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.isInFront) private var isInFront
    @Environment(\.scenePhase) private var scenePhase

    @FocusState private var searchFocused: Bool

    private var work: ModelsWork? { app.modelsWork }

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
            TopBar(hasRule: false) {
                BackBarButton(title: Copy.Models.back) { window.backFromModelPage() }
                Spacer()
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    Text(BrowserWords.search)
                        .type(.macTitle)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityAddTraits(.isHeader)
                        .padding(.bottom, 16)

                    searchField
                        .padding(.bottom, 8)
                    Text(Copy.Chooser.catalog).type(.macNote).foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true).padding(.bottom, 16)

                    if let problem = work?.problem ?? app.problem {
                        ProblemLine(text: problem) {
                            work?.dismissProblem()
                            app.problem = nil
                        }
                        .padding(.bottom, 16)
                    }

                    if let work {
                        offersSection(work)
                    }
                }
                .frame(maxWidth: 640, alignment: .leading)
                .padding(.horizontal, 24)
                .padding(.top, 8)
                .padding(.bottom, 40)
                .frame(maxWidth: .infinity)
            }
            .scrollBounceBehavior(.basedOnSize)
        }
        .onAppear {
            searchFocused = true
            app.openGetModel()
        }
        .onChange(of: work != nil) { _, ready in
            if ready { app.openGetModel() }
        }
        .onChange(of: isInFront) { wasInFront, nowInFront in
            if !wasInFront && nowInFront {
                app.retryModelOffersIfNeeded()
            }
        }
        .onChange(of: scenePhase) { oldPhase, newPhase in
            if oldPhase != .active && newPhase == .active {
                app.retryModelOffersIfNeeded()
            }
        }
        .onChange(of: app.isConnected) { wasConnected, nowConnected in
            if !wasConnected && nowConnected {
                app.retryModelOffersIfNeeded()
            }
        }
    }

    private var searchField: some View {
        let query = work?.query ?? ""
        return HStack(spacing: 10) {
            Image(systemName: "magnifyingglass").foregroundStyle(HG.muted)
            TextField(
                "",
                text: searchBinding,
                prompt: Text(Copy.Models.searchHubPrompt).foregroundStyle(HG.dim)
            )
            .textFieldStyle(.plain)
            .type(.macBody)
            .foregroundStyle(HG.ink)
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
        .padding(.horizontal, 12)
        .padding(.vertical, 7)
        .frame(minHeight: 38)
        .background {
            RoundedRectangle(cornerRadius: 9).fill(HG.raised)
        }
        .overlay {
            RoundedRectangle(cornerRadius: 9)
                .strokeBorder(searchFocused ? HG.accent : HG.rule, lineWidth: 1)
                .allowsHitTesting(false)
        }
    }

    private func offersSection(_ work: ModelsWork) -> some View {
        ModelBrowser(work: work, device: .mac, canRun: canRun, run: run,
                     open: { window.openModelPage(.model($0)) }, perform: perform)
    }

    private func canRun(_ offer: ModelsWork.Offer) -> Bool {
        if case .load = offer, app.loading != nil { return false }
        if let work { return work.canRun(offer) }
        if case .cancelLoad = offer { return true }
        return app.loading == nil
    }

    private func perform(_ action: OfferAction) {
        switch action {
        case let .openPage(url):
            Outside.open(url)
        case let .get(repo, variant):
            Task { _ = await app.downloadModel(repo: repo, variant: variant) }
        }
    }

    private func run(_ offer: ModelsWork.Offer) {
        if case .unload = offer, app.sessions.contains(where: \.usesLoadedModel) {
            window.ask = .unload
            return
        }
        Task { await app.performModelOffer(offer) }
    }
}
