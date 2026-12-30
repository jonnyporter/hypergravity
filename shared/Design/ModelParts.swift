import SwiftUI

// MARK: - Decisions (view-independent, shared by Mac and iPhone)

/// One line about what the loaded model does now, or why the previous one was unloaded.
struct ModelNowLine: Equatable, Sendable {
    let name: String
    let detail: String
    let isLoaded: Bool

    var text: String {
        guard !name.isEmpty else { return detail }
        return "\(name). \(detail)"
    }

    static func make(
        now: ModelNow?,
        lastModel: LastModel?,
        readingProgress: Double? = nil,
        at date: Date = Date()
    ) -> ModelNowLine? {
        if let now {
            let detail = Self.detail(for: now, readingProgress: readingProgress, at: date)
            return ModelNowLine(name: now.displayName, detail: detail, isLoaded: now.state == .loaded)
        }
        if let lastModel {
            let line = lastModel.line.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !line.isEmpty else { return nil }
            return ModelNowLine(name: lastModel.displayName, detail: line, isLoaded: false)
        }
        return nil
    }

    /// Extracts a 0...1 reading share from a session's status detail such as
    /// `"Reading the conversation, 41%"`, returning `nil` for other statuses.
    static func readingProgress(from detail: String?) -> Double? {
        guard let detail else { return nil }
        let trimmed = detail.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.hasPrefix("Reading"), trimmed.hasSuffix("%") else { return nil }
        let withoutPercent = trimmed.dropLast()
        guard let comma = withoutPercent.lastIndex(of: ",") else { return nil }
        let number = withoutPercent[withoutPercent.index(after: comma)...]
            .trimmingCharacters(in: .whitespaces)
        guard !number.isEmpty, number.allSatisfy(\.isASCII), let percent = Int(number),
              (0...100).contains(percent) else { return nil }
        return Double(percent) / 100.0
    }

    private static func detail(for now: ModelNow, readingProgress: Double?, at date: Date) -> String {
        switch now.state {
        case .loading:
            if let line = now.line, !line.isEmpty { return line }
            if let progress = now.progress { return Copy.Models.loading(percent: ModelRowWords.percent(progress)) }
            return Copy.Models.loading
        case .loaded:
            switch now.doing {
            case .reading:
                if let progress = now.progress ?? readingProgress {
                    return Copy.Models.reading(percent: ModelRowWords.percent(progress))
                }
                return Copy.Models.reading
            case .writing:
                if let speed = now.writePerSecond, speed.isFinite, speed >= 0.5 {
                    return Copy.Models.writing(wordsPerSecond: Int(speed.rounded()))
                }
                return Copy.Models.writing
            case .preparing:
                return Copy.Models.preparing
            case nil:
                if let raw = now.unloadsAt, let target = TimestampFormatter.parse(raw) {
                    let remaining = target.timeIntervalSince(date)
                    if remaining < 45 { return Copy.Models.unloadsSoon }
                    return Copy.Models.unloadsIn(minutes: max(1, Int((remaining / 60).rounded())))
                }
                if let line = now.line, !line.isEmpty { return line }
                return Copy.Models.loaded
            }
        }
    }
}

/// Plain text and progress helpers for a model row and its page.
enum ModelRowWords {
    private static let gibibyte = 1_073_741_824.0

    static func clamped(_ progress: Double) -> Double {
        progress.isFinite ? min(max(progress, 0), 1) : 0
    }

    static func percent(_ progress: Double) -> Int {
        Int((clamped(progress) * 100).rounded())
    }

    static func sizeText(bytes: Int64) -> String {
        guard bytes > 0 else { return "" }
        return MemoryWords.gigabytes(Double(bytes) / gibibyte)
    }

    /// Plain download speed in decimal bytes per second, without slashes.
    static func speedText(bytesPerSecond: Int64?) -> String? {
        guard let bytesPerSecond, bytesPerSecond > 0 else { return nil }
        let value = Double(bytesPerSecond)
        if value >= 999_500_000 {
            return Copy.Models.speed(MemoryWords.gigabytes(value / 1_000_000_000))
        }
        if value >= 999_500 {
            let mb = value / 1_000_000
            let amount = mb < 9.95 ? MemoryWords.number(mb) : CountWords.number(Int(mb.rounded()))
            return Copy.Models.speed(Copy.Screen.labelMb("\(amount)"))
        }
        if value >= 1_000 {
            let kb = max(1, Int((value / 1_000).rounded()))
            return Copy.Models.speed(Copy.Screen.labelKb("\(CountWords.number(kb))"))
        }
        return Copy.Models.speed(Copy.Screen.labelB("\(CountWords.number(Int(bytesPerSecond)))"))
    }

    /// Joins `base`, running speed, and remaining time without duplicating parts already in `base`.
    static func downloadStatusLine(base: String, download: ModelDownload?) -> String {
        var parts: [String] = []
        if !base.isEmpty { parts.append(base) }
        if let download, download.state == .running,
           let speed = speedText(bytesPerSecond: download.bytesPerSecond),
           !base.contains(speed) {
            parts.append(speed)
        }
        if let left = download?.leftLine, !left.isEmpty, !base.contains(left) {
            parts.append(left)
        }
        return parts.joined(separator: ", ")
    }

    /// The state in words as the helper sent it, with a plain fallback for older helpers.
    static func stateLine(for model: ModelInfo, download: ModelDownload? = nil) -> String {
        let base: String
        if let line = model.line, !line.isEmpty {
            base = line
        } else {
            switch model.state {
            case .loaded: base = Copy.Models.loaded
            case .loading:
                base = model.progress.map { Copy.Models.loading(percent: percent($0)) } ?? Copy.Models.loading
            case .ready, .tooLarge: base = model.fitText
            case .downloading: base = Copy.Models.downloading
            case .incomplete: base = Copy.Models.incomplete
            case .driveMissing: base = Copy.Models.driveMissing
            case .noAccess: base = Copy.Models.noAccess
            case .unsupported: base = Copy.Models.unsupported
            }
        }
        if model.state == .downloading {
            return downloadStatusLine(base: base, download: download)
        }
        return base
    }

    /// `line` and `notes` on one line, keeping every helper string intact.
    static func subtitle(for model: ModelInfo, download: ModelDownload? = nil) -> String {
        let parts = [stateLine(for: model, download: download)] + model.notes.filter { !$0.isEmpty }
        return parts.filter { !$0.isEmpty }.joined(separator: ", ")
    }

    /// Helper model state line, with speed and remaining time while its download runs.
    static func helperLine(for helper: ModelHelper, download: ModelDownload? = nil) -> String {
        let base = helper.line.isEmpty ? (download?.line ?? "") : helper.line
        if helper.state == .downloading {
            return downloadStatusLine(base: base, download: download)
        }
        return base
    }

    /// Architecture name when known, or empty when missing or `"unknown"`.
    static func knownArchitecture(for model: ModelInfo) -> String {
        let family = model.architecture.trimmingCharacters(in: .whitespacesAndNewlines)
        return family.caseInsensitiveCompare("unknown") == .orderedSame ? "" : family
    }

    /// Family, size in parameters, and format, leaving out empty or unknown fields.
    static func identity(for model: ModelInfo) -> String {
        [knownArchitecture(for: model), model.paramsLabel, model.quantFormat]
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
            .joined(separator: ", ")
    }

    /// Progress 0...1 while loading or downloading, `nil` otherwise.
    static func progress(for model: ModelInfo, download: ModelDownload? = nil) -> Double? {
        switch model.state {
        case .loading:
            return clamped(model.progress ?? 0)
        case .downloading:
            return clamped(download?.progress ?? model.progress ?? 0)
        default:
            return nil
        }
    }

    /// Only what everybody knows from a player or a browser has an icon before its word.
    static func offerIcon(_ offer: ModelsWork.Offer) -> Icon? {
        switch offer {
        case .pauseDownload: return .pause
        case .resumeDownload: return .play
        case .downloadRest, .getHelper: return .download
        case .load, .unload, .cancelLoad, .cancelDownload, .openAccessSetting: return nil
        }
    }

