import SwiftUI

struct ModelDestinations: View {
    let count: Int
    let library: () -> Void
    let search: (() -> Void)?

    var body: some View {
        VStack(spacing: 0) {
            if let search {
                link("magnifyingglass", BrowserWords.search, BrowserWords.findNote, "models.search", action: search)
            }
            link("square.and.arrow.down", BrowserWords.library, BrowserWords.manage, "models.library",
                 value: count.formatted(), action: library)
        }
        .overlay(alignment: .bottom) { Rule().allowsHitTesting(false) }
    }

    private func link(_ icon: String, _ title: String, _ note: String, _ id: String,
                      value: String? = nil, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 13) {
                Image(systemName: icon).frame(width: 24).foregroundStyle(HG.accentText)
                VStack(alignment: .leading, spacing: 3) {
                    Text(title).type(.rowStrong).foregroundStyle(HG.ink)
                    Text(note).type(.label).foregroundStyle(HG.muted)
                }
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                if let value { Text(value).type(.small).foregroundStyle(HG.muted) }
                Image(systemName: "chevron.right").font(.system(size: 12, weight: .semibold)).foregroundStyle(HG.dim)
            }
            .multilineTextAlignment(.leading)
            .padding(.vertical, 15)
            .frame(minHeight: 64)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .overlay(alignment: .top) { Rule().allowsHitTesting(false) }
        .accessibilityIdentifier(id)
    }
}

enum BrowserWords {
    static var search: String { tr("ModelBrowser.search", "Search models") }
    static var findNote: String { tr("ModelBrowser.findNote", "Browse Hugging Face and choose a model to download.") }
    static var library: String { tr("ModelBrowser.library", "Downloaded models") }
    static var manage: String { tr("ModelBrowser.manage", "Manage local models and downloads.") }
    static var formats: String { tr("ModelBrowser.formats", "All formats") }
    static var reasoning: String { tr("ModelBrowser.reasoning", "Reasoning") }
    static var vision: String { tr("ModelBrowser.vision", "Vision") }
    static var tools: String { tr("ModelBrowser.tools", "Tools") }
    static var filters: String { tr("ModelBrowser.filters", "Filters") }
    static var reset: String { tr("ModelBrowser.reset", "Clear filters") }
    static var sort: String { tr("ModelBrowser.sort", "Sort by") }
    static var order: String { tr("ModelBrowser.order", "Relevance") }
    static var popular: String { tr("ModelBrowser.popular", "Most downloads") }
    static var small: String { tr("ModelBrowser.small", "Smallest file") }
    static var long: String { tr("ModelBrowser.long", "Longest context") }
    static var noMatches: String { tr("ModelBrowser.noMatches", "No models match these filters.") }
    static var result: String { tr("ModelBrowser.result", "1 result") }
    static var family: String { tr("ModelBrowser.family", "Architecture") }
    static var parameters: String { tr("ModelBrowser.parameters", "Parameters") }
    static var downloads: String { tr("ModelBrowser.downloads", "Hub downloads") }
    static var features: String { tr("ModelBrowser.features", "Capabilities") }
    static var file: String { tr("ModelBrowser.file", "File") }
    static var source: String { tr("ModelBrowser.source", "Repository") }
    static var details: String { tr("ModelBrowser.details", "Model details") }
    static var back: String { tr("ModelBrowser.back", "Back to results") }
    static var formatsHelp: String { tr("ModelBrowser.formatsHelp", "Smaller files use less memory. Higher precision can improve answers.") }
    static var download: String { tr("ModelBrowser.download", "Download") }
    static var hub: String { tr("ModelBrowser.hub", "View on Hugging Face") }
    static var retry: String { tr("ModelBrowser.retry", "Retry search") }
    static var fileSize: String { tr("ModelBrowser.fileSize", "Download size") }
    static var gated: String { tr("ModelBrowser.gated", "Access required") }
    static var recommended: String { tr("ModelBrowser.recommended", "Recommended") }
    static var findFile: String { tr("ModelBrowser.findFile", "Filter by file name or precision") }
    static var downloadTo: String { tr("ModelBrowser.downloadTo", "Download to computer") }
    static func context(_ amount: String) -> String { tr("ModelBrowser.context", "{1} context", amount) }
    static func results(_ count: String) -> String { tr("ModelBrowser.results", "{1} results", count) }
    static func filtered(_ current: String, _ total: String) -> String { tr("ModelBrowser.filtered", "{1} of {2} results", current, total) }
}

