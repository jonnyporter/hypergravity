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
        if model.state == .downloading,
           let left = download?.leftLine, !left.isEmpty, !base.contains(left) {
            return "\(base), \(left)"
        }
        return base
    }

    /// `line` and `notes` on one line, keeping every helper string intact.
    static func subtitle(for model: ModelInfo, download: ModelDownload? = nil) -> String {
        let parts = [stateLine(for: model, download: download)] + model.notes.filter { !$0.isEmpty }
        return parts.filter { !$0.isEmpty }.joined(separator: ", ")
    }

    /// Helper model state line, with remaining time while its download runs.
    static func helperLine(for helper: ModelHelper, download: ModelDownload? = nil) -> String {
        let base = helper.line.isEmpty ? (download?.line ?? "") : helper.line
        if helper.state == .downloading,
           let left = download?.leftLine, !left.isEmpty, !base.contains(left) {
            return base.isEmpty ? left : "\(base), \(left)"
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
        case 2: return "\(items[0]) and \(items[1])"
        default: return items.dropLast().joined(separator: ", ") + ", and " + items[items.count - 1]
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
        changedContextHere: Bool = false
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
                    isFilled: true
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
            wherePart = Copy.Models.lookedIn("\(names[0]) and \(names[1])")
        case 3:
            wherePart = Copy.Models.lookedIn("\(names[0]), \(names[1]), and \(names[2])")
        default:
            wherePart = Copy.Models.lookedIn("\(names[0]), \(names[1]), and \(CountWords.number(names.count - 2)) more")
        }

        let leftPart = leftOut > 0 ? Copy.Models.leftOut(leftOut) : nil
        let joined = [wherePart, leftPart].compactMap { $0 }.joined(separator: " ")
        return joined.isEmpty ? nil : joined
    }
}

// MARK: - Shared views (Mac and iPhone)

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

/// One model row for both Mac and iPhone: name, `line` + `notes`, main offer before the size,
/// and a thin accent progress line at the bottom edge while loading or downloading.
struct ModelListRow: View {
    let model: ModelInfo
    var download: ModelDownload?
    var offer: ModelsWork.Offer?
    var isOfferDisabled = false
    var problem: String?
    var hasRule = true
    let onOpen: () -> Void
    let onOffer: (ModelsWork.Offer) -> Void
    var onDismissProblem: (() -> Void)?

    @Environment(\.dynamicTypeSize) private var typeSize

    #if os(macOS)
    private static let minRowHeight: CGFloat = 54
    @ScaledMetric(relativeTo: .footnote) private var sizeWidth: CGFloat = 58
    #else
    private static let minRowHeight: CGFloat = 62
    @ScaledMetric(relativeTo: .footnote) private var sizeWidth: CGFloat = 66
    #endif

    var body: some View {
        let subtitle = ModelRowWords.subtitle(for: model, download: download)
        let progress = ModelRowWords.progress(for: model, download: download)

        VStack(alignment: .leading, spacing: 0) {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    openButton(subtitle: subtitle)
                    HStack(alignment: .firstTextBaseline, spacing: 14) {
                        if let offer { offerButton(offer) }
                        if !model.sizeText.isEmpty {
                            Text(model.sizeText)
                                .type(Sized.mono)
                                .foregroundStyle(HG.dim)
                                .accessibilityHidden(true)
                        }
                    }
                    .padding(.bottom, 8)
                }
            } else {
                HStack(spacing: 14) {
                    openButton(subtitle: subtitle)
                    if let offer { offerButton(offer) }
                    Text(model.sizeText)
                        .type(Sized.mono)
                        .foregroundStyle(HG.dim)
                        .frame(width: sizeWidth, alignment: .trailing)
                        .fixedSize(horizontal: true, vertical: false)
                        .accessibilityHidden(true)
                }
            }
            if let problem, !problem.isEmpty {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(problem)
                        .type(Sized.note)
                        .foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if let onDismissProblem {
                        Button(Copy.Agents.dismiss, action: onDismissProblem)
                            .plainButton(HG.muted)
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

    private func openButton(subtitle: String) -> some View {
        Button(action: onOpen) {
            VStack(alignment: .leading, spacing: 1) {
                Text(model.displayName)
                    .type(model.state == .loaded ? Sized.strong : Sized.row)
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
            .padding(.vertical, 8)
            .frame(minHeight: Self.minRowHeight)
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityValue(model.sizeText)
    }

    private func offerButton(_ offer: ModelsWork.Offer) -> some View {
        let title = ModelRowWords.offerTitle(offer)
        return Button(title) { onOffer(offer) }
            .plainButton(HG.accentText)
            .disabled(isOfferDisabled)
            .fixedSize()
            .accessibilityLabel("\(title) \(model.displayName)")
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