    /// Quiet word for an offer from `ModelsWork.offers(for:)` or `ModelsWork.helperOffer(for:)`.
    static func offerTitle(_ offer: ModelsWork.Offer, helperBytes: Int64 = 0) -> String {
        switch offer {
        case .load: return Copy.Models.load
        case .unload: return Copy.Models.unload
        case .cancelLoad, .cancelDownload: return Copy.Models.cancel
        case .pauseDownload: return Copy.Models.pause
        case .resumeDownload: return Copy.Models.resume
        case .downloadRest: return Copy.Models.downloadRest
        case .openAccessSetting: return Copy.Models.openSetting
        case .getHelper:
            let size = sizeText(bytes: helperBytes)
            return Copy.Models.getHelper(size.isEmpty ? nil : size)
        }
    }
}

/// One plain row of facts on a model's page.
struct ModelFact: Equatable, Identifiable, Sendable {
    enum Kind: String, Equatable, Hashable, Sendable {
        case sizeOnDisk
        case memory
        case longestConversation
        case usesTools
        case thinksFirst
        case readsImages
        case location
        case sharedWith
    }

    let kind: Kind
    let title: String
    let value: String
    var isMono = false
    /// Quiet note belonging to the figure, such as `memory_note`.
    var note: String?
    /// Offers "Show in Finder" beside the path on this Mac.
    var canReveal = false

    var id: Kind { kind }
}

/// Decisions for the facts, context chooser, and buttons on a model's page.
enum ModelPageModel {
    static func facts(
        for model: ModelInfo,
        now: ModelNow? = nil,
        supportsLocalModels: Bool = true,
        device: AgentInfo.Device = .this
    ) -> [ModelFact] {
        var result: [ModelFact] = []

        if model.sizeBytes > 0 {
            result.append(ModelFact(
                kind: .sizeOnDisk,
                title: Copy.Models.sizeOnDisk,
                value: model.sizeText,
                isMono: true
            ))
        }

        if ![.downloading, .incomplete, .unsupported].contains(model.state) {
            let isLive = model.state == .loaded && now?.modelID == model.id
            let memoryBytes = (isLive ? now?.memoryBytes : nil) ?? model.memoryBytes
            if let memoryBytes, memoryBytes > 0 {
                let note = isLive ? now?.memoryNote.flatMap { $0.isEmpty ? nil : $0 } : nil
                result.append(ModelFact(
                    kind: .memory,
                    title: Copy.Models.memoryWhenLoaded,
                    value: ModelRowWords.sizeText(bytes: memoryBytes),
                    isMono: true,
                    note: note
                ))
            }
        }

        if model.state != .downloading, let longest = longestConversation(for: model) {
            result.append(ModelFact(
                kind: .longestConversation,
                title: Copy.Models.longestConversation,
                value: longest.value,
                isMono: longest.isMono
            ))
        }

        let hasCapabilities = model.state != .downloading
            && !(model.state == .incomplete
                && ModelRowWords.knownArchitecture(for: model).isEmpty
                && model.engine == nil)
        if hasCapabilities {
            if supportsLocalModels {
                result.append(ModelFact(
                    kind: .usesTools,
                    title: Copy.Models.canUseTools,
                    value: model.usesTools ? Copy.Models.yes : Copy.Models.no
                ))
                result.append(ModelFact(
                    kind: .thinksFirst,
                    title: Copy.Models.thinksFirst,
                    value: model.thinks ? Copy.Models.yes : Copy.Models.no
                ))
            }
            result.append(ModelFact(
                kind: .readsImages,
                title: Copy.Models.canReadImages,
                value: model.isVision ? Copy.Models.yes : Copy.Models.no
            ))
        }

        if let folder = model.folder, !folder.isEmpty {
            let canReveal = device == .mac
                && model.state != .driveMissing
                && model.state != .downloading
            result.append(ModelFact(
                kind: .location,
                title: Copy.Models.location,
                value: PathWords.short(folder),
                isMono: true,
                canReveal: canReveal
            ))
        }

        let owners = model.owners.filter { !$0.isEmpty }
        if !owners.isEmpty {
            result.append(ModelFact(
                kind: .sharedWith,
                title: Copy.Models.sharedWith,
                value: Self.joinedList(owners)
            ))
        }

        return result
    }

    private static func joinedList(_ items: [String]) -> String {
        switch items.count {
        case 0: return ""
        case 1: return items[0]
        case 2: return Copy.Screen.labelAnd("\(items[0])", "\(items[1])")
        default: return items.dropLast().joined(separator: ", ") + Copy.Screen.labelAnd2 + items[items.count - 1]
        }
    }

    private static func longestConversation(for model: ModelInfo) -> (value: String, isMono: Bool)? {
        let maxTokens = model.contextMax.flatMap { $0 > 0 ? $0 : nil }
        let possibleTokens = model.contextPossible.flatMap { $0 > 0 ? $0 : nil }
        if let maxTokens {
            if let possibleTokens, possibleTokens < maxTokens {
                return (
                    Copy.Models.longestCapped(
                        max: ContextScale.label(maxTokens),
                        possible: ContextScale.label(possibleTokens)
                    ),
                    false
                )
            }
            return (ContextScale.label(maxTokens), true)
        }
        if let possibleTokens {
            return (Copy.Models.longestPossible(ContextScale.label(possibleTokens)), false)
        }
        return nil
    }

    static func showsContextChooser(for model: ModelInfo) -> Bool {
        model.state == .ready || model.state == .loaded || model.state == .loading
    }

    static func initialContext(
        for model: ModelInfo,
        now: ModelNow? = nil,
        fallbackLoaded: Int? = nil
    ) -> Int {
        guard model.state == .loaded else { return 0 }
        let loaded = (now?.modelID == model.id ? now?.contextLength : nil)
            ?? model.contextLength
            ?? fallbackLoaded
        guard let loaded, loaded > 0 else { return 0 }
        if let automatic = model.contextAuto, automatic > 0, loaded == automatic {
            return 0
        }
        return loaded
    }

    /// Where a model's page goes when `modelID` changes across download lifecycle steps or disappears.
    static func followTarget(
        for modelID: String,
        trackedDownloadID: String? = nil,
        trackedRepo: String? = nil,
        trackedFolder: String? = nil,
        rows: [ModelInfo],
        downloads: [ModelDownload],
        hasLoaded: Bool
    ) -> ModelPageTransition {
        if rows.contains(where: { $0.id == modelID }) { return .stay }
        let downloadID: String? = {
            if let trackedDownloadID, !trackedDownloadID.isEmpty { return trackedDownloadID }
            if modelID.hasPrefix("download:") {
                let suffix = String(modelID.dropFirst("download:".count))
                return suffix.isEmpty ? nil : suffix
            }
            return nil
        }()
        if let downloadID {
            let placeholderID = "download:\(downloadID)"
            if placeholderID != modelID, rows.contains(where: { $0.id == placeholderID }) {
                return .open(placeholderID)
            }
            if let arrived = downloads.first(where: { $0.id == downloadID })?.modelID,
               rows.contains(where: { $0.id == arrived }) {
                return .open(arrived)
            }
            return hasLoaded ? .close : .stay
        }
        if let repo = trackedRepo, !repo.isEmpty,
           let match = rows.first(where: { $0.state == .downloading && $0.repo == repo }) {
            return .open(match.id)
        }
        if let folder = trackedFolder, !folder.isEmpty,
           let match = rows.first(where: { $0.state == .downloading && $0.folder == folder }) {
            return .open(match.id)
        }
        return hasLoaded ? .close : .stay
    }
}

/// Transition for an open model page when the list changes.
enum ModelPageTransition: Equatable, Sendable {
    case stay
    case open(String)
    case close
}

/// The actions at the bottom of a model's page: at most one filled button, an optional quiet
/// secondary offer, and whether "Move to Trash" is shown.
struct ModelPageButtons: Equatable, Sendable {
    struct Choice: Equatable, Sendable {
        let title: String
        let offer: ModelsWork.Offer
        let isFilled: Bool
    }