struct CatalogFilter: Equatable {
    enum Format: CaseIterable { case any, gguf, mlx }
    enum Order: CaseIterable {
        case original, popular, small, long
        var title: String {
            switch self {
            case .original: BrowserWords.order
            case .popular: BrowserWords.popular
            case .small: BrowserWords.small
            case .long: BrowserWords.long
            }
        }
    }
    var format = Format.any
    var fits = false
    var vision = false
    var tools = false
    var thinks = false
    var order = Order.original

    var count: Int { [format != .any, fits, vision, tools, thinks].filter { $0 }.count }
    mutating func clear() { self = CatalogFilter(order: order) }

    func results(_ list: [ModelOffer], active: [String: ModelOffer.Variant] = [:]) -> [ModelOffer] {
        var seen = Set<String>()
        let matches = list.filter { offer in
            guard seen.insert(offer.id).inserted else { return false }
            let engine = offer.engine?.lowercased()
            if format == .gguf && engine != "llama" && engine != "gguf" { return false }
            if format == .mlx && engine != "mlx" { return false }
            return (!fits || (active[offer.id]?.fit ?? offer.fit) == .yes) && (!vision || offer.isVision)
                && (!tools || offer.usesTools) && (!thinks || offer.thinks)
        }
        switch order {
        case .original: return matches
        case .popular: return matches.sorted { ($0.downloadCount ?? -1) > ($1.downloadCount ?? -1) }
        case .small:
            func size(_ offer: ModelOffer) -> Int64 {
                let bytes = active[offer.id]?.sizeBytes ?? offer.sizeBytes
                return bytes > 0 ? bytes : .max
            }
            return matches.sorted { size($0) < size($1) }
        case .long:
            return matches.sorted { ($0.context(for: active[$0.id]) ?? 0) > ($1.context(for: active[$1.id]) ?? 0) }
        }
    }

    static func countLine(_ count: Int, total: Int) -> String {
        if count < total { return BrowserWords.filtered(count.formatted(), total.formatted()) }
        return count == 1 ? BrowserWords.result : BrowserWords.results(count.formatted())
    }
}

extension ModelOffer {
    var capabilities: [String] {
        [isVision ? BrowserWords.vision : nil, usesTools ? BrowserWords.tools : nil,
         thinks ? BrowserWords.reasoning : nil].compactMap { $0 }
    }
    func context(for file: Variant?) -> Int? {
        guard let file else { return contextAuto }
        if let value = file.contextAuto { return value }
        return file.id == GetModelRow.defaultVariant(for: self).id ? contextAuto : nil
    }
    func summary(for file: Variant) -> String {
        let format = GetModelRow.formatText(engine: engine, quantFormat: file.quantFormat)
        let context = context(for: file).flatMap { $0 > 0 ? BrowserWords.context(ContextScale.label($0)) : nil }
        return [paramsLabel, format, context ?? ""].filter { !$0.isEmpty }.joined(separator: "  ·  ")
    }
}

/// The host owns navigation, unload confirmation and permission to act on the computer.
struct ModelBrowser: View {
    let work: ModelsWork
    let device: AgentInfo.Device
    let canRun: (ModelsWork.Offer) -> Bool
    let run: (ModelsWork.Offer) -> Void
    let open: (String) -> Void
    let perform: (OfferAction) -> Void
    @State private var filter = CatalogFilter()
    @State private var selected: ModelOffer?
    @State private var variants: [String: String] = [:]

