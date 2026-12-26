import Foundation
import Observation

/// State of a model folder as the helper sends it, keeping newer states such as `drive_silent`
/// alongside `ModelPlace.State`.
enum PlaceState: Equatable, Hashable, Sendable {
    case there
    case driveMissing
    case driveSilent
    case noAccess
    case other(String)

    init(rawValue: String) {
        switch rawValue {
        case "there": self = .there
        case "drive_missing": self = .driveMissing
        case "drive_silent": self = .driveSilent
        case "no_access": self = .noAccess
        default: self = .other(rawValue)
        }
    }

    init(_ state: ModelPlace.State) {
        switch state {
        case .there: self = .there
        case .driveMissing: self = .driveMissing
        case .noAccess: self = .noAccess
        }
    }

    var rawValue: String {
        switch self {
        case .there: return "there"
        case .driveMissing: return "drive_missing"
        case .driveSilent: return "drive_silent"
        case .noAccess: return "no_access"
        case let .other(raw): return raw
        }
    }

    /// True when macOS may be waiting on a Files & Folders prompt on the Mac.
    var mayNeedMacPermission: Bool {
        self == .driveSilent || self == .noAccess
    }
}

/// A model folder from `GET /api/models` with its exact wire state.
struct ListedPlace: Identifiable, Equatable, Sendable {
    let place: ModelPlace
    let state: PlaceState

    var id: String { place.id }
    var path: String { place.path }
    var name: String { place.name }
    var line: String? { place.line }

    init(place: ModelPlace, state: PlaceState? = nil) {
        self.place = place
        self.state = state ?? PlaceState(place.state)
    }

    /// The line to show when this place is not `there`.
    var problemLine: String? {
        guard state != .there else { return nil }
        if let line = place.line?.trimmingCharacters(in: .whitespacesAndNewlines), !line.isEmpty {
            return line
        }
        let fallback: String
        switch state {
        case .there: return nil
        case .driveMissing: fallback = Copy.Models.driveMissing
        case .driveSilent: fallback = Copy.Models.driveSilent
        case .noAccess: fallback = Copy.Models.noAccess
        case .other: fallback = Copy.Models.placeUnavailable
        }
        let name = place.name.trimmingCharacters(in: .whitespacesAndNewlines)
        return name.isEmpty ? fallback : "\(fallback), \(name)"
    }
}

/// What `GET /api/models` returns, including per-model thinking levels and exact place states
/// alongside `ModelsResponse`.
struct ModelsCatalog: Decodable, Equatable, Sendable {
    let response: ModelsResponse
    /// Per-model thinking levels sent by the helper. Models without an `efforts` key (older
    /// helpers) are omitted so callers can tell absent from an explicit empty list.
    let modelEfforts: [String: [ReasoningEffort]]
    /// Model folders with their exact wire state, including `drive_silent` and future states.
    let places: [ListedPlace]

    private struct KindlyEffortWord: Decodable {
        let value: String?

        init(from decoder: Decoder) throws {
            value = try? String(from: decoder)
        }
    }

    private struct RawModel: Decodable {
        let id: String
        let efforts: [ReasoningEffort]?

        enum CodingKeys: String, CodingKey { case id, efforts }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            if let list: [KindlyEffortWord] = c.kindly(.efforts) {
                efforts = ReasoningEffort.unique(list.compactMap(\.value))
            } else {
                efforts = nil
            }
        }
    }

    private struct RawPlace: Decodable {
        let place: ModelPlace
        let rawState: String?

        enum CodingKeys: String, CodingKey { case state }

        init(from decoder: Decoder) throws {
            place = try ModelPlace(from: decoder)
            let c = try decoder.container(keyedBy: CodingKeys.self)
            rawState = c.kindly(.state)
        }

        var listed: ListedPlace {
            ListedPlace(place: place, state: rawState.map(PlaceState.init(rawValue:)))
        }
    }

    private enum CodingKeys: String, CodingKey {
        case models, places
    }

    init(
        response: ModelsResponse,
        modelEfforts: [String: [ReasoningEffort]] = [:],
        places: [ListedPlace]? = nil
    ) {
        self.response = response
        self.modelEfforts = modelEfforts
        self.places = places ?? response.places.map { ListedPlace(place: $0) }
    }

    init(from decoder: Decoder) throws {
        response = try ModelsResponse(from: decoder)
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawModels: [RawModel] = c.kindly(all: .models)
        var effortsByID: [String: [ReasoningEffort]] = [:]
        for item in rawModels {
            if let efforts = item.efforts {
                effortsByID[item.id] = efforts
            }
        }
        modelEfforts = effortsByID
        let rawPlaces: [RawPlace] = c.kindly(all: .places)
        places = rawPlaces.map(\.listed)
    }
}

extension APIClient {
    func fetchModelsCatalog(again: Bool = false) async throws -> ModelsCatalog {
        let query = again ? [URLQueryItem(name: "again", value: "1")] : []
        return try await send(method: "GET", path: "/api/models", queryItems: query, timeout: 20)
    }
}

/// Everything about models on this Mac, shared across all model screens of the app.
@MainActor @Observable
final class ModelsWork {
    /// What a row or its helper model offers to do. The first entry is the main action.
    enum Offer: Equatable, Hashable, Sendable {
        case load(modelID: String, contextLength: Int = 0)
        case unload(modelID: String)
        case cancelLoad(modelID: String)
        case pauseDownload(id: String, rowID: String)
        case resumeDownload(id: String, rowID: String)
        case cancelDownload(id: String, rowID: String)
        case downloadRest(modelID: String, repo: String)
        case openAccessSetting(modelID: String)
        case getHelper(modelID: String)

        var rowID: String {
            switch self {
            case let .load(modelID, _),
                 let .unload(modelID),
                 let .cancelLoad(modelID),
                 let .downloadRest(modelID, _),
                 let .openAccessSetting(modelID),
                 let .getHelper(modelID):
                return modelID
            case let .pauseDownload(_, rowID),
                 let .resumeDownload(_, rowID),
                 let .cancelDownload(_, rowID):
                return rowID
            }
        }
    }

    /// How long `search(_:)` waits after the last letter before asking the helper.
    nonisolated static let searchDelay = Duration.milliseconds(400)
    /// How often downloads are polled while a screen that shows them is open.
    nonisolated static let pollInterval = Duration.seconds(1)
    /// How often the list is checked again while the helper scans folders in the background.
    nonisolated static let lookInterval = Duration.milliseconds(500)