    let main: Choice?
    let secondary: Choice?
    let showsTrash: Bool

    static func make(
        for model: ModelInfo,
        offers: [ModelsWork.Offer],
        chosenContext: Int,
        loadedContext: Int?,
        supportsLocalModels: Bool = true,
        changedContextHere: Bool = false,
        device: AgentInfo.Device = .this
    ) -> ModelPageButtons {
        let showsTrash = supportsLocalModels
            && ![.loaded, .loading, .downloading, .driveMissing].contains(model.state)

        switch model.state {
        case .ready:
            return ModelPageButtons(
                main: Choice(
                    title: Copy.Models.load,
                    offer: .load(modelID: model.id, contextLength: chosenContext),
                    isFilled: true
                ),
                secondary: nil,
                showsTrash: showsTrash
            )

        case .loaded:
            let needsReload = ContextChooserModel.needsReload(
                chosen: chosenContext,
                loaded: loadedContext,
                automatic: model.contextAuto,
                most: model.contextMax,
                changedHere: changedContextHere
            )
            if needsReload {
                let label = chosenContext == 0 ? nil : ContextScale.label(chosenContext)
                return ModelPageButtons(
                    main: Choice(
                        title: Copy.Length.reload(label),
                        offer: .load(modelID: model.id, contextLength: chosenContext),
                        isFilled: true
                    ),
                    secondary: Choice(
                        title: Copy.Models.unload,
                        offer: .unload(modelID: model.id),
                        isFilled: false
                    ),
                    showsTrash: showsTrash
                )
            }
            return ModelPageButtons(
                main: Choice(
                    title: Copy.Models.unload,
                    offer: .unload(modelID: model.id),
                    isFilled: false
                ),
                secondary: nil,
                showsTrash: showsTrash
            )

        case .loading:
            return ModelPageButtons(
                main: Choice(
                    title: Copy.Models.cancel,
                    offer: .cancelLoad(modelID: model.id),
                    isFilled: false
                ),
                secondary: nil,
                showsTrash: showsTrash
            )

        case .downloading:
            guard let first = offers.first else {
                return ModelPageButtons(main: nil, secondary: nil, showsTrash: false)
            }
            let isResume: Bool
            if case .resumeDownload = first { isResume = true } else { isResume = false }
            let second = offers.dropFirst().first.map {
                Choice(title: ModelRowWords.offerTitle($0), offer: $0, isFilled: false)
            }
            return ModelPageButtons(
                main: Choice(title: ModelRowWords.offerTitle(first), offer: first, isFilled: isResume),
                secondary: second,
                showsTrash: false
            )

        case .incomplete:
            let main = offers.first.map {
                Choice(title: ModelRowWords.offerTitle($0), offer: $0, isFilled: true)
            }
            return ModelPageButtons(main: main, secondary: nil, showsTrash: showsTrash)

        case .noAccess:
            guard device == .mac else {
                return ModelPageButtons(main: nil, secondary: nil, showsTrash: showsTrash)
            }
            return ModelPageButtons(
                main: Choice(
                    title: Copy.Models.openSetting,
                    offer: .openAccessSetting(modelID: model.id),
                    isFilled: true
                ),
                secondary: nil,
                showsTrash: showsTrash
            )

        case .tooLarge, .driveMissing, .unsupported:
            return ModelPageButtons(main: nil, secondary: nil, showsTrash: showsTrash)
        }
    }
}

/// Splits the helper's Trash confirmation sentence into title and detail without changing a word.
struct TrashPrompt: Equatable, Sendable {
    let title: String
    let note: String?

    init(_ question: TrashQuestion) {
        let text = question.question.trimmingCharacters(in: .whitespacesAndNewlines)
        if let mark = text.firstIndex(of: "?") {
            let head = String(text[...mark]).trimmingCharacters(in: .whitespacesAndNewlines)
            let tail = String(text[text.index(after: mark)...]).trimmingCharacters(in: .whitespacesAndNewlines)
            title = head.isEmpty ? Copy.Models.trashTitle : head
            note = tail.isEmpty ? nil : tail
        } else {
            title = Copy.Models.trashTitle
            note = text.isEmpty ? nil : text
        }
    }
}

/// One quiet line below the list saying where models were looked for and how many non-chat files
/// were left out.
enum ModelPlacesSummary {
    static func line(places: [ModelPlace]) -> String? {
        var seen: Set<String> = []
        let names = places
            .map { $0.name.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty && seen.insert($0).inserted }
        let leftOut = places.reduce(0) { $0 + max(0, $1.leftOut) }

        let wherePart: String?
        switch names.count {
        case 0:
            wherePart = nil
        case 1:
            wherePart = Copy.Models.lookedIn(names[0])
        case 2:
            wherePart = Copy.Models.lookedIn(Copy.Screen.labelAnd("\(names[0])", "\(names[1])"))
        case 3:
            wherePart = Copy.Models.lookedIn(Copy.Screen.labelAnd3("\(names[0])", "\(names[1])", "\(names[2])"))
        default:
            wherePart = Copy.Models.lookedIn(Copy.Screen.labelAndMore("\(names[0])", "\(names[1])", "\(CountWords.number(names.count - 2))"))
        }

        let leftPart = leftOut > 0 ? Copy.Models.leftOut(leftOut) : nil
        let joined = [wherePart, leftPart].compactMap { $0 }.joined(separator: " ")
        return joined.isEmpty ? nil : joined
    }
}

// MARK: - Get a model decisions (view-independent, shared by Mac and iPhone)

/// Heading and status text for the Get a model page across suggestions, search, and offline states.
struct GetModelPageState: Equatable, Sendable {
    let isQueryEmpty: Bool
    let heading: String
    /// Shown in place of the list when there are no offers to show.
    let statusLine: String?
    /// Shown above the list if the helper sent a notice alongside offers.
    let bannerLine: String?

    static func make(
        query: String,
        offers: [ModelOffer],
        offerLine: String?,
        isSearching: Bool,
        isLoadingSuggested: Bool,
        hasLoadedSuggested: Bool,
        device: AgentInfo.Device = .this
    ) -> GetModelPageState {
        let trimmedQuery = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let isQueryEmpty = trimmedQuery.isEmpty
        let trimmedLine = offerLine?.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanLine = trimmedLine.flatMap { $0.isEmpty ? nil : $0 }

        let heading: String
        if isQueryEmpty {
            heading = Copy.Models.suggestedHeading(on: device)
        } else if isSearching && !offers.isEmpty {
            heading = Copy.Models.searching
        } else {
            heading = Copy.Models.searchResultsHeading
        }

        if !offers.isEmpty {
            return GetModelPageState(
                isQueryEmpty: isQueryEmpty,
                heading: heading,
                statusLine: nil,
                bannerLine: cleanLine
            )
        }

        let statusLine: String?
        if isQueryEmpty && isLoadingSuggested && (!hasLoadedSuggested || cleanLine == nil) {
            statusLine = Copy.Models.looking
        } else if isSearching {
            statusLine = Copy.Models.searching
        } else if let cleanLine {
            statusLine = cleanLine
        } else if !isQueryEmpty {
            statusLine = Copy.Models.noMatch
        } else {
            statusLine = nil
        }

        // A heading with nothing under it says less than one line about what can be done here.
        if isQueryEmpty && statusLine == nil {
            return GetModelPageState(isQueryEmpty: true, heading: "", statusLine: Copy.Models.searchOrPaste, bannerLine: nil)
        }

        return GetModelPageState(
            isQueryEmpty: isQueryEmpty,
            heading: heading,
            statusLine: statusLine,
            bannerLine: nil
        )
    }
}

/// One key-value fact in an offer's expanded details.
struct OfferFact: Equatable, Identifiable, Sendable {
    enum Kind: String, Equatable, Hashable, Sendable {
        case publisher
        case format
        case memory
        case longestConversation
    }

    let kind: Kind
    let title: String
    let value: String
    var isMono = false

    var id: Kind { kind }
}