    var body: some View {
        let source = work.onOffer
        let active = source.reduce(into: [String: ModelOffer.Variant]()) { $0[$1.id] = choice(for: $1) }
        let offers = filter.results(source, active: active)
        let page = GetModelPageState.make(query: work.query, offers: source, offerLine: work.onOfferLine,
                                         isSearching: work.isSearching, isLoadingSuggested: work.isLoadingSuggested,
                                         hasLoadedSuggested: work.hasLoadedSuggested, device: device)
        VStack(alignment: .leading, spacing: 10) {
            if page.isQueryEmpty, !page.heading.isEmpty {
                Text(page.heading).type(.rowStrong).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
            }
            CatalogControls(filter: $filter, count: offers.count, total: Set(source.map(\.id)).count,
                            searching: work.isSearching || (page.isQueryEmpty && work.isLoadingSuggested && source.isEmpty))
            if let line = page.bannerLine ?? page.statusLine, !work.isSearching {
                Text(line).type(.small).foregroundStyle(HG.muted)
            }
            if work.isSearching {
                ProgressView().frame(maxWidth: .infinity, minHeight: 80)
            } else if !source.isEmpty && offers.isEmpty {
                Text(BrowserWords.noMatches).type(.body).foregroundStyle(HG.muted)
                Button(BrowserWords.reset) { filter.clear() }.buttonStyle(.plain).foregroundStyle(HG.accentText)
            } else if source.isEmpty && work.needsOffersRetry {
                Button(BrowserWords.retry) { work.retryOffersIfNeeded() }.buttonStyle(.plain).foregroundStyle(HG.accentText)
            } else {
                ForEach(offers) { offer in
                    CatalogResult(offer: offer, row: resolve(offer), active: active[offer.id], open: { selected = offer })
                }
            }
        }
        .sheet(item: $selected) { original in
            let offer = work.onOffer.first(where: { $0.id == original.id }) ?? original
            let row = resolve(offer)
            let choice = choice(for: offer)
            CatalogDetail(offer: offer, selected: choice, choose: { variants[offer.id] = $0 },
                          close: { selected = nil }, source: { perform(.openPage($0)) }) {
                controls(row)
            }
            #if os(macOS)
            .frame(width: 570, height: 610)
            #endif
        }
    }

    private func choice(for offer: ModelOffer) -> ModelOffer.Variant {
        GetModelRow.resolvedVariant(for: offer, defaultVariant: GetModelRow.defaultVariant(for: offer),
            selectedVariantID: variants[offer.id], rows: work.rows, downloads: work.downloads,
            cancelledDownloadIDs: work.cancelledDownloadIDs, pendingArrivals: work.pendingArrivals,
            hasLoadedModels: work.hasLoaded)
    }

    private func resolve(_ offer: ModelOffer) -> GetModelRow {
        GetModelRow.make(offer: offer, selectedVariantID: variants[offer.id], rows: work.rows,
                         downloads: work.downloads, cancelledDownloadIDs: work.cancelledDownloadIDs,
                         pendingArrivals: work.pendingArrivals, hasLoadedModels: work.hasLoaded,
                         startingOffers: work.startingOffers, device: device)
    }

    @ViewBuilder private func controls(_ row: GetModelRow) -> some View {
        switch row {
        case let .offer(item):
            if let problem = work.problem(forOffer: item.activeRepo, variant: item.activeVariant) {
                Text(problem).type(.label).foregroundStyle(HG.bad)
            }
            if let action = item.action {
                let label = device == .phone ? BrowserWords.downloadTo : BrowserWords.download
                Button(offerTitle(action, label, item.sizeText)) { perform(action) }
                    .buttonStyle(.pill(height: 46)).disabled(item.isDisabled)
                    .accessibilityIdentifier("models.download")
            } else {
                Text(item.subtitle).type(.small).foregroundStyle(HG.muted)
            }
        case let .model(item):
            let actions = item.offers.filter { action in
                if case .openAccessSetting = action { return device != .phone }
                return true
            }
            ModelListRow(model: item.model, download: item.download, offers: actions,
                         disabledOffers: Set(actions.filter { !canRun($0) }), subtitleOverride: item.subtitleOverride,
                         problem: work.problem(for: item.model), hasRule: false, onOpen: {
                             if item.canOpenPage { selected = nil; open(item.model.id) }
                         }, onOffer: { action in
                             if case .unload = action { selected = nil }
                             run(action)
                         }, onDismissProblem: { work.dismissProblem(for: item.model.id) })
        }
    }

