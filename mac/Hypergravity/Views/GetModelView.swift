import SwiftUI

/// Suggestions that fit this Mac and search on huggingface.co, with in-place details and live
/// download progress.
struct GetModelView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.isInFront) private var isInFront
    @Environment(\.scenePhase) private var scenePhase

    @FocusState private var searchFocused: Bool
    @State private var expandedOfferID: String?
    @State private var selectedVariants: [String: String] = [:]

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
                BackBarButton(title: Copy.Models.back) { window.macPage = .overview }
                Spacer()
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    Text(Copy.Models.getAModel)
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
                .frame(maxWidth: 560, alignment: .leading)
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

    @ViewBuilder
    private func offersSection(_ work: ModelsWork) -> some View {
        let offers = work.onOffer
        let pageState = GetModelPageState.make(
            query: work.query,
            offers: offers,
            offerLine: work.onOfferLine,
            isSearching: work.isSearching,
            isLoadingSuggested: work.isLoadingSuggested,
            hasLoadedSuggested: work.hasLoadedSuggested
        )
        let rows = work.rows

        VStack(alignment: .leading, spacing: 0) {
            if !pageState.heading.isEmpty {
                MacLabel(pageState.heading)
                    .padding(.bottom, 8)
            }

            if let banner = pageState.bannerLine {
                Text(banner)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, 10)
            }

            if offers.isEmpty {
                if let status = pageState.statusLine {
                    Text(status)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.vertical, 12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .overlay(alignment: .top) { Rule() }
                }
            } else {
                ForEach(Array(offers.enumerated()), id: \.element.id) { index, offer in
                    let resolved = GetModelRow.make(
                        offer: offer,
                        selectedVariantID: selectedVariants[offer.id],
                        isFirstSuggestion: pageState.isQueryEmpty && index == 0,
                        rows: rows,
                        downloads: work.downloads,
                        cancelledDownloadIDs: work.cancelledDownloadIDs,
                        pendingArrivals: work.pendingArrivals,
                        hasLoadedModels: work.hasLoaded,
                        startingOffers: work.startingOffers
                    )
                    switch resolved {
                    case let .model(presentation):
                        ModelListRow(
                            model: presentation.model,
                            download: presentation.download,
                            offers: presentation.offers,
                            disabledOffers: Set(presentation.offers.filter { !canRun($0) }),
                            subtitleOverride: presentation.subtitleOverride,
                            problem: work.problem(for: presentation.model),
                            onOpen: {
                                if presentation.canOpenPage {
                                    window.macPage = .model(presentation.model.id)
                                }
                            },
                            onOffer: { run($0) },
                            onDismissProblem: { work.dismissProblem(for: presentation.model.id) }
                        )
                    case let .offer(presentation):
                        OfferRow(
                            presentation: presentation,
                            isExpanded: expandedOfferID == offer.id,
                            problem: work.problem(forOffer: presentation.activeRepo, variant: presentation.activeVariant),
                            onToggleDetails: {
                                expandedOfferID = expandedOfferID == offer.id ? nil : offer.id
                            },
                            onAction: { action in
                                perform(action, offerID: offer.id)
                            },
                            onSelectVariant: { variantID in
                                selectedVariants[offer.id] = variantID
                            },
                            onOpenPage: { url in
                                Outside.open(url)
                            },
                            onDismissProblem: {
                                work.dismissOfferProblem(for: presentation.activeRepo, variant: presentation.activeVariant)
                            }
                        )
                    }
                }
                Rule()
            }
        }
    }

    private func canRun(_ offer: ModelsWork.Offer) -> Bool {
        if case .load = offer, app.loading != nil { return false }
        if let work { return work.canRun(offer) }
        if case .cancelLoad = offer { return true }
        return app.loading == nil
    }

    private func perform(_ action: OfferAction, offerID: String) {
        switch action {
        case let .openPage(url):
            Outside.open(url)
        case let .get(repo, variant):
            if expandedOfferID == offerID { expandedOfferID = nil }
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

/// One model on offer from huggingface.co, matching `ModelListRow` geometry so switching to a
/// live download row never shifts height or button placement.
private struct OfferRow: View {
    let presentation: GetModelRow.OfferPresentation
    let isExpanded: Bool
    let problem: String?
    let onToggleDetails: () -> Void
    let onAction: (OfferAction) -> Void
    let onSelectVariant: (String) -> Void
    let onOpenPage: (URL) -> Void
    let onDismissProblem: () -> Void

    @Environment(\.dynamicTypeSize) private var typeSize
    @ScaledMetric(relativeTo: .footnote) private var sizeWidth: CGFloat = ModelListRow.sizeColumnWidth
    @ScaledMetric(relativeTo: .footnote) private var actionWidth: CGFloat = ModelListRow.actionColumnWidth

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    rowButton(includesSize: false)
                    ViewThatFits(in: .horizontal) {
                        HStack(alignment: .firstTextBaseline, spacing: 14) {
                            accessibilityFooterItems
                        }
                        VStack(alignment: .leading, spacing: 4) {
                            accessibilityFooterItems
                        }
                    }
                    .padding(.bottom, 8)
                }
            } else {
                HStack(spacing: 14) {
                    rowButton(includesSize: true)
                    Group {
                        if let action = presentation.action {
                            actionButton(action)
                        } else {
                            Color.clear.frame(width: 0, height: 1).accessibilityHidden(true)
                        }
                    }
                    .frame(minWidth: actionWidth, alignment: .trailing)
                }
            }

            if let problem, !problem.isEmpty {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(problem)
                        .type(.macNote)
                        .foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    CloseButton(label: Copy.Agents.dismiss, action: onDismissProblem)
                }
                .padding(.bottom, 10)
            }

            if isExpanded {
                OfferDetailsView(
                    details: presentation.details,
                    onSelectVariant: onSelectVariant,
                    onOpenPage: onOpenPage
                )
            }
        }
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .contain)
    }

    @ViewBuilder
    private var accessibilityFooterItems: some View {
        if !presentation.sizeText.isEmpty {
            Text(presentation.sizeText)
                .type(.macMono)
                .foregroundStyle(HG.dim)
                .accessibilityHidden(true)
        }
        if let action = presentation.action {
            actionButton(action)
        }
    }

    private func rowButton(includesSize: Bool) -> some View {
        Button(action: onToggleDetails) {
            HStack(spacing: 14) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(presentation.displayName)
                        .type(.macRow)
                        .foregroundStyle(HG.ink)
                    if !presentation.subtitle.isEmpty {
                        Text(presentation.subtitle)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                    }
                }
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 8)
                .frame(minHeight: ModelListRow.minRowHeight)

                if includesSize {
                    Text(presentation.sizeText)
                        .type(.macMono)
                        .foregroundStyle(HG.dim)
                        .frame(width: sizeWidth, alignment: .trailing)
                        .fixedSize(horizontal: true, vertical: false)
                        .accessibilityHidden(true)
                }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityValue(presentation.sizeText)
        .accessibilityHint(isExpanded ? Copy.Models.hidesDetails : Copy.Models.showsDetails)
    }

    @ViewBuilder
    private func actionButton(_ action: OfferAction) -> some View {
        let label = Copy.Phrase.modelAction("\(action.title)", "\(presentation.displayName)")
        if presentation.isFilled {
            Button(action.title) { onAction(action) }
                .buttonStyle(.macPill(isFilled: true))
                .disabled(presentation.isDisabled)
                .fixedSize()
                .accessibilityLabel(label)
        } else {
            Button(action.title) { onAction(action) }
                .buttonStyle(.macQuiet(HG.accentText, .macRow, height: 32))
                .disabled(presentation.isDisabled)
                .fixedSize()
                .accessibilityLabel(label)
        }
    }
}