/// One selectable variant row in an offer's expanded details.
struct OfferVariantChoice: Equatable, Identifiable, Sendable {
    let id: String
    let title: String
    let note: String?
    let sizeText: String
    let fit: ModelFit
    let isSelected: Bool
}

/// Everything shown in place below an expanded offer row.
struct OfferDetails: Equatable, Sendable {
    let facts: [OfferFact]
    let licenceLine: String?
    let helperLine: String?
    let variants: [OfferVariantChoice]
    let pageURL: URL?
}

/// Primary button on an offer row when it is not yet downloading or on this Mac.
enum OfferAction: Equatable, Sendable {
    case get(repo: String, variant: String?)
    case openPage(URL)

    var title: String {
        switch self {
        case .get: return Copy.Models.get
        case .openPage: return Copy.Models.openPage
        }
    }
}

/// Resolved presentation of one offer row on Get a model, either a remote offer or the live
/// download/model row once fetched or already present on this Mac.
enum GetModelRow: Equatable, Sendable {
    struct OfferPresentation: Equatable, Sendable {
        let displayName: String
        let subtitle: String
        let sizeText: String
        let action: OfferAction?
        let isFilled: Bool
        let isDisabled: Bool
        let activeRepo: String
        let activeVariant: String?
        let details: OfferDetails
        var alternative: OfferVariantChoice? = nil
    }

    struct ModelPresentation: Equatable, Sendable {
        let model: ModelInfo
        let download: ModelDownload?
        let subtitleOverride: String?
        let offers: [ModelsWork.Offer]
        let canOpenPage: Bool
    }

    case offer(OfferPresentation)
    case model(ModelPresentation)

    static func make(
        offer: ModelOffer,
        selectedVariantID: String? = nil,
        isFirstSuggestion: Bool = false,
        rows: [ModelInfo] = [],
        downloads: [ModelDownload] = [],
        cancelledDownloadIDs: Set<String> = [],
        pendingArrivals: Set<String> = [],
        hasLoadedModels: Bool = false,
        startingOffers: Set<String> = [],
        device: AgentInfo.Device = .this
    ) -> GetModelRow {
        let defaultVariant = Self.defaultVariant(for: offer)
        let activeVariant = Self.resolvedVariant(
            for: offer,
            defaultVariant: defaultVariant,
            selectedVariantID: selectedVariantID,
            rows: rows,
            downloads: downloads,
            cancelledDownloadIDs: cancelledDownloadIDs,
            pendingArrivals: pendingArrivals,
            hasLoadedModels: hasLoadedModels
        )
        let isDefault = activeVariant.repo == defaultVariant.repo
            && activeVariant.variant == defaultVariant.variant

        // 1. Live active download for the chosen variant (or offer download_id on default variant).
        if let activeDownload = Self.matchingActiveDownload(
            for: offer,
            variant: activeVariant,
            isDefault: isDefault,
            downloads: downloads,
            cancelledDownloadIDs: cancelledDownloadIDs
        ) {
            let liveRow = rows.first {
                $0.downloadID == activeDownload.id || $0.id == "download:\(activeDownload.id)"
            }
            let row = liveRow ?? Self.syntheticDownloadRow(for: offer, download: activeDownload, variant: activeVariant)
            return .model(ModelPresentation(
                model: row,
                download: activeDownload,
                subtitleOverride: nil,
                offers: Self.downloadOffers(for: activeDownload, rowID: row.id),
                canOpenPage: liveRow != nil
            ))
        }

        // Check a downloading placeholder already in `rows` before `/api/models/downloads` arrives.
        if let placeholder = Self.matchingDownloadingRow(
            for: offer,
            variant: activeVariant,
            isDefault: isDefault,
            rows: rows,
            downloads: downloads,
            cancelledDownloadIDs: cancelledDownloadIDs
        ), let dlID = Self.downloadID(for: placeholder) {
            let primary: ModelsWork.Offer = Self.lineSuggestsResume(placeholder.line)
                ? .resumeDownload(id: dlID, rowID: placeholder.id)
                : .pauseDownload(id: dlID, rowID: placeholder.id)
            return .model(ModelPresentation(
                model: placeholder,
                download: nil,
                subtitleOverride: nil,
                offers: [primary, .cancelDownload(id: dlID, rowID: placeholder.id)],
                canOpenPage: true
            ))
        }

        // 2. Finished download or model already present on this Mac.
        let doneDownload = Self.matchingDoneDownload(
            for: offer,
            variant: activeVariant,
            downloads: downloads
        )
        let candidateModelID: String? = {
            if let arrived = doneDownload?.modelID, !arrived.isEmpty { return arrived }
            if isDefault, offer.have == .yes, let existing = offer.modelID, !existing.isEmpty {
                return existing
            }
            return nil
        }()

        if let modelID = candidateModelID, let existingRow = rows.first(where: { $0.id == modelID }) {
            let subtitleOverride: String?
            if existingRow.state == .ready {
                subtitleOverride = existingRow.fit == .tight ? Copy.Models.readyTight : Copy.Models.ready
            } else {
                subtitleOverride = nil
            }
            let offers = Self.offers(for: existingRow, downloads: downloads, device: device)
            return .model(ModelPresentation(
                model: existingRow,
                download: existingRow.downloadID.flatMap { id in downloads.first { $0.id == id } },
                subtitleOverride: subtitleOverride,
                offers: offers,
                canOpenPage: true
            ))
        }

        // Brief arrival window right after a download finishes, before the model list refresh lands.
        if let doneDownload, pendingArrivals.contains(doneDownload.id) || !hasLoadedModels {
            let sizeBytes = doneDownload.totalBytes > 0 ? doneDownload.totalBytes : activeVariant.sizeBytes
            if let arrivedID = doneDownload.modelID, !arrivedID.isEmpty {
                let synthetic = ModelInfo(
                    id: arrivedID,
                    displayName: offer.displayName,
                    sizeBytes: sizeBytes,
                    state: .ready,
                    line: Copy.Models.ready
                )
                return .model(ModelPresentation(
                    model: synthetic,
                    download: nil,
                    subtitleOverride: Copy.Models.ready,
                    offers: [.load(modelID: arrivedID)],
                    canOpenPage: false
                ))
            }
            let synthetic = ModelInfo(
                id: "download:\(doneDownload.id)",
                displayName: offer.displayName,
                sizeBytes: sizeBytes,
                state: .ready,
                line: doneDownload.line.isEmpty ? Copy.Models.ready : doneDownload.line
            )
            return .model(ModelPresentation(
                model: synthetic,
                download: nil,
                subtitleOverride: doneDownload.line.isEmpty ? Copy.Models.ready : doneDownload.line,
                offers: [],
                canOpenPage: false
            ))
        }

        // Before `rows` has loaded once, honor `offer.have == .yes` from the helper.
        if !hasLoadedModels, isDefault, offer.have == .yes,
           let existingID = offer.modelID, !existingID.isEmpty {
            let synthetic = ModelInfo(
                id: existingID,
                displayName: offer.displayName,
                sizeBytes: activeVariant.sizeBytes,
                state: .ready,
                line: Copy.Models.ready
            )
            return .model(ModelPresentation(
                model: synthetic,
                download: nil,
                subtitleOverride: Copy.Models.ready,
                offers: [.load(modelID: existingID)],
                canOpenPage: false
            ))
        }

        // 3. Remote offer not yet downloaded.
        let effectiveRoomLine = Self.effectiveRoomLine(for: offer, variant: activeVariant, isDefault: isDefault)
        let pageURL = Self.pageURL(for: offer, variant: activeVariant)
        let targetVariant = activeVariant.variant.isEmpty ? nil : activeVariant.variant
        let isStarting = startingOffers.contains(ModelsWork.offerKey(repo: activeVariant.repo, variant: targetVariant))

        let action: OfferAction?
        let isFilled: Bool
        let tooLarge = device == .phone && activeVariant.fit == .no
        if effectiveRoomLine != nil || tooLarge {
            action = nil
            isFilled = false
        } else if offer.gated {
            action = pageURL.map { .openPage($0) }
            isFilled = false
        } else {
            action = .get(repo: activeVariant.repo, variant: targetVariant)
            isFilled = isFirstSuggestion && activeVariant.fit != .no
        }

        let subtitle = Self.offerSubtitle(
            offer: offer,
            variant: activeVariant,
            roomLine: effectiveRoomLine
        )
        let details = Self.offerDetails(
            offer: offer,
            variant: activeVariant,
            isDefault: isDefault,
            pageURL: pageURL
        )

        let alternative = tooLarge ? offer.variants.filter {
            $0.fit != .no && $0.sizeBytes > 0 &&
                Self.effectiveRoomLine(for: offer, variant: $0, isDefault: $0.id == defaultVariant.id) == nil
        }.max { $0.sizeBytes < $1.sizeBytes } : nil
        return .offer(OfferPresentation(
            displayName: offer.displayName,
            subtitle: tooLarge ? Copy.Models.fitTooLarge : subtitle,
            sizeText: ModelRowWords.sizeText(bytes: activeVariant.sizeBytes),
            action: action,
            isFilled: isFilled,
            isDisabled: isStarting,
            activeRepo: activeVariant.repo,
            activeVariant: targetVariant,
            details: details,
            alternative: details.variants.first { $0.id == alternative?.id }
        ))
    }