    private func offerTitle(_ action: OfferAction, _ title: String, _ size: String) -> String {
        if case .openPage = action { return Copy.Models.openPage }
        return size.isEmpty ? title : "\(title) · \(size)"
    }
}

struct CatalogControls: View {
    @Binding var filter: CatalogFilter
    let count: Int
    let total: Int
    let searching: Bool

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 14) {
                resultCount
                Spacer(minLength: 0)
                menus
            }
            VStack(alignment: .leading, spacing: 4) {
                resultCount
                menus
            }
        }
        .type(.small)
    }

    private var resultCount: some View {
        Text(searching ? Copy.Models.searching : CatalogFilter.countLine(count, total: total))
            .monospacedDigit().foregroundStyle(HG.muted).fixedSize(horizontal: true, vertical: true)
            .accessibilityIdentifier("models.results.count")
    }

    private var menus: some View {
        HStack(spacing: 16) {
            Menu {
                Picker(Copy.Models.format, selection: $filter.format) {
                    Text(BrowserWords.formats).tag(CatalogFilter.Format.any)
                    Text(verbatim: "GGUF").tag(CatalogFilter.Format.gguf)
                    Text(verbatim: "MLX").tag(CatalogFilter.Format.mlx)
                }
                Divider()
                Toggle(Copy.Models.fitYes, isOn: $filter.fits)
                Toggle(BrowserWords.vision, isOn: $filter.vision)
                Toggle(BrowserWords.tools, isOn: $filter.tools)
                Toggle(BrowserWords.reasoning, isOn: $filter.thinks)
                if filter.count > 0 {
                    Divider()
                    Button(BrowserWords.reset) { filter.clear() }
                }
            } label: {
                Label(filter.count > 0 ? "\(BrowserWords.filters) (\(filter.count))" : BrowserWords.filters,
                      systemImage: "line.3.horizontal.decrease")
                    .frame(minHeight: 44).contentShape(Rectangle())
            }
            .accessibilityIdentifier("models.filters")
            Menu {
                Picker(BrowserWords.sort, selection: $filter.order) {
                    ForEach(CatalogFilter.Order.allCases, id: \.self) { item in
                        Text(item.title).tag(item)
                    }
                }
            } label: {
                Label(filter.order.title, systemImage: "arrow.up.arrow.down")
                    .frame(minHeight: 44).contentShape(Rectangle())
            }
            .accessibilityIdentifier("models.sort")
        }
        #if os(macOS)
        .menuStyle(.borderlessButton)
        .fixedSize()
        #endif
        .foregroundStyle(HG.accentText)
    }
}

struct CatalogResult: View {
    let offer: ModelOffer
    let row: GetModelRow
    var active: ModelOffer.Variant?
    let open: () -> Void
    private var file: ModelOffer.Variant { active ?? GetModelRow.defaultVariant(for: offer) }
    @State private var hovering = false

    private var status: String {
        switch row {
        case let .model(item):
            return item.subtitleOverride ?? ModelRowWords.stateLine(for: item.model, download: item.download)
        case let .offer(item):
            if offer.gated { return BrowserWords.gated }
            if item.action == nil { return item.subtitle }
            return GetModelRow.fitText(file.fit)
        }
    }