    private(set) var downloads: [ModelDownload] = []
    private(set) var places: [ModelPlace] = []
    private(set) var listedPlaces: [ListedPlace] = []
    private(set) var modelEfforts: [String: [ReasoningEffort]] = [:]
    private(set) var engines: [String: EngineStatus] = [:]
    private(set) var isLooking = false
    private(set) var hasLoaded = false

    private(set) var suggested: [ModelOffer] = []
    private(set) var suggestedLine: String?
    private(set) var hasLoadedSuggested = false
    private(set) var isLoadingSuggested = false
    private(set) var onOffer: [ModelOffer] = []
    private(set) var onOfferLine: String?
    private(set) var query = ""
    private(set) var isSearching = false

    private(set) var settings: ModelSettings?
    /// What the loaded or loading model does at this moment, from `/api/status`.
    private(set) var now: ModelNow?
    /// The model that was loaded before, and why it was unloaded.
    private(set) var lastModel: LastModel?
    /// Open Trash confirmation question, held until the person answers.
    private(set) var question: TrashQuestion?

    /// Rows currently running an action. Nothing on a busy row can be started twice.
    private(set) var busy: Set<String> = []
    /// Model currently being loaded through `do(.load)`, if any.
    private(set) var loadingModelID: String?
    /// True while a load-cancel request is in flight.
    private(set) var isCancellingLoad = false
    /// One-line error belonging to no single row.
    var problem: String?
    /// One-line errors per row.
    private(set) var rowProblems: [String: String] = [:]
    /// One-line errors per offer repo when starting a download fails.
    private(set) var offerProblems: [String: String] = [:]
    /// Offer keys currently starting a download, so "Get" cannot be triggered twice.
    private(set) var startingOffers: Set<String> = []
    /// Downloads that finished and are waiting for the next model list refresh to deliver their model.
    private(set) var pendingArrivals: Set<String> = []

    /// Called when the person activates `.openAccessSetting` on a `no_access` row.
    @ObservationIgnored var onOpenAccessSetting: (() -> Void)?

    private struct ActiveLoad {
        let id: UUID
        let modelID: String
    }

    private struct ActiveCancelLoad {
        let id: UUID
        let loadID: UUID?
        let task: Task<Bool, Never>
    }

    private var rawModels: [ModelInfo] = []
    private(set) var cancelledDownloadIDs: Set<String> = []
    private var listClock: UInt64 = 0
    private var nowClock: UInt64 = 0
    private var liveLoading: LoadingModel?
    private var liveLoadingClock: UInt64 = 0
    private var statusSaysNothingLoaded = false

    @ObservationIgnored private let helper: any ModelsHelper
    @ObservationIgnored private let searchDelay: Duration
    @ObservationIgnored private let pollInterval: Duration
    @ObservationIgnored private let lookInterval: Duration

    @ObservationIgnored private var completedDownloadIDs: Set<String> = []
    @ObservationIgnored private var activeLoad: ActiveLoad?
    @ObservationIgnored private var cancelledLoads: Set<UUID> = []
    @ObservationIgnored private var activeCancelLoad: ActiveCancelLoad?
    @ObservationIgnored private var busyPlaces: Set<String> = []
    @ObservationIgnored private var isChangingSettings = false
    @ObservationIgnored private var lastSuggestedFailed = false
    @ObservationIgnored private var lastSearchFailed = false

    @ObservationIgnored private var hasLoadedDownloads = false
    @ObservationIgnored private var watchers = 0
    @ObservationIgnored private var pollTask: Task<Void, Never>?
    @ObservationIgnored private var pollGeneration: UInt64 = 0
    @ObservationIgnored private var lookingTask: Task<Void, Never>?
    @ObservationIgnored private var lookingGeneration: UInt64 = 0
    @ObservationIgnored private var searchTask: Task<Void, Never>?
    @ObservationIgnored private var searchGeneration: UInt64 = 0
    @ObservationIgnored private var suggestedTask: Task<Void, Never>?
    @ObservationIgnored private var suggestedGeneration: UInt64 = 0
    @ObservationIgnored private var refreshTask: Task<Void, Never>?
    @ObservationIgnored private var needsAnotherRefresh = false
    @ObservationIgnored private var modelsGeneration: UInt64 = 0
    @ObservationIgnored private var downloadsGeneration: UInt64 = 0
    @ObservationIgnored private var settingsGeneration: UInt64 = 0

    init(
        _ helper: any ModelsHelper,
        searchDelay: Duration = ModelsWork.searchDelay,
        pollInterval: Duration = ModelsWork.pollInterval,
        lookInterval: Duration = ModelsWork.lookInterval
    ) {
        self.helper = helper
        self.searchDelay = searchDelay
        self.pollInterval = pollInterval
        self.lookInterval = lookInterval
    }

    deinit {
        pollTask?.cancel()
        lookingTask?.cancel()
        searchTask?.cancel()
        suggestedTask?.cancel()
        refreshTask?.cancel()
    }

    /// True when the helper runs models on this Mac itself, false for older or LM Studio only helpers.
    var supportsLocalModels: Bool { !engines.isEmpty }

    /// True only when the helper runs models with LM Studio.
    var usesLMStudio: Bool {
        ModelListNotice.usesLMStudio(
            engines: engines,
            runWith: settings?.runWith,
            hasLoadedModels: hasLoaded
        )
    }

    var hasUnfinishedDownloads: Bool {
        if downloads.contains(where: { !$0.state.isFinished }) { return true }
        return rawModels.contains { model in
            if model.state == .downloading, let id = downloadID(for: model), !cancelledDownloadIDs.contains(id) {
                return download(id: id) == nil
            }
            if model.helper?.state == .downloading, let id = model.helper?.downloadID, !cancelledDownloadIDs.contains(id) {
                return download(id: id) == nil
            }
            return false
        }
    }

    func isBusy(_ rowID: String) -> Bool { busy.contains(rowID) }
    func isBusy(_ model: ModelInfo) -> Bool { busy.contains(model.id) }

    /// True while any model is going into memory, whether started here or on another device.
    var isAnyModelLoading: Bool {
        loadingModelID != nil
            || liveLoading != nil
            || now?.state == .loading
            || rows.contains { $0.state == .loading }
    }