    // MARK: - Variant selection and formatting helpers

    static func defaultVariant(for offer: ModelOffer) -> ModelOffer.Variant {
        if let exact = offer.variants.first(where: { $0.repo == offer.repo && $0.variant == offer.variant }) {
            return exact
        }
        if !offer.variant.isEmpty, let byName = offer.variants.first(where: { $0.variant == offer.variant }) {
            return byName
        }
        if let byRepo = offer.variants.first(where: { $0.repo == offer.repo }) {
            return byRepo
        }
        return ModelOffer.Variant(
            repo: offer.repo,
            variant: offer.variant,
            quantFormat: offer.quantFormat,
            sizeBytes: offer.sizeBytes,
            fit: offer.fit,
            contextAuto: offer.contextAuto
        )
    }

    static func formatText(engine: String?, quantFormat: String) -> String {
        let engineLabel: String
        switch engine?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "mlx": engineLabel = "MLX"
        case "llama": engineLabel = "GGUF"
        default: engineLabel = ""
        }
        let quant = quantFormat.trimmingCharacters(in: .whitespacesAndNewlines)
        return [engineLabel, quant].filter { !$0.isEmpty }.joined(separator: ", ")
    }

    static func fitText(_ fit: ModelFit) -> String {
        switch fit {
        case .yes: return Copy.Models.fitYes
        case .tight: return Copy.Models.fitTight
        case .no: return Copy.Models.fitTooLarge
        }
    }

    static func publisher(for offer: ModelOffer, variant: ModelOffer.Variant) -> String {
        let fromRepo = variant.repo.split(separator: "/").first.map(String.init) ?? ""
        if !fromRepo.isEmpty { return fromRepo }
        return offer.publisher.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func pageURL(for offer: ModelOffer, variant: ModelOffer.Variant) -> URL? {
        if variant.repo != offer.repo {
            return validatedWebURL("https://huggingface.co/\(variant.repo)")
        }
        if let page = offer.page, let url = validatedWebURL(page) {
            return url
        }
        return validatedWebURL("https://huggingface.co/\(offer.repo)")
    }

    private static func validatedWebURL(_ raw: String) -> URL? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              let url = URL(string: trimmed),
              let scheme = url.scheme?.lowercased(),
              scheme == "https" || scheme == "http",
              let host = url.host, !host.isEmpty else { return nil }
        return url
    }

    static func resolvedVariant(
        for offer: ModelOffer,
        defaultVariant: ModelOffer.Variant,
        selectedVariantID: String?,
        rows: [ModelInfo],
        downloads: [ModelDownload],
        cancelledDownloadIDs: Set<String>,
        pendingArrivals: Set<String>,
        hasLoadedModels: Bool
    ) -> ModelOffer.Variant {
        if let selectedVariantID,
           let chosen = offer.variants.first(where: { $0.id == selectedVariantID }) {
            return chosen
        }
        // When returning to Get a model without an explicit variant choice, pick up any variant of
        // this offer that is actively downloading so progress stays visible on the row.
        if matchingActiveDownload(
            for: offer,
            variant: defaultVariant,
            isDefault: true,
            downloads: downloads,
            cancelledDownloadIDs: cancelledDownloadIDs
        ) != nil {
            return defaultVariant
        }
        if let downloadingVariant = offer.variants.first(where: { candidate in
            matchingActiveDownload(
                for: offer,
                variant: candidate,
                isDefault: false,
                downloads: downloads,
                cancelledDownloadIDs: cancelledDownloadIDs
            ) != nil
        }) {
            return downloadingVariant
        }
        // Keep the default variant if it is already installed or arriving; otherwise keep a
        // completed non-default download visible as Ready instead of reverting to Get.
        if hasPresentVariant(
            for: offer,
            variant: defaultVariant,
            isDefault: true,
            rows: rows,
            downloads: downloads,
            pendingArrivals: pendingArrivals,
            hasLoadedModels: hasLoadedModels
        ) {
            return defaultVariant
        }
        if let completedVariant = offer.variants
            .compactMap({ candidate -> (variant: ModelOffer.Variant, index: Int)? in
                guard let done = matchingDoneDownload(for: offer, variant: candidate, downloads: downloads),
                      isCompletedDownloadPresent(
                          done,
                          rows: rows,
                          pendingArrivals: pendingArrivals,
                          hasLoadedModels: hasLoadedModels
                      ),
                      let index = downloads.lastIndex(where: { $0.id == done.id }) else {
                    return nil
                }
                return (candidate, index)
            })
            .max(by: { $0.index < $1.index })?
            .variant {
            return completedVariant
        }
        return defaultVariant
    }

    private static func hasPresentVariant(
        for offer: ModelOffer,
        variant: ModelOffer.Variant,
        isDefault: Bool,
        rows: [ModelInfo],
        downloads: [ModelDownload],
        pendingArrivals: Set<String>,
        hasLoadedModels: Bool
    ) -> Bool {
        if isDefault, offer.have == .yes, let existingID = offer.modelID, !existingID.isEmpty {
            if !hasLoadedModels || rows.contains(where: { $0.id == existingID }) {
                return true
            }
        }
        if let done = matchingDoneDownload(for: offer, variant: variant, downloads: downloads),
           isCompletedDownloadPresent(done, rows: rows, pendingArrivals: pendingArrivals, hasLoadedModels: hasLoadedModels) {
            return true
        }
        return false
    }

    private static func isCompletedDownloadPresent(
        _ download: ModelDownload,
        rows: [ModelInfo],
        pendingArrivals: Set<String>,
        hasLoadedModels: Bool
    ) -> Bool {
        if let arrived = download.modelID, !arrived.isEmpty, rows.contains(where: { $0.id == arrived }) {
            return true
        }
        return pendingArrivals.contains(download.id) || !hasLoadedModels
    }

    private static func effectiveRoomLine(
        for offer: ModelOffer,
        variant: ModelOffer.Variant,
        isDefault: Bool
    ) -> String? {
        guard let raw = offer.roomLine?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty else { return nil }
        // Only suppress the helper's room warning when the user explicitly picks a smaller variant.
        return isDefault || variant.sizeBytes >= offer.sizeBytes ? raw : nil
    }

    private static func offerSubtitle(
        offer: ModelOffer,
        variant: ModelOffer.Variant,
        roomLine: String?
    ) -> String {
        if let roomLine { return roomLine }
        if offer.gated {
            let gated = offer.gatedLine?.trimmingCharacters(in: .whitespacesAndNewlines)
            return (gated?.isEmpty == false ? gated! : Copy.Models.gatedLine)
        }
        if variant.fit == .no {
            return Copy.Models.fitTooLarge
        }
        if let note = offer.note?.trimmingCharacters(in: .whitespacesAndNewlines), !note.isEmpty {
            return variant.fit == .tight ? Copy.Models.fitTight : note
        }
        let fitWord: String? = variant.fit == .tight ? Copy.Models.fitTight : nil
        let pub = publisher(for: offer, variant: variant)
        return [fitWord, pub.isEmpty ? nil : pub].compactMap { $0 }.joined(separator: ", ")
    }

    static func offerDetails(
        offer: ModelOffer,
        variant: ModelOffer.Variant,
        isDefault: Bool,
        pageURL: URL?
    ) -> OfferDetails {
        var facts: [OfferFact] = []

        let pub = publisher(for: offer, variant: variant)
        if !pub.isEmpty {
            facts.append(OfferFact(kind: .publisher, title: Copy.Models.publisher, value: pub))
        }

        let format = formatText(engine: offer.engine, quantFormat: variant.quantFormat)
        if !format.isEmpty {
            facts.append(OfferFact(kind: .format, title: Copy.Models.format, value: format))
        }

        facts.append(OfferFact(kind: .memory, title: Copy.Models.memory, value: fitText(variant.fit)))

        if let contextAuto = variant.contextAuto ?? (isDefault ? offer.contextAuto : nil), contextAuto > 0 {
            facts.append(OfferFact(
                kind: .longestConversation,
                title: Copy.Models.longestConversation,
                value: ContextScale.label(contextAuto),
                isMono: true
            ))
        }

        let licenceLine: String? = {
            if let line = offer.licenceLine?.trimmingCharacters(in: .whitespacesAndNewlines), !line.isEmpty {
                return line
            }
            if let raw = offer.licence?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty {
                return Copy.Models.license(raw)
            }
            return nil
        }()

        let helperLine: String? = {
            // The helper computes helper-model eligibility only for the default variant.
            guard isDefault else { return nil }
            if let line = offer.helperLine?.trimmingCharacters(in: .whitespacesAndNewlines), !line.isEmpty {
                return line
            }
            if let bytes = offer.helperBytes, bytes > 0 {
                let size = ModelRowWords.sizeText(bytes: bytes)
                if !size.isEmpty { return Copy.Models.helperAlong(size) }
            }
            return nil
        }()

        let variantChoices = Self.variantChoices(for: offer, selected: variant)
        return OfferDetails(
            facts: facts,
            licenceLine: licenceLine,
            helperLine: helperLine,
            variants: variantChoices,
            pageURL: pageURL
        )
    }

    private static func variantChoices(
        for offer: ModelOffer,
        selected: ModelOffer.Variant
    ) -> [OfferVariantChoice] {
        guard offer.variants.count > 1 else { return [] }
        var quantCounts: [String: Int] = [:]
        var variantCounts: [String: Int] = [:]
        for item in offer.variants {
            let quant = item.quantFormat.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if !quant.isEmpty { quantCounts[quant, default: 0] += 1 }
            let name = item.variant.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if !name.isEmpty { variantCounts[name, default: 0] += 1 }
        }
        return offer.variants.map { item in
            let quant = item.quantFormat.trimmingCharacters(in: .whitespacesAndNewlines)
            let name = item.variant.trimmingCharacters(in: .whitespacesAndNewlines)
            let repoName = item.repo.split(separator: "/").last.map(String.init) ?? item.repo
            let title: String
            if !quant.isEmpty, quantCounts[quant.lowercased()] == 1 {
                title = quant
            } else if !name.isEmpty, variantCounts[name.lowercased()] == 1 {
                title = name
            } else if !quant.isEmpty {
                title = "\(repoName), \(quant)"
            } else {
                title = repoName
            }
            let note: String?
            switch item.fit {
            case .yes: note = nil
            case .tight: note = Copy.Models.fitTight
            case .no: note = Copy.Models.fitTooLarge
            }
            return OfferVariantChoice(
                id: item.id,
                title: title,
                note: note,
                sizeText: ModelRowWords.sizeText(bytes: item.sizeBytes),
                fit: item.fit,
                isSelected: item.id == selected.id
            )
        }
    }

    private static func matchesDownload(_ dl: ModelDownload, variant: ModelOffer.Variant) -> Bool {
        guard dl.helperOf == nil, dl.repo == variant.repo else { return false }
        if variant.variant.isEmpty || dl.variant.isEmpty { return true }
        return dl.variant == variant.variant
    }

    private static func matchingActiveDownload(
        for offer: ModelOffer,
        variant: ModelOffer.Variant,
        isDefault: Bool,
        downloads: [ModelDownload],
        cancelledDownloadIDs: Set<String>
    ) -> ModelDownload? {
        if let matched = downloads.first(where: { dl in
            !dl.state.isFinished && !cancelledDownloadIDs.contains(dl.id) && matchesDownload(dl, variant: variant)
        }) {
            return matched
        }
        if isDefault, let id = offer.downloadID, !id.isEmpty, !cancelledDownloadIDs.contains(id) {
            return downloads.first { $0.id == id && !$0.state.isFinished && $0.helperOf == nil }
        }
        return nil
    }

    private static func matchingDoneDownload(
        for offer: ModelOffer,
        variant: ModelOffer.Variant,
        downloads: [ModelDownload]
    ) -> ModelDownload? {
        downloads.last { dl in
            dl.state == .done && matchesDownload(dl, variant: variant)
        }
    }

    private static func matchingDownloadingRow(
        for offer: ModelOffer,
        variant: ModelOffer.Variant,
        isDefault: Bool,
        rows: [ModelInfo],
        downloads: [ModelDownload],
        cancelledDownloadIDs: Set<String>
    ) -> ModelInfo? {
        let knownDownloadIDs = Set(downloads.map(\.id))
        if isDefault, let id = offer.downloadID, !id.isEmpty,
           !cancelledDownloadIDs.contains(id), !knownDownloadIDs.contains(id) {
            if let match = rows.first(where: {
                $0.state == .downloading && (downloadID(for: $0) == id)
            }) {
                return match
            }
        }
        return rows.first { row in
            guard row.state == .downloading, row.repo == variant.repo else { return false }
            if let id = downloadID(for: row),
               cancelledDownloadIDs.contains(id) || knownDownloadIDs.contains(id) {
                return false
            }
            return offer.variants.count <= 1 || isDefault
        }
    }

    private static func syntheticDownloadRow(
        for offer: ModelOffer,
        download: ModelDownload,
        variant: ModelOffer.Variant
    ) -> ModelInfo {
        ModelInfo(
            id: "download:\(download.id)",
            displayName: download.displayName.isEmpty ? offer.displayName : download.displayName,
            sizeBytes: download.totalBytes > 0 ? download.totalBytes : variant.sizeBytes,
            state: .downloading,
            line: download.line,
            progress: download.progress,
            folder: download.folder,
            publisher: publisher(for: offer, variant: variant),
            repo: download.repo,
            downloadID: download.id
        )
    }

    private static func downloadOffers(for dl: ModelDownload, rowID: String) -> [ModelsWork.Offer] {
        guard !dl.state.isFinished else { return [] }
        let primary: ModelsWork.Offer = dl.state.canResume
            ? .resumeDownload(id: dl.id, rowID: rowID)
            : .pauseDownload(id: dl.id, rowID: rowID)
        return [primary, .cancelDownload(id: dl.id, rowID: rowID)]
    }

    private static func offers(
        for model: ModelInfo,
        downloads: [ModelDownload],
        device: AgentInfo.Device
    ) -> [ModelsWork.Offer] {
        switch model.state {
        case .loaded:
            return [.unload(modelID: model.id)]
        case .loading:
            return [.cancelLoad(modelID: model.id)]
        case .ready:
            return [.load(modelID: model.id)]
        case .downloading:
            guard let id = downloadID(for: model) else { return [] }
            if let dl = downloads.first(where: { $0.id == id }) {
                return downloadOffers(for: dl, rowID: model.id)
            }
            let primary: ModelsWork.Offer = lineSuggestsResume(model.line)
                ? .resumeDownload(id: id, rowID: model.id)
                : .pauseDownload(id: id, rowID: model.id)
            return [primary, .cancelDownload(id: id, rowID: model.id)]
        case .incomplete:
            guard let repo = model.repo, !repo.isEmpty else { return [] }
            return [.downloadRest(modelID: model.id, repo: repo)]
        case .noAccess:
            return device == .mac ? [.openAccessSetting(modelID: model.id)] : []
        case .tooLarge, .driveMissing, .unsupported:
            return []
        }
    }

    private static func downloadID(for model: ModelInfo) -> String? {
        if let id = model.downloadID, !id.isEmpty { return id }
        if model.id.hasPrefix("download:") {
            let suffix = String(model.id.dropFirst("download:".count))
            return suffix.isEmpty ? nil : suffix
        }
        return nil
    }

    private static func lineSuggestsResume(_ line: String?) -> Bool {
        guard let line else { return false }
        return line.localizedCaseInsensitiveContains("paused")
            || line.localizedCaseInsensitiveContains("failed")
    }
}