/// In-place details disclosed below an offer row when the row itself is clicked.
private struct OfferDetailsView: View {
    let details: OfferDetails
    let onSelectVariant: (String) -> Void
    let onOpenPage: (URL) -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if !details.facts.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(details.facts) { fact in
                        factRow(fact)
                    }
                }
            }

            if let licence = details.licenceLine {
                Text(verbatim: licence)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let helper = details.helperLine {
                Text(verbatim: helper)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !details.variants.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    MacLabel(Copy.Models.variants)
                        .padding(.top, 4)
                    VStack(spacing: 0) {
                        ForEach(details.variants) { variant in
                            variantRow(variant)
                        }
                    }
                }
            }

            if let url = details.pageURL {
                Button(Copy.Models.showOnHuggingFace, .outside) { onOpenPage(url) }
                    .buttonStyle(.macQuiet(HG.accentText, .macNote))
                    .fixedSize()
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.top, 4)
        .padding(.bottom, 14)
    }

    @ViewBuilder
    private func factRow(_ fact: OfferFact) -> some View {
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 2) {
                    Text(fact.title)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                    Text(verbatim: fact.value)
                        .type(fact.isMono ? .macMono : .macNote)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 16) {
                    Text(fact.title)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .fixedSize()
                    Text(verbatim: fact.value)
                        .type(fact.isMono ? .macMono : .macNote)
                        .foregroundStyle(HG.ink)
                        .multilineTextAlignment(.trailing)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .trailing)
                }
            }
        }
        .accessibilityElement(children: .combine)
    }

    private func variantRow(_ variant: OfferVariantChoice) -> some View {
        Button { onSelectVariant(variant.id) } label: {
            Group {
                if typeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            ChoiceMark(isOn: variant.isSelected, size: 14)
                            MacRowText(
                                title: variant.title,
                                note: variant.note,
                                isStrong: variant.isSelected,
                                noteLines: nil
                            )
                        }
                        if !variant.sizeText.isEmpty {
                            Text(variant.sizeText)
                                .type(.macMono)
                                .foregroundStyle(HG.dim)
                                .padding(.leading, 24)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                } else {
                    HStack(spacing: 10) {
                        ChoiceMark(isOn: variant.isSelected, size: 14)
                        MacRowText(
                            title: variant.title,
                            note: variant.note,
                            isStrong: variant.isSelected,
                            noteLines: nil
                        )
                        if !variant.sizeText.isEmpty {
                            Text(variant.sizeText)
                                .type(.macMono)
                                .foregroundStyle(HG.dim)
                                .fixedSize()
                        }
                    }
                }
            }
            .padding(.vertical, 6)
            .frame(minHeight: 34)
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(variant.isSelected ? [.isButton, .isSelected] : .isButton)
    }
}
