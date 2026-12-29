import Foundation
import Testing
@testable import Shared

private actor MadeUpFirstStartHelper: FirstStartHelper {
    var suggestedHandler: (@Sendable () async throws -> SuggestedFoldersResponse)?
    var startersHandler: (@Sendable (String) async throws -> FolderStartersResponse)?
    var workspacesHandler: (@Sendable (String?) async throws -> WorkspaceResponse)?

    private(set) var workspaceCalls = 0
    private(set) var startersPaths: [String] = []

    func setSuggestedHandler(_ handler: (@Sendable () async throws -> SuggestedFoldersResponse)?) {
        suggestedHandler = handler
    }

    func setStartersHandler(_ handler: (@Sendable (String) async throws -> FolderStartersResponse)?) {
        startersHandler = handler
    }

    func setWorkspacesHandler(_ handler: (@Sendable (String?) async throws -> WorkspaceResponse)?) {
        workspacesHandler = handler
    }

    func fetchSuggestedFolders() async throws -> SuggestedFoldersResponse {
        guard let suggestedHandler else { return SuggestedFoldersResponse() }
        return try await suggestedHandler()
    }

    func fetchFolderStarters(path: String) async throws -> FolderStartersResponse {
        startersPaths.append(path)
        guard let startersHandler else { return FolderStartersResponse(path: path) }
        return try await startersHandler(path)
    }

    func fetchWorkspaces(path: String?) async throws -> WorkspaceResponse {
        workspaceCalls += 1
        if let workspacesHandler { return try await workspacesHandler(path) }
        return WorkspaceResponse(currentPath: "/Users/sam", parentPath: "/Users", quickPaths: [], entries: [])
    }
}

struct FirstStartTests {
    private let claude = AgentInfo(id: "claude", name: "Claude Code", state: .ready)
    private let codex = AgentInfo(id: "codex", name: "Codex", state: .ready)
    private let antigravity = AgentInfo(id: "antigravity", name: "Antigravity", state: .ready)
    private let signedOutClaude = AgentInfo(id: "claude", name: "Claude Code", state: .signedOut)

    // MARK: - Initial load gate

    @Test func loadGateWaitsBeforeDecidingSetupVsReturning() throws {
        let session = try Made.session("s1")
        let readyModel = try Made.model("qwen-9b", name: "Qwen3.5 9B", state: "ready")
        let downloading = try Made.model("download:d1", name: "Qwen3.5 9B", state: "downloading")

        #expect(FirstStartState.layout(hasLoaded: false, sessions: [], agents: [], models: []) == .loading)
        #expect(FirstStartState.layout(hasLoaded: false, sessions: [session], agents: [claude], models: [readyModel]) == .loading)

        #expect(FirstStartState.layout(hasLoaded: true, sessions: [], agents: [claude], models: [readyModel]) == .fullSetup)
        #expect(FirstStartState.layout(hasLoaded: true, sessions: [session], agents: [signedOutClaude], models: [downloading]) == .fullSetup)
        #expect(FirstStartState.layout(hasLoaded: true, sessions: [session], agents: [claude], models: []) == .returning)
        #expect(FirstStartState.layout(hasLoaded: true, sessions: [session], agents: [], models: [readyModel]) == .returning)
    }

    // MARK: - Unified worker priority

    @Test func suggestedWorkerFollowsPriorityAndRejectsIneligibleModels() throws {
        let ready = try Made.model("qwen-ready", name: "Qwen Ready", state: "ready")
        let defaultReady = try Made.model("qwen-default", name: "Qwen Default", state: "ready")
        let loaded = try Made.model("qwen-loaded", name: "Qwen Loaded", state: "loaded")
        let fakeReadyPlaceholder = try Made.model("download:d9", name: "Fake", state: "ready")
        let downloading = try Made.model("qwen-dl", name: "Downloading", state: "downloading")
        let loading = try Made.model("qwen-loading", name: "Loading", state: "loading")
        let incomplete = try Made.model("qwen-inc", name: "Incomplete", state: "incomplete")
        let driveMissing = try Made.model("qwen-drive", name: "Drive Missing", state: "drive_missing")
        let noAccess = try Made.model("qwen-noaccess", name: "No Access", state: "no_access")
        let tooLarge = try Made.model("qwen-big", name: "Too Large", state: "too_large")
        let unsupported = try Made.model("qwen-unsup", name: "Unsupported", state: "unsupported")
        let ineligible = [
            fakeReadyPlaceholder, downloading, loading, incomplete,
            driveMissing, noAccess, tooLarge, unsupported,
        ]

        // 1. Last session's worker wins when still usable.
        let codexLast = [
            try Made.session("old", updated: "2026-12-24T10:00:00Z", with: ["agent_id": "local", "model_id": "qwen-loaded"]),
            try Made.session("new", updated: "2026-12-25T10:00:00Z", with: ["agent_id": "codex", "model_id": "default"]),
        ]
        #expect(
            FirstStartState.suggestedWorker(
                sessions: codexLast,
                agents: [claude, codex],
                models: [loaded, ready]
            ) == codex.worker
        )