/// What a model list shows when a folder or drive cannot be read, or when no models were found.
struct ModelListNotice: Equatable, Sendable {
    /// Helper `line` for every place whose state is not `there`, in order without duplicates.
    let placeLines: [String]
    /// Extra sentence when any place is `drive_silent` or `no_access`.
    let accessHelp: String?
    /// True on the Mac when `accessHelp` is shown so a button opens Privacy & Security, Files & Folders.
    let showsOpenSetting: Bool
    /// Shown only when no models were found and every place is `there`.
    let emptyLine: String?

    var hasPlaceIssues: Bool { !placeLines.isEmpty }

    /// True only when the helper runs models through LM Studio.
    static func usesLMStudio(
        engines: [String: EngineStatus],
        runWith: ModelSettings.RunWith?,
        hasLoadedModels: Bool
    ) -> Bool {
        if let runWith { return runWith == .lmstudio }
        guard hasLoadedModels else { return false }
        return engines.isEmpty
    }

    /// Whether lightweight live polling should refresh `/api/models`, including when any place is
    /// not `there` so granting access or reconnecting a drive clears the notice even if other models
    /// are already listed.
    static func shouldPollModels(
        models: [ModelInfo],
        places: [ListedPlace],
        hasLoaded: Bool,
        isLooking: Bool,
        hasModelChange: Bool,
        needsSync: Bool
    ) -> Bool {
        hasModelChange
            || needsSync
            || !hasLoaded
            || isLooking
            || models.isEmpty
            || places.contains(where: { $0.state != .there })
            || models.contains(where: { $0.loaded && $0.sizeBytes == 0 })
    }