    var body: some View {
        Button(action: open) {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 5) {
                    Text(offer.displayName).type(.rowStrong).foregroundStyle(HG.ink)
                    HStack(spacing: 12) {
                        Text(offer.publisher.isEmpty ? offer.repo : offer.publisher)
                        if let downloads = offer.downloadCount {
                            Label(downloads.formatted(.number.notation(.compactName)), systemImage: "arrow.down")
                                .accessibilityLabel("\(BrowserWords.downloads) \(downloads.formatted())")
                        }
                    }
                    .type(.label).foregroundStyle(HG.muted)
                    if let note = offer.note, !note.isEmpty {
                        Text(note).type(.small).foregroundStyle(HG.ink)
                    }
                    let summary = offer.summary(for: file)
                    if !summary.isEmpty {
                        Text(summary).type(.small).foregroundStyle(HG.muted)
                    }
                    if !offer.capabilities.isEmpty {
                        Text(offer.capabilities.joined(separator: "  ·  ")).type(.label).foregroundStyle(HG.muted)
                    }
                    Text([ModelRowWords.sizeText(bytes: file.sizeBytes), status]
                        .filter { !$0.isEmpty }.joined(separator: "  ·  "))
                        .type(.small).foregroundStyle(file.fit == .no ? HG.muted : HG.accentText)
                }
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                Image(systemName: "chevron.right").font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(hovering ? HG.accentText : HG.dim)
            }
            .multilineTextAlignment(.leading)
            .padding(.horizontal, 16).padding(.vertical, 14)
            .background(RoundedRectangle(cornerRadius: 14).fill(HG.raised))
            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(hovering ? HG.accent : HG.rule))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .accessibilityHint(BrowserWords.details)
        .accessibilityIdentifier("models.result.\(offer.id)")
    }
}

enum CatalogFiles {
    // Keep the row order stable when a user changes the selected file.
    static func visible(_ choices: [OfferVariantChoice], recommended: String, query: String) -> [OfferVariantChoice] {
        let words = query.split(whereSeparator: \.isWhitespace)
        let matches = choices.filter { item in
            words.allSatisfy { item.title.localizedStandardContains(String($0)) || item.id.localizedStandardContains(String($0)) }
        }
        func rank(_ item: OfferVariantChoice) -> Int {
            if item.id == recommended { return 0 }
            switch item.fit { case .yes: return 1; case .tight: return 2; case .no: return 3 }
        }
        return matches.sorted { rank($0) < rank($1) }
    }
}

struct CatalogDetail<Controls: View>: View {
    let offer: ModelOffer
    let selected: ModelOffer.Variant
    let choose: (String) -> Void
    let close: () -> Void
    let source: (URL) -> Void
    @ViewBuilder let controls: () -> Controls
    @State private var fileQuery = ""

    var body: some View {
        let details = GetModelRow.offerDetails(
            offer: offer, variant: selected, isDefault: selected.id == GetModelRow.defaultVariant(for: offer).id,
            pageURL: GetModelRow.pageURL(for: offer, variant: selected))
        VStack(alignment: .leading, spacing: 0) {
            Button(action: close) {
                Label(BrowserWords.back, systemImage: "chevron.left")
                    .type(.small).foregroundStyle(HG.accentText)
                    .padding(.horizontal, 20).frame(minHeight: 48).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .keyboardShortcut(.cancelAction)
            .accessibilityIdentifier("models.details.back")
            Rule()
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text(offer.displayName).type(.title).foregroundStyle(HG.ink)
                        .accessibilityAddTraits(.isHeader)
                    if let note = offer.note, !note.isEmpty {
                        Text(note).type(.body).foregroundStyle(HG.ink)
                    }
                    if offer.gated {
                        Text(offer.gatedLine ?? BrowserWords.gated).type(.small).foregroundStyle(HG.ink)
                    }
                    ForEach(details.facts) { fact in
                        factRow(fact.title, fact.value)
                    }
                    factRow(BrowserWords.fileSize, ModelRowWords.sizeText(bytes: selected.sizeBytes))
                    factRow(BrowserWords.parameters, offer.paramsLabel)
                    factRow(BrowserWords.family, offer.architecture)
                    factRow(BrowserWords.features, offer.capabilities.joined(separator: ", "))
                    if let count = offer.downloadCount { factRow(BrowserWords.downloads, count.formatted()) }
                    if let helper = details.helperLine { Text(helper).type(.small).foregroundStyle(HG.muted) }
                    Rule()
                    factRow(BrowserWords.source, selected.repo)
                    factRow(BrowserWords.file, selected.variant)
                    if let license = details.licenceLine { Text(license).type(.small).foregroundStyle(HG.muted) }
                    if let url = details.pageURL {
                        Button { source(url) } label: {
                            Label(BrowserWords.hub, systemImage: "arrow.up.right.square")
                                .type(.small).frame(minHeight: 44).contentShape(Rectangle())
                        }
                        .buttonStyle(.plain).foregroundStyle(HG.accentText)
                    }
                    if !details.variants.isEmpty {
                        Rule()
                        files(details.variants)
                    }
                }
                .padding(20)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            Rule()
            VStack(alignment: .leading, spacing: 8) { controls() }
                .frame(maxWidth: .infinity).padding(.horizontal, 20).padding(.vertical, 12)
        }
        .background(HG.background)
        .accessibilityAction(.escape, close)
    }

