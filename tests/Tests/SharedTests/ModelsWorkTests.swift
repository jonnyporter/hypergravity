import Foundation
import Testing
@testable import Shared

private struct LoadCall: Equatable, Sendable {
    let modelID: String
    let contextLength: Int
}

private struct TrashCall: Equatable, Sendable {
    let modelID: String
    let confirmed: Bool
}

private struct DownloadChangeCall: Equatable, Sendable {
    let id: String
    let action: DownloadAction
}

private struct StartDownloadCall: Equatable, Sendable {
    let repo: String
    let variant: String?
}

/// Suspends an async call until a test lets it return or fail.
private actor Gate<Value: Sendable> {
    private var continuation: CheckedContinuation<Value, Error>?
    private(set) var isWaiting = false

    func wait() async throws -> Value {
        try await withCheckedThrowingContinuation { continuation in
            self.continuation = continuation
            self.isWaiting = true
        }
    }

    func resume(returning value: Value) {
        isWaiting = false
        continuation?.resume(returning: value)
        continuation = nil
    }

    func resume(throwing error: Error) {
        isWaiting = false
        continuation?.resume(throwing: error)
        continuation = nil
    }
}

/// A made-up helper that answers every route of docs/plan/models.md in memory.
actor MadeUpModels: ModelsHelper {
    var listResponse = ModelsResponse(engines: ["llama": EngineStatus(there: true), "mlx": EngineStatus(there: true)])
    var loading: LoadingModel?
    var downloads: [ModelDownload] = []
    var settings = ModelSettings(idleMinutes: 15, folder: "", folderForNew: "/Users/sam/Models", keepReadGB: 8, runWith: .own)
    var suggested = ModelOffersResponse()

    var listHandler: (@Sendable (Bool) async throws -> ModelsResponse)?
    var downloadsHandler: (@Sendable () async throws -> [ModelDownload])?
    var searchHandler: (@Sendable (String) async throws -> ModelOffersResponse)?
    var loadHandler: (@Sendable (String, Int) async throws -> LoadModelResponse)?
    var unloadHandler: (@Sendable () async throws -> UnloadModelResponse)?
    var cancelLoadHandler: (@Sendable () async throws -> Bool)?
    var trashHandler: (@Sendable (String, Bool) async throws -> TrashAnswer)?
    var startDownloadHandler: (@Sendable (String, String?) async throws -> ModelDownload)?
    var downloadHelperHandler: (@Sendable (String) async throws -> ModelDownload)?
    var changeDownloadHandler: (@Sendable (String, DownloadAction) async throws -> ModelDownload)?
    var settingsError: Error?
    var downloadsError: Error?
    var placeError: Error?
    var revealError: Error?

    private var queuedListResponses: [ModelsResponse] = []

    private(set) var listCalls: [Bool] = []
    private(set) var downloadPolls = 0
    private(set) var searchCalls: [String] = []
    fileprivate private(set) var loadCalls: [LoadCall] = []
    private(set) var unloadCalls = 0
    private(set) var cancelLoadCalls = 0
    fileprivate private(set) var trashCalls: [TrashCall] = []
    private(set) var revealCalls: [String] = []
    fileprivate private(set) var changeDownloadCalls: [DownloadChangeCall] = []
    fileprivate private(set) var startDownloadCalls: [StartDownloadCall] = []
    private(set) var helperDownloadCalls: [String] = []
    private(set) var addedPlaces: [String] = []
    private(set) var forgottenPlaces: [String] = []

    func setList(_ response: ModelsResponse) { listResponse = response }
    func enqueueLists(_ responses: [ModelsResponse]) { queuedListResponses.append(contentsOf: responses) }
    func setModels(_ models: [ModelInfo], places: [ModelPlace] = [], engines: [String: EngineStatus]? = nil, looking: Bool = false) {
        listResponse = ModelsResponse(
            models: models,
            places: places,
            engines: engines ?? listResponse.engines,
            looking: looking
        )
    }
    func setDownloads(_ list: [ModelDownload]) { downloads = list }
    func setSuggested(_ response: ModelOffersResponse) { suggested = response }
    func setListHandler(_ handler: (@Sendable (Bool) async throws -> ModelsResponse)?) { listHandler = handler }
    func setDownloadsHandler(_ handler: (@Sendable () async throws -> [ModelDownload])?) { downloadsHandler = handler }
    func setSearchHandler(_ handler: (@Sendable (String) async throws -> ModelOffersResponse)?) { searchHandler = handler }
    func setLoadHandler(_ handler: (@Sendable (String, Int) async throws -> LoadModelResponse)?) { loadHandler = handler }
    func setUnloadHandler(_ handler: (@Sendable () async throws -> UnloadModelResponse)?) { unloadHandler = handler }
    func setCancelLoadHandler(_ handler: (@Sendable () async throws -> Bool)?) { cancelLoadHandler = handler }
    func setTrashHandler(_ handler: (@Sendable (String, Bool) async throws -> TrashAnswer)?) { trashHandler = handler }
    func setStartDownloadHandler(_ handler: (@Sendable (String, String?) async throws -> ModelDownload)?) { startDownloadHandler = handler }
    func setDownloadHelperHandler(_ handler: (@Sendable (String) async throws -> ModelDownload)?) { downloadHelperHandler = handler }
    func setChangeDownloadHandler(_ handler: (@Sendable (String, DownloadAction) async throws -> ModelDownload)?) { changeDownloadHandler = handler }
    func setDownloadsError(_ error: Error?) { downloadsError = error }
    func setSettingsError(_ error: Error?) { settingsError = error }
    func setPlaceError(_ error: Error?) { placeError = error }
    func setRevealError(_ error: Error?) { revealError = error }

    func fetchModelList(again: Bool) async throws -> ModelsResponse {
        try Task.checkCancellation()
        listCalls.append(again)
        if let listHandler { return try await listHandler(again) }
        if !queuedListResponses.isEmpty {
            let next = queuedListResponses.removeFirst()
            listResponse = next
            return next
        }
        return listResponse
    }

    func loadModel(modelID: String, contextLength: Int) async throws -> LoadModelResponse {
        try Task.checkCancellation()
        loadCalls.append(LoadCall(modelID: modelID, contextLength: contextLength))
        if let loadHandler { return try await loadHandler(modelID, contextLength) }
        return LoadModelResponse(status: "loaded", modelID: modelID, contextLength: contextLength == 0 ? 65536 : contextLength)
    }

    func fetchModelLoading() async throws -> LoadingModel? {
        try Task.checkCancellation()
        return loading
    }

    func cancelModelLoad() async throws -> Bool {
        try Task.checkCancellation()
        cancelLoadCalls += 1
        if let cancelLoadHandler { return try await cancelLoadHandler() }
        return true
    }

    func unloadModels() async throws -> UnloadModelResponse {
        try Task.checkCancellation()
        unloadCalls += 1
        if let unloadHandler { return try await unloadHandler() }
        return UnloadModelResponse(status: "unloaded")
    }

    func trashModel(modelID: String, confirmed: Bool) async throws -> TrashAnswer {
        try Task.checkCancellation()
        trashCalls.append(TrashCall(modelID: modelID, confirmed: confirmed))
        if let trashHandler { return try await trashHandler(modelID, confirmed) }
        return .inTrash
    }

    func revealModel(modelID: String) async throws {
        try Task.checkCancellation()
        revealCalls.append(modelID)
        if let revealError { throw revealError }
    }

    func fetchModelSettings() async throws -> ModelSettings {
        try Task.checkCancellation()
        if let settingsError { throw settingsError }
        return settings
    }

    func changeModelSettings(_ change: ModelSettingsChange) async throws -> ModelSettings {
        try Task.checkCancellation()
        if let settingsError { throw settingsError }
        if let idle = change.idleMinutes { settings.idleMinutes = idle }
        if let folder = change.folder {
            settings.folder = folder
            settings.folderForNew = folder.isEmpty ? "/Users/sam/Models" : folder
        }
        if let keep = change.keepReadGB { settings.keepReadGB = keep }
        if let runWith = change.runWith { settings.runWith = runWith }
        return settings
    }

    func addModelPlace(path: String) async throws {
        try Task.checkCancellation()
        if let placeError { throw placeError }
        addedPlaces.append(path)
    }

    func forgetModelPlace(path: String) async throws {
        try Task.checkCancellation()
        if let placeError { throw placeError }
        forgottenPlaces.append(path)
    }

    func fetchSuggestedModels() async throws -> ModelOffersResponse {
        try Task.checkCancellation()
        return suggested
    }

    func searchModels(query: String) async throws -> ModelOffersResponse {
        try Task.checkCancellation()
        searchCalls.append(query)
        if let searchHandler { return try await searchHandler(query) }
        return ModelOffersResponse(models: [], line: "No models found for “\(query)”")
    }

    func startDownload(repo: String, variant: String?) async throws -> ModelDownload {
        try Task.checkCancellation()
        startDownloadCalls.append(StartDownloadCall(repo: repo, variant: variant))
        if let startDownloadHandler { return try await startDownloadHandler(repo, variant) }
        let dl = ModelDownload(
            id: "dl-\(startDownloadCalls.count)",
            repo: repo,
            variant: variant ?? "4bit",
            displayName: repo.split(separator: "/").last.map(String.init) ?? repo,
            state: .running,
            line: "Downloading, 0.0 of 10.0 GB",
            doneBytes: 0,
            totalBytes: 10_000_000_000,
            progress: 0
        )
        downloads.append(dl)
        return dl
    }

    func downloadHelper(modelID: String) async throws -> ModelDownload {
        try Task.checkCancellation()
        helperDownloadCalls.append(modelID)
        if let downloadHelperHandler { return try await downloadHelperHandler(modelID) }
        let dl = ModelDownload(
            id: "hl-\(helperDownloadCalls.count)",
            repo: "org/helper",
            variant: "4bit",
            displayName: "Helper model for \(modelID)",
            state: .running,
            line: "Downloading, 0.0 of 1.0 GB",
            doneBytes: 0,
            totalBytes: 1_000_000_000,
            progress: 0,
            helperOf: modelID
        )
        downloads.append(dl)
        return dl
    }

    func fetchDownloads() async throws -> [ModelDownload] {
        try Task.checkCancellation()
        downloadPolls += 1
        if let downloadsHandler { return try await downloadsHandler() }
        if let downloadsError { throw downloadsError }
        return downloads
    }

    func changeDownload(id: String, action: DownloadAction) async throws -> ModelDownload {
        try Task.checkCancellation()
        changeDownloadCalls.append(DownloadChangeCall(id: id, action: action))
        if let changeDownloadHandler { return try await changeDownloadHandler(id, action) }
        guard let index = downloads.firstIndex(where: { $0.id == id }) else {
            throw APIError.serverError(statusCode: 404, message: "This download has ended.")
        }
        let old = downloads[index]
        let nextState: ModelDownload.State
        let nextLine: String
        switch action {
        case .pause:
            nextState = .paused
            nextLine = "Download paused"
        case .resume:
            nextState = .running
            nextLine = "Downloading, 1.0 of 10.0 GB"
        case .cancel:
            nextState = .cancelled
            nextLine = "Download canceled"
        }
        let updated = ModelDownload(
            id: old.id,
            repo: old.repo,
            variant: old.variant,
            displayName: old.displayName,
            state: nextState,
            line: nextLine,
            doneBytes: old.doneBytes,
            totalBytes: old.totalBytes,
            progress: old.progress,
            folder: old.folder,
            modelID: old.modelID,
            why: nil,
            helperOf: old.helperOf
        )
        if action == .cancel {
            downloads.remove(at: index)
        } else {
            downloads[index] = updated
        }
        return updated
    }
}