    static func make(
        modelsCount: Int,
        places: [ListedPlace],
        usesLMStudio: Bool,
        lmStudioOnline: Bool,
        isLooking: Bool = false,
        hasLoaded: Bool = true,
        device: AgentInfo.Device = .this
    ) -> ModelListNotice {
        let problemPlaces = places.filter { $0.state != .there }
        var seen: Set<String> = []
        let lines = problemPlaces
            .compactMap(\.problemLine)
            .filter { !$0.isEmpty && seen.insert($0).inserted }

        let needsPermission = problemPlaces.contains { $0.state.mayNeedMacPermission }
        let hasDriveSilent = problemPlaces.contains { $0.state == .driveSilent }
        let accessHelp = needsPermission
            ? Copy.Models.placeAccessHelp(forDrive: hasDriveSilent, on: device)
            : nil
        let showsOpenSetting = needsPermission && device == .mac

        let emptyLine: String?
        if modelsCount > 0 || !problemPlaces.isEmpty {
            emptyLine = nil
        } else if !hasLoaded || isLooking {
            emptyLine = Copy.Models.looking
        } else if usesLMStudio && !lmStudioOnline {
            emptyLine = Copy.Models.lmStudioClosed(on: device)
        } else {
            emptyLine = Copy.Models.noModels(on: device)
        }

        return ModelListNotice(
            placeLines: lines,
            accessHelp: accessHelp,
            showsOpenSetting: showsOpenSetting,
            emptyLine: emptyLine
        )
    }
}

// MARK: - Shared views (Mac and iPhone)

/// Unreadable model places shown above any models that were found, in `HG.muted`.
struct ModelPlacesNoticeView: View {
    let notice: ModelListNotice
    var onOpenSetting: (() -> Void)?