    @ViewBuilder private func factRow(_ title: String, _ value: String) -> some View {
        if !value.isEmpty {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    Text(title).foregroundStyle(HG.muted)
                    Spacer(minLength: 0)
                    Text(value).foregroundStyle(HG.ink)
                }
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).foregroundStyle(HG.muted)
                    Text(value).foregroundStyle(HG.ink).textSelection(.enabled)
                }
            }
            .type(.small).accessibilityElement(children: .combine)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func files(_ choices: [OfferVariantChoice]) -> some View {
        let list = CatalogFiles.visible(choices, recommended: GetModelRow.defaultVariant(for: offer).id, query: fileQuery)
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(Copy.Models.variants).type(.rowStrong).foregroundStyle(HG.ink)
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                Text(CatalogFilter.countLine(list.count, total: choices.count)).type(.label).foregroundStyle(HG.muted)
            }
            Text(BrowserWords.formatsHelp).type(.small).foregroundStyle(HG.muted)
            if choices.count > 8 {
                HStack(spacing: 8) {
                    Image(systemName: "magnifyingglass").foregroundStyle(HG.muted)
                    TextField(BrowserWords.findFile, text: $fileQuery)
                        .textFieldStyle(.plain).type(.small).foregroundStyle(HG.ink)
                        .autocorrectionDisabled().accessibilityIdentifier("models.variant.filter")
                    if !fileQuery.isEmpty {
                        IconButton(.close, Copy.Models.clear, size: Sized.iconSmall) { fileQuery = "" }
                    }
                }
                .padding(.horizontal, 10).frame(minHeight: 44)
                .background(RoundedRectangle(cornerRadius: 10).fill(HG.raised))
            }
            if list.isEmpty { Text(Copy.Models.noMatch).type(.small).foregroundStyle(HG.muted) }
            LazyVStack(spacing: 1) {
                ForEach(list) { item in choice(item) }
            }
        }
    }

    private func choice(_ item: OfferVariantChoice) -> some View {
        Button { choose(item.id) } label: {
            HStack(spacing: 10) {
                Image(systemName: item.isSelected ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(item.isSelected ? HG.accentText : HG.dim)
                VStack(alignment: .leading, spacing: 3) {
                    Text(item.title).type(.rowStrong).foregroundStyle(HG.ink)
                    if item.id == GetModelRow.defaultVariant(for: offer).id, item.fit == .yes {
                        Text(BrowserWords.recommended).type(.label).foregroundStyle(HG.accentText)
                    } else {
                        Text(item.note ?? GetModelRow.fitText(item.fit)).type(.label).foregroundStyle(HG.muted)
                    }
                }
                Spacer(minLength: 0)
                Text(item.sizeText).type(.small).foregroundStyle(HG.ink)
            }
            .multilineTextAlignment(.leading)
            .padding(.horizontal, 12).padding(.vertical, 10).frame(minHeight: 48)
            .background(RoundedRectangle(cornerRadius: 10).fill(item.isSelected ? HG.raised : Color.clear))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(item.isSelected ? .isSelected : [])
        .accessibilityIdentifier("models.variant.\(item.id)")
    }
}