    /// Whether an offer can run right now. Cancelling a load stays enabled while the load runs.
    func canRun(_ offer: Offer) -> Bool {
        switch offer {
        case .cancelLoad:
            return !isCancellingLoad
        case .load:
            return !isAnyModelLoading && !busy.contains(offer.rowID)
        default:
            return !busy.contains(offer.rowID)
        }
    }

    func problem(for rowID: String) -> String? { rowProblems[rowID] }
    func problem(for model: ModelInfo) -> String? { rowProblems[model.id] }
    func problem(forOffer repo: String, variant: String? = nil) -> String? {
        offerProblems[Self.offerKey(repo: repo, variant: variant)]
    }

    func dismissProblem() { problem = nil }
    func dismissProblem(for rowID: String) { rowProblems[rowID] = nil }
    func dismissOfferProblem(for repo: String, variant: String? = nil) {
        offerProblems[Self.offerKey(repo: repo, variant: variant)] = nil
    }

    nonisolated static func offerKey(repo: String, variant: String?) -> String {
        "\(repo)::\(variant ?? "")"
    }

    /// True when the helper returned an empty list with a connectivity or site-trouble notice
    /// rather than a valid zero-result answer such as "No models found" or "too large".
    nonisolated static func isRetryableOfferLine(_ line: String?) -> Bool {
        guard let raw = line?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return false
        }
        let normalized = raw.lowercased().replacingOccurrences(of: "\u{2019}", with: "'")
        if normalized.hasPrefix("no models found")
            || normalized.hasPrefix("all models for")
            || normalized.hasPrefix("not enough memory") {
            return false
        }
        return normalized.contains("can't reach")
            || normalized.contains("internet connection")
            || normalized.contains("offline")
            || normalized.contains("isn't responding")
            || normalized.contains("not responding")
            || normalized.contains("try again")
            || normalized.contains("timed out")
    }

    /// True when Get a model has no offers because of an error or a connectivity or site-trouble
    /// notice, so coming back to it should try again by itself.
    var needsOffersRetry: Bool {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty {
            guard !isLoadingSuggested else { return false }
            return lastSuggestedFailed
                || !hasLoadedSuggested
                || (onOffer.isEmpty && Self.isRetryableOfferLine(onOfferLine))
        }
        guard !isSearching else { return false }
        return lastSearchFailed || (onOffer.isEmpty && Self.isRetryableOfferLine(onOfferLine))
    }

    func download(id: String) -> ModelDownload? {
        downloads.first { $0.id == id }
    }

    func download(for model: ModelInfo) -> ModelDownload? {
        guard let id = downloadID(for: model) else { return nil }
        return download(id: id)
    }

    func helperDownload(for model: ModelInfo) -> ModelDownload? {
        guard let id = model.helper?.downloadID else { return nil }
        return download(id: id)
    }

    // MARK: - List and order

    /// Models in the order a person looks for them: loaded and loading first, then downloads,
    /// then ready by name, then unavailable now, then too large and unsupported last.
    var rows: [ModelInfo] {
        let downloadsByID = Dictionary(downloads.map { ($0.id, $0) }, uniquingKeysWith: { _, latest in latest })
        let helperDownloadsByModel = Dictionary(
            downloads.compactMap { dl in dl.helperOf.map { ($0, dl) } },
            uniquingKeysWith: { _, latest in latest }
        )
        let modelIDs = Set(rawModels.map(\.id))
        var representedDownloads: Set<String> = []
        var combined: [ModelInfo] = []
        combined.reserveCapacity(rawModels.count + downloads.count)

        for var model in rawModels {
            if let helperDownload = helperDownloadsByModel[model.id] {
                apply(helperDownload: helperDownload, to: &model)
                representedDownloads.insert(helperDownload.id)
            } else if let helperDownloadID = model.helper?.downloadID, cancelledDownloadIDs.contains(helperDownloadID) {
                model.helper = ModelHelper(
                    state: .missing,
                    used: false,
                    sizeBytes: model.helper?.sizeBytes ?? 0,
                    line: model.helper?.line ?? "",
                    downloadID: nil
                )
            }

            if model.state == .downloading {
                let id = downloadID(for: model)
                if let id, cancelledDownloadIDs.contains(id) { continue }
                if let id, let dl = downloadsByID[id] {
                    representedDownloads.insert(dl.id)
                    if dl.state == .cancelled { continue }
                    if dl.state == .done, let arrivedID = dl.modelID, modelIDs.contains(arrivedID) { continue }
                    apply(download: dl, to: &model)
                }
            } else if model.state == .incomplete,
                      let dl = matchingDownload(for: model, excluded: representedDownloads) {
                representedDownloads.insert(dl.id)
                model.state = .downloading
                apply(download: dl, to: &model)
            } else {
                for dl in downloads where dl.helperOf == nil && dl.modelID == model.id {
                    representedDownloads.insert(dl.id)
                }
            }

            if nowClock > listClock {
                if let now {
                    if now.modelID == model.id {
                        apply(now: now, to: &model)
                    } else if model.state == .loaded || model.state == .loading {
                        demoteToReady(&model)
                    }
                } else if statusSaysNothingLoaded, model.state == .loaded || model.state == .loading {
                    demoteToReady(&model)
                }
            }

            if let liveLoading, liveLoadingClock > listClock, liveLoadingClock >= nowClock {
                if liveLoading.modelID == model.id {
                    model.state = .loading
                    model.loaded = false
                    model.progress = liveLoading.progress
                    model.line = Copy.Models.loading(percent: ModelRowWords.percent(liveLoading.progress))
                } else if model.state == .loading {
                    demoteToReady(&model)
                }
            }

            combined.append(model)
        }

        for dl in downloads where dl.helperOf == nil && !dl.state.isFinished && !representedDownloads.contains(dl.id) {
            if let arrivedID = dl.modelID, modelIDs.contains(arrivedID) { continue }
            combined.append(Self.row(for: dl))
        }

        return combined.sorted(by: Self.comesBefore)
    }

    private func matchingDownload(for incomplete: ModelInfo, excluded: Set<String>) -> ModelDownload? {
        downloads.first { dl in
            guard dl.helperOf == nil, !dl.state.isFinished, !excluded.contains(dl.id) else { return false }
            if let repo = incomplete.repo, !repo.isEmpty, dl.repo == repo { return true }
            if let folder = incomplete.folder, !folder.isEmpty, dl.folder == folder { return true }
            return false
        }
    }

    private func apply(download: ModelDownload, to model: inout ModelInfo) {
        model.downloadID = download.id
        model.line = download.line
        model.progress = download.progress
        if download.totalBytes > 0 { model.sizeBytes = download.totalBytes }
    }

    private func apply(helperDownload: ModelDownload, to model: inout ModelInfo) {
        if helperDownload.state == .cancelled {
            if model.helper?.downloadID == helperDownload.id {
                model.helper = ModelHelper(
                    state: .missing,
                    used: false,
                    sizeBytes: model.helper?.sizeBytes ?? helperDownload.totalBytes,
                    line: model.helper?.line ?? "",
                    downloadID: nil
                )
            }
            return
        }
        if !helperDownload.state.isFinished {
            model.helper = ModelHelper(
                state: .downloading,
                used: false,
                sizeBytes: helperDownload.totalBytes > 0 ? helperDownload.totalBytes : (model.helper?.sizeBytes ?? 0),
                line: helperDownload.line,
                downloadID: helperDownload.id
            )
        }
    }

    private func apply(now: ModelNow, to model: inout ModelInfo) {
        switch now.state {
        case .loading:
            model.state = .loading
            model.loaded = false
            model.progress = now.progress
            if let line = now.line { model.line = line }
        case .loaded:
            model.state = .loaded
            model.loaded = true
            model.progress = nil
            if let line = now.line { model.line = line }
            if let memory = now.memoryBytes { model.memoryBytes = memory }
            if let length = now.contextLength { model.contextLength = length }
        }
    }

    private func demoteToReady(_ model: inout ModelInfo) {
        model.state = model.fitsInMemory ? .ready : .tooLarge
        model.loaded = false
        model.progress = nil
        model.line = nil
    }

    private static func row(for download: ModelDownload) -> ModelInfo {
        let publisher = download.repo.split(separator: "/").first.map(String.init)
        return ModelInfo(
            id: "download:\(download.id)",
            displayName: download.displayName,
            sizeBytes: download.totalBytes,
            state: .downloading,
            line: download.line,
            progress: download.progress,
            folder: download.folder,
            publisher: publisher,
            repo: download.repo,
            downloadID: download.id
        )
    }

    private static func comesBefore(_ lhs: ModelInfo, _ rhs: ModelInfo) -> Bool {
        let leftRank = rank(lhs.state)
        let rightRank = rank(rhs.state)
        if leftRank != rightRank { return leftRank < rightRank }
        let nameOrder = lhs.displayName.localizedCaseInsensitiveCompare(rhs.displayName)
        if nameOrder != .orderedSame { return nameOrder == .orderedAscending }
        return lhs.id < rhs.id
    }

    private static func rank(_ state: ModelState) -> Int {
        switch state {
        case .loaded: return 0
        case .loading: return 1
        case .downloading: return 2
        case .ready: return 3
        case .driveMissing, .noAccess, .incomplete: return 4
        case .tooLarge: return 5
        case .unsupported: return 6
        }
    }

    // MARK: - Offers

    /// What a row offers in its current state, matching the "States" table of the contract.
    func offers(for model: ModelInfo) -> [Offer] {
        switch model.state {
        case .loaded:
            return [.unload(modelID: model.id)]
        case .loading:
            return [.cancelLoad(modelID: model.id)]
        case .ready:
            return [.load(modelID: model.id)]
        case .downloading:
            guard let id = downloadID(for: model) else { return [] }
            return downloadOffers(id: id, rowID: model.id, fallbackLine: model.line)
        case .incomplete:
            guard let repo = model.repo, !repo.isEmpty else { return [] }
            return [.downloadRest(modelID: model.id, repo: repo)]
        case .noAccess:
            return [.openAccessSetting(modelID: model.id)]
        case .tooLarge, .driveMissing, .unsupported:
            return []
        }
    }

    /// What a model's helper offers, matching the "Helper models" table of the contract.
    func helperOffer(for model: ModelInfo) -> [Offer] {
        guard let helper = model.helper else { return [] }
        switch helper.state {
        case .there, .builtIn:
            return []
        case .missing:
            return [.getHelper(modelID: model.id)]
        case .downloading:
            guard let id = helper.downloadID, !id.isEmpty else { return [] }
            return downloadOffers(id: id, rowID: model.id, fallbackLine: helper.line)
        }
    }

    private func downloadOffers(id: String, rowID: String, fallbackLine: String?) -> [Offer] {
        let shouldResume: Bool
        if let dl = download(id: id) {
            if dl.state.isFinished { return [] }
            shouldResume = dl.state.canResume
        } else if let line = fallbackLine {
            shouldResume = line.localizedCaseInsensitiveContains("paused")
                || line.localizedCaseInsensitiveContains("failed")
        } else {
            shouldResume = false
        }
        let primary: Offer = shouldResume
            ? .resumeDownload(id: id, rowID: rowID)
            : .pauseDownload(id: id, rowID: rowID)
        return [primary, .cancelDownload(id: id, rowID: rowID)]
    }

    private func downloadID(for model: ModelInfo) -> String? {
        if let id = model.downloadID, !id.isEmpty { return id }
        if model.id.hasPrefix("download:") {
            let suffix = String(model.id.dropFirst("download:".count))
            return suffix.isEmpty ? nil : suffix
        }
        return nil
    }

    // MARK: - Running offers

    /// Runs an offer from `offers(for:)` or `helperOffer(for:)`.
    func `do`(_ offer: Offer) async {
        switch offer {
        case let .openAccessSetting(modelID):
            rowProblems[modelID] = nil
            onOpenAccessSetting?()

        case let .cancelLoad(modelID):
            _ = await cancelLoad(for: modelID)

        case let .load(modelID, contextLength):
            guard activeLoad == nil else { return }
            let loadID = UUID()
            let raw = rawModels.first { $0.id == modelID }
            let loadedContext = (now?.modelID == modelID ? now?.contextLength : nil) ?? raw?.contextLength
            let shouldUnloadFirst = isModelLoadedWithoutLiveLoading(modelID)
                && ContextChooserModel.shouldUnloadBeforeReload(
                    chosen: contextLength,
                    loaded: loadedContext,
                    most: raw?.contextMax
                )
            await runOnRow(modelID) {
                activeLoad = ActiveLoad(id: loadID, modelID: modelID)
                loadingModelID = modelID
                if liveLoading?.modelID != modelID {
                    take(loading: LoadingModel(modelID: modelID, contextLength: contextLength, progress: 0))
                }
                defer {
                    if activeLoad?.id == loadID {
                        activeLoad = nil
                        loadingModelID = nil
                        if liveLoading?.modelID == modelID { liveLoading = nil }
                    }
                    cancelledLoads.remove(loadID)
                }
                do {
                    if shouldUnloadFirst {
                        _ = try await helper.unloadModels()
                    }
                    let response = try await helper.loadModel(modelID: modelID, contextLength: contextLength)
                    if now?.modelID != modelID || now?.state != .loaded
                        || (response.contextLength != nil && now?.contextLength != response.contextLength) {
                        now = nil
                    }
                    if lastModel?.modelID == modelID {
                        lastModel = nil
                    }
                    await refreshModels(again: false)
                } catch {
                    var wasCancelled = cancelledLoads.remove(loadID) != nil
                    if !wasCancelled, let pending = activeCancelLoad, pending.loadID == loadID {
                        wasCancelled = await pending.task.value
                        cancelledLoads.remove(loadID)
                    }
                    if (now?.state == .loading || shouldUnloadFirst) && now?.modelID == modelID {
                        now = nil
                    }
                    if wasCancelled {
                        await refreshModels(again: false)
                        return
                    }
                    if shouldUnloadFirst || rawModels.contains(where: { $0.id == modelID && $0.state == .loading }) {
                        scheduleRefresh()
                    }
                    throw error
                }
            }

        case let .unload(modelID):
            await runOnRow(modelID) {
                _ = try await helper.unloadModels()
                if now?.modelID == modelID || now?.state == .loaded { now = nil }
                await refreshModels(again: false)
            }

        case let .pauseDownload(id, rowID):
            await runOnRow(rowID) {
                let updated = try await helper.changeDownload(id: id, action: .pause)
                applyDownloadUpdate(updated, refreshOnFinish: true)
            }

        case let .resumeDownload(id, rowID):
            await runOnRow(rowID) {
                let updated = try await helper.changeDownload(id: id, action: .resume)
                applyDownloadUpdate(updated, refreshOnFinish: true)
            }

        case let .cancelDownload(id, rowID):
            await runOnRow(rowID) {
                do {
                    let updated = try await helper.changeDownload(id: id, action: .cancel)
                    applyDownloadUpdate(updated, refreshOnFinish: false)
                    await refreshModels(again: false)
                } catch {
                    await refreshDownloads()
                    throw error
                }
            }

        case let .downloadRest(modelID, repo):
            await runOnRow(modelID) {
                let started = try await helper.startDownload(repo: repo, variant: nil)
                applyDownloadUpdate(started, refreshOnFinish: true)
            }

        case let .getHelper(modelID):
            await runOnRow(modelID) {
                let started = try await helper.downloadHelper(modelID: modelID)
                applyDownloadUpdate(started, refreshOnFinish: true)
            }
        }
    }

    /// Cancels an active load and reports whether the helper confirmed that loading stopped.
    @discardableResult
    func cancelLoad(for modelID: String) async -> Bool {
        guard activeCancelLoad == nil else { return false }
        isCancellingLoad = true
        let addedBusy = busy.insert(modelID).inserted
        defer {
            isCancellingLoad = false
            if addedBusy { busy.remove(modelID) }
        }
        rowProblems[modelID] = nil
        let cancelID = UUID()
        let targetLoadID = activeLoad?.modelID == modelID ? activeLoad?.id : nil
        let helper = self.helper
        let cancelTask = Task<Bool, Never> { [weak self] in
            do {
                let stopped = try await helper.cancelModelLoad()
                guard let self else { return stopped }
                if stopped, let targetLoadID, self.activeLoad?.id == targetLoadID {
                    self.cancelledLoads.insert(targetLoadID)
                    self.activeLoad = nil
                    self.loadingModelID = nil
                }
                return stopped
            } catch {
                if let self, !error.isCancellation {
                    self.rowProblems[modelID] = Self.errorLine(error)
                }
                return false
            }
        }
        activeCancelLoad = ActiveCancelLoad(id: cancelID, loadID: targetLoadID, task: cancelTask)
        let stopped = await cancelTask.value
        if activeCancelLoad?.id == cancelID {
            activeCancelLoad = nil
        }
        if stopped {
            if now?.state == .loading && now?.modelID == modelID { now = nil }
            if liveLoading?.modelID == modelID { liveLoading = nil }
            await refreshModels(again: false)
        }
        return stopped
    }

    private func isModelLoadedWithoutLiveLoading(_ modelID: String) -> Bool {
        if nowClock > listClock {
            if let now { return now.modelID == modelID && now.state == .loaded }
            if statusSaysNothingLoaded { return false }
        }
        return rawModels.first { $0.id == modelID }?.state == .loaded
    }

    private func runOnRow(_ rowID: String, _ work: () async throws -> Void) async {
        guard busy.insert(rowID).inserted else { return }
        defer { busy.remove(rowID) }
        rowProblems[rowID] = nil
        do {
            try await work()
        } catch {
            guard !error.isCancellation else { return }
            rowProblems[rowID] = Self.errorLine(error)
        }
    }

    // MARK: - Refreshing and status

    /// Reads the list of models, places, engines and downloads from the helper.
    func refresh(again: Bool = false) async {
        modelsGeneration &+= 1
        let generation = modelsGeneration
        do {
            let catalog = try await fetchCatalog(again: again)
            if modelsGeneration == generation {
                applyCatalog(catalog)
                problem = nil
            }
            await refreshDownloads()
        } catch {
            guard !error.isCancellation else { return }
            if modelsGeneration == generation {
                problem = Self.errorLine(error)
            }
        }
    }

    /// Takes a model list already fetched elsewhere, keeping places, engines and rows in sync.
    func take(_ response: ModelsResponse) {
        modelsGeneration &+= 1
        applyModelList(response)
    }

    /// Takes a model catalog already fetched elsewhere, keeping efforts and exact place states in sync.
    func take(_ catalog: ModelsCatalog) {
        modelsGeneration &+= 1
        applyCatalog(catalog)
    }

    /// Monotonic counter bumped on settings writes so background reads can discard stale values.
    var settingsVersion: UInt64 { settingsGeneration }

    /// Takes model settings already fetched elsewhere if no newer write happened meanwhile.
    func take(_ settings: ModelSettings, ifVersion version: UInt64? = nil) {
        if let version, settingsGeneration != version { return }
        settingsGeneration &+= 1
        self.settings = settings
    }

    /// Takes live loading progress from `/api/models/loading` while a model goes into memory.
    func take(loading: LoadingModel?) {
        if let loading {
            liveLoading = loading
            liveLoadingClock = max(liveLoadingClock, max(listClock, nowClock)) + 1
        } else if activeLoad == nil {
            liveLoading = nil
        }
    }

    /// Clears cached loaded status immediately after an unload initiated outside `do(.unload)`.
    func clearNow() {
        now = nil
        if activeLoad == nil {
            liveLoading = nil
            statusSaysNothingLoaded = true
            nowClock = max(nowClock, max(listClock, liveLoadingClock)) + 1
        }
    }

    /// The loaded conversation length reported for `modelID`, when known.
    func currentLoadedContext(for modelID: String) -> Int? {
        if now?.modelID == modelID, let length = now?.contextLength, length > 0 { return length }
        if let row = rows.first(where: { $0.id == modelID }), let length = row.contextLength, length > 0 { return length }
        return nil
    }

    /// Takes what `/api/status` says about the currently loaded or loading model.
    func take(_ status: ServerStatus?) {
        let previousNow = now
        let nextNow = status?.model
        let nextLast = status?.lastModel
        if now != nextNow { now = nextNow }
        if lastModel != nextLast { lastModel = nextLast }
        if nextNow?.state != .loading && activeLoad == nil {
            liveLoading = nil
        }

        guard let status else {
            statusSaysNothingLoaded = false
            return
        }

        if activeLoad != nil && nextNow?.state != .loading {
            nowClock = max(nowClock, listClock) + 1
            if liveLoading != nil {
                liveLoadingClock = max(liveLoadingClock, nowClock + 1)
            }
        } else {
            nowClock = max(nowClock, max(listClock, liveLoadingClock)) + 1
        }
        let reportsEmpty = nextNow == nil
            && status.loadedModels.isEmpty
            && (supportsLocalModels || nextLast != nil || previousNow != nil)
        statusSaysNothingLoaded = reportsEmpty

        guard hasLoaded else { return }
        let nowChanged = previousNow?.modelID != nextNow?.modelID || previousNow?.state != nextNow?.state
        let staleLoadedInList = reportsEmpty
            && rawModels.contains(where: { $0.state == .loaded || $0.state == .loading })
        if nowChanged || staleLoadedInList {
            scheduleRefresh()
        }
    }

    private func fetchCatalog(again: Bool) async throws -> ModelsCatalog {
        if let api = helper as? APIClient {
            return try await api.fetchModelsCatalog(again: again)
        }
        return ModelsCatalog(response: try await helper.fetchModelList(again: again))
    }

    @discardableResult
    private func refreshModels(again: Bool) async -> Bool {
        modelsGeneration &+= 1
        let generation = modelsGeneration
        let arrivalsBefore = pendingArrivals
        do {
            let catalog = try await fetchCatalog(again: again)
            guard modelsGeneration == generation else { return true }
            applyCatalog(catalog, resolvedArrivals: arrivalsBefore)
            return true
        } catch {
            guard !error.isCancellation else { return false }
            if modelsGeneration == generation {
                problem = Self.errorLine(error)
            }
            return false
        }
    }

    private func applyCatalog(_ catalog: ModelsCatalog, resolvedArrivals: Set<String> = []) {
        modelEfforts = catalog.modelEfforts
        listedPlaces = catalog.places
        applyModelList(catalog.response, syncPlaces: false, resolvedArrivals: resolvedArrivals)
    }

    private func applyModelList(
        _ response: ModelsResponse,
        syncPlaces: Bool = true,
        resolvedArrivals: Set<String> = []
    ) {
        rawModels = response.models
        places = response.places
        if syncPlaces {
            modelEfforts = [:]
            listedPlaces = response.places.map { ListedPlace(place: $0) }
        }
        engines = response.engines
        isLooking = response.looking
        hasLoaded = true
        listClock = max(listClock, max(nowClock, liveLoadingClock)) + 1
        statusSaysNothingLoaded = false
        if let active = activeLoad {
            if let listed = response.models.first(where: { $0.id == active.modelID }), listed.state == .loading {
                if let progress = listed.progress, progress > (liveLoading?.progress ?? -1) {
                    liveLoading = LoadingModel(modelID: active.modelID, progress: progress)
                }
            } else if liveLoading?.modelID == active.modelID {
                // Keep the optimistic loading row visible while a stale list arrives before the helper publishes the load.
                liveLoadingClock = listClock + 1
            }
        } else if !response.models.contains(where: { $0.state == .loading }) {
            liveLoading = nil
        }
        let listedDownloadIDs = Set(
            response.models.compactMap(downloadID(for:)) + response.models.compactMap { $0.helper?.downloadID }
        )
        cancelledDownloadIDs = cancelledDownloadIDs.intersection(listedDownloadIDs)
        if !pendingArrivals.isEmpty {
            let listedModelIDs = Set(response.models.map(\.id))
            pendingArrivals.subtract(resolvedArrivals)
            pendingArrivals = pendingArrivals.filter { id in
                guard let arrived = download(id: id)?.modelID else { return refreshTask != nil }
                return !listedModelIDs.contains(arrived) && refreshTask != nil
            }
        }
        updateLooking()
        updatePolling()
    }

    private func updateLooking() {
        guard isLooking else {
            lookingGeneration &+= 1
            lookingTask?.cancel()
            lookingTask = nil
            return
        }
        guard lookingTask == nil else { return }
        lookingGeneration &+= 1
        let generation = lookingGeneration
        lookingTask = Task { [weak self, lookInterval] in
            while !Task.isCancelled {
                try? await Task.sleep(for: lookInterval)
                guard !Task.isCancelled, let self, self.lookingGeneration == generation,
                      self.isLooking else { break }
                let succeeded = await self.refreshModels(again: false)
                if !succeeded { break }
            }
            if self?.lookingGeneration == generation {
                self?.lookingTask = nil
            }
        }
    }

    private func scheduleRefresh() {
        if refreshTask != nil {
            needsAnotherRefresh = true
            return
        }
        refreshTask = Task { [weak self] in
            while let self, !Task.isCancelled {
                self.needsAnotherRefresh = false
                await self.refreshModels(again: false)
                if !self.needsAnotherRefresh { break }
            }
            self?.refreshTask = nil
        }
    }

    // MARK: - Trash

    /// First step of moving a model to the Trash. Keeps the helper's question in `question`
    /// until the person confirms or cancels.
    func trash(_ modelID: String) async {
        await runOnRow(modelID) {
            switch try await helper.trashModel(modelID: modelID, confirmed: false) {
            case .inTrash:
                if question?.modelID == modelID { question = nil }
                await refreshModels(again: false)
            case let .asks(text, apps):
                question = TrashQuestion(modelID: modelID, question: text, apps: apps)
            }
        }
    }

    func confirmTrash() async {
        guard let pending = question else { return }
        guard busy.insert(pending.modelID).inserted else { return }
        defer { busy.remove(pending.modelID) }
        question = nil
        rowProblems[pending.modelID] = nil
        do {
            switch try await helper.trashModel(modelID: pending.modelID, confirmed: true) {
            case .inTrash:
                await refreshModels(again: false)
            case let .asks(text, apps):
                question = TrashQuestion(modelID: pending.modelID, question: text, apps: apps)
            }
        } catch {
            guard !error.isCancellation else { return }
            rowProblems[pending.modelID] = Self.errorLine(error)
        }
    }

    func cancelTrash() {
        question = nil
    }

    func reveal(_ modelID: String) async {
        await runOnRow(modelID) {
            try await helper.revealModel(modelID: modelID)
        }
    }

    // MARK: - Search and suggestions

    func loadSuggested() async {
        let task = startSuggestedLoad()
        await task.value
    }

    @discardableResult
    private func startSuggestedLoad() -> Task<Void, Never> {
        suggestedGeneration &+= 1
        let generation = suggestedGeneration
        suggestedTask?.cancel()
        isLoadingSuggested = true
        let task = Task { [weak self] in
            guard let self else { return }
            defer {
                if self.suggestedGeneration == generation {
                    self.isLoadingSuggested = false
                    self.suggestedTask = nil
                }
            }
            do {
                let response = try await self.helper.fetchSuggestedModels()
                guard !Task.isCancelled, self.suggestedGeneration == generation else { return }
                self.suggested = response.models
                self.suggestedLine = response.line
                self.hasLoadedSuggested = true
                self.lastSuggestedFailed = false
                if self.query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    self.onOffer = response.models
                    self.onOfferLine = response.line
                }
            } catch {
                guard !error.isCancellation, self.suggestedGeneration == generation else { return }
                if Self.isUnsupportedRoute(error), !self.supportsLocalModels { return }
                let message = Self.errorLine(error)
                if self.suggested.isEmpty {
                    self.suggestedLine = message
                    self.lastSuggestedFailed = true
                    if self.query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        self.onOffer = []
                        self.onOfferLine = message
                    }
                }
            }
        }
        suggestedTask = task
        return task
    }

    /// Opens or returns to Get a model: refreshes suggestions when empty, or retries a failed or
    /// offline search without dropping results that already loaded.
    func openOffers() {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty {
            searchGeneration &+= 1
            searchTask?.cancel()
            searchTask = nil
            isSearching = false
            if hasLoadedSuggested
                && !lastSuggestedFailed
                && !(suggested.isEmpty && Self.isRetryableOfferLine(suggestedLine)) {
                onOffer = suggested
                onOfferLine = suggestedLine
            } else if onOffer.isEmpty && (lastSuggestedFailed || Self.isRetryableOfferLine(onOfferLine)) {
                onOfferLine = nil
            }
            startSuggestedLoad()
        } else {
            retryOffersIfNeeded()
        }
    }

    /// Retries suggestions or the active search when the page had no results due to being offline
    /// or an error, such as when the person comes back to the page.
    func retryOffersIfNeeded() {
        guard needsOffersRetry else { return }
        performSearch(query, immediate: true)
    }

    /// Searches huggingface.co after a 0.4 second pause. Empty search shows `suggested`.
    /// Late answers from an earlier search are forgotten.
    func search(_ text: String) {
        performSearch(text, immediate: false)
    }

    /// Runs the current search immediately without waiting for the typing pause.
    func searchNow() {
        performSearch(query, immediate: true)
    }

    private func performSearch(_ text: String, immediate: Bool) {
        query = text
        searchGeneration &+= 1
        let generation = searchGeneration
        searchTask?.cancel()
        searchTask = nil

        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty {
            isSearching = false
            lastSearchFailed = false
            if hasLoadedSuggested
                && !lastSuggestedFailed
                && !(suggested.isEmpty && Self.isRetryableOfferLine(suggestedLine)) {
                onOffer = suggested
                onOfferLine = suggestedLine
                return
            }
            if onOffer.isEmpty && (lastSuggestedFailed || Self.isRetryableOfferLine(onOfferLine)) {
                onOfferLine = nil
            }
            startSuggestedLoad()
            return
        }

        isSearching = true
        searchTask = Task { [weak self, searchDelay] in
            if !immediate {
                try? await Task.sleep(for: searchDelay)
            }
            guard let self, !Task.isCancelled, self.searchGeneration == generation else { return }
            defer {
                if self.searchGeneration == generation {
                    self.isSearching = false
                    self.searchTask = nil
                }
            }
            do {
                let response = try await self.helper.searchModels(query: trimmed)
                guard !Task.isCancelled, self.searchGeneration == generation else { return }
                self.onOffer = response.models
                self.onOfferLine = response.line
                self.lastSearchFailed = false
            } catch {
                guard !error.isCancellation, self.searchGeneration == generation else { return }
                self.onOffer = []
                self.onOfferLine = Self.errorLine(error)
                self.lastSearchFailed = true
            }
        }
    }

    /// Starts fetching a model from search or suggestions.
    @discardableResult
    func download(repo: String, variant: String? = nil) async -> ModelDownload? {
        let key = Self.offerKey(repo: repo, variant: variant)
        guard startingOffers.insert(key).inserted else { return nil }
        defer { startingOffers.remove(key) }
        offerProblems[key] = nil
        do {
            let started = try await helper.startDownload(repo: repo, variant: variant)
            applyDownloadUpdate(started, refreshOnFinish: true)
            return started
        } catch {
            guard !error.isCancellation else { return nil }
            offerProblems[key] = Self.errorLine(error)
            return nil
        }
    }

    // MARK: - Downloads watching and live updates

    /// A screen that shows downloads opened. Polls once a second while any download is unfinished.
    func watch() {
        watchers += 1
        updatePolling()
    }

    /// A screen that shows downloads closed.
    func leave() {
        watchers = max(0, watchers - 1)
        updatePolling()
    }

    /// Takes a `download_updated` event from an open session.
    func take(_ download: ModelDownload) {
        applyDownloadUpdate(download, refreshOnFinish: true)
    }

    private func applyDownloadUpdate(_ download: ModelDownload, refreshOnFinish: Bool) {
        downloadsGeneration &+= 1
        let previous = downloads.first { $0.id == download.id }
        switch download.state {
        case .cancelled:
            downloads.removeAll { $0.id == download.id }
            completedDownloadIDs.remove(download.id)
            pendingArrivals.remove(download.id)
            cancelledDownloadIDs.insert(download.id)
            updatePolling()
            if refreshOnFinish { scheduleRefresh() }

        case .done:
            upsertDownload(download)
            let newlyDone = !completedDownloadIDs.contains(download.id) && previous?.state != .done
            completedDownloadIDs.insert(download.id)
            if refreshOnFinish, newlyDone {
                pendingArrivals.insert(download.id)
            }
            updatePolling()
            if refreshOnFinish, newlyDone { scheduleRefresh() }

        case .waiting, .running, .paused, .offline, .checking, .failed:
            cancelledDownloadIDs.remove(download.id)
            completedDownloadIDs.remove(download.id)
            pendingArrivals.remove(download.id)
            upsertDownload(download)
            updatePolling()
        }
    }

    private func upsertDownload(_ download: ModelDownload) {
        if let index = downloads.firstIndex(where: { $0.id == download.id }) {
            downloads[index] = download
        } else {
            downloads.append(download)
        }
    }

    private func updatePolling() {
        guard watchers > 0, hasUnfinishedDownloads else {
            pollGeneration &+= 1
            pollTask?.cancel()
            pollTask = nil
            return
        }
        guard pollTask == nil else { return }
        pollGeneration &+= 1
        let generation = pollGeneration
        pollTask = Task { [weak self, pollInterval] in
            while !Task.isCancelled {
                try? await Task.sleep(for: pollInterval)
                guard !Task.isCancelled, let self, self.pollGeneration == generation,
                      self.watchers > 0, self.hasUnfinishedDownloads else { break }
                await self.refreshDownloads()
            }
            if self?.pollGeneration == generation {
                self?.pollTask = nil
            }
        }
    }

    private func refreshDownloads() async {
        downloadsGeneration &+= 1
        let generation = downloadsGeneration
        do {
            let fresh = try await helper.fetchDownloads()
            guard downloadsGeneration == generation else { return }
            let wasFirstLoad = !hasLoadedDownloads
            hasLoadedDownloads = true

            let previousUnfinished = Set(downloads.filter { !$0.state.isFinished }.map(\.id))
            let freshIDs = Set(fresh.map(\.id))
            var shouldRefreshModels = false

            for dl in fresh {
                if dl.state == .done {
                    if previousUnfinished.contains(dl.id) || (!wasFirstLoad && !completedDownloadIDs.contains(dl.id)) {
                        shouldRefreshModels = true
                        pendingArrivals.insert(dl.id)
                    }
                    completedDownloadIDs.insert(dl.id)
                } else if !dl.state.isFinished {
                    completedDownloadIDs.remove(dl.id)
                    cancelledDownloadIDs.remove(dl.id)
                    pendingArrivals.remove(dl.id)
                }
            }
            if !wasFirstLoad, !previousUnfinished.subtracting(freshIDs).isEmpty {
                shouldRefreshModels = true
            }

            downloads = fresh.filter { $0.state != .cancelled }
            updatePolling()
            if shouldRefreshModels {
                scheduleRefresh()
            }
        } catch {
            guard !error.isCancellation else { return }
        }
    }

    // MARK: - Places and settings

    func addPlace(_ path: String) async {
        guard busyPlaces.insert(path).inserted else { return }
        defer { busyPlaces.remove(path) }
        problem = nil
        do {
            try await helper.addModelPlace(path: path)
            await refreshModels(again: false)
        } catch {
            guard !error.isCancellation else { return }
            problem = Self.errorLine(error)
        }
    }

    func forgetPlace(_ path: String) async {
        guard busyPlaces.insert(path).inserted else { return }
        defer { busyPlaces.remove(path) }
        problem = nil
        do {
            try await helper.forgetModelPlace(path: path)
            await refreshModels(again: false)
        } catch {
            guard !error.isCancellation else { return }
            problem = Self.errorLine(error)
        }
    }

    func loadSettings() async {
        let version = settingsGeneration
        do {
            let fetched = try await helper.fetchModelSettings()
            guard settingsGeneration == version else { return }
            settingsGeneration &+= 1
            settings = fetched
        } catch {
            guard !error.isCancellation else { return }
            if Self.isUnsupportedRoute(error), !supportsLocalModels { return }
            problem = Self.errorLine(error)
        }
    }

    func changeSettings(_ change: ModelSettingsChange) async {
        guard !isChangingSettings else { return }
        isChangingSettings = true
        defer { isChangingSettings = false }
        problem = nil
        settingsGeneration &+= 1
        do {
            let updated = try await helper.changeModelSettings(change)
            settingsGeneration &+= 1
            settings = updated
            if change.runWith != nil {
                now = nil
            }
            if change.runWith != nil || change.folder != nil {
                await refreshModels(again: false)
            }
        } catch {
            guard !error.isCancellation else { return }
            problem = Self.errorLine(error)
        }
    }

    /// Waits until in-flight background refreshes, searches, and suggestion loads finish.
    func settled() async {
        while let task = refreshTask {
            await task.value
            if task == refreshTask { break }
        }
        while let task = searchTask {
            await task.value
            if task == searchTask { break }
        }
        while let task = suggestedTask {
            await task.value
            if task == suggestedTask { break }
        }
    }

    // MARK: - Errors

    private static func isUnsupportedRoute(_ error: Error) -> Bool {
        guard let code = (error as? APIError)?.statusCode else { return false }
        return code == 404 || code == 405 || code == 409
    }

    private static func errorLine(_ error: Error) -> String {
        let raw: String
        if case let APIError.serverError(_, message)? = error as? APIError, !message.isEmpty {
            raw = message
        } else {
            raw = error.localizedDescription
        }
        return raw
            .split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
            .joined(separator: " ")
    }
}