    var body: some View {
        if notice.hasPlaceIssues {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(notice.placeLines, id: \.self) { line in
                    Text(line)
                        .type(Sized.row)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let help = notice.accessHelp {
                    Text(help)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if notice.showsOpenSetting, let onOpenSetting {
                    Button(Copy.Models.openSetting, action: onOpenSetting)
                        .plainButton(HG.accentText)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

/// A thin accent line along the bottom edge of a row while loading or downloading.
struct ModelProgressLine: View {
    let progress: Double

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let share = ModelRowWords.clamped(progress)
        GeometryReader { proxy in
            HG.accent
                .frame(width: proxy.size.width * share, height: 2)
                .frame(maxWidth: .infinity, alignment: .leading)
                .animation(reduceMotion ? nil : .easeOut(duration: 0.25), value: share)
        }
        .frame(height: 2)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

/// One line about what the loaded model does now, or why the previous one went out of memory.
/// The status line stays useful after unloading, but only a loaded model has an action.
struct CurrentModelLine: View {
    let line: ModelNowLine
    let inUse: Bool
    let enabled: Bool
    let unload: () -> Void

    var body: some View {
        VStack(spacing: 8) {
            ModelNowText(line: line)
            if line.isLoaded {
                Button(action: unload) {
                    Text(Copy.Models.unload)
                        .type(Sized.strong)
                        .foregroundStyle(inUse || !enabled ? HG.dim : HG.accentText)
                        .padding(.horizontal, 16)
                        .frame(minHeight: Sized.rowHeight)
                        .background(Capsule().fill(HG.accentSoft))
                        .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .disabled(inUse || !enabled)
                .accessibilityHint(inUse ? Copy.ContextUse.inUse : "")
                #if os(macOS)
                .help(inUse ? Copy.ContextUse.inUse : Copy.Models.unload)
                #endif
            }
        }
    }
}

struct ModelNowText: View {
    let line: ModelNowLine

    var body: some View {
        Group {
            if line.name.isEmpty {
                Text(line.detail).foregroundStyle(HG.muted)
            } else {
                Text(line.name).foregroundStyle(HG.ink)
                    + Text(". \(line.detail)").foregroundStyle(HG.muted)
            }
        }
        .type(Sized.row)
        .multilineTextAlignment(.center)
        .fixedSize(horizontal: false, vertical: true)
    }
}

/// One model row for both Mac and iPhone: name, `line` + `notes`, size, offers at the right,
/// and a thin accent progress line at the bottom edge while loading or downloading.
struct ModelListRow: View {
    let model: ModelInfo
    var download: ModelDownload?
    var offers: [ModelsWork.Offer] = []
    var disabledOffers: Set<ModelsWork.Offer> = []
    var subtitleOverride: String?
    var problem: String?
    var hasRule = true
    /// Among rows whose names are all strong.
    var nameType: TypeStyle?
    let onOpen: () -> Void
    let onOffer: (ModelsWork.Offer) -> Void
    var onDismissProblem: (() -> Void)?

    @Environment(\.dynamicTypeSize) private var typeSize

    #if os(macOS)
    static let minRowHeight: CGFloat = 54
    static let sizeColumnWidth: CGFloat = 58
    static let actionColumnWidth: CGFloat = 128
    #else
    static let minRowHeight: CGFloat = 62
    static let sizeColumnWidth: CGFloat = 66
    static let actionColumnWidth: CGFloat = 132
    #endif
    @ScaledMetric(relativeTo: .footnote) private var sizeWidth: CGFloat = ModelListRow.sizeColumnWidth
    @ScaledMetric(relativeTo: .footnote) private var actionWidth: CGFloat = ModelListRow.actionColumnWidth

    var body: some View {
        let subtitle = subtitleOverride ?? ModelRowWords.subtitle(for: model, download: download)
        let progress = ModelRowWords.progress(for: model, download: download)

        VStack(alignment: .leading, spacing: 0) {
            #if os(macOS)
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    openButton(subtitle: subtitle, includesSize: false)
                    ViewThatFits(in: .horizontal) {
                        HStack(alignment: .firstTextBaseline, spacing: 14) {
                            accessibilityFooterItems
                        }
                        VStack(alignment: .leading, spacing: 4) {
                            accessibilityFooterItems
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .trailing)
                    .padding(.bottom, 8)
                }
            } else {
                HStack(spacing: 14) {
                    openButton(subtitle: subtitle, includesSize: true)
                    if !offers.isEmpty {
                        HStack(spacing: 14) {
                            ForEach(offers, id: \.self) { offer in
                                offerButton(offer)
                            }
                        }
                        .frame(minWidth: actionWidth, alignment: .trailing)
                    }
                }
            }
            #else
            if offers.count == 1, !typeSize.isAccessibilitySize {
                // One row: the size goes under the name, the one thing to do stands beside them.
                HStack(spacing: 14) {
                    openButton(subtitle: [model.sizeText, subtitle].filter { !$0.isEmpty }.joined(separator: ", "),
                               includesSize: false, isBeside: true)
                    offerButton(offers[0])
                }
            } else {
            openButton(subtitle: subtitle, includesSize: !typeSize.isAccessibilitySize)
            if !offers.isEmpty || (typeSize.isAccessibilitySize && !model.sizeText.isEmpty) {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .center, spacing: 18) {
                        phoneFooterItems
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        phoneFooterItems
                    }
                }
                .frame(maxWidth: .infinity, alignment: .trailing)
                .padding(.bottom, 6)
            }
            }
            #endif
            if let problem, !problem.isEmpty {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(problem)
                        .type(Sized.note)
                        .foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if let onDismissProblem {
                        IconButton(.close, Copy.Agents.dismiss, size: Sized.iconSmall, action: onDismissProblem)
                    }
                }
                .padding(.bottom, 10)
            }
        }
        .overlay(alignment: .top) { if hasRule { Rule() } }
        .overlay(alignment: .bottom) {
            if let progress { ModelProgressLine(progress: progress) }
        }
        .accessibilityElement(children: .contain)
    }

    @ViewBuilder
    private var accessibilityFooterItems: some View {
        if !model.sizeText.isEmpty {
            Text(model.sizeText)
                .type(Sized.mono)
                .foregroundStyle(HG.dim)
                .accessibilityHidden(true)
        }
        ForEach(offers, id: \.self) { offer in
            offerButton(offer)
        }
    }

    #if !os(macOS)
    @ViewBuilder
    private var phoneFooterItems: some View {
        if typeSize.isAccessibilitySize && !model.sizeText.isEmpty {
            Text(model.sizeText)
                .type(Sized.mono)
                .foregroundStyle(HG.dim)
                .accessibilityHidden(true)
        }
        ForEach(offers, id: \.self) { offer in
            offerButton(offer)
        }
    }
    #endif

    private func openButton(subtitle: String, includesSize: Bool, isBeside: Bool = false) -> some View {
        Button(action: onOpen) {
            HStack(spacing: 14) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(model.displayName)
                        .type(nameType ?? (model.state == .loaded ? Sized.strong : Sized.row))
                        .foregroundStyle(HG.ink)
                    if !subtitle.isEmpty {
                        Text(subtitle)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                    }
                }
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                #if os(macOS)
                .padding(.vertical, 8)
                .frame(minHeight: Self.minRowHeight)
                #else
                .padding(.top, 8)
                .padding(.bottom, offers.isEmpty || isBeside ? 8 : 2)
                .frame(minHeight: offers.isEmpty || isBeside ? Self.minRowHeight : 48)
                #endif

                #if os(macOS)
                if includesSize {
                    Text(model.sizeText)
                        .type(Sized.mono)
                        .foregroundStyle(HG.dim)
                        .frame(width: sizeWidth, alignment: .trailing)
                        .fixedSize(horizontal: true, vertical: false)
                        .accessibilityHidden(true)
                }
                #else
                if includesSize && !model.sizeText.isEmpty {
                    Text(model.sizeText)
                        .type(Sized.mono)
                        .foregroundStyle(HG.dim)
                        .fixedSize(horizontal: true, vertical: false)
                        .accessibilityHidden(true)
                }
                #endif
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityValue(isBeside ? "" : model.sizeText)
    }

    private func offerButton(_ offer: ModelsWork.Offer) -> some View {
        let title = ModelRowWords.offerTitle(offer)
        #if os(macOS)
        return Button(title, ModelRowWords.offerIcon(offer)) { onOffer(offer) }
            .plainButton(HG.accentText)
            .disabled(disabledOffers.contains(offer))
            .fixedSize()
            .accessibilityLabel(Copy.Phrase.modelAction("\(title)", "\(model.displayName)"))
        #else
        return Button(title, ModelRowWords.offerIcon(offer)) { onOffer(offer) }
            .buttonStyle(.quiet(HG.accentText, .small, alignment: .trailing))
            .disabled(disabledOffers.contains(offer))
            .fixedSize()
            .accessibilityLabel(Copy.Phrase.modelAction("\(title)", "\(model.displayName)"))
        #endif
    }
}

/// Plain key-value fact rows on a model's page, working with both pointer and finger.
struct ModelFactsList: View {
    let facts: [ModelFact]
    var onReveal: (() -> Void)?

    @State private var openNote: ModelFact.Kind?

    var body: some View {
        if !facts.isEmpty {
            VStack(spacing: 0) {
                ForEach(facts) { fact in
                    ModelFactRow(
                        fact: fact,
                        showsNote: openNote == fact.kind,
                        onToggleNote: fact.note == nil ? nil : {
                            openNote = openNote == fact.kind ? nil : fact.kind
                        },
                        onReveal: fact.canReveal ? onReveal : nil
                    )
                }
                Rule()
            }
        }
    }
}

private struct ModelFactRow: View {
    let fact: ModelFact
    let showsNote: Bool
    let onToggleNote: (() -> Void)?
    let onReveal: (() -> Void)?

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let base = VStack(alignment: .leading, spacing: 4) {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 2) {
                    Text(fact.title).type(Sized.note).foregroundStyle(HG.muted)
                    valueText(alignment: .leading)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 16) {
                    Text(fact.title)
                        .type(Sized.row)
                        .foregroundStyle(HG.muted)
                        .fixedSize()
                    valueText(alignment: .trailing)
                        .frame(maxWidth: .infinity, alignment: .trailing)
                }
            }
            if showsNote, let note = fact.note {
                Text(note)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.top, 2)
            }
            if let onReveal {
                HStack {
                    if !typeSize.isAccessibilitySize { Spacer(minLength: 0) }
                    Button(Copy.Models.showInFinder, action: onReveal)
                        .plainButton(HG.accentText)
                }
            }
        }
        .padding(.vertical, 8)
        .frame(minHeight: Sized.lineHeight)
        .overlay(alignment: .top) { Rule() }

        if let onToggleNote {
            Button(action: onToggleNote) { base }
                .buttonStyle(.row)
                .helpOnMac(fact.note)
                .accessibilityElement(children: .combine)
        } else if onReveal != nil {
            base
                .accessibilityElement(children: .contain)
        } else {
            base
                .accessibilityElement(children: .combine)
        }
    }

    @ViewBuilder
    private func valueText(alignment: TextAlignment) -> some View {
        let text = Text(verbatim: fact.value)
            .type(fact.isMono ? Sized.mono : Sized.row)
            .foregroundStyle(HG.ink)
            .multilineTextAlignment(alignment)
            .fixedSize(horizontal: false, vertical: true)
        if onToggleNote == nil {
            text.textSelection(.enabled)
        } else {
            text
        }
    }
}

private extension View {
    @ViewBuilder
    func helpOnMac(_ text: String?) -> some View {
        #if os(macOS)
        if let text, !text.isEmpty {
            help(text)
        } else {
            self
        }
        #else
        self
        #endif
    }
}