        // Unusable last session (signed out agent or ineligible model) falls through to loaded model.
        let signedOutLast = try Made.session("s1", updated: "2026-12-25T10:00:00Z", with: ["agent_id": "claude", "model_id": "default"])
        let driveMissingLast = try Made.session("s2", updated: "2026-12-25T10:00:00Z", with: ["agent_id": "local", "model_id": "qwen-drive"])
        let placeholderLast = try Made.session("s3", updated: "2026-12-25T10:00:00Z", with: ["agent_id": "local", "model_id": "download:d9"])
        #expect(
            FirstStartState.suggestedWorker(
                sessions: [signedOutLast],
                agents: [signedOutClaude, codex],
                models: ineligible + [loaded, ready]
            ) == Worker(modelID: "qwen-loaded")
        )
        #expect(
            FirstStartState.suggestedWorker(
                sessions: [driveMissingLast],
                agents: [antigravity],
                models: ineligible + [loaded]
            ) == Worker(modelID: "qwen-loaded")
        )
        #expect(
            FirstStartState.suggestedWorker(
                sessions: [placeholderLast],
                agents: [antigravity],
                models: ineligible + [ready]
            ) == antigravity.worker
        )

        // 2. Loaded local model beats ready agents when there is no usable last session.
        #expect(
            FirstStartState.suggestedWorker(
                sessions: [],
                agents: [claude, codex, antigravity],
                models: ineligible + [ready, loaded]
            ) == Worker(modelID: "qwen-loaded")
        )

        // 3. Agent order is claude, codex, antigravity regardless of list order.
        #expect(
            FirstStartState.suggestedWorker(
                sessions: [],
                agents: [antigravity, codex, claude],
                models: ineligible + [ready]
            ) == claude.worker
        )
        #expect(
            FirstStartState.suggestedWorker(
                sessions: [],
                agents: [antigravity, codex, signedOutClaude],
                models: [ready]
            ) == codex.worker
        )
        #expect(
            FirstStartState.suggestedWorker(
                sessions: [],
                agents: [antigravity],
                models: [ready]
            ) == antigravity.worker
        )

        // 4. Default, then last-used, then first .ready fitting local model.
        #expect(
            FirstStartState.suggestedWorker(
                sessions: [],
                agents: [signedOutClaude],
                models: ineligible + [ready, defaultReady],
                defaultModelID: "qwen-default"
            ) == Worker(modelID: "qwen-default")
        )
        let localOlder = try Made.session("old-local", updated: "2026-12-20T10:00:00Z", with: ["agent_id": "local", "model_id": "qwen-default"])
        let deadNewer = try Made.session("dead-agent", updated: "2026-12-25T10:00:00Z", with: ["agent_id": "codex", "model_id": "default"])
        #expect(
            FirstStartState.suggestedWorker(
                sessions: [localOlder, deadNewer],
                agents: [],
                models: ineligible + [ready, defaultReady]
            ) == Worker(modelID: "qwen-default")
        )
        #expect(
            FirstStartState.suggestedWorker(
                sessions: [],
                agents: [],
                models: ineligible + [ready, defaultReady]
            ) == Worker(modelID: "qwen-ready")
        )

        // 5. No ready agent and no eligible local model returns nil.
        #expect(
            FirstStartState.suggestedWorker(
                sessions: [],
                agents: [signedOutClaude],
                models: ineligible
            ) == nil
        )
    }

    // MARK: - DownloadEstimate (decimal GB)

    @Test func downloadEstimateUsesDecimalGBAndTimeRange() throws {
        #expect(DownloadEstimate.sizeText(bytes: 0) == "")
        #expect(DownloadEstimate.sizeText(bytes: 6_000_000_000) == "6.0 GB")
        #expect(DownloadEstimate.sizeText(bytes: 17_400_000_000) == "17.4 GB")
        #expect(DownloadEstimate.sizeText(bytes: 99_940_000_000) == "99.9 GB")
        #expect(DownloadEstimate.sizeText(bytes: 99_950_000_000) == "100 GB")
        #expect(DownloadEstimate.sizeText(bytes: 120_000_000_000) == "120 GB")

        let sixGB = DownloadEstimate(bytes: 6_000_000_000)
        #expect(sixGB.minMinutes == 2)
        #expect(sixGB.maxMinutes == 10)
        #expect(!sixGB.isUnderOneMinute)
        #expect(sixGB.subtitle(on: .mac) == "Free model on this computer, 6.0 GB, about 2 to 10 min")
        #expect(sixGB.subtitle(on: .phone) == "Free model on your computer, 6.0 GB, about 2 to 10 min")

        let tiny = DownloadEstimate(bytes: 500_000_000)
        #expect(tiny.isUnderOneMinute)
        #expect(tiny.minMinutes == nil && tiny.maxMinutes == nil)
        #expect(tiny.subtitle(on: .mac) == "Free model on this computer, 0.5 GB, under 1 min")
        #expect(tiny.subtitle(on: .phone) == "Free model on your computer, 0.5 GB, under 1 min")

        let singleMinute = DownloadEstimate(bytes: 600_000_000)
        #expect(singleMinute.minMinutes == 1 && singleMinute.maxMinutes == 1)
        #expect(singleMinute.subtitle == "Free model on this computer, 0.6 GB, about 1 min")

        let zero = DownloadEstimate(bytes: 0)
        #expect(zero.subtitle == "")

        let withHelper = try Made.offer("org/qwen-9b", name: "Qwen3.5 9B", [
            "size_bytes": Int64(5_000_000_000),
            "helper_bytes": Int64(1_000_000_000),
        ])
        let offerEstimate = DownloadEstimate(offer: withHelper)
        #expect(offerEstimate.bytes == 6_000_000_000)
        #expect(offerEstimate.sizeText == "6.0 GB")
    }

    // MARK: - SuggestedModelRow (409, empty, room_line, gated, normal)

    @Test func suggestedModelRowCoversOffersGatedRoomLineEmptyAnd409() throws {
        let fitting = try Made.offer("org/qwen-9b", name: "Qwen3.5 9B", [
            "variant": "qwen-9b-4bit",
            "size_bytes": Int64(6_000_000_000),
        ])
        guard case let .offer(_, name, subtitle, estimate, action) = SuggestedModelRow.make(offers: [fitting]) else {
            Issue.record("expected normal offer row")
            return
        }
        let wrongSize = try Made.offer("org/large", name: "Large", [
            "variant": "large", "fit": "yes",
            "variants": [["repo": "org/large", "variant": "large", "fit": "no", "size_bytes": 10000]]
        ])
        #expect(SuggestedModelRow.make(offers: [wrongSize, fitting]) == SuggestedModelRow.make(offers: [fitting]))
        #expect(name == "Qwen3.5 9B")
        #expect(subtitle == "Free model on this computer, 6.0 GB, about 2 to 10 min")
        #expect(estimate.sizeText == "6.0 GB")
        #expect(action == .get(repo: "org/qwen-9b", variant: "qwen-9b-4bit"))

        let gated = try Made.offer("meta/llama", name: "Llama", [
            "gated": true,
            "gated_line": "Accept the license on huggingface.co first.",
            "page": "https://huggingface.co/meta/llama",
        ])
        guard case let .offer(_, _, gatedSub, _, gatedAction) = SuggestedModelRow.make(offers: [gated]) else {
            Issue.record("expected gated offer row")
            return
        }
        #expect(gatedSub == "Accept the license on huggingface.co first.")
        #expect(gatedAction == .openPage(URL(string: "https://huggingface.co/meta/llama")!))

        let gatedFallback = try Made.offer("meta/private", name: "Private", ["gated": true])
        guard case let .offer(_, _, fallbackSub, _, _) = SuggestedModelRow.make(offers: [gatedFallback]) else {
            Issue.record("expected gated fallback offer row")
            return
        }
        #expect(fallbackSub == Copy.Models.gatedLine)

        let noRoom = try Made.offer("org/qwen-9b", name: "Qwen3.5 9B", [
            "gated": true,
            "room_line": "This download needs 6.0 GB of disk space. Only 2.0 GB is free.",
        ])
        guard case let .offer(_, _, roomSub, _, roomAction) = SuggestedModelRow.make(offers: [noRoom]) else {
            Issue.record("expected room_line offer row")
            return
        }
        #expect(roomSub == "This download needs 6.0 GB of disk space. Only 2.0 GB is free.")
        #expect(roomAction == nil)

        // Too-large suggestions are skipped on first start.
        let tooLarge = try Made.offer("org/huge", name: "Huge", ["fit": "no"])
        #expect(
            SuggestedModelRow.make(offers: [tooLarge], line: "Not enough memory on your Mac for suggested models")
                == .unavailable(line: "Not enough memory on your Mac for suggested models")
        )

        #expect(
            SuggestedModelRow.make(offers: [], line: "Not enough memory on your Mac for suggested models")
                == .unavailable(line: "Not enough memory on your Mac for suggested models")
        )
        #expect(
            SuggestedModelRow.make(offers: [], line: nil, device: .mac)
                == .unavailable(line: "No suggested models fit this computer.")
        )
        #expect(
            SuggestedModelRow.make(offers: [], line: nil, device: .phone)
                == .unavailable(line: "No suggested models fit your computer.")
        )

        let engineError = APIError.serverError(statusCode: 409, message: "Required component isn’t installed")
        #expect(SuggestedModelRow.isLocalEngineUnavailable(engineError))
        #expect(!SuggestedModelRow.isLocalEngineUnavailable(APIError.networkError("Offline")))
        #expect(
            SuggestedModelRow.make(offers: [], error: engineError)
                == .unavailable(line: "Required component isn’t installed")
        )
        #expect(
            SuggestedModelRow.make(offers: [], error: APIError.serverError(statusCode: 409, message: ""), device: .mac)
                == .unavailable(line: "Models on this computer aren’t available yet.")
        )
        #expect(
            SuggestedModelRow.make(offers: [], error: APIError.serverError(statusCode: 409, message: ""), device: .phone)
                == .unavailable(line: "Models on your computer aren’t available yet.")
        )
        guard case let .offer(_, _, phoneSub, _, _) = SuggestedModelRow.make(offers: [fitting], device: .phone) else {
            Issue.record("expected phone offer row")
            return
        }
        #expect(phoneSub == "Free model on your computer, 6.0 GB, about 2 to 10 min")
    }

    // MARK: - QueuedStart lifecycle

    @Test @MainActor func queuedStartChecksKeysInEveryModeAndTracksFullDraft() throws {
        let download = try Made.download("d1", repo: "org/qwen-9b", name: "Qwen3.5 9B", state: "running", [
            "variant": "4bit",
        ])
        let baseDraft = QueuedStart.Draft(
            folder: "/Users/sam/Developer/harbor-api",
            mode: .agent,
            text: "Explain how this project works",
            pictures: ["data:image/jpeg;base64,abc"],
            ownCopy: true,
            sandbox: .readOnly,
            effort: .high,
            contextLength: 65_536,
            approvesAll: true
        )
        let keys = KeyWatch()

        // Empty draft or missing folder cannot arm.
        let empty = QueuedStart.Draft(folder: "/Users/sam/Developer/harbor-api", text: "   ")
        #expect(QueuedStart.arm(download: download, draft: empty, keys: keys) == .emptyDraft)
        let noFolder = QueuedStart.Draft(folder: " ", text: "Hi")
        #expect(QueuedStart.arm(download: download, draft: noFolder, keys: keys) == .emptyDraft)

        // Failed, cancelled, and helper downloads cannot arm; paused/offline arm as paused.
        let failedDL = try Made.download("d-fail", repo: "org/qwen-9b", name: "Qwen3.5 9B", state: "failed")
        let cancelledDL = try Made.download("d-cancel", repo: "org/qwen-9b", name: "Qwen3.5 9B", state: "cancelled")
        let helperDL = try Made.download("h1", repo: "org/helper", name: "Helper", state: "running", ["helper_of": "m1"])
        #expect(QueuedStart.arm(download: failedDL, draft: baseDraft, keys: KeyWatch()) == .unavailableDownload)
        #expect(QueuedStart.arm(download: cancelledDL, draft: baseDraft, keys: KeyWatch()) == .unavailableDownload)
        #expect(QueuedStart.arm(download: helperDL, draft: baseDraft, keys: KeyWatch()) == .unavailableDownload)

        let pausedDL = try Made.download("d-pause", repo: "org/qwen-9b", name: "Qwen3.5 9B", state: "paused")
        guard case let .armed(armedPaused) = QueuedStart.arm(download: pausedDL, draft: baseDraft, keys: KeyWatch()) else {
            Issue.record("expected paused download to arm as paused")
            return
        }
        #expect(armedPaused.isPaused)
        #expect(!armedPaused.isArmed)
        #expect(armedPaused.statusLine == "Waiting for Qwen3.5 9B download to resume")

        let offlineDL = try Made.download("d-off", repo: "org/qwen-9b", name: "Qwen3.5 9B", state: "offline")
        guard case let .armed(armedOffline) = QueuedStart.arm(download: offlineDL, draft: baseDraft, keys: KeyWatch()) else {
            Issue.record("expected offline download to arm as paused")
            return
        }
        #expect(armedOffline.isPaused)

        // Secret key blocks arming until the user explicitly leaves it.
        var secretDraft = baseDraft
        secretDraft.text = "Use sk_test_1234567890abcdefghij"
        #expect(QueuedStart.arm(download: download, draft: secretDraft, keys: keys) == .needsKeyReview)
        #expect(keys.hasStopped)
        keys.leave(secretDraft.text)

        // Auto needs only the key check. Bypass must still stop at that check.
        secretDraft.mode = .bypass
        #expect(QueuedStart.arm(download: download, draft: secretDraft, keys: KeyWatch()) == .needsKeyReview)
        secretDraft.mode = .auto
        guard case let .armed(queued) = QueuedStart.arm(download: download, draft: secretDraft, keys: keys) else {
            Issue.record("expected Auto to arm after key review")
            return
        }
        #expect(queued.downloadID == "d1")
        #expect(queued.repo == "org/qwen-9b")
        #expect(queued.variant == "4bit")
        #expect(queued.modelName == "Qwen3.5 9B")
        #expect(queued.draft == secretDraft)
        #expect(queued.isArmed)
        #expect(queued.statusLine == "Starting when Qwen3.5 9B is ready")

        // Editing any draft field or switching worker disarms while caller keeps edits.
        let dlWorker = Worker(modelID: "download:d1")
        #expect(!queued.shouldDisarm(draft: secretDraft, selectedWorker: dlWorker))
        #expect(!queued.shouldDisarm(draft: secretDraft, selectedWorker: nil))
        #expect(queued.shouldDisarm(draft: secretDraft, selectedWorker: claude.worker))
        #expect(queued.shouldDisarm(draft: secretDraft, selectedWorker: Worker(modelID: "other")))

        var edited = secretDraft
        edited.text += "!"
        #expect(queued.shouldDisarm(draft: edited, selectedWorker: dlWorker))
        edited = secretDraft; edited.pictures.append("data:image/jpeg;base64,def")
        #expect(queued.shouldDisarm(draft: edited, selectedWorker: dlWorker))
        edited = secretDraft; edited.folder = "/Users/sam/Developer/other"
        #expect(queued.shouldDisarm(draft: edited, selectedWorker: dlWorker))
        edited = secretDraft; edited.mode = .ask
        #expect(queued.shouldDisarm(draft: edited, selectedWorker: dlWorker))
        edited = secretDraft; edited.ownCopy = false
        #expect(queued.shouldDisarm(draft: edited, selectedWorker: dlWorker))
        edited = secretDraft; edited.sandbox = .unrestricted
        #expect(queued.shouldDisarm(draft: edited, selectedWorker: dlWorker))
        edited = secretDraft; edited.effort = .low
        #expect(queued.shouldDisarm(draft: edited, selectedWorker: dlWorker))
        edited = secretDraft; edited.contextLength = 0
        #expect(queued.shouldDisarm(draft: edited, selectedWorker: dlWorker))
        edited = secretDraft; edited.approvesAll = false
        #expect(queued.shouldDisarm(draft: edited, selectedWorker: dlWorker))
    }

    @Test func queuedStartHandlesPauseResumeArrivalAndFailure() throws {
        var queued = QueuedStart(
            downloadID: "d1",
            repo: "org/qwen-9b",
            variant: "4bit",
            modelName: "Qwen3.5 9B",
            draft: QueuedStart.Draft(folder: "/Users/sam/Developer/harbor-api", text: "Fix checks")
        )

        let paused = try Made.download("d1", repo: "org/qwen-9b", name: "Qwen3.5 9B", state: "paused")
        #expect(queued.update(downloads: [paused], models: []) == .paused)
        #expect(queued.isPaused)
        #expect(!queued.isArmed)
        #expect(queued.shouldKeepWatchingModels)
        #expect(queued.startWorker == nil)
        #expect(queued.statusLine == "Waiting for Qwen3.5 9B download to resume")

        let offline = try Made.download("d1", repo: "org/qwen-9b", name: "Qwen3.5 9B", state: "offline")
        #expect(queued.update(downloads: [offline], models: []) == .paused)

        let running = try Made.download("d1", repo: "org/qwen-9b", name: "Qwen3.5 9B", state: "running")
        #expect(queued.update(downloads: [running], models: []) == .waiting)
        #expect(queued.isArmed)

        // Done without a real arrived modelID in refreshed models must keep waiting.
        let doneNoID = try Made.download("d1", repo: "org/qwen-9b", name: "Qwen3.5 9B", state: "done")
        #expect(queued.update(downloads: [doneNoID], models: []) == .waiting)

        let doneFakeID = try Made.download("d1", repo: "org/qwen-9b", name: "Qwen3.5 9B", state: "done", ["model_id": "download:d1"])
        let fakeReady = try Made.model("download:d1", name: "Qwen3.5 9B", state: "ready")
        #expect(queued.update(downloads: [doneFakeID], models: [fakeReady]) == .waiting)
        #expect(queued.startWorker == nil)

        let doneArrived = try Made.download("d1", repo: "org/qwen-9b", name: "Qwen3.5 9B", state: "done", ["model_id": "qwen-9b"])
        #expect(queued.update(downloads: [doneArrived], models: []) == .waiting)

        let stillLoading = try Made.model("qwen-9b", name: "Qwen3.5 9B", state: "loading")
        #expect(queued.update(downloads: [doneArrived], models: [stillLoading]) == .waiting)

        let ready = try Made.model("qwen-9b", name: "Qwen3.5 9B", state: "ready")
        #expect(queued.update(downloads: [doneArrived], models: [ready]) == .readyToStart(modelID: "qwen-9b"))
        #expect(queued.startWorker == Worker(modelID: "qwen-9b"))

        // Failure stays cancelled even after later polls drop the ID from downloads and cancelledDownloadIDs.
        let expectedReason = "Session not started because Qwen3.5 9B didn’t finish downloading."
        let failed = try Made.download("d1", repo: "org/qwen-9b", name: "Qwen3.5 9B", state: "failed")
        var failedQueued = QueuedStart(
            downloadID: "d1", repo: "org/qwen-9b", modelName: "Qwen3.5 9B", draft: queued.draft
        )
        #expect(failedQueued.update(downloads: [failed], models: []) == .cancelled(reason: expectedReason))
        #expect(!failedQueued.shouldKeepWatchingModels)
        #expect(failedQueued.statusLine == expectedReason)
        #expect(failedQueued.update(downloads: [], cancelledDownloadIDs: [], models: []) == .cancelled(reason: expectedReason))

        var cancelledQueued = QueuedStart(
            downloadID: "d1", repo: "org/qwen-9b", modelName: "Qwen3.5 9B", draft: queued.draft
        )
        #expect(cancelledQueued.update(downloads: [], cancelledDownloadIDs: ["d1"], models: []) == .cancelled(reason: expectedReason))
        #expect(cancelledQueued.update(downloads: [], cancelledDownloadIDs: [], models: []) == .cancelled(reason: expectedReason))

        // Disappearing from a freshly loaded download list cancels instead of polling forever.
        var removedQueued = QueuedStart(
            downloadID: "d1", repo: "org/qwen-9b", modelName: "Qwen3.5 9B", draft: queued.draft
        )
        #expect(removedQueued.update(downloads: [], models: [], hasLoadedDownloads: true) == .cancelled(reason: expectedReason))
        #expect(!removedQueued.shouldKeepWatchingModels)

        // Done with missing model_id after models refreshed cancels cleanly.
        var missingIDQueued = QueuedStart(
            downloadID: "d1", repo: "org/qwen-9b", modelName: "Qwen3.5 9B", draft: queued.draft
        )
        #expect(missingIDQueued.update(downloads: [doneNoID], models: [], hasLoadedModels: true) == .cancelled(reason: expectedReason))
        #expect(!missingIDQueued.shouldKeepWatchingModels)

        // Done whose arrived model lands in a non-transient ineligible state cancels with its line.
        let tooLargeModel = try Made.model(
            "qwen-9b", name: "Qwen3.5 9B", state: "too_large", line: "Too large for your Mac’s memory"
        )
        var tooLargeQueued = QueuedStart(
            downloadID: "d1", repo: "org/qwen-9b", modelName: "Qwen3.5 9B", draft: queued.draft
        )
        #expect(
            tooLargeQueued.update(downloads: [doneArrived], models: [tooLargeModel])
                == .cancelled(reason: "Too large for your Mac’s memory")
        )
        #expect(!tooLargeQueued.shouldKeepWatchingModels)

        // A ready model with fits_in_memory == false is ineligible across all first-start checks.
        let readyButTooLarge = try Made.model("qwen-9b", name: "Qwen3.5 9B", state: "ready", ["fits_in_memory": false])
        #expect(!FirstStartState.isEligibleLocalModel(readyButTooLarge))
        #expect(!FirstStartState.hasEligibleWorker(agents: [], models: [readyButTooLarge]))
        #expect(FirstStartState.suggestedWorker(sessions: [], agents: [], models: [readyButTooLarge]) == nil)
        #expect(!MacReadySummary(agents: [], models: [readyButTooLarge]).isReady)
        var readyNoFitQueued = QueuedStart(
            downloadID: "d1", repo: "org/qwen-9b", modelName: "Qwen3.5 9B", draft: queued.draft
        )
        #expect(readyNoFitQueued.update(downloads: [doneArrived], models: [readyButTooLarge]) == .cancelled(reason: expectedReason))
    }

    // MARK: - MacReadySummary & PermissionHint

    @Test func macReadySummaryCountsOnlyReadyAgentsAndEligibleModels() throws {
        let ineligible = [
            try Made.model("download:d1", state: "ready"),
            try Made.model("m-dl", state: "downloading"),
            try Made.model("m-inc", state: "incomplete"),
            try Made.model("m-drive", state: "drive_missing"),
            try Made.model("m-access", state: "no_access"),
            try Made.model("m-big", state: "too_large"),
            try Made.model("m-unsup", state: "unsupported"),
            try Made.model("m-loading", state: "loading"),
        ]
        let empty = MacReadySummary(agents: [signedOutClaude], models: ineligible)
        // Nothing is said to be missing before that is certain.
        #expect(empty.line(isCertain: false) == nil && empty.line(isCertain: true) == Copy.FirstStart.noAgentOrModel)
        #expect(!empty.isReady)
        #expect(empty.sidebarSubtitle == "Not set up yet")
        #expect(empty.pairRow == .init(
            title: "No agent or model ready",
            note: "Sign in to an agent or download a model on your computer.",
            isReady: false
        ))

        let oneAgent = MacReadySummary(agents: [signedOutClaude, codex], models: ineligible)
        #expect(oneAgent.line(isCertain: false) == Copy.FirstStart.agentReady(codex.name))
        #expect(oneAgent.sidebarSubtitle == "Codex ready")
        #expect(oneAgent.pairRow == .init(title: "Ready to work", note: "1 agent ready", isReady: true))

        let readyModel = try Made.model("qwen-9b", state: "ready")
        let loadedModel = try Made.model("gemma-12b", state: "loaded")
        let twoEach = MacReadySummary(agents: [claude, codex, antigravity], models: ineligible + [readyModel, loadedModel])
        #expect(twoEach.readyAgentCount == 3)
        #expect(twoEach.readyModelCount == 2)
        #expect(twoEach.sidebarSubtitle == "3 agents ready")
        #expect(twoEach.pairRow == .init(title: "Ready to work", note: "3 agents ready, 2 models ready", isReady: true))

        let modelsOnly = MacReadySummary(agents: [], models: [readyModel])
        #expect(modelsOnly.sidebarSubtitle == "1 model ready")
        #expect(modelsOnly.pairRow == .init(title: "Ready to work", note: "1 model ready", isReady: true))
    }

    @Test func permissionHintsMatchContractCopy() {
        #expect(PermissionHint.macFolders.text == "macOS may ask for access so Hypergravity can read and edit files there.")
        #expect(PermissionHint.macDrives.text == "macOS may ask for drive access so Hypergravity can read projects or models there.")
        #expect(PermissionHint.macLocalNetwork.text == "macOS may ask for local network access so your iPhone can connect on Wi-Fi.")
        #expect(PermissionHint.iosCamera.text == "Your camera is only used to scan the QR code.")
        #expect(PermissionHint.iosLocalNetwork.text == "iOS may ask for local network access to reach your computer on Wi-Fi.")
    }

    // MARK: - Folders, starters, decoding, and 404 fallbacks

    @Test func suggestedFoldersAndStartersDecodeKindlyForOlderAndNewerHelpers() throws {
        let foldersJSON = """
        {
          "folders": [
            {
              "path": "/Users/sam/Developer/harbor-api",
              "name": "harbor-api",
              "short_path": "~/Developer/harbor-api",
              "has_git": true,
              "open_files": 3,
              "kind": "code",
              "updated_at": "2026-12-25T17:40:02Z",
              "source": "session"
            },
            {
              "path": "/Users/sam/Developer/my-site",
              "open_files": null,
              "kind": "future_kind",
              "source": "future_source"
            }
          ],
          "looking": true
        }
        """
        let decodedFolders = try JSONDecoder().decode(SuggestedFoldersResponse.self, from: Data(foldersJSON.utf8))
        #expect(decodedFolders.looking)
        #expect(decodedFolders.folders.count == 2)
        #expect(FirstStartState.folderSubtitle(for: decodedFolders.folders[0]) == "~/Developer/harbor-api, 3 uncommitted changes")
        #expect(FirstStartState.folderSubtitle(for: decodedFolders.folders[0], compact: true) == "3 uncommitted changes")
        #expect(decodedFolders.folders[1].name == "my-site")
        #expect(decodedFolders.folders[1].shortPath == "~/Developer/my-site")
        #expect(decodedFolders.folders[1].openFiles == nil)
        #expect(decodedFolders.folders[1].kind == .other)
        #expect(decodedFolders.folders[1].source == .recent)
        #expect(FirstStartState.folderSubtitle(for: decodedFolders.folders[1]) == "~/Developer/my-site")

        let startersJSON = """
        {
          "path": "/Users/sam/Developer/harbor-api",
          "starters": [
            {},
            {"id": "missing-rest"},
            {"id": "blank", "label": " ", "prompt": "Run checks.", "mode": "ask"},
            {"id": "one", "label": "Explain why a check fails", "prompt": "Run checks.", "mode": "future_mode"},
            {"id": "two", "label": "Fix it", "prompt": "Fix it.", "mode": "auto"},
            {"id": "three", "label": "Plan it", "prompt": "Plan it.", "mode": "plan"},
            {"id": "four", "label": "Edit it", "prompt": "Edit it.", "mode": "agent"}
          ]
        }
        """
        let decodedStarters = try JSONDecoder().decode(FolderStartersResponse.self, from: Data(startersJSON.utf8))
        #expect(decodedStarters.starters.map(\.id) == ["one", "two", "three", "four"])
        #expect(decodedStarters.starters.map(\.mode) == [.ask, .ask, .ask, .agent])
        #expect(decodedStarters.hasGit == false)
        #expect(decodedStarters.kind == .other)
    }

    @Test func fallbacksTriggerOnlyOn404AndDeterministicStartersAlwaysReturnThree() async throws {
        let helper = MadeUpFirstStartHelper()

        // 404 on /api/workspaces/suggested falls back to recent paths without querying workspaces.
        await helper.setSuggestedHandler {
            throw APIError.serverError(statusCode: 404, message: "Not Found")
        }
        let macFallback = try await helper.loadSuggestedFolders(
            fallbackPaths: ["/Users/sam/Developer/a", "/Users/sam/Developer/a", "/Users/sam/Developer/b"],
            useQuickPaths: true
        )
        #expect(!macFallback.isSupported)
        #expect(macFallback.folders.map(\.path) == ["/Users/sam/Developer/a", "/Users/sam/Developer/b"])
        #expect(await helper.workspaceCalls == 0)

        // With empty recent paths and useQuickPaths enabled, iPhone falls back to quick_paths.
        await helper.setWorkspacesHandler { _ in
            WorkspaceResponse(
                currentPath: "/Users/sam",
                parentPath: "/Users",
                quickPaths: [QuickPath(name: "Developer", path: "/Users/sam/Developer")],
                entries: []
            )
        }
        let phoneFallback = try await helper.loadSuggestedFolders(fallbackPaths: [], useQuickPaths: true)
        #expect(!phoneFallback.isSupported)
        #expect(phoneFallback.folders.map(\.path) == ["/Users/sam/Developer"])
        #expect(await helper.workspaceCalls == 1)

        // Cancellation and 401 during quick_paths fallback must propagate rather than look empty.
        await helper.setWorkspacesHandler { _ in throw CancellationError() }
        await #expect(throws: CancellationError.self) {
            _ = try await helper.loadSuggestedFolders(fallbackPaths: [], useQuickPaths: true)
        }
        await helper.setWorkspacesHandler { _ in throw APIError.unauthorized }
        await #expect(throws: APIError.self) {
            _ = try await helper.loadSuggestedFolders(fallbackPaths: [], useQuickPaths: true)
        }

        // Non-positive limits return empty fallback lists.
        #expect(FirstStartState.fallbackFolders(from: ["/Users/sam/Developer/a"], limit: 0).isEmpty)
        #expect(
            FirstStartState.fallbackFolders(
                from: [],
                quickPaths: [QuickPath(name: "Developer", path: "/Users/sam/Developer")],
                limit: 0
            ).isEmpty
        )

        // Non-404 errors on /api/workspaces/suggested still propagate.
        await helper.setSuggestedHandler {
            throw APIError.forbidden("Not allowed.")
        }
        await #expect(throws: APIError.self) {
            _ = try await helper.loadSuggestedFolders(fallbackPaths: ["/Users/sam/Developer/a"])
        }

        // Missing-route 404 on /api/workspaces/starters falls back to three deterministic starters.
        await helper.setStartersHandler { _ in
            throw APIError.serverError(statusCode: 404, message: "Not Found")
        }
        let webStarters = try await helper.loadFolderStarters(for: "/Users/sam/Developer/site", kind: .web, openFiles: 1)
        #expect(!webStarters.isSupported)
        #expect(webStarters.starters.count == 3)
        #expect(webStarters.starters[0].label == "Continue with my 1 uncommitted change")
        #expect(webStarters.starters[1].label == "Change the colors on the main page")

        // Path-specific 404 and 403 must NOT pretend the helper is outdated.
        await helper.setStartersHandler { _ in
            throw APIError.serverError(statusCode: 404, message: "Folder not found.")
        }
        await #expect(throws: APIError.self) {
            _ = try await helper.loadFolderStarters(for: "/Users/sam/Developer/gone")
        }
        await helper.setStartersHandler { _ in
            throw APIError.forbidden("This folder isn’t a known project.")
        }
        await #expect(throws: APIError.self) {
            _ = try await helper.loadFolderStarters(for: "/Users/sam/.ssh")
        }

        let cases: [FolderStartersResponse] = [
            FirstStartState.fallbackStarters(for: "/a", kind: .empty),
            FirstStartState.fallbackStarters(for: "/b", kind: .web),
            FirstStartState.fallbackStarters(for: "/c", kind: .code, openFiles: 3, hasChecks: true),
            FirstStartState.fallbackStarters(for: "/d", kind: .code, hasChecks: true),
            FirstStartState.fallbackStarters(for: "/e", kind: .docs, openFiles: 2),
            FirstStartState.fallbackStarters(for: "/f", kind: .other),
        ]
        for response in cases {
            #expect(response.starters.count == 3)
            for starter in response.starters {
                #expect(starter.label.count <= 46)
                #expect(!starter.prompt.isEmpty)
            }
        }
    }

    // MARK: - .phone filtering on ModelsWork and GetModelRow

    @Test @MainActor func phoneFilteringOmitsOpenAccessSettingOnModelsWorkAndGetModelRow() async throws {
        let helper = MadeUpModels()
        let noAccess = try Made.model("na-1", name: "Blocked Model", state: "no_access")
        let ready = try Made.model("r-1", name: "Ready Model", state: "ready")
        await helper.setModels([noAccess, ready])

        let macWork = ModelsWork(helper, device: .mac)
        let phoneWork = ModelsWork(helper, device: .phone)

        #expect(macWork.offers(for: noAccess) == [.openAccessSetting(modelID: "na-1")])
        #expect(macWork.offers(for: noAccess, device: .phone).isEmpty)
        #expect(phoneWork.offers(for: noAccess).isEmpty)
        #expect(phoneWork.offers(for: noAccess, device: .mac) == [.openAccessSetting(modelID: "na-1")])
        #expect(phoneWork.offers(for: ready) == [.load(modelID: "r-1")])

        var openedSettings = false
        phoneWork.onOpenAccessSetting = { openedSettings = true }
        let outcome = await phoneWork.runOffer(.openAccessSetting(modelID: "na-1"))
        #expect(outcome == .failed)
        #expect(!openedSettings)

        let offer = try Made.offer("org/blocked", name: "Blocked Model", [
            "have": "yes",
            "model_id": "na-1",
        ])
        guard case let .model(macRow) = GetModelRow.make(
            offer: offer,
            rows: [noAccess],
            hasLoadedModels: true,
            device: .mac
        ) else {
            Issue.record("expected model row on mac")
            return
        }
        #expect(macRow.offers == [.openAccessSetting(modelID: "na-1")])

        guard case let .model(phoneRow) = GetModelRow.make(
            offer: offer,
            rows: [noAccess],
            hasLoadedModels: true,
            device: .phone
        ) else {
            Issue.record("expected model row on phone")
            return
        }
        #expect(phoneRow.offers.isEmpty)
    }

    // MARK: - Voice rules

    @Test func firstStartCopyFollowsVoiceRules() {
        let samples = [
            Copy.FirstStart.whoHeading,
            Copy.FirstStart.whereHeading,
            Copy.FirstStart.startersHeading,
            Copy.FirstStart.prompt,
            Copy.FirstStart.chooseFolder,
            Copy.FirstStart.noAgent,
            Copy.FirstStart.suggestedModel(size: "6.0 GB", minMinutes: 2, maxMinutes: 10, on: .mac),
            Copy.FirstStart.suggestedModel(size: "6.0 GB", minMinutes: 2, maxMinutes: 10, on: .phone),
            Copy.FirstStart.suggestedModelUnderMinute(size: "0.5 GB", on: .mac),
            Copy.FirstStart.suggestedModelUnderMinute(size: "0.5 GB", on: .phone),
            Copy.FirstStart.moreModels,
            Copy.FirstStart.noSuggestedModels(on: .mac),
            Copy.FirstStart.noSuggestedModels(on: .phone),
            Copy.FirstStart.localModelsUnavailable(on: .mac),
            Copy.FirstStart.localModelsUnavailable(on: .phone),
            Copy.FirstStart.startWhenReady,
            Copy.FirstStart.startsWhenReady("Qwen3.5 9B"),
            Copy.FirstStart.waitingForDownload("Qwen3.5 9B"),
            Copy.FirstStart.notStartedDownloadFailed("Qwen3.5 9B"),
            Copy.FirstStart.uncommittedChanges(1),
            Copy.FirstStart.uncommittedChanges(3),
            Copy.FirstStart.lookingForFolders,
            Copy.FirstStart.macFoldersHint,
            Copy.FirstStart.macDrivesHint,
            Copy.FirstStart.macLocalNetworkHint,
            Copy.FirstStart.iosCameraHint,
            Copy.FirstStart.iosLocalNetworkHint,
            Copy.FirstStart.pairMacRequirement,
            Copy.FirstStart.agentsHeading,
            Copy.FirstStart.updateMacForAgents,
            Copy.FirstStart.noAgentsFound,
            Copy.FirstStart.agentsLoadFailed,
            Copy.FirstStart.noAgentOrModel,
            Copy.FirstStart.agentReady("Codex"),
            Copy.FirstStart.agentsReady(2),
            Copy.FirstStart.modelsReady(1),
            Copy.FirstStart.modelsReady(3),
            Copy.FirstStart.pairReadyTitle,
            Copy.FirstStart.pairNotReadyTitle,
            Copy.FirstStart.pairNotReadyNote,
        ]

        let starterSamples = [
            FirstStartState.fallbackStarters(for: "/a", kind: .empty),
            FirstStartState.fallbackStarters(for: "/b", kind: .web, openFiles: 2),
            FirstStartState.fallbackStarters(for: "/c", kind: .code, hasChecks: true),
            FirstStartState.fallbackStarters(for: "/d", kind: .other, openFiles: 1),
        ].flatMap { $0.starters.flatMap { [$0.label, $0.prompt] } }

        for text in samples + starterSamples {
            #expect(!text.isEmpty)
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
            #expect(!text.localizedCaseInsensitiveContains("LLM"))
            #expect(!text.localizedCaseInsensitiveContains("weights"))
            #expect(!text.localizedCaseInsensitiveContains("engine"))
        }
    }
}
