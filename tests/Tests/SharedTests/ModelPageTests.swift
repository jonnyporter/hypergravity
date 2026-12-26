import Foundation
import Testing
@testable import Shared

private actor AsyncGate<Value: Sendable> {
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

@MainActor
private func waitUntil(_ check: @MainActor () async -> Bool) async {
    for _ in 0..<20_000 {
        if await check() { return }
        try? await Task.sleep(for: .milliseconds(1))
    }
}

struct ModelPageTests {

    // MARK: - The line about now

    @Test func nowLineDescribesReadingWritingPreparingAndIdleUnload() throws {
        let base = try #require(TimestampFormatter.parse("2026-12-25T18:00:00Z"))

        let reading = ModelNow(
            modelID: "qwen",
            displayName: "Qwen3.5 27B",
            state: .loaded,
            progress: 0.41,
            doing: .reading
        )
        let readingLine = try #require(ModelNowLine.make(now: reading, lastModel: nil, at: base))
        #expect(readingLine.isLoaded)
        #expect(readingLine.detail == "Reading, 41%")
        #expect(readingLine.text == "Qwen3.5 27B. Reading, 41%")

        let readingUnknown = ModelNow(modelID: "qwen", displayName: "Qwen3.5 27B", state: .loaded, doing: .reading)
        #expect(ModelNowLine.make(now: readingUnknown, lastModel: nil, at: base)?.detail == "Reading")

        // Real /api/status leaves now.progress nil while reading; session reading progress fills it in.
        let readingFromSession = try #require(
            ModelNowLine.make(now: readingUnknown, lastModel: nil, readingProgress: 0.41, at: base)
        )
        #expect(readingFromSession.detail == "Reading, 41%")
        #expect(readingFromSession.text == "Qwen3.5 27B. Reading, 41%")
        #expect(ModelNowLine.readingProgress(from: "Reading the conversation, 41%") == 0.41)
        #expect(ModelNowLine.readingProgress(from: "Reading the conversation, 0%") == 0.0)
        #expect(ModelNowLine.readingProgress(from: "Reading the conversation, 100%") == 1.0)
        #expect(ModelNowLine.readingProgress(from: "Thinking") == nil)
        #expect(ModelNowLine.readingProgress(from: "Loading model into memory, 41%") == nil)
        #expect(ModelNowLine.readingProgress(from: "Reading") == nil)
        #expect(ModelNowLine.readingProgress(from: "Reading, 120%") == nil)
        #expect(ModelNowLine.readingProgress(from: nil) == nil)

        let writing = ModelNow(
            modelID: "qwen",
            displayName: "Qwen3.5 27B",
            state: .loaded,
            doing: .writing,
            writePerSecond: 42.3
        )
        #expect(ModelNowLine.make(now: writing, lastModel: nil, at: base)?.detail == "Writing, 42 words a second")

        let slowWriting = ModelNow(
            modelID: "qwen",
            displayName: "Qwen3.5 27B",
            state: .loaded,
            doing: .writing,
            writePerSecond: 1.0
        )
        #expect(ModelNowLine.make(now: slowWriting, lastModel: nil, at: base)?.detail == "Writing, 1 word a second")

        let writingNoRate = ModelNow(
            modelID: "qwen",
            displayName: "Qwen3.5 27B",
            state: .loaded,
            doing: .writing,
            writePerSecond: 0.1
        )
        #expect(ModelNowLine.make(now: writingNoRate, lastModel: nil, at: base)?.detail == "Writing")

        let preparing = ModelNow(modelID: "qwen", displayName: "Qwen3.5 27B", state: .loaded, doing: .preparing)
        #expect(ModelNowLine.make(now: preparing, lastModel: nil, at: base)?.detail == "Preparing")

        let idleTwelve = ModelNow(
            modelID: "qwen",
            displayName: "Qwen3.5 27B",
            state: .loaded,
            line: "Loaded",
            unloadsAt: "2026-12-25T18:12:00Z"
        )
        #expect(ModelNowLine.make(now: idleTwelve, lastModel: nil, at: base)?.detail == "Unloads in 12 minutes without use")

        let idleOne = ModelNow(
            modelID: "qwen",
            displayName: "Qwen3.5 27B",
            state: .loaded,
            unloadsAt: "2026-12-25T18:01:00Z"
        )
        #expect(ModelNowLine.make(now: idleOne, lastModel: nil, at: base)?.detail == "Unloads in 1 minute without use")

        let idleSoon = ModelNow(
            modelID: "qwen",
            displayName: "Qwen3.5 27B",
            state: .loaded,
            unloadsAt: "2026-12-25T18:00:25Z"
        )
        #expect(ModelNowLine.make(now: idleSoon, lastModel: nil, at: base)?.detail == "Unloads in less than a minute without use")

        let idleNoTimer = ModelNow(
            modelID: "qwen",
            displayName: "Qwen3.5 27B",
            state: .loaded,
            line: "Loaded"
        )
        #expect(ModelNowLine.make(now: idleNoTimer, lastModel: nil, at: base)?.detail == "Loaded")
    }

    @Test func nowLineFallsBackToLastModelWhenNothingIsLoaded() {
        let last = LastModel(
            modelID: "qwen",
            displayName: "Qwen3.5 27B",
            line: "Unloaded after 15 minutes without use"
        )
        let fromLast = ModelNowLine.make(now: nil, lastModel: last)
        #expect(fromLast == ModelNowLine(
            name: "Qwen3.5 27B",
            detail: "Unloaded after 15 minutes without use",
            isLoaded: false
        ))
        #expect(fromLast?.text == "Qwen3.5 27B. Unloaded after 15 minutes without use")

        // Loaded model takes precedence over last_model.
        let active = ModelNow(modelID: "gemma", displayName: "Gemma 4 31B", state: .loaded, line: "Loaded")
        #expect(ModelNowLine.make(now: active, lastModel: last)?.name == "Gemma 4 31B")

        // Loading state keeps its helper line.
        let loading = ModelNow(modelID: "gemma", displayName: "Gemma 4 31B", state: .loading, line: "Loading, 40%", progress: 0.4)
        #expect(ModelNowLine.make(now: loading, lastModel: last)?.detail == "Loading, 40%")

        // Empty lastModel line or nothing at all shows no line.
        #expect(ModelNowLine.make(now: nil, lastModel: LastModel(modelID: "q", displayName: "Q", line: "  ")) == nil)
        #expect(ModelNowLine.make(now: nil, lastModel: nil) == nil)
    }

    // MARK: - Row presentation

    @Test func rowWordsKeepHelperLinesIntactAndFormatProgressAndOffers() throws {
        let model = try Made.model("m1", name: "Qwen3.5 27B", state: "ready", line: "Fits if you close other apps", [
            "architecture": "qwen35",
            "params_label": "27B",
            "quant_format": "4-bit",
            "notes": ["Can read images", "From LM Studio"],
        ])
        #expect(ModelRowWords.subtitle(for: model) == "Fits if you close other apps, Can read images, From LM Studio")
        #expect(ModelRowWords.identity(for: model) == "qwen35, 27B, 4-bit")
        #expect(ModelRowWords.progress(for: model) == nil)

        // Unknown architecture is left out of the identity line.
        let unknownArch = try Made.model("m2", state: "ready", [
            "architecture": "unknown",
            "params_label": "8B",
            "quant_format": "Q4_K_M",
        ])
        #expect(ModelRowWords.identity(for: unknownArch) == "8B, Q4_K_M")

        // Downloading row appends remaining time and exposes clamped progress.
        let downloading = try Made.model("download:d1", state: "downloading", line: "Downloading, 2.0 of 8.0 GB", [
            "progress": 0.25,
            "download_id": "d1",
        ])
        let dl = try Made.download("d1", state: "running", [
            "line": "Downloading, 2.0 of 8.0 GB",
            "progress": 0.5,
            "left_line": "3 minutes left",
        ])
        #expect(ModelRowWords.subtitle(for: downloading, download: dl) == "Downloading, 2.0 of 8.0 GB, 3 minutes left")
        #expect(ModelRowWords.progress(for: downloading, download: dl) == 0.5)

        // Loading row exposes progress.
        let loading = try Made.model("m3", state: "loading", line: "Loading, 40%", ["progress": 0.4])
        #expect(ModelRowWords.progress(for: loading) == 0.4)

        // Older helper with no `line` falls back cleanly.
        let oldReady = try Made.oldModel("old-1", loaded: false, fits: true, ["is_vision": true])
        let oldLoaded = try Made.oldModel("old-2", loaded: true, fits: true)
        #expect(ModelRowWords.subtitle(for: oldReady) == "Fits, supports images")
        #expect(ModelRowWords.subtitle(for: oldLoaded) == "Loaded")

        // Every offer produces the exact quiet word.
        #expect(ModelRowWords.offerTitle(.load(modelID: "m1")) == "Load")
        #expect(ModelRowWords.offerTitle(.unload(modelID: "m1")) == "Unload")
        #expect(ModelRowWords.offerTitle(.cancelLoad(modelID: "m1")) == "Cancel")
        #expect(ModelRowWords.offerTitle(.pauseDownload(id: "d1", rowID: "r1")) == "Pause")
        #expect(ModelRowWords.offerTitle(.resumeDownload(id: "d1", rowID: "r1")) == "Resume")
        #expect(ModelRowWords.offerTitle(.cancelDownload(id: "d1", rowID: "r1")) == "Cancel")
        #expect(ModelRowWords.offerTitle(.downloadRest(modelID: "m1", repo: "org/m")) == "Download the rest")
        #expect(ModelRowWords.offerTitle(.openAccessSetting(modelID: "m1")) == "Open the setting")
        #expect(ModelRowWords.offerTitle(.getHelper(modelID: "m1"), helperBytes: 1_181_116_006) == "Get it, 1.1 GB")
        #expect(ModelRowWords.offerTitle(.getHelper(modelID: "m1"), helperBytes: 0) == "Get it")
    }

    // MARK: - Which facts are shown for which model

    @Test func fullLocalModelShowsAllEightFactsInOrderWithMacOnlyReveal() throws {
        let model = try Made.model("qwen-30b", name: "Qwen3 30B", state: "ready", [
            "size_bytes": Int64(18 * 1_073_741_824),
            "memory_bytes": Int64(22 * 1_073_741_824),
            "context_max": 262_144,
            "context_possible": 262_144,
            "uses_tools": true,
            "thinks": true,
            "is_vision": false,
            "folder": "/Users/sam/.lmstudio/models/qwen",
            "owners": ["LM Studio"],
        ])

        let macFacts = ModelPageModel.facts(for: model, supportsLocalModels: true, device: .mac)
        #expect(macFacts.map(\.kind) == [
            .sizeOnDisk,
            .memory,
            .longestConversation,
            .usesTools,
            .thinksFirst,
            .readsImages,
            .location,
            .sharedWith,
        ])
        #expect(macFacts.first { $0.kind == .sizeOnDisk }?.value == "18 GB")
        #expect(macFacts.first { $0.kind == .memory }?.value == "22 GB")
        #expect(macFacts.first { $0.kind == .longestConversation }?.value == "256K")
        #expect(macFacts.first { $0.kind == .usesTools }?.value == "Yes")
        #expect(macFacts.first { $0.kind == .thinksFirst }?.value == "Yes")
        #expect(macFacts.first { $0.kind == .readsImages }?.value == "No")
        #expect(macFacts.first { $0.kind == .location }?.value == "~/.lmstudio/models/qwen")
        #expect(macFacts.first { $0.kind == .location }?.canReveal == true)
        #expect(macFacts.first { $0.kind == .sharedWith }?.value == "LM Studio")

        let phoneFacts = ModelPageModel.facts(for: model, supportsLocalModels: true, device: .phone)
        #expect(phoneFacts.first { $0.kind == .location }?.canReveal == false)
    }

    @Test func loadedModelUsesLiveMemoryAndNoteAndCappedContextShowsBoth() throws {
        let model = try Made.model("gemma", name: "Gemma 4 31B", state: "loaded", [
            "size_bytes": Int64(19 * 1_073_741_824),
            "memory_bytes": Int64(21 * 1_073_741_824),
            "context_max": 1_048_576,
            "context_possible": 762_880,
            "owners": ["LM Studio", "Ollama"],
        ])
        let now = ModelNow(
            modelID: "gemma",
            displayName: "Gemma 4 31B",
            state: .loaded,
            memoryBytes: Int64(23 * 1_073_741_824),
            memoryNote: "Activity Monitor counts this full amount in Wired Memory."
        )

        let facts = ModelPageModel.facts(for: model, now: now, supportsLocalModels: true, device: .mac)
        let memory = try #require(facts.first { $0.kind == .memory })
        #expect(memory.value == "23 GB")
        #expect(memory.note == "Activity Monitor counts this full amount in Wired Memory.")
        #expect(facts.first { $0.kind == .longestConversation }?.value == "1M, 745K fits")
        #expect(facts.first { $0.kind == .sharedWith }?.value == "LM Studio and Ollama")

        // A model with no listed limit still reports how long fits on this Mac.
        let noMax = try Made.model("open", state: "ready", ["context_possible": 524_288])
        let noMaxFacts = ModelPageModel.facts(for: noMax, supportsLocalModels: true, device: .mac)
        #expect(noMaxFacts.first { $0.kind == .longestConversation }?.value == "512K fits")
    }

    @Test func factsOmitUnknownOrInapplicableRowsByModelState() throws {
        // Downloading: only disk size and folder, never memory, capabilities, or Finder reveal.
        let downloading = try Made.model("download:d1", state: "downloading", [
            "size_bytes": Int64(10 * 1_073_741_824),
            "folder": "/Users/sam/Models/qwen",
        ])
        let dlFacts = ModelPageModel.facts(for: downloading, supportsLocalModels: true, device: .mac)
        #expect(dlFacts.map(\.kind) == [.sizeOnDisk, .location])
        #expect(dlFacts.first { $0.kind == .location }?.canReveal == false)

        // Drive missing: no Finder reveal.
        let missingDrive = try Made.model("drive-1", state: "drive_missing", [
            "size_bytes": Int64(8 * 1_073_741_824),
            "folder": "/Volumes/Archive/model",
        ])
        let driveFacts = ModelPageModel.facts(for: missingDrive, supportsLocalModels: true, device: .mac)
        #expect(driveFacts.first { $0.kind == .location }?.canReveal == false)

        // Unsupported: never shows memory when loaded.
        let unsupported = try Made.model("unsup", state: "unsupported", [
            "size_bytes": Int64(8 * 1_073_741_824),
            "memory_bytes": Int64(10 * 1_073_741_824),
            "architecture": "alien",
        ])
        let unsupFacts = ModelPageModel.facts(for: unsupported, supportsLocalModels: true, device: .mac)
        #expect(!unsupFacts.contains { $0.kind == .memory })

        // Incomplete partial file serializes architecture as "unknown" with engine nil: omits memory and capabilities.
        let partial = try Made.model("part-1", state: "incomplete", [
            "architecture": "unknown",
            "size_bytes": Int64(3 * 1_073_741_824),
            "memory_bytes": Int64(5 * 1_073_741_824),
            "folder": "/Users/sam/Models/partial",
        ])
        let partialFacts = ModelPageModel.facts(for: partial, supportsLocalModels: true, device: .mac)
        #expect(partialFacts.map(\.kind) == [.sizeOnDisk, .location])
        #expect(partialFacts.first { $0.kind == .location }?.canReveal == true)

        // Incomplete model whose header was parsed still reports capabilities.
        let parsedIncomplete = try Made.model("part-2", state: "incomplete", [
            "architecture": "qwen3",
            "size_bytes": Int64(3 * 1_073_741_824),
            "uses_tools": true,
            "thinks": true,
            "is_vision": false,
        ])
        let parsedFacts = ModelPageModel.facts(for: parsedIncomplete, supportsLocalModels: true, device: .mac)
        #expect(parsedFacts.map(\.kind) == [.sizeOnDisk, .usesTools, .thinksFirst, .readsImages])

        // Own folder (no owners): omits sharedWith.
        let own = try Made.model("own-1", state: "ready", ["size_bytes": Int64(4 * 1_073_741_824)])
        #expect(!ModelPageModel.facts(for: own, supportsLocalModels: true, device: .mac).contains { $0.kind == .sharedWith })

        // Older helper: reports size and image support, omits tools and thinking which it does not send.
        let old = try Made.oldModel("old-1", loaded: false, fits: true, ["is_vision": true])
        let oldFacts = ModelPageModel.facts(for: old, supportsLocalModels: false, device: .mac)
        #expect(oldFacts.map(\.kind) == [.sizeOnDisk, .readsImages])
        #expect(oldFacts.first { $0.kind == .readsImages }?.value == "Yes")
    }

    // MARK: - The button of the page and context chooser

    @Test func pageButtonsAndTrashFollowEveryModelState() throws {
        // Ready: filled Load with chosen context, and Move to Trash.
        let ready = try Made.model("m1", state: "ready", ["context_max": 262_144])
        let readyButtons = ModelPageButtons.make(
            for: ready,
            offers: [.load(modelID: "m1")],
            chosenContext: 65_536,
            loadedContext: nil
        )
        #expect(readyButtons.main == .init(title: "Load", offer: .load(modelID: "m1", contextLength: 65_536), isFilled: true))
        #expect(readyButtons.secondary == nil)
        #expect(readyButtons.showsTrash)
        #expect(ModelPageModel.showsContextChooser(for: ready))

        // Loaded at same length: filled Unload, no Trash.
        let loaded = try Made.model("m1", state: "loaded", [
            "context_max": 1_048_576,
            "context_auto": 131_072,
            "context_length": 131_072,
        ])
        let loadedSame = ModelPageButtons.make(
            for: loaded,
            offers: [.unload(modelID: "m1")],
            chosenContext: 0,
            loadedContext: 131_072
        )
        #expect(loadedSame.main == .init(title: "Unload", offer: .unload(modelID: "m1"), isFilled: true))
        #expect(loadedSame.secondary == nil)
        #expect(!loadedSame.showsTrash)
        #expect(ModelPageModel.showsContextChooser(for: loaded))

        // Loaded after changing conversation length: filled Reload, quiet Unload beside it.
        let loadedChanged = ModelPageButtons.make(
            for: loaded,
            offers: [.unload(modelID: "m1")],
            chosenContext: 262_144,
            loadedContext: 131_072
        )
        #expect(loadedChanged.main == .init(title: "Reload with 256K", offer: .load(modelID: "m1", contextLength: 262_144), isFilled: true))
        #expect(loadedChanged.secondary == .init(title: "Unload", offer: .unload(modelID: "m1"), isFilled: false))
        #expect(!loadedChanged.showsTrash)

        // Loading: outlined Cancel, no Trash.
        let loading = try Made.model("m1", state: "loading", ["progress": 0.4])
        let loadingButtons = ModelPageButtons.make(
            for: loading,
            offers: [.cancelLoad(modelID: "m1")],
            chosenContext: 0,
            loadedContext: nil
        )
        #expect(loadingButtons.main == .init(title: "Cancel", offer: .cancelLoad(modelID: "m1"), isFilled: false))
        #expect(loadingButtons.secondary == nil)
        #expect(!loadingButtons.showsTrash)
        #expect(ModelPageModel.showsContextChooser(for: loading))

        // Downloading running: outlined Pause + quiet Cancel, no Trash, no context chooser.
        let dlRun = try Made.model("download:d1", state: "downloading", ["download_id": "d1"])
        let dlRunButtons = ModelPageButtons.make(
            for: dlRun,
            offers: [.pauseDownload(id: "d1", rowID: "download:d1"), .cancelDownload(id: "d1", rowID: "download:d1")],
            chosenContext: 0,
            loadedContext: nil
        )
        #expect(dlRunButtons.main == .init(title: "Pause", offer: .pauseDownload(id: "d1", rowID: "download:d1"), isFilled: false))
        #expect(dlRunButtons.secondary == .init(title: "Cancel", offer: .cancelDownload(id: "d1", rowID: "download:d1"), isFilled: false))
        #expect(!dlRunButtons.showsTrash)
        #expect(!ModelPageModel.showsContextChooser(for: dlRun))

        // Downloading paused: filled Resume + quiet Cancel.
        let dlPauseButtons = ModelPageButtons.make(
            for: dlRun,
            offers: [.resumeDownload(id: "d1", rowID: "download:d1"), .cancelDownload(id: "d1", rowID: "download:d1")],
            chosenContext: 0,
            loadedContext: nil
        )
        #expect(dlPauseButtons.main == .init(title: "Resume", offer: .resumeDownload(id: "d1", rowID: "download:d1"), isFilled: true))
        #expect(dlPauseButtons.secondary == .init(title: "Cancel", offer: .cancelDownload(id: "d1", rowID: "download:d1"), isFilled: false))

        // Incomplete with repo vs without repo.
        let incKnown = try Made.model("inc-1", state: "incomplete", ["repo": "org/m"])
        let incKnownButtons = ModelPageButtons.make(
            for: incKnown,
            offers: [.downloadRest(modelID: "inc-1", repo: "org/m")],
            chosenContext: 0,
            loadedContext: nil
        )
        #expect(incKnownButtons.main == .init(title: "Download the rest", offer: .downloadRest(modelID: "inc-1", repo: "org/m"), isFilled: true))
        #expect(incKnownButtons.showsTrash)

        let incUnknown = try Made.model("inc-2", state: "incomplete")
        let incUnknownButtons = ModelPageButtons.make(for: incUnknown, offers: [], chosenContext: 0, loadedContext: nil)
        #expect(incUnknownButtons.main == nil)
        #expect(incUnknownButtons.showsTrash)

        // No access: filled Open the setting + Trash.
        let noAccess = try Made.model("na-1", state: "no_access")
        let noAccessButtons = ModelPageButtons.make(
            for: noAccess,
            offers: [.openAccessSetting(modelID: "na-1")],
            chosenContext: 0,
            loadedContext: nil
        )
        #expect(noAccessButtons.main == .init(title: "Open the setting", offer: .openAccessSetting(modelID: "na-1"), isFilled: true))
        #expect(noAccessButtons.showsTrash)

        // Too large and unsupported: no main button, can Trash. Drive missing: no main, no Trash.
        let tooLarge = try Made.model("big", state: "too_large")
        let tooLargeButtons = ModelPageButtons.make(for: tooLarge, offers: [], chosenContext: 0, loadedContext: nil)
        #expect(tooLargeButtons.main == nil && tooLargeButtons.showsTrash)
        #expect(!ModelPageModel.showsContextChooser(for: tooLarge))

        let driveMissing = try Made.model("drive", state: "drive_missing")
        let driveButtons = ModelPageButtons.make(for: driveMissing, offers: [], chosenContext: 0, loadedContext: nil)
        #expect(driveButtons.main == nil && !driveButtons.showsTrash)

        // Older helper never offers Trash.
        let oldButtons = ModelPageButtons.make(
            for: ready,
            offers: [.load(modelID: "m1")],
            chosenContext: 0,
            loadedContext: nil,
            supportsLocalModels: false
        )
        #expect(oldButtons.main?.title == "Load" && !oldButtons.showsTrash)

        // iPhone omits the macOS-only privacy setting button while keeping Trash.
        let phoneNoAccessButtons = ModelPageButtons.make(
            for: noAccess,
            offers: [.openAccessSetting(modelID: "na-1")],
            chosenContext: 0,
            loadedContext: nil,
            device: .phone
        )
        #expect(phoneNoAccessButtons.main == nil && phoneNoAccessButtons.secondary == nil && phoneNoAccessButtons.showsTrash)
    }

    @Test func initialContextMatchesAutomaticOrCustomLoadedLength() throws {
        let ready = try Made.model("m1", state: "ready", ["context_auto": 131_072])
        #expect(ModelPageModel.initialContext(for: ready) == 0)

        let loadedAuto = try Made.model("m1", state: "loaded", ["context_auto": 131_072, "context_length": 131_072])
        #expect(ModelPageModel.initialContext(for: loadedAuto) == 0)

        let loadedCustom = try Made.model("m1", state: "loaded", ["context_auto": 131_072, "context_length": 262_144])
        #expect(ModelPageModel.initialContext(for: loadedCustom) == 262_144)

        let loadedFromNow = try Made.model("m1", state: "loaded", ["context_auto": 131_072])
        let now = ModelNow(modelID: "m1", displayName: "M1", state: .loaded, contextLength: 65_536)
        #expect(ModelPageModel.initialContext(for: loadedFromNow, now: now) == 65_536)
    }

    @Test func trashPromptSplitsQuestionWithoutDroppingWords() {
        let shared = TrashPrompt(TrashQuestion(
            modelID: "qwen",
            question: "Move Qwen 32B to the Trash? LM Studio will lose this model too. It uses 19.4 GB of disk space.",
            apps: ["LM Studio"]
        ))
        #expect(shared.title == "Move Qwen 32B to the Trash?")
        #expect(shared.note == "LM Studio will lose this model too. It uses 19.4 GB of disk space.")

        let noMark = TrashPrompt(TrashQuestion(modelID: "qwen", question: "This model uses 19.4 GB of disk space.", apps: []))
        #expect(noMark.title == "Move to Trash?")
        #expect(noMark.note == "This model uses 19.4 GB of disk space.")
    }

    // MARK: - Places summary

    @Test func placesSummaryDeduplicatesNamesAndCountsLeftOutFiles() {
        #expect(ModelPlacesSummary.line(places: []) == nil)

        let single = [ModelPlace(path: "/a", name: "LM Studio", kind: .app, leftOut: 0)]
        #expect(ModelPlacesSummary.line(places: single) == "Looked in LM Studio.")

        let duplicated = [
            ModelPlace(path: "/a", name: "LM Studio", kind: .app, leftOut: 1),
            ModelPlace(path: "/b", name: "LM Studio", kind: .app, leftOut: 0),
            ModelPlace(path: "/c", name: "Hugging Face", kind: .app, leftOut: 0),
        ]
        #expect(
            ModelPlacesSummary.line(places: duplicated)
                == "Looked in LM Studio and Hugging Face. 1 file left out because it isn’t a chat model."
        )

        let three = [
            ModelPlace(path: "/a", name: "LM Studio", leftOut: 0),
            ModelPlace(path: "/b", name: "Hugging Face", leftOut: 2),
            ModelPlace(path: "/c", name: "Ollama", leftOut: 1),
        ]
        #expect(
            ModelPlacesSummary.line(places: three)
                == "Looked in LM Studio, Hugging Face, and Ollama. 3 files left out because they aren’t chat models."
        )

        let four = three + [ModelPlace(path: "/d", name: "Hypergravity", leftOut: 0)]
        #expect(
            ModelPlacesSummary.line(places: four)
                == "Looked in LM Studio, Hugging Face, and 2 more. 3 files left out because they aren’t chat models."
        )
    }

    // MARK: - ModelsWork reload pre-unload and live loading updates

    @Test @MainActor func reloadingLoadedModelUnloadsFirstOnlyWhenShorterOrAutomatic() async throws {
        let helper = MadeUpModels()
        let loaded = try Made.model("m1", name: "Qwen 30B", state: "loaded", line: "Loaded", [
            "context_max": 1_048_576,
            "context_auto": 131_072,
            "context_length": 262_144,
        ])
        await helper.setModels([loaded])

        let work = ModelsWork(helper)
        await work.refresh()

        // Reloading with a shorter length unloads first even if liveLoading was already set.
        work.take(loading: LoadingModel(modelID: "m1", contextLength: 65_536, progress: 0))
        await work.do(.load(modelID: "m1", contextLength: 65_536))
        #expect(await helper.unloadCalls == 1)

        // Reloading with a longer length does not unload first.
        work.take(loading: LoadingModel(modelID: "m1", contextLength: 524_288, progress: 0))
        await work.do(.load(modelID: "m1", contextLength: 524_288))
        #expect(await helper.unloadCalls == 1)

        // Reloading with automatic (0) unloads first even with liveLoading set beforehand.
        work.take(loading: LoadingModel(modelID: "m1", contextLength: 0, progress: 0))
        await work.do(.load(modelID: "m1", contextLength: 0))
        #expect(await helper.unloadCalls == 2)
    }

    @Test @MainActor func liveLoadingAndTakeResponseKeepRowsAndCanRunAccurate() async throws {
        let helper = MadeUpModels()
        let work = ModelsWork(helper)
        let m1 = try Made.model("m1", name: "Qwen 30B", state: "ready", line: "Fits in memory")
        let m2 = try Made.model("m2", name: "Gemma 9B", state: "ready", line: "Fits in memory")
        let place = ModelPlace(path: "/Users/sam/.lmstudio/models", name: "LM Studio", kind: .app, leftOut: 2)
        await helper.setModels([m1, m2], places: [place])
        work.take(ModelsResponse(models: [m1, m2], places: [place], engines: ["mlx": EngineStatus(there: true)], looking: false))

        #expect(work.rows.count == 2)
        #expect(work.places == [place])
        #expect(work.canRun(.load(modelID: "m1")))
        #expect(work.canRun(.load(modelID: "m2")))

        // External loading reported via liveLoading disables Load on all other models.
        work.take(loading: LoadingModel(modelID: "m1", progress: 0.45))
        let loadingRow = try #require(work.rows.first { $0.id == "m1" })
        #expect(loadingRow.state == .loading)
        #expect(loadingRow.progress == 0.45)
        #expect(loadingRow.line == "Loading, 45%")
        #expect(work.offers(for: loadingRow) == [.cancelLoad(modelID: "m1")])
        #expect(work.isAnyModelLoading)
        #expect(work.canRun(.cancelLoad(modelID: "m1")))
        #expect(!work.canRun(.load(modelID: "m2")))

        // External loading reported via /api/status also disables Load until it finishes.
        work.take(loading: nil)
        work.take(try Made.status([
            "model": [
                "model_id": "m1",
                "display_name": "Qwen 30B",
                "state": "loading",
                "progress": 0.6,
                "line": "Loading, 60%",
            ],
        ]))
        #expect(work.isAnyModelLoading)
        #expect(!work.canRun(.load(modelID: "m2")))
        #expect(work.canRun(.cancelLoad(modelID: "m1")))

        // Once status reports loaded, other models can be loaded again.
        work.take(try Made.status([
            "model": [
                "model_id": "m1",
                "display_name": "Qwen 30B",
                "state": "loaded",
                "line": "Loaded",
            ],
        ]))
        #expect(!work.isAnyModelLoading)
        #expect(work.canRun(.load(modelID: "m2")))

        // clearNow immediately drops stale loaded status before the next poll arrives.
        work.clearNow()
        #expect(work.now == nil)
        #expect(work.rows.first { $0.id == "m1" }?.state == .ready)
    }

    @Test @MainActor func activeLoadSurvivesNonLoadingStatusAndFailedCancelKeepsLoadingActive() async throws {
        let helper = MadeUpModels()
        let m1 = try Made.model("m1", name: "Qwen 30B", state: "ready", line: "Fits in memory")
        let m2 = try Made.model("m2", name: "Gemma 9B", state: "ready", line: "Fits in memory")
        await helper.setModels([m1, m2])

        let loadGate = AsyncGate<LoadModelResponse>()
        await helper.setLoadHandler { _, _ in
            try await loadGate.wait()
        }
        await helper.setCancelLoadHandler {
            false
        }

        let work = ModelsWork(helper)
        await work.refresh()

        let task = Task { await work.do(.load(modelID: "m1")) }
        await waitUntil { await loadGate.isWaiting }
        #expect(work.rows.first { $0.id == "m1" }?.state == .loading)
        #expect(!work.canRun(.load(modelID: "m2")))

        // Stale non-loading status and list poll while load is starting must not flip m1 back to ready.
        work.take(try Made.status(["model": NSNull(), "loaded_models": []]))
        work.take(ModelsResponse(models: [m1, m2], places: [], engines: ["mlx": EngineStatus(there: true)], looking: false))
        #expect(work.rows.first { $0.id == "m1" }?.state == .loading)
        #expect(work.offers(for: try #require(work.rows.first { $0.id == "m1" })) == [.cancelLoad(modelID: "m1")])

        // A cancel that returns false must keep the active load visible and report false.
        let stoppedWhenFalse = await work.cancelLoad(for: "m1")
        #expect(!stoppedWhenFalse)
        #expect(work.isAnyModelLoading)
        #expect(work.rows.first { $0.id == "m1" }?.state == .loading)

        // A throwing cancel must also report false and leave the load active with the row error.
        await helper.setCancelLoadHandler {
            throw APIError.serverError(statusCode: 500, message: "Cancel failed")
        }
        let stoppedOnError = await work.cancelLoad(for: "m1")
        #expect(!stoppedOnError)
        #expect(work.problem(for: "m1") == "Cancel failed")
        #expect(work.isAnyModelLoading)

        // A succeeding cancel stops it cleanly and returns true.
        await helper.setCancelLoadHandler { true }
        let stopped = await work.cancelLoad(for: "m1")
        #expect(stopped)
        #expect(!work.isAnyModelLoading)

        // Starting a second load before the first unwinds keeps the second load active.
        let loadGate2 = AsyncGate<LoadModelResponse>()
        await helper.setLoadHandler { _, _ in
            try await loadGate2.wait()
        }
        let secondTask = Task { await work.do(.load(modelID: "m2", contextLength: 65_536)) }
        await waitUntil { await loadGate2.isWaiting }
        #expect(work.rows.first { $0.id == "m2" }?.state == .loading)

        await loadGate.resume(throwing: APIError.serverError(statusCode: 500, message: "Loading was stopped"))
        await task.value
        #expect(work.problem(for: "m1") == nil)
        #expect(work.isAnyModelLoading)
        #expect(work.rows.first { $0.id == "m2" }?.state == .loading)

        let loaded = try Made.model("m2", name: "Gemma 9B", state: "loaded", line: "Loaded", ["context_length": 65_536])
        await helper.setModels([m1, loaded])
        await loadGate2.resume(returning: LoadModelResponse(status: "loaded", modelID: "m2", contextLength: 65_536))
        await secondTask.value
        #expect(work.rows.first { $0.id == "m2" }?.state == .loaded)
        #expect(!work.isAnyModelLoading)
    }

    @Test func followTargetFollowsIncompleteThroughDownloadToArrivedModel() throws {
        let placeholder = try Made.model("download:d1", name: "Qwen 14B", state: "downloading", line: "Downloading, 2.0 of 8.0 GB", [
            "download_id": "d1",
            "repo": "org/qwen",
            "folder": "/Users/sam/Models/qwen",
        ])
        let arrived = try Made.model("qwen-14b", name: "Qwen 14B", state: "ready", line: "Fits in memory")
        let done = try Made.download("d1", repo: "org/qwen", name: "Qwen 14B", state: "done", [
            "model_id": "qwen-14b",
            "progress": 1.0,
        ])

        // Resuming an incomplete model replaces its ID with download:d1.
        #expect(
            ModelPageModel.followTarget(
                for: "qwen-14b",
                trackedDownloadID: "d1",
                rows: [placeholder],
                downloads: [],
                hasLoaded: true
            ) == .open("download:d1")
        )

        // Even before downloadID was seen, matching repo or folder follows the resumed download.
        #expect(
            ModelPageModel.followTarget(
                for: "qwen-14b",
                trackedDownloadID: nil,
                trackedRepo: "org/qwen",
                rows: [placeholder],
                downloads: [],
                hasLoaded: true
            ) == .open("download:d1")
        )
        #expect(
            ModelPageModel.followTarget(
                for: "qwen-14b",
                trackedDownloadID: nil,
                trackedFolder: "/Users/sam/Models/qwen",
                rows: [placeholder],
                downloads: [],
                hasLoaded: true
            ) == .open("download:d1")
        )

        // Finishing download:d1 follows it to qwen-14b.
        #expect(
            ModelPageModel.followTarget(
                for: "download:d1",
                rows: [arrived],
                downloads: [done],
                hasLoaded: true
            ) == .open("qwen-14b")
        )

        // Cancelling download:d1 closes instead of jumping to another download of the same repo.
        let otherPlaceholder = try Made.model("download:d2", name: "Qwen 14B 8-bit", state: "downloading", [
            "download_id": "d2",
            "repo": "org/qwen",
        ])
        #expect(
            ModelPageModel.followTarget(
                for: "download:d1",
                trackedRepo: "org/qwen",
                rows: [otherPlaceholder],
                downloads: [],
                hasLoaded: true
            ) == .close
        )

        // Before initial load, stay open instead of closing prematurely.
        #expect(
            ModelPageModel.followTarget(
                for: "qwen-14b",
                rows: [],
                downloads: [],
                hasLoaded: false
            ) == .stay
        )
    }

    // MARK: - Voice rules

    @Test func modelCopyFollowsVoiceRules() {
        let samples = [
            Copy.Models.back,
            Copy.Models.listHeading(on: .mac),
            Copy.Models.listHeading(on: .phone),
            Copy.Models.search,
            Copy.Models.searchLabel,
            Copy.Models.noMatch,
            Copy.Models.none,
            Copy.Models.looking,
            Copy.Models.getAModel,
            Copy.Models.getModelNote,
            Copy.Models.folders,
            Copy.Models.load,
            Copy.Models.unload,
            Copy.Models.cancel,
            Copy.Models.pause,
            Copy.Models.resume,
            Copy.Models.downloadRest,
            Copy.Models.openSetting,
            Copy.Models.busy,
            Copy.Models.noAccessOnMac,
            Copy.Models.getHelper("1.1 GB"),
            Copy.Models.getHelper(nil),
            Copy.Models.loaded,
            Copy.Models.loading,
            Copy.Models.loading(percent: 45),
            Copy.Models.reading,
            Copy.Models.reading(percent: 41),
            Copy.Models.writing,
            Copy.Models.writing(wordsPerSecond: 1),
            Copy.Models.writing(wordsPerSecond: 42),
            Copy.Models.preparing,
            Copy.Models.unloadsIn(minutes: 1),
            Copy.Models.unloadsIn(minutes: 12),
            Copy.Models.unloadsSoon,
            Copy.Models.sizeOnDisk,
            Copy.Models.memoryWhenLoaded,
            Copy.Models.longestConversation,
            Copy.Models.canUseTools,
            Copy.Models.thinksFirst,
            Copy.Models.canReadImages,
            Copy.Models.location,
            Copy.Models.sharedWith,
            Copy.Models.showInFinder,
            Copy.Models.yes,
            Copy.Models.no,
            Copy.Models.longestCapped(max: "1M", possible: "745K"),
            Copy.Models.longestPossible("512K"),
            Copy.Models.helperHeading,
            Copy.Models.helperNote,
            Copy.Models.moveToTrash,
            Copy.Models.trashTitle,
            Copy.Models.lookedIn("LM Studio and Hugging Face"),
            Copy.Models.leftOut(1),
            Copy.Models.leftOut(3),
        ]

        for text in samples {
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("--"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.contains("·"))
            #expect(!text.contains("/"))
            #expect(!text.contains("|"))
            #expect(!text.localizedCaseInsensitiveContains("token"))
            #expect(!text.localizedCaseInsensitiveContains("context"))
            #expect(!text.localizedCaseInsensitiveContains("quantization"))
            #expect(!text.localizedCaseInsensitiveContains("please"))
            #expect(!text.localizedCaseInsensitiveContains("successfully"))
        }
    }
}