/// Waits for a condition to become true, up to two seconds.
@MainActor
private func until(_ check: @MainActor () async -> Bool) async {
    for _ in 0..<2000 {
        if await check() { return }
        try? await Task.sleep(for: .milliseconds(1))
    }
}

@MainActor
struct ModelsWorkTests {

    // MARK: - Order and deduplication

    @Test func rowsFollowTheOrderPeopleLookForThem() async throws {
        let helper = MadeUpModels()
        await helper.setModels([
            try Made.model("unsup", name: "Alien 9B", state: "unsupported", line: "Not supported in this version"),
            try Made.model("huge", name: "Giant 120B", state: "too_large", line: "Too large for your Mac’s memory"),
            try Made.model("inc", name: "Beta 14B", state: "incomplete", line: "Download stopped, missing files", ["repo": "org/beta"]),
            try Made.model("noacc", name: "Gamma 8B", state: "no_access", line: "macOS doesn’t allow access to its folder"),
            try Made.model("drive", name: "Alpha Drive", state: "drive_missing", line: "Drive disconnected, Archive"),
            try Made.model("ready-z", name: "Zebra 7B", state: "ready", line: "Fits in memory"),
            try Made.model("ready-a", name: "Amber 7B", state: "ready", line: "Fits in memory"),
            try Made.model("download:d1", name: "Delta 12B", state: "downloading", line: "Downloading, 2.0 of 8.0 GB", ["download_id": "d1", "progress": 0.25]),
            try Made.model("loading-1", name: "Echo 27B", state: "loading", line: "Loading, 40%", ["progress": 0.4]),
            try Made.model("loaded-1", name: "Loaded 30B", state: "loaded", line: "Loaded"),
        ])

        let work = ModelsWork(helper)
        await work.refresh()

        #expect(work.rows.map(\.id) == [
            "loaded-1",
            "loading-1",
            "download:d1",
            "ready-a",
            "ready-z",
            "drive",
            "inc",
            "noacc",
            "huge",
            "unsup",
        ])
    }

    @Test func downloadsBelongingToListedModelsAreNotShownTwice() async throws {
        let helper = MadeUpModels()
        await helper.setModels([
            try Made.model("download:d1", name: "Delta 12B", state: "downloading", line: "Downloading, 1.0 of 8.0 GB", ["download_id": "d1", "repo": "org/delta"]),
            try Made.model("inc-1", name: "Incomplete 8B", state: "incomplete", line: "Download stopped, missing files", ["repo": "org/inc"]),
            try Made.model("arrived", name: "Arrived 7B", state: "ready", line: "Fits in memory"),
            try Made.model("with-helper", name: "Big 30B", state: "ready", line: "Fits in memory", [
                "helper": ["state": "missing", "used": false, "size_bytes": 1_000_000_000, "line": "A 1.0 GB helper model speeds up replies"],
            ]),
        ])
        await helper.setDownloads([
            // Same download already in models list, with newer progress.
            try Made.download("d1", repo: "org/delta", name: "Delta 12B", state: "running", ["line": "Downloading, 4.0 of 8.0 GB", "progress": 0.5, "total_bytes": 8_000_000_000]),
            // Download resuming an incomplete model in the list.
            try Made.download("d2", repo: "org/inc", name: "Incomplete 8B", state: "running", ["line": "Downloading, 2.0 of 5.0 GB", "progress": 0.4]),
            // Finished download whose model is already in the list.
            try Made.download("d3", repo: "org/arrived", name: "Arrived 7B", state: "done", ["model_id": "arrived", "progress": 1.0]),
            // Helper download belongs to its model row, never a row of its own.
            try Made.download("d4", repo: "org/helper", name: "Helper for Big 30B", state: "running", ["line": "Downloading, 0.5 of 1.0 GB", "progress": 0.5, "helper_of": "with-helper"]),
            // Brand new download not yet in models list.
            try Made.download("d5", repo: "org/fresh", name: "Fresh 4B", state: "waiting", ["line": "Waiting for another download", "progress": 0.0]),
        ])

        let work = ModelsWork(helper)
        await work.refresh()

        let rows = work.rows
        #expect(rows.count == 5)
        #expect(rows.filter { $0.downloadID == "d1" }.count == 1)
        #expect(rows.first { $0.downloadID == "d1" }?.progress == 0.5)
        #expect(rows.filter { $0.repo == "org/inc" }.count == 1)
        #expect(rows.first { $0.repo == "org/inc" }?.state == .downloading)
        #expect(rows.filter { $0.id == "arrived" }.count == 1)
        #expect(rows.first { $0.id == "download:d4" } == nil)
        #expect(rows.first { $0.id == "with-helper" }?.helper?.state == .downloading)
        #expect(rows.first { $0.id == "with-helper" }?.helper?.downloadID == "d4")
        #expect(rows.contains { $0.id == "download:d5" && $0.state == .downloading })
    }

    // MARK: - Each state and its offers

    @Test func everyStateAndHelperStateOffersWhatTheContractSpecifies() async throws {
        let helper = MadeUpModels()
        await helper.setDownloads([
            try Made.download("dl-run", state: "running"),
            try Made.download("dl-wait", state: "waiting"),
            try Made.download("dl-off", state: "offline"),
            try Made.download("dl-chk", state: "checking"),
            try Made.download("dl-pause", state: "paused"),
            try Made.download("dl-fail", state: "failed", ["why": "drive disconnected"]),
            try Made.download("hl-run", state: "running", ["helper_of": "m-hl-run"]),
            try Made.download("hl-pause", state: "paused", ["helper_of": "m-hl-pause"]),
        ])
        let work = ModelsWork(helper)
        await work.refresh()

        let loaded = try Made.model("m-loaded", state: "loaded")
        let loading = try Made.model("m-loading", state: "loading", ["progress": 0.3])
        let ready = try Made.model("m-ready", state: "ready")
        let tooLarge = try Made.model("m-large", state: "too_large")
        let dlRun = try Made.model("download:dl-run", state: "downloading", ["download_id": "dl-run"])
        let dlWait = try Made.model("download:dl-wait", state: "downloading", ["download_id": "dl-wait"])
        let dlOff = try Made.model("download:dl-off", state: "downloading", ["download_id": "dl-off"])
        let dlChk = try Made.model("download:dl-chk", state: "downloading", ["download_id": "dl-chk"])
        let dlPause = try Made.model("download:dl-pause", state: "downloading", ["download_id": "dl-pause"])
        let dlFail = try Made.model("download:dl-fail", state: "downloading", ["download_id": "dl-fail"])
        let incKnown = try Made.model("m-inc", state: "incomplete", ["repo": "org/inc"])
        let incUnknown = try Made.model("m-inc-none", state: "incomplete")
        let driveMissing = try Made.model("m-drive", state: "drive_missing")
        let noAccess = try Made.model("m-noacc", state: "no_access")
        let unsupported = try Made.model("m-unsup", state: "unsupported", line: "Not made for conversations")

        #expect(work.offers(for: loaded) == [.unload(modelID: "m-loaded")])
        #expect(work.offers(for: loading) == [.cancelLoad(modelID: "m-loading")])
        #expect(work.offers(for: ready) == [.load(modelID: "m-ready", contextLength: 0)])
        #expect(work.offers(for: tooLarge).isEmpty)
        #expect(work.offers(for: dlRun) == [.pauseDownload(id: "dl-run", rowID: "download:dl-run"), .cancelDownload(id: "dl-run", rowID: "download:dl-run")])
        #expect(work.offers(for: dlWait) == [.pauseDownload(id: "dl-wait", rowID: "download:dl-wait"), .cancelDownload(id: "dl-wait", rowID: "download:dl-wait")])
        #expect(work.offers(for: dlOff) == [.pauseDownload(id: "dl-off", rowID: "download:dl-off"), .cancelDownload(id: "dl-off", rowID: "download:dl-off")])
        #expect(work.offers(for: dlChk) == [.pauseDownload(id: "dl-chk", rowID: "download:dl-chk"), .cancelDownload(id: "dl-chk", rowID: "download:dl-chk")])
        #expect(work.offers(for: dlPause) == [.resumeDownload(id: "dl-pause", rowID: "download:dl-pause"), .cancelDownload(id: "dl-pause", rowID: "download:dl-pause")])
        #expect(work.offers(for: dlFail) == [.resumeDownload(id: "dl-fail", rowID: "download:dl-fail"), .cancelDownload(id: "dl-fail", rowID: "download:dl-fail")])
        #expect(work.offers(for: incKnown) == [.downloadRest(modelID: "m-inc", repo: "org/inc")])
        #expect(work.offers(for: incUnknown).isEmpty)
        #expect(work.offers(for: driveMissing).isEmpty)
        #expect(work.offers(for: noAccess) == [.openAccessSetting(modelID: "m-noacc")])
        #expect(work.offers(for: unsupported).isEmpty)

        let helperThere = try Made.model("m-hl-there", state: "ready", ["helper": ["state": "there", "used": true, "line": "Faster replies"]])
        let helperBuiltIn = try Made.model("m-hl-bi", state: "ready", ["helper": ["state": "built_in", "used": true, "line": "Faster replies"]])
        let helperMissing = try Made.model("m-hl-miss", state: "ready", ["helper": ["state": "missing", "size_bytes": 1_000_000_000, "line": "A 1.0 GB helper"]])
        let helperRun = try Made.model("m-hl-run", state: "ready", ["helper": ["state": "downloading", "download_id": "hl-run", "line": "Downloading"]])
        let helperPause = try Made.model("m-hl-pause", state: "ready", ["helper": ["state": "downloading", "download_id": "hl-pause", "line": "Download paused"]])

        #expect(work.helperOffer(for: ready).isEmpty)
        #expect(work.helperOffer(for: helperThere).isEmpty)
        #expect(work.helperOffer(for: helperBuiltIn).isEmpty)
        #expect(work.helperOffer(for: helperMissing) == [.getHelper(modelID: "m-hl-miss")])
        #expect(work.helperOffer(for: helperRun) == [.pauseDownload(id: "hl-run", rowID: "m-hl-run"), .cancelDownload(id: "hl-run", rowID: "m-hl-run")])
        #expect(work.helperOffer(for: helperPause) == [.resumeDownload(id: "hl-pause", rowID: "m-hl-pause"), .cancelDownload(id: "hl-pause", rowID: "m-hl-pause")])

        var openedAccess = 0
        work.onOpenAccessSetting = { openedAccess += 1 }
        await work.do(.openAccessSetting(modelID: "m-noacc"))
        #expect(openedAccess == 1)
    }

    // MARK: - Unknown state

    @Test func anUnknownStateDecodesAsUnsupportedWithItsLine() async throws {
        let model = try Made.decode(ModelInfo.self, [
            "id": "future-1",
            "display_name": "Future 9B",
            "state": "needs_neural_accelerator",
            "line": "Needs a newer Mac chip",
            "notes": ["From LM Studio"],
        ])

        #expect(model.state == .unsupported)
        #expect(model.line == "Needs a newer Mac chip")
        #expect(model.notes == ["From LM Studio"])

        let helper = MadeUpModels()
        await helper.setModels([
            model,
            try Made.model("ready-1", name: "Ready 7B", state: "ready"),
        ])
        let work = ModelsWork(helper)
        await work.refresh()

        #expect(work.rows.map(\.id) == ["ready-1", "future-1"])
        #expect(work.offers(for: model).isEmpty)
    }

    // MARK: - Search debounce, overtaking, and empty -> suggested

    @Test func searchWaitsForTypingForgetsLateAnswersAndShowsSuggestedWhenEmpty() async throws {
        let helper = MadeUpModels()
        let suggestedOffer = try Made.offer("org/suggested", name: "Suggested 30B", ["note": "Fast replies and solid for coding."])
        let llamaOffer = try Made.offer("org/llama", name: "Llama 8B")
        let qwenOffer = try Made.offer("org/qwen", name: "Qwen 14B")
        await helper.setSuggested(ModelOffersResponse(models: [suggestedOffer], line: nil))

        let slowGate = Gate<ModelOffersResponse>()
        await helper.setSearchHandler { query in
            if query == "llama" {
                return try await slowGate.wait()
            }
            return ModelOffersResponse(models: [qwenOffer], line: nil)
        }

        let work = ModelsWork(helper, searchDelay: .milliseconds(25))
        await work.loadSuggested()
        #expect(work.suggested == [suggestedOffer])
        #expect(work.onOffer == [suggestedOffer])

        // Rapid letters only trigger one search after the pause.
        work.search("l")
        work.search("ll")
        work.search("lla")
        work.search("llama")
        await until { await slowGate.isWaiting }
        #expect(await helper.searchCalls == ["llama"])

        // A newer search overtakes the slow one and finishes first.
        work.search("qwen")
        await until { !work.isSearching && work.onOffer == [qwenOffer] }
        #expect(work.onOffer == [qwenOffer])
        #expect(await helper.searchCalls == ["llama", "qwen"])

        // The slow search arrives late and must be forgotten.
        await slowGate.resume(returning: ModelOffersResponse(models: [llamaOffer], line: nil))
        try? await Task.sleep(for: .milliseconds(20))
        #expect(work.onOffer == [qwenOffer])

        // Empty search returns to suggested immediately.
        work.search("   ")
        #expect(work.onOffer == [suggestedOffer])
        #expect(!work.isSearching)
    }

    // MARK: - Downloads: start to done, polling, WebSocket, fail and resume

    @Test func downloadRunsFromStartToDoneAndRefreshesTheList() async throws {
        let helper = MadeUpModels()
        let started = try Made.download("d1", repo: "org/qwen", name: "Qwen 14B", state: "running", [
            "line": "Downloading, 0.5 of 8.0 GB",
            "done_bytes": 500_000_000,
            "total_bytes": 8_000_000_000,
            "progress": 0.0625,
        ])
        await helper.setStartDownloadHandler { _, _ in
            await helper.setDownloads([started])
            return started
        }

        let work = ModelsWork(helper, pollInterval: .milliseconds(15))
        await work.refresh()
        #expect(work.rows.isEmpty)
        let initialListCalls = await helper.listCalls.count

        // Start a download and open a screen watching downloads.
        let returned = await work.download(repo: "org/qwen", variant: nil)
        #expect(returned == started)
        #expect(work.rows.count == 1)
        #expect(work.rows[0].state == .downloading)

        work.watch()
        let halfway = try Made.download("d1", repo: "org/qwen", name: "Qwen 14B", state: "running", [
            "line": "Downloading, 4.0 of 8.0 GB",
            "done_bytes": 4_000_000_000,
            "total_bytes": 8_000_000_000,
            "progress": 0.5,
        ])
        await helper.setDownloads([halfway])
        await until { work.rows.first?.progress == 0.5 }
        #expect(work.rows.first?.line == "Downloading, 4.0 of 8.0 GB")

        // Leaving stops polling.
        work.leave()
        let pollsAfterLeave = await helper.downloadPolls
        try? await Task.sleep(for: .milliseconds(45))
        #expect(await helper.downloadPolls == pollsAfterLeave)

        // Live download_updated from an open session brings completion and triggers a list refresh.
        let arrived = try Made.model("qwen-14b", name: "Qwen 14B", state: "ready", line: "Fits in memory")
        await helper.setModels([arrived])
        let done = try Made.download("d1", repo: "org/qwen", name: "Qwen 14B", state: "done", [
            "line": "Download complete",
            "done_bytes": 8_000_000_000,
            "total_bytes": 8_000_000_000,
            "progress": 1.0,
            "model_id": "qwen-14b",
        ])
        work.take(done)
        await work.settled()

        #expect(await helper.listCalls.count > initialListCalls)
        #expect(work.rows.map(\.id) == ["qwen-14b"])
        #expect(work.rows.first?.state == .ready)
        #expect(!work.hasUnfinishedDownloads)
    }

    @Test func aFailedDownloadOffersResumeAndGoesOnToCompletion() async throws {
        let helper = MadeUpModels()
        let running = try Made.download("d1", repo: "org/coder", name: "Coder 30B", state: "running", [
            "line": "Downloading, 3.0 of 10.0 GB",
            "progress": 0.3,
        ])
        await helper.setDownloads([running])

        let work = ModelsWork(helper, pollInterval: .milliseconds(15))
        await work.refresh()
        #expect(work.rows.count == 1)
        #expect(work.offers(for: work.rows[0]).first == .pauseDownload(id: "d1", rowID: "download:d1"))

        // Download fails midway.
        let failed = try Made.download("d1", repo: "org/coder", name: "Coder 30B", state: "failed", [
            "line": "Download failed, drive disconnected",
            "why": "drive disconnected",
            "progress": 0.3,
        ])
        await helper.setDownloads([failed])
        work.take(failed)

        #expect(work.rows.count == 1)
        #expect(work.rows[0].line == "Download failed, drive disconnected")
        let failedOffers = work.offers(for: work.rows[0])
        #expect(failedOffers == [.resumeDownload(id: "d1", rowID: "download:d1"), .cancelDownload(id: "d1", rowID: "download:d1")])

        // Tapping Resume goes on.
        await work.do(failedOffers[0])
        #expect(await helper.changeDownloadCalls == [DownloadChangeCall(id: "d1", action: .resume)])
        #expect(work.offers(for: work.rows[0]).first == .pauseDownload(id: "d1", rowID: "download:d1"))

        // Finishes via polling while watched.
        work.watch()
        let ready = try Made.model("coder-30b", name: "Coder 30B", state: "ready", line: "Fits in memory")
        await helper.setModels([ready])
        await helper.setDownloads([
            try Made.download("d1", repo: "org/coder", name: "Coder 30B", state: "done", [
                "line": "Download complete",
                "progress": 1.0,
                "model_id": "coder-30b",
            ]),
        ])

        await until { work.rows.map(\.id) == ["coder-30b"] }
        #expect(work.rows.map(\.id) == ["coder-30b"])
        #expect(work.rows[0].state == .ready)
        work.leave()
    }

    // MARK: - Trash with its question

    @Test func trashHoldsItsQuestionUntilAnsweredAndOnlyThenDeletes() async throws {
        let helper = MadeUpModels()
        let model = try Made.model("qwen-32b", name: "Qwen 32B", state: "ready", line: "Fits in memory", ["owners": ["LM Studio"]])
        await helper.setModels([model])
        await helper.setTrashHandler { _, confirmed in
            if !confirmed {
                return .asks(
                    question: "Move Qwen 32B to the Trash? LM Studio will lose this model too. It uses 19.4 GB of disk space.",
                    apps: ["LM Studio"]
                )
            }
            await helper.setModels([])
            return .inTrash
        }

        let work = ModelsWork(helper)
        await work.refresh()
        #expect(work.rows.map(\.id) == ["qwen-32b"])

        // First call asks and keeps the question without making the second call.
        await work.trash("qwen-32b")
        #expect(work.question == TrashQuestion(
            modelID: "qwen-32b",
            question: "Move Qwen 32B to the Trash? LM Studio will lose this model too. It uses 19.4 GB of disk space.",
            apps: ["LM Studio"]
        ))
        #expect(await helper.trashCalls == [TrashCall(modelID: "qwen-32b", confirmed: false)])
        #expect(work.rows.map(\.id) == ["qwen-32b"])

        // Cancelling drops the question without calling again.
        work.cancelTrash()
        #expect(work.question == nil)
        #expect(await helper.trashCalls.count == 1)

        // Asking again and confirming sends the second call and removes the row.
        await work.trash("qwen-32b")
        #expect(work.question != nil)
        await work.confirmTrash()
        #expect(work.question == nil)
        #expect(await helper.trashCalls == [
            TrashCall(modelID: "qwen-32b", confirmed: false),
            TrashCall(modelID: "qwen-32b", confirmed: false),
            TrashCall(modelID: "qwen-32b", confirmed: true),
        ])
        #expect(work.rows.isEmpty)
    }

    @Test func trashRefusalWithoutQuestionBecomesARowProblem() async throws {
        let helper = MadeUpModels()
        await helper.setModels([try Made.model("ollama-1", name: "Llama 8B", state: "ready", ["owners": ["Ollama"]])])
        await helper.setTrashHandler { _, _ in
            throw APIError.serverError(statusCode: 409, message: "This model belongs to Ollama. Remove it there.")
        }

        let work = ModelsWork(helper)
        await work.refresh()
        await work.trash("ollama-1")

        #expect(work.question == nil)
        #expect(work.problem(for: "ollama-1") == "This model belongs to Ollama. Remove it there.")
        #expect(work.problem == nil)
    }

    // MARK: - Two taps on the same button and error placement

    @Test func twoTapsOnTheSameButtonOnlyStartOnceAndShowRowBusy() async throws {
        let helper = MadeUpModels()
        await helper.setModels([try Made.model("m1", name: "Qwen 7B", state: "ready", line: "Fits in memory")])

        let loadGate = Gate<LoadModelResponse>()
        await helper.setLoadHandler { _, _ in
            try await loadGate.wait()
        }

        let work = ModelsWork(helper)
        await work.refresh()
        let loadOffer = try #require(work.offers(for: work.rows[0]).first)

        let first = Task { await work.do(loadOffer) }
        await until { await loadGate.isWaiting }
        #expect(work.isBusy("m1"))

        // Second tap while the first is still running does nothing.
        await work.do(loadOffer)
        #expect(await helper.loadCalls == [LoadCall(modelID: "m1", contextLength: 0)])

        // Finish the first call.
        await helper.setModels([try Made.model("m1", name: "Qwen 7B", state: "loaded", line: "Loaded")])
        await loadGate.resume(returning: LoadModelResponse(status: "loaded", modelID: "m1", contextLength: 32768))
        await first.value

        #expect(!work.isBusy("m1"))
        #expect(work.rows[0].state == .loaded)
        #expect(await helper.loadCalls.count == 1)
    }

    @Test func cancelLoadWorksWhileLoadIsInFlightWithoutShowingAnError() async throws {
        let helper = MadeUpModels()
        await helper.setModels([try Made.model("m1", name: "Qwen 7B", state: "ready")])

        let loadGate = Gate<LoadModelResponse>()
        await helper.setLoadHandler { _, _ in
            try await loadGate.wait()
        }
        await helper.setCancelLoadHandler {
            await loadGate.resume(throwing: APIError.serverError(statusCode: 500, message: "Loading was stopped"))
            return true
        }

        let work = ModelsWork(helper)
        await work.refresh()

        let loadingTask = Task { await work.do(.load(modelID: "m1")) }
        await until { await loadGate.isWaiting }
        await work.do(.cancelLoad(modelID: "m1"))
        await loadingTask.value

        #expect(await helper.cancelLoadCalls == 1)
        #expect(work.problem(for: "m1") == nil)
        #expect(!work.isBusy("m1"))
    }

    @Test func errorsAppearAtTheRowOrAtTheTopWhenBelongingToNoRow() async throws {
        let helper = MadeUpModels()
        await helper.setModels([try Made.model("m1", name: "Qwen 7B", state: "ready")])
        await helper.setLoadHandler { _, _ in
            throw APIError.serverError(statusCode: 500, message: "Qwen 7B needs 24.0 GB of memory. Your Mac gives models at most 18.0 GB.")
        }
        await helper.setPlaceError(APIError.serverError(statusCode: 400, message: "Folder not found."))

        let work = ModelsWork(helper)
        await work.refresh()

        await work.do(.load(modelID: "m1"))
        #expect(work.problem(for: "m1") == "Qwen 7B needs 24.0 GB of memory. Your Mac gives models at most 18.0 GB.")
        #expect(work.problem == nil)

        await work.addPlace("/missing/folder")
        #expect(work.problem == "Folder not found.")
    }

    // MARK: - Older helper compatibility

    @Test func anOlderHelperWithOnlyOldFieldsStillWorksCleanly() async throws {
        let rawList: [String: Any] = [
            "models": [
                [
                    "id": "big",
                    "display_name": "Big 70B",
                    "architecture": "llama",
                    "params_label": "70B",
                    "quant_format": "GGUF",
                    "size_bytes": 42_000_000_000,
                    "loaded": false,
                    "is_abliterated": false,
                    "is_vision": false,
                    "fits_in_memory": false,
                ],
                [
                    "id": "ready",
                    "display_name": "Ready 8B",
                    "architecture": "qwen2",
                    "params_label": "8B",
                    "quant_format": "MLX",
                    "size_bytes": 5_000_000_000,
                    "loaded": false,
                    "is_abliterated": false,
                    "is_vision": true,
                    "fits_in_memory": true,
                ],
                [
                    "id": "active",
                    "display_name": "Active 30B",
                    "architecture": "qwen2",
                    "params_label": "30B",
                    "quant_format": "MLX",
                    "size_bytes": 18_000_000_000,
                    "loaded": true,
                    "is_abliterated": false,
                    "is_vision": false,
                    "fits_in_memory": true,
                ],
            ],
        ]
        let response = try Made.decode(ModelsResponse.self, rawList)
        #expect(response.places.isEmpty)
        #expect(response.engines.isEmpty)
        #expect(!response.looking)

        let helper = MadeUpModels()
        await helper.setList(response)
        await helper.setDownloadsError(APIError.serverError(statusCode: 404, message: "Not Found"))
        await helper.setSettingsError(APIError.serverError(statusCode: 404, message: "Not Found"))

        let work = ModelsWork(helper)
        await work.refresh()
        await work.loadSettings()
        work.take(try Made.status(["loaded_models": ["active"]]))

        #expect(!work.supportsLocalModels)
        #expect(work.problem == nil)
        #expect(work.settings == nil)
        #expect(work.now == nil)
        #expect(work.rows.map(\.id) == ["active", "ready", "big"])
        #expect(work.rows.map(\.state) == [.loaded, .ready, .tooLarge])
        #expect(work.rows.allSatisfy { $0.line == nil && $0.notes.isEmpty && $0.helper == nil })
        #expect(work.offers(for: work.rows[0]) == [.unload(modelID: "active")])
        #expect(work.offers(for: work.rows[1]) == [.load(modelID: "ready", contextLength: 0)])
        #expect(work.offers(for: work.rows[2]).isEmpty)
    }

    // MARK: - Status, events, and contract types

    @Test func statusProvidesNowAndLastModelAndSocketDecodesDownloadUpdated() async throws {
        let loadedStatus = try Made.status([
            "model": [
                "model_id": "qwen3.5-27b",
                "display_name": "Qwen3.5 27B",
                "engine": "mlx",
                "state": "loaded",
                "line": "Loaded",
                "memory_bytes": 17_850_000_000,
                "memory_note": "Activity Monitor counts this full amount in Wired Memory.",
                "context_length": 65536,
                "context_used": 41200,
                "doing": "writing",
                "session_id": "s1",
                "read_per_second": 210.0,
                "write_per_second": 18.4,
                "unloads_at": "2026-12-25T18:12:00Z",
            ],
        ])

        let helper = MadeUpModels()
        let work = ModelsWork(helper)
        work.take(loadedStatus)

        #expect(work.now?.modelID == "qwen3.5-27b")
        #expect(work.now?.state == .loaded)
        #expect(work.now?.doing == .writing)
        #expect(work.now?.contextLength == 65536)
        #expect(work.now?.contextUsed == 41200)
        #expect(work.now?.writePerSecond == 18.4)
        #expect(work.lastModel == nil)

        let idleStatus = try Made.status([
            "model": NSNull(),
            "last_model": [
                "model_id": "qwen3.5-27b",
                "display_name": "Qwen3.5 27B",
                "line": "Unloaded after 15 minutes without use",
            ],
        ])
        work.take(idleStatus)
        #expect(work.now == nil)
        #expect(work.lastModel == LastModel(
            modelID: "qwen3.5-27b",
            displayName: "Qwen3.5 27B",
            line: "Unloaded after 15 minutes without use"
        ))

        let event = try Made.decode(ServerEvent.self, [
            "type": "download_updated",
            "download": [
                "id": "abc123",
                "repo": "org/model",
                "variant": "4bit",
                "display_name": "Model",
                "state": "running",
                "line": "Downloading, 2.0 of 10.0 GB",
                "done_bytes": 2_000_000_000,
                "total_bytes": 10_000_000_000,
                "progress": 0.2,
                "bytes_per_second": 50_000_000,
                "seconds_left": 160,
                "left_line": "3 minutes left",
            ],
        ])
        guard case let .downloadUpdated(dl) = event else {
            Issue.record("expected downloadUpdated event")
            return
        }
        #expect(dl.id == "abc123")
        #expect(dl.leftLine == "3 minutes left")
        #expect(dl.progress == 0.2)
    }

    @Test func contractTypesDecodePlacesOffersVariantsAndSettings() throws {
        let place = try Made.decode(ModelPlace.self, [
            "path": "/Volumes/Archive/Models",
            "name": "Models",
            "kind": "added",
            "state": "drive_missing",
            "line": "Drive disconnected, Archive",
            "models": 3,
            "left_out": 2,
        ])
        #expect(place.kind == .added)
        #expect(place.state == .driveMissing)
        #expect(place.models == 3 && place.leftOut == 2)

        let offer = try Made.offer("org/qwen-4bit", name: "Qwen 30B", [
            "variants": [
                ["repo": "org/qwen-4bit", "variant": "4bit", "quant_format": "4-bit", "size_bytes": 17_000_000_000, "fit": "yes"],
                ["repo": "org/qwen-8bit", "variant": "8bit", "quant_format": "8-bit", "size_bytes": 32_000_000_000, "fit": "tight"],
            ],
            "licence": "apache-2.0",
            "licence_line": "Model license, apache-2.0",
            "gated": true,
            "gated_line": "You need an account",
            "page": "https://huggingface.co/org/qwen-4bit",
            "helper_bytes": 1_100_000_000,
            "helper_line": "Includes a helper model (1.1 GB) for faster replies",
        ])
        #expect(offer.variants.count == 2)
        #expect(offer.variants[1].repo == "org/qwen-8bit")
        #expect(offer.variants[1].fit == .tight)
        #expect(offer.gated && offer.licence == "apache-2.0")
        #expect(offer.helperBytes == 1_100_000_000)

        let settings = try Made.decode(ModelSettings.self, [
            "idle_minutes": 30,
            "folder": "",
            "folder_for_new": "/Users/sam/.lmstudio/models",
            "keep_read_gb": 12,
            "run_with": "lmstudio",
        ])
        #expect(settings.idleMinutes == 30)
        #expect(settings.folderForNew == "/Users/sam/.lmstudio/models")
        #expect(settings.keepReadGB == 12)
        #expect(settings.runWith == .lmstudio)
    }

    @Test func settingsPlacesRevealAndHelperDownloadsUseTheHelper() async throws {
        let helper = MadeUpModels()
        await helper.setModels([
            try Made.model("m1", name: "Big 30B", state: "ready", [
                "helper": ["state": "missing", "size_bytes": 1_000_000_000, "line": "A 1.0 GB helper model speeds up replies"],
            ]),
            try Made.model("m2", name: "Partial 8B", state: "incomplete", ["repo": "org/partial"]),
        ])

        let work = ModelsWork(helper)
        await work.refresh()

        await work.loadSettings()
        #expect(work.settings?.idleMinutes == 15)

        await work.changeSettings(ModelSettingsChange(idleMinutes: 30, runWith: .lmstudio))
        #expect(work.settings?.idleMinutes == 30)
        #expect(work.settings?.runWith == .lmstudio)

        await work.addPlace("/Volumes/Extra/Models")
        await work.forgetPlace("/Volumes/Extra/Models")
        #expect(await helper.addedPlaces == ["/Volumes/Extra/Models"])
        #expect(await helper.forgottenPlaces == ["/Volumes/Extra/Models"])

        await work.reveal("m1")
        #expect(await helper.revealCalls == ["m1"])

        let bigRow = try #require(work.rows.first { $0.id == "m1" })
        let getHelperOffer = try #require(work.helperOffer(for: bigRow).first)
        await work.do(getHelperOffer)
        #expect(await helper.helperDownloadCalls == ["m1"])
        #expect(work.rows.first { $0.id == "m1" }?.helper?.state == .downloading)
        #expect(work.rows.count == 2)

        let partialRow = try #require(work.rows.first { $0.id == "m2" })
        let restOffer = try #require(work.offers(for: partialRow).first)
        await work.do(restOffer)
        #expect(await helper.startDownloadCalls == [StartDownloadCall(repo: "org/partial", variant: nil)])
        #expect(work.rows.first { $0.id == "m2" }?.state == .downloading)
        #expect(work.rows.count == 2)
    }

    // MARK: - Review fixes: races, freshness, and polling

    @Test func downloadPollingRefreshesModelsAfterLastDownloadFinishesEvenWithListedPlaceholder() async throws {
        let helper = MadeUpModels()
        let placeholder = try Made.model("download:d1", name: "Coder 30B", state: "downloading", line: "Downloading, 4.0 of 10.0 GB", ["download_id": "d1", "progress": 0.4])
        let running = try Made.download("d1", repo: "org/coder", name: "Coder 30B", state: "running", [
            "line": "Downloading, 4.0 of 10.0 GB",
            "progress": 0.4,
        ])
        await helper.setModels([placeholder])
        await helper.setDownloads([running])

        let work = ModelsWork(helper, pollInterval: .milliseconds(15))
        await work.refresh()
        work.watch()

        let arrived = try Made.model("coder-30b", name: "Coder 30B", state: "ready", line: "Fits in memory")
        await helper.setModels([arrived])
        await helper.setDownloads([
            try Made.download("d1", repo: "org/coder", name: "Coder 30B", state: "done", [
                "line": "Download complete",
                "progress": 1.0,
                "model_id": "coder-30b",
            ]),
        ])

        await until { work.rows.map(\.id) == ["coder-30b"] }
        #expect(work.rows.map(\.id) == ["coder-30b"])
        #expect(work.rows.first?.state == .ready)
        #expect(!work.hasUnfinishedDownloads)
        work.leave()
    }

    @Test func freshModelListsAndActionsOverrideStaleStatusNow() async throws {
        let helper = MadeUpModels()
        let m1Ready = try Made.model("m1", name: "Alpha 7B", state: "ready", line: "Fits in memory")
        let m1Loaded = try Made.model("m1", name: "Alpha 7B", state: "loaded", line: "Loaded")
        let m2Ready = try Made.model("m2", name: "Beta 14B", state: "ready", line: "Fits in memory")
        let m2Loaded = try Made.model("m2", name: "Beta 14B", state: "loaded", line: "Loaded")
        await helper.setModels([m1Ready, m2Ready])

        let work = ModelsWork(helper)
        await work.refresh()

        // 1. Stale loading status must not overwrite m1 after load finishes.
        work.take(try Made.status([
            "model": [
                "model_id": "m1",
                "display_name": "Alpha 7B",
                "state": "loading",
                "progress": 0.7,
                "line": "Loading, 70%",
            ],
        ]))
        let m1Loading = try #require(work.rows.first { $0.id == "m1" })
        #expect(m1Loading.state == .loading)
        #expect(work.offers(for: m1Loading) == [.cancelLoad(modelID: "m1")])

        await helper.setLoadHandler { _, _ in
            await helper.setModels([m1Loaded, m2Ready])
            return LoadModelResponse(status: "loaded", modelID: "m1", contextLength: 32768)
        }
        await work.do(.load(modelID: "m1"))
        #expect(work.now == nil)
        let m1AfterLoad = try #require(work.rows.first { $0.id == "m1" })
        #expect(m1AfterLoad.state == .loaded)
        #expect(work.offers(for: m1AfterLoad) == [.unload(modelID: "m1")])

        // 2. Stale loaded status on m1 must not keep m1 loaded after loading m2.
        work.take(try Made.status([
            "model": [
                "model_id": "m1",
                "display_name": "Alpha 7B",
                "state": "loaded",
                "line": "Loaded",
            ],
        ]))
        await work.settled()
        await helper.setLoadHandler { _, _ in
            await helper.setModels([m1Ready, m2Loaded])
            return LoadModelResponse(status: "loaded", modelID: "m2", contextLength: 32768)
        }
        await work.do(.load(modelID: "m2"))
        #expect(work.rows.filter { $0.state == .loaded }.map(\.id) == ["m2"])
        #expect(work.rows.first { $0.id == "m1" }?.state == .ready)

        // 3. Switching run_with clears stale now and shows m2 as ready after the helper unloads it.
        work.take(try Made.status([
            "model": [
                "model_id": "m2",
                "display_name": "Beta 14B",
                "state": "loaded",
                "line": "Loaded",
            ],
        ]))
        await work.settled()
        await helper.setModels([m1Ready, m2Ready])
        await work.changeSettings(ModelSettingsChange(runWith: .lmstudio))
        #expect(work.now == nil)
        #expect(work.rows.allSatisfy { $0.state == .ready })

        // 4. A failed load clears stale loading status and returns the row to ready with its error.
        work.take(try Made.status([
            "model": [
                "model_id": "m1",
                "display_name": "Alpha 7B",
                "state": "loading",
                "progress": 0.5,
                "line": "Loading, 50%",
            ],
        ]))
        #expect(work.rows.first { $0.id == "m1" }?.state == .loading)
        await helper.setLoadHandler { _, _ in
            throw APIError.serverError(statusCode: 500, message: "The model ran out of memory")
        }
        await work.do(.load(modelID: "m1"))
        #expect(work.now == nil)
        let m1AfterFail = try #require(work.rows.first { $0.id == "m1" })
        #expect(m1AfterFail.state == .ready)
        #expect(work.offers(for: m1AfterFail) == [.load(modelID: "m1", contextLength: 0)])
        #expect(work.problem(for: "m1") == "The model ran out of memory")

        // 5. A newer model list refresh wins over an older status.now even without a local action.
        work.take(try Made.status([
            "model": [
                "model_id": "m1",
                "display_name": "Alpha 7B",
                "state": "loaded",
                "line": "Loaded",
            ],
        ]))
        await helper.setModels([m1Ready, m2Loaded])
        await work.refresh()
        #expect(work.rows.filter { $0.state == .loaded }.map(\.id) == ["m2"])
        #expect(work.rows.first { $0.id == "m1" }?.state == .ready)
    }

    @Test func statusUpdatesHandleReloadExternalSwitchAndIdleUnload() async throws {
        let helper = MadeUpModels()
        let m1Loaded = try Made.model("m1", name: "Alpha 7B", state: "loaded", line: "Loaded")
        let m1Loading = try Made.model("m1", name: "Alpha 7B", state: "loading", line: "Loading, 40%", ["progress": 0.4, "loaded": false])
        let m1Ready = try Made.model("m1", name: "Alpha 7B", state: "ready", line: "Fits in memory")
        let m2Ready = try Made.model("m2", name: "Beta 14B", state: "ready", line: "Fits in memory")
        let m2Loaded = try Made.model("m2", name: "Beta 14B", state: "loaded", line: "Loaded")
        await helper.setModels([m1Loaded, m2Ready])

        let work = ModelsWork(helper)
        await work.refresh()

        // Reloading an already-loaded model sets state to loading and clears loaded.
        await helper.setModels([m1Loading, m2Ready])
        work.take(try Made.status([
            "model": [
                "model_id": "m1",
                "display_name": "Alpha 7B",
                "state": "loading",
                "progress": 0.4,
                "line": "Loading, 40%",
            ],
        ]))
        let reloading = try #require(work.rows.first { $0.id == "m1" })
        #expect(reloading.state == .loading)
        #expect(!reloading.loaded)
        #expect(work.offers(for: reloading) == [.cancelLoad(modelID: "m1")])
        await work.settled()

        // External load of m2 immediately demotes m1 so two models never show as loaded at once.
        await helper.setModels([m1Ready, m2Loaded])
        work.take(try Made.status([
            "model": [
                "model_id": "m2",
                "display_name": "Beta 14B",
                "state": "loaded",
                "line": "Loaded",
            ],
        ]))
        #expect(work.rows.filter { $0.state == .loaded }.map(\.id) == ["m2"])
        #expect(work.rows.first { $0.id == "m1" }?.state == .ready)
        await work.settled()
        #expect(work.rows.first { $0.id == "m1" }?.line == "Fits in memory")

        // Idle unload via status demotes m2 immediately and refreshes the list from the helper.
        await helper.setModels([m1Ready, m2Ready])
        work.take(try Made.status([
            "model": NSNull(),
            "last_model": [
                "model_id": "m2",
                "display_name": "Beta 14B",
                "line": "Unloaded after 15 minutes without use",
            ],
        ]))
        #expect(work.now == nil)
        #expect(work.lastModel?.modelID == "m2")
        let m2Immediately = try #require(work.rows.first { $0.id == "m2" })
        #expect(m2Immediately.state == .ready)
        #expect(!m2Immediately.loaded)
        #expect(work.offers(for: m2Immediately) == [.load(modelID: "m2", contextLength: 0)])
        await work.settled()
        #expect(work.rows.first { $0.id == "m2" }?.line == "Fits in memory")
    }

    @Test func pausingOrResumingAnAlreadyFinishedDownloadRefreshesTheList() async throws {
        let helper = MadeUpModels()
        let d1Running = try Made.download("d1", repo: "org/qwen", name: "Qwen 14B", state: "running")
        let d2Paused = try Made.download("d2", repo: "org/gemma", name: "Gemma 9B", state: "paused")
        let qwenReady = try Made.model("qwen-14b", name: "Qwen 14B", state: "ready", line: "Fits in memory")
        let gemmaReady = try Made.model("gemma-9b", name: "Gemma 9B", state: "ready", line: "Fits in memory")
        let d1Done = try Made.download("d1", repo: "org/qwen", name: "Qwen 14B", state: "done", [
            "line": "Download complete",
            "progress": 1.0,
            "model_id": "qwen-14b",
        ])
        let d2Done = try Made.download("d2", repo: "org/gemma", name: "Gemma 9B", state: "done", [
            "line": "Download complete",
            "progress": 1.0,
            "model_id": "gemma-9b",
        ])
        await helper.setDownloads([d1Running, d2Paused])
        await helper.setChangeDownloadHandler { id, _ in
            if id == "d1" {
                await helper.setModels([qwenReady])
                return d1Done
            }
            await helper.setModels([qwenReady, gemmaReady])
            return d2Done
        }

        let work = ModelsWork(helper)
        await work.refresh()

        await work.do(.pauseDownload(id: "d1", rowID: "download:d1"))
        await work.settled()
        #expect(work.rows.contains { $0.id == "qwen-14b" && $0.state == .ready })
        #expect(!work.rows.contains { $0.downloadID == "d1" })

        await work.do(.resumeDownload(id: "d2", rowID: "download:d2"))
        await work.settled()
        #expect(work.rows.map(\.id) == ["gemma-9b", "qwen-14b"])
        #expect(!work.rows.contains { $0.downloadID == "d2" })
    }

    @Test func backgroundScanKeepsCheckingUntilLookingFinishes() async throws {
        let helper = MadeUpModels()
        let engines = ["llama": EngineStatus(there: true), "mlx": EngineStatus(there: true)]
        let m1 = try Made.model("m1", name: "Alpha 7B", state: "ready", line: "Fits in memory")
        let m2 = try Made.model("m2", name: "Beta 14B", state: "ready", line: "Fits in memory")
        let extraPlace = ModelPlace(path: "/Volumes/Extra/Models", name: "Models", kind: .added, state: .there, models: 1)

        let work = ModelsWork(helper, lookInterval: .milliseconds(10))

        // refresh(again: true) keeps checking while looking is true.
        await helper.enqueueLists([
            ModelsResponse(models: [], places: [], engines: engines, looking: true),
            ModelsResponse(models: [m1], places: [], engines: engines, looking: false),
        ])
        await work.refresh(again: true)
        await until { !work.isLooking && work.rows.map(\.id) == ["m1"] }
        #expect(!work.isLooking)
        #expect(work.rows.map(\.id) == ["m1"])
        #expect(await helper.listCalls == [true, false])

        // addPlace polls until looking finishes and picks up the new models and place.
        await helper.enqueueLists([
            ModelsResponse(models: [m1], places: [], engines: engines, looking: true),
            ModelsResponse(models: [m1, m2], places: [extraPlace], engines: engines, looking: false),
        ])
        await work.addPlace("/Volumes/Extra/Models")
        await until { !work.isLooking && work.rows.map(\.id) == ["m1", "m2"] }
        #expect(!work.isLooking)
        #expect(work.rows.map(\.id) == ["m1", "m2"])
        #expect(work.places == [extraPlace])

        // forgetPlace polls until looking finishes and drops the removed place's models.
        await helper.enqueueLists([
            ModelsResponse(models: [m1, m2], places: [extraPlace], engines: engines, looking: true),
            ModelsResponse(models: [m1], places: [], engines: engines, looking: false),
        ])
        await work.forgetPlace("/Volumes/Extra/Models")
        await until { !work.isLooking && work.rows.map(\.id) == ["m1"] }
        #expect(!work.isLooking)
        #expect(work.rows.map(\.id) == ["m1"])
        #expect(work.places.isEmpty)
    }

    @Test func staleDownloadPollDoesNotOverwriteCancelPauseStartOrLiveUpdate() async throws {
        let helper = MadeUpModels()
        let d1 = try Made.download("d1", repo: "org/alpha", name: "Alpha 7B", state: "running")
        let d2 = try Made.download("d2", repo: "org/beta", name: "Beta 14B", state: "running")
        await helper.setDownloads([d1, d2])

        let work = ModelsWork(helper, pollInterval: .milliseconds(10))
        await work.refresh()

        let firstPollGate = Gate<[ModelDownload]>()
        let secondPollGate = Gate<[ModelDownload]>()
        await helper.setDownloadsHandler {
            try await firstPollGate.wait()
        }

        work.watch()
        await until { await firstPollGate.isWaiting }
        await helper.setDownloadsHandler {
            try await secondPollGate.wait()
        }

        // Newer state changes happen while the first poll is still in flight.
        await work.do(.cancelDownload(id: "d1", rowID: "download:d1"))
        await work.do(.pauseDownload(id: "d2", rowID: "download:d2"))
        let started = try #require(await work.download(repo: "org/gamma"))
        let liveUpdate = try Made.download(started.id, repo: "org/gamma", name: "gamma", state: "running", [
            "line": "Downloading, 5.0 of 10.0 GB",
            "progress": 0.5,
        ])
        work.take(liveUpdate)

        // Release the older poll snapshot and wait for pollTask to move on to the next cycle.
        await firstPollGate.resume(returning: [d1, d2])
        await until { await secondPollGate.isWaiting }

        #expect(work.download(id: "d1") == nil)
        #expect(!work.rows.contains { $0.downloadID == "d1" })
        #expect(work.download(id: "d2")?.state == .paused)
        #expect(work.download(id: started.id)?.progress == 0.5)

        work.leave()
        await secondPollGate.resume(throwing: CancellationError())
    }

    @Test func realLoadFailureThatBeatsCancelIsShownAtTheRow() async throws {
        let helper = MadeUpModels()
        await helper.setModels([try Made.model("m1", name: "Qwen 7B", state: "ready")])

        let loadGate = Gate<LoadModelResponse>()
        let cancelGate = Gate<Bool>()
        await helper.setLoadHandler { _, _ in
            try await loadGate.wait()
        }
        await helper.setCancelLoadHandler {
            try await cancelGate.wait()
        }

        let work = ModelsWork(helper)
        await work.refresh()

        let loadingTask = Task { await work.do(.load(modelID: "m1")) }
        await until { await loadGate.isWaiting }

        let cancelTask = Task { await work.do(.cancelLoad(modelID: "m1")) }
        await until { await cancelGate.isWaiting }

        // The real load error arrives before cancelModelLoad answers false.
        await loadGate.resume(throwing: APIError.serverError(statusCode: 500, message: "The model ran out of memory"))
        try? await Task.sleep(for: .milliseconds(10))
        await cancelGate.resume(returning: false)

        await cancelTask.value
        await loadingTask.value

        #expect(work.problem(for: "m1") == "The model ran out of memory")
        #expect(!work.isBusy("m1"))
    }

    @Test func cancellingOneLoadAndStartingAnotherDoesNotShowStoppedErrorAndLoadsSerialize() async throws {
        let helper = MadeUpModels()
        await helper.setModels([
            try Made.model("m1", name: "Alpha 7B", state: "ready"),
            try Made.model("m2", name: "Beta 14B", state: "ready"),
        ])

        let loadGate1 = Gate<LoadModelResponse>()
        let loadGate2 = Gate<LoadModelResponse>()
        await helper.setLoadHandler { modelID, _ in
            if modelID == "m1" {
                return try await loadGate1.wait()
            }
            return try await loadGate2.wait()
        }
        await helper.setCancelLoadHandler {
            true
        }

        let work = ModelsWork(helper)
        await work.refresh()

        let load1 = Task { await work.do(.load(modelID: "m1")) }
        await until { await loadGate1.isWaiting }

        // A second load on another row is refused while m1 is still loading.
        await work.do(.load(modelID: "m2"))
        #expect(await helper.loadCalls == [LoadCall(modelID: "m1", contextLength: 0)])
        #expect(!work.isBusy("m2"))

        // Cancel m1 (server returns true) and start m2 while m1's HTTP call is still unwinding.
        await work.do(.cancelLoad(modelID: "m1"))
        let load2 = Task { await work.do(.load(modelID: "m2")) }
        await until { await loadGate2.isWaiting }
        #expect(await helper.loadCalls == [
            LoadCall(modelID: "m1", contextLength: 0),
            LoadCall(modelID: "m2", contextLength: 0),
        ])

        // m1 unwinds with "Loading was stopped" and must not show an error or clear m2.
        await loadGate1.resume(throwing: APIError.serverError(statusCode: 500, message: "Loading was stopped"))
        await load1.value
        #expect(work.problem(for: "m1") == nil)
        #expect(!work.isBusy("m1"))
        #expect(work.isBusy("m2"))

        await helper.setModels([
            try Made.model("m1", name: "Alpha 7B", state: "ready"),
            try Made.model("m2", name: "Beta 14B", state: "loaded", line: "Loaded"),
        ])
        await loadGate2.resume(returning: LoadModelResponse(status: "loaded", modelID: "m2", contextLength: 32768))
        await load2.value

        #expect(work.rows.first?.id == "m2")
        #expect(work.rows.first?.state == .loaded)
        #expect(work.problem(for: "m1") == nil)
        #expect(work.problem(for: "m2") == nil)
    }

    @Test func backgroundWaitsForThePhoneEvenWithAnOpenDownloadScreen() async throws {
        let helper = MadeUpModels()
        let item = try Made.download("d1", repo: "org/model", name: "Fresh", state: "running", ["progress": 0.25])
        await helper.setDownloads([item])
        let work = ModelsWork(helper, pollInterval: .milliseconds(10))
        work.setInBackground(true)
        work.watch()
        await work.refresh()
        let before = await helper.downloadPolls
        try await Task.sleep(for: .milliseconds(60))
        #expect(await helper.downloadPolls == before)
        work.setInBackground(false)
        await until { await helper.downloadPolls > before }
        work.leave()
        #expect(await helper.downloadPolls > before)
    }

    @Test func watchingBeforeListDiscoversDownloadStillStartsPolling() async throws {
        let helper = MadeUpModels()
        let work = ModelsWork(helper, pollInterval: .milliseconds(15))
        work.watch()
        await work.refresh()
        #expect(!work.hasUnfinishedDownloads)

        let placeholder = try Made.model("download:d1", name: "Fresh 7B", state: "downloading", line: "Downloading, 1.0 of 4.0 GB", ["download_id": "d1", "progress": 0.25])
        let arrived = try Made.model("fresh-7b", name: "Fresh 7B", state: "ready", line: "Fits in memory")
        let finished = try Made.download("d1", repo: "org/fresh", name: "Fresh 7B", state: "done", [
            "line": "Download complete",
            "progress": 1.0,
            "model_id": "fresh-7b",
        ])

        // Discover the download via a model-list refresh while watching, then finish on poll.
        await helper.setDownloadsError(APIError.serverError(statusCode: 503, message: "Offline"))
        await helper.setModels([placeholder])
        await work.refresh()
        #expect(work.hasUnfinishedDownloads)

        await helper.setDownloadsError(nil)
        await helper.setModels([arrived])
        await helper.setDownloads([finished])

        await until { work.rows.map(\.id) == ["fresh-7b"] }
        #expect(work.rows.map(\.id) == ["fresh-7b"])
        work.leave()
    }

    @Test func runOfferReportsSucceededFailedCancelledAndBusyForLoadAndUnload() async throws {
        let helper = MadeUpModels()
        let m1Loaded = try Made.model("m1", name: "Alpha 7B", state: "loaded", line: "Loaded", ["context_length": 131_072])
        let m2Ready = try Made.model("m2", name: "Beta 14B", state: "ready", line: "Fits in memory")
        await helper.setModels([m1Loaded, m2Ready])

        let work = ModelsWork(helper)
        await work.refresh()

        // Reload failure on an already-loaded model reports .failed while m1 stays .loaded.
        await helper.setLoadHandler { _, _ in
            throw APIError.serverError(statusCode: 500, message: "Not enough memory for 512K.")
        }
        let reloadFail = await work.runOffer(.load(modelID: "m1", contextLength: 524_288))
        #expect(reloadFail == .failed)
        #expect(work.rows.first { $0.id == "m1" }?.state == .loaded)
        #expect(work.problem(for: "m1") == "Not enough memory for 512K.")

        // Unload failure reports .failed and keeps now intact.
        work.take(try Made.status([
            "model": ["model_id": "m1", "display_name": "Alpha 7B", "state": "loaded", "line": "Loaded"],
        ]))
        await work.settled()
        await helper.setUnloadHandler {
            throw APIError.serverError(statusCode: 500, message: "Unload failed")
        }
        let unloadFail = await work.runOffer(.unload(modelID: "m1"))
        #expect(unloadFail == .failed)
        #expect(work.now?.modelID == "m1")
        #expect(work.problem(for: "m1") == "Unload failed")

        // Second concurrent load reports .busy, and cancelling the active one reports .cancelled.
        let loadGate = Gate<LoadModelResponse>()
        await helper.setLoadHandler { _, _ in try await loadGate.wait() }
        await helper.setCancelLoadHandler {
            await loadGate.resume(throwing: APIError.serverError(statusCode: 500, message: "Loading was stopped"))
            return true
        }
        let loadTask = Task { await work.runOffer(.load(modelID: "m2", contextLength: 0)) }
        await until { await loadGate.isWaiting }
        #expect(await work.runOffer(.load(modelID: "m1", contextLength: 0)) == .busy)
        #expect(await work.runOffer(.unload(modelID: "m2")) == .busy)
        #expect(await work.runOffer(.cancelLoad(modelID: "m2")) == .succeeded)
        #expect(await loadTask.value == .cancelled)

        // Successful unload reports .succeeded and clears now.
        await helper.setUnloadHandler {
            await helper.setModels([
                try Made.model("m1", name: "Alpha 7B", state: "ready", line: "Fits in memory"),
                m2Ready,
            ])
            return UnloadModelResponse(status: "unloaded")
        }
        #expect(await work.runOffer(.unload(modelID: "m1")) == .succeeded)
        #expect(work.now == nil)
    }

    @Test func takeStatusAndCatalogSuppressDuplicateFetchesAndKeepLoadingVisible() async throws {
        let helper = MadeUpModels()
        let engines = ["mlx": EngineStatus(there: true)]
        let m1Ready = try Made.model("m1", name: "Alpha 7B", state: "ready", line: "Fits in memory")
        let m1Loading = try Made.model("m1", name: "Alpha 7B", state: "loading", line: "Loading, 35%", ["progress": 0.35])
        let m1Loaded = try Made.model("m1", name: "Alpha 7B", state: "loaded", line: "Loaded")

        let work = ModelsWork(helper)

        // First load where status is newer (.loading) than catalog (.ready) keeps .loading and refreshes once.
        await helper.setModels([m1Loading], engines: engines)
        let loadingStatus = try Made.status([
            "model": ["model_id": "m1", "display_name": "Alpha 7B", "state": "loading", "progress": 0.25, "line": "Loading, 25%"],
        ])
        let staleReadyCatalog = ModelsCatalog(response: ModelsResponse(models: [m1Ready], engines: engines))
        work.take(status: loadingStatus, catalog: staleReadyCatalog)
        #expect(work.rows.first { $0.id == "m1" }?.state == .loading)
        await work.settled()
        #expect(await helper.listCalls.count == 1)
        #expect(work.rows.first { $0.id == "m1" }?.state == .loading)

        // take(_:scheduleRefresh: false) never triggers a background model list fetch.
        let callsBeforeNoSchedule = await helper.listCalls.count
        let loadedStatus = try Made.status([
            "model": ["model_id": "m1", "display_name": "Alpha 7B", "state": "loaded", "line": "Loaded"],
        ])
        work.take(loadedStatus, scheduleRefresh: false)
        await work.settled()
        #expect(await helper.listCalls.count == callsBeforeNoSchedule)

        // Matching status and catalog trigger zero extra fetches.
        let loadedCatalog = ModelsCatalog(response: ModelsResponse(models: [m1Loaded], engines: engines))
        work.take(status: loadedStatus, catalog: loadedCatalog)
        await work.settled()
        #expect(await helper.listCalls.count == callsBeforeNoSchedule)

        // Empty status with a loaded row in catalog triggers one follow-up refresh.
        await helper.setModels([m1Ready], engines: engines)
        let emptyStatus = try Made.status(["model": NSNull(), "loaded_models": []])
        work.take(status: emptyStatus, catalog: loadedCatalog)
        await work.settled()
        #expect(await helper.listCalls.count == callsBeforeNoSchedule + 1)
        #expect(work.rows.first { $0.id == "m1" }?.state == .ready)
    }
}
