import Foundation
import Observation

/// One session as it is open in the app: the live connection, what is being typed, its changes
/// and what the pages about its work show. It is shared, so two windows on the same session
/// show the same.
@MainActor
@Observable
final class Conversation: Identifiable {
    struct PartUndoNotice: Equatable, Sendable {
        let path: String
        let undoRef: String
    }

    let id: String
    @ObservationIgnored let socket: SessionSocket
    @ObservationIgnored let git: GitWork
    /// Carries out what the row above the message box offers.
    @ObservationIgnored let steps: WorkSteps
    @ObservationIgnored let agreed: AgreedWork
    @ObservationIgnored let checks: ChecksWork
    @ObservationIgnored let clash: ClashWork
    @ObservationIgnored let main: MainWork
    /// What is chosen or typed for an open question. The button for it stands in the row.
    @ObservationIgnored let answer = AnswerDraft()
    @ObservationIgnored private let client: APIClient

    /// What is in the message box. It stays when another session is chosen.
    var sideQuestion: SideQuestion?
    var draft = "" { didSet { keepDraft() } }
    var pictures: [String] = [] { didSet { keepDraft() } }
    var pins: [PreviewPin] = []
    private(set) var sendingPins = 0
    @ObservationIgnored private var shownPorts: Set<Int> = []

    var previewInfo: PreviewInfo?
    var previewURL: String?

    func newPreviewPort(_ info: PreviewInfo) -> Int? {
        let ports = info.projectPorts.filter { (1...65535).contains($0) }
        let first = ports.first { !shownPorts.contains($0) }
        let selected = info.port.flatMap { ports.contains($0) && !shownPorts.contains($0) ? $0 : nil }
        shownPorts.formUnion(ports)
        return selected ?? first
    }

    func addPin(_ pin: PreviewPin) {
        if pins.count + sendingPins < PreviewPin.maxPerMessage { pins.append(pin) }
    }
    @ObservationIgnored lazy var voice = VoiceControlsModel()

    /// How long finished steps took, where it was seen here.
    private(set) var seconds: [String: Double] = [:]
    @ObservationIgnored private var startedAt: [String: Date] = [:]

    private(set) var changes: WorkspaceChangesResponse?
    private(set) var isLoadingChanges = false
    private(set) var changesProblem: String?
    private(set) var ignoreSpace = false

    private(set) var review: ChangeReview?
    private(set) var isReviewUnsupported = false
    private(set) var isReviewActionInFlight = false
    private(set) var reviewProblem: String?

    private(set) var inFlightPartIDs: Set<String> = []
    private(set) var inFlightFinePaths: Set<String> = []
    private(set) var lastPartUndo: PartUndoNotice?
    private(set) var lastRemovedComment: LineComment?
    private(set) var isUndoingPart = false
    private(set) var isRestoringComment = false
    private(set) var partProblem: String?
    /// Shared across split and single-column diffs so unsaved drafts survive layout and toggle changes.
    var commentDrafts = DiffCommentDraftStore()

    @ObservationIgnored private var spaceState = IgnoreSpaceState()
    @ObservationIgnored private var changesClock: UInt64 = 0
    @ObservationIgnored private var reviewClock: UInt64 = 0
    @ObservationIgnored private var commentsClock: UInt64 = 0
    @ObservationIgnored private var localCommentUpserts: [String: (comment: LineComment, clock: UInt64)] = [:]
    @ObservationIgnored private var localCommentDeletes: [String: UInt64] = [:]
    @ObservationIgnored private var partsClock: UInt64 = 0
    @ObservationIgnored private var fineClock: UInt64 = 0
    @ObservationIgnored private var activeChangesLoads = 0

    init(id: String, client: APIClient, startedAt: Date?) {
        self.id = id
        self.client = client
        git = GitWork(sessionID: id, client: client)
        socket = SessionSocket(sessionID: id, apiClient: client, initialActivityStartedAt: startedAt)
        steps = WorkSteps(socket: socket, git: git, client: client)
        agreed = AgreedWork(sessionID: id, client: client)
        checks = ChecksWork(socket: socket, client: client)
        clash = ClashWork(sessionID: id, client: client)
        main = MainWork(client: client)
        if let saved = MessageDrafts.shared[id] {
            draft = saved.text
            pictures = saved.pictures
        }
    }

    private var history = PromptHistory()

    func recall(older: Bool, atStart: Bool) -> Bool {
        guard let prompt = history.move(older: older, atStart: atStart, draft: draft, messages: socket.messages)
        else { return false }
        draft = prompt
        return true
    }

    private let draftEpoch = MessageDrafts.shared.generation

    private func keepDraft() {
        guard draftEpoch == MessageDrafts.shared.generation else { return }
        MessageDrafts.shared.put(id, history.original ?? draft, pictures)
    }

    var hasDraft: Bool {
        voice.state.attachedClip != nil || !pins.isEmpty || !pictures.isEmpty
            || !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    var effectiveReview: ChangeReview? {
        review ?? changes?.review
    }

    var pendingComments: [LineComment] {
        (changes?.comments ?? []).filter { $0.sentInMessageID == nil }
    }

    // Leave the draft in place until it arrives. Typing can continue while sending.
    private(set) var sendingDraft = false

    func send(now: Bool = false, audio: AudioPayload? = nil) async {
        guard !sendingDraft, audio == voice.state.attachedClip, !voice.isBusy, hasDraft else { return }
        sendingDraft = true
        defer { sendingDraft = false }
        let text = draft
        let images = pictures
        socket.says(text, pictures: images, audio: audio)
        let sentPins = pins
        sendingPins += sentPins.count
        defer { sendingPins -= sentPins.count }
        pins = []
        let worker = socket.turnWorker
        let didSend: Bool
        // They can take a while, and what the agent does by then says how the message goes.
        let isComplete = await socket.bringDocuments(of: text)
        if let kept = await socket.keepIfOffline(text, images: images, hasExtras: !sentPins.isEmpty || audio != nil, interrupt: now) {
            didSend = kept
        } else if !isComplete {
            didSend = false
        } else if !(await socket.checkWorker(worker)) {
            didSend = false
        } else if socket.agentState.canSteer {
            didSend = await socket.sendSteer(
                content: text, mode: now ? .interrupt : .queue, images: images, pins: sentPins, audio: audio, worker: worker
            )
        } else {
            didSend = await socket.sendMessage(content: text, images: images, pins: sentPins, audio: audio, worker: worker)
        }
        socket.hasSaid(didSend)
        guard didSend else {
            pins = Array((sentPins + pins).prefix(PreviewPin.maxPerMessage))
            return
        }
        if socket.turnWorker?.id == worker?.id { socket.turnWorker = nil }
        draft = history.afterSend(draft, sent: text)
        if !socket.waiting.isEmpty { MessageDrafts.shared.flush() }
        if pictures == images { pictures = [] }
        if voice.state.attachedClip == audio { voice.removeClip() }
        lastRemovedComment = nil
        if socket.connectionState.isConnected { Task { await loadChanges() } }
    }

    /// Do not read, clear or send anything staged in the session's composer.
    func sendFromSlingshot(_ text: String) async -> Bool {
        guard !sendingDraft, !voice.isBusy, pendingComments.isEmpty, socket.connectionState.isConnected,
              socket.pendingApprovals.isEmpty, socket.pendingQuestions.isEmpty,
              !socket.isSettling, socket.turnWorker == nil, socket.waiting.isEmpty else { return false }
        if socket.agentState.canSteer {
            return await socket.sendSteer(content: text, mode: .queue)
        }
        return await socket.sendMessage(content: text, images: [])
    }

    /// Notes when tools begin and end. Only the last messages can still change.
    func watchSteps(now: Date = Date()) {
        for message in socket.messages.suffix(3) {
            for tool in message.toolCalls {
                let id = "STEP_\(message.id)_\(tool.id)"
                if tool.status == .running {
                    if startedAt[id] == nil { startedAt[id] = now }
                } else if let start = startedAt.removeValue(forKey: id) {
                    seconds[id] = now.timeIntervalSince(start)
                }
            }
        }
    }

    /// Routes live WebSocket review updates straight into `applyReview`, avoiding stale `socket.review` replay on remount.
    func bindReviewEvents() {
        socket.onReviewUpdated = { [weak self] new in
            self?.applyReview(new)
        }
    }

    func loadChanges() async {
        await loadChanges(spaceRequest: spaceState.startLoad())
    }

    func toggleIgnoreSpace() async {
        await loadChanges(spaceRequest: spaceState.beginToggle())
    }

    private func loadChanges(spaceRequest: IgnoreSpaceState.Request) async {
        changesClock &+= 1
        let started = changesClock
        let revAtStart = reviewClock
        let commentsAtStart = commentsClock
        let partsAtStart = partsClock
        let fineAtStart = fineClock
        activeChangesLoads += 1
        isLoadingChanges = true
        defer {
            activeChangesLoads = max(0, activeChangesLoads - 1)
            isLoadingChanges = activeChangesLoads > 0
        }
        do {
            let new = try await client.fetchSessionChanges(sessionID: id, ignoreSpace: spaceRequest.requested)
            guard started == changesClock else { return }
            spaceState.finishSuccess(requested: spaceRequest.requested)
            ignoreSpace = spaceState.confirmed
            let hasNewComments = commentsClock != commentsAtStart
            let upserts: [LineComment]? = hasNewComments
                ? localCommentUpserts.values.filter { $0.clock > commentsAtStart }.map(\.comment)
                : nil
            let deletes: Set<String> = hasNewComments
                ? Set(localCommentDeletes.filter { $0.value > commentsAtStart }.keys)
                : []
            localCommentUpserts = localCommentUpserts.filter { $0.value.clock > commentsAtStart }
            localCommentDeletes = localCommentDeletes.filter { $0.value > commentsAtStart }
            let merged = ChangesPatch.merging(
                server: new,
                over: changes,
                preserveReview: reviewClock != revAtStart,
                liveReview: review,
                preserveComments: false,
                preserveExcludedParts: partsClock != partsAtStart,
                preserveFineMarks: fineClock != fineAtStart,
                upsertedComments: upserts,
                deletedCommentIDs: deletes
            )
            if reviewClock == revAtStart {
                review = new.review
            }
            if merged != changes { changes = merged }
            changesProblem = nil
            if hasNewComments {
                Task { await self.loadChanges() }
            }
        } catch {
            guard started == changesClock else { return }
            spaceState.finishFailure(at: spaceRequest.clock)
            guard !error.isCancellation else { return }
            changesProblem = error.localizedDescription
        }
    }

    func applyReview(_ new: ChangeReview) {
        reviewClock &+= 1
        review = new
        if var current = changes, current.review != new {
            current.review = new
            changes = current
        }
    }

    func startReview(agentID: String?) async {
        guard !isReviewActionInFlight else { return }
        isReviewActionInFlight = true
        defer { isReviewActionInFlight = false }
        let revAtStart = reviewClock
        reviewProblem = nil
        do {
            let started = try await client.startReview(sessionID: id, agentID: agentID)
            isReviewUnsupported = false
            // A live review_updated event may have finished before the 202 reply arrived.
            if revAtStart == reviewClock {
                applyReview(started)
            }
        } catch {
            guard !error.isCancellation else { return }
            if let code = (error as? APIError)?.statusCode, code == 404 || code == 405 {
                isReviewUnsupported = true
                return
            }
            reviewProblem = error.localizedDescription
        }
    }

    func cancelReview() async {
        guard !isReviewActionInFlight else { return }
        isReviewActionInFlight = true
        defer { isReviewActionInFlight = false }
        reviewProblem = nil
        do {
            let cancelled = try await client.cancelReview(sessionID: id)
            applyReview(cancelled)
        } catch {
            guard !error.isCancellation else { return }
            reviewProblem = error.localizedDescription
        }
    }

    func createLineComment(_ anchor: DiffCommentAnchor, body: String) async -> String? {
        do {
            let created = try await client.createLineComment(sessionID: id, anchor.draft(body: body))
            commentsClock &+= 1
            localCommentDeletes.removeValue(forKey: created.id)
            localCommentUpserts[created.id] = (created, commentsClock)
            if let current = changes {
                changes = ChangesPatch.upserting(comment: created, in: current)
            }
            changesProblem = nil
            return nil
        } catch {
            guard !error.isCancellation else { return nil }
            return error.localizedDescription
        }
    }

    func updateLineComment(_ comment: LineComment, body: String) async -> String? {
        do {
            let updated = try await client.updateLineComment(sessionID: id, commentID: comment.id, body: body)
            commentsClock &+= 1
            localCommentDeletes.removeValue(forKey: updated.id)
            localCommentUpserts[updated.id] = (updated, commentsClock)
            if let current = changes {
                changes = ChangesPatch.upserting(comment: updated, in: current)
            }
            return nil
        } catch {
            guard !error.isCancellation else { return nil }
            return error.localizedDescription
        }
    }

    func deleteLineComment(_ comment: LineComment) async -> String? {
        do {
            try await client.deleteLineComment(sessionID: id, commentID: comment.id)
            commentsClock &+= 1
            localCommentUpserts.removeValue(forKey: comment.id)
            localCommentDeletes[comment.id] = commentsClock
            if let current = changes {
                changes = ChangesPatch.removing(commentID: comment.id, from: current)
            }
            lastRemovedComment = comment
            return nil
        } catch {
            guard !error.isCancellation else { return nil }
            return error.localizedDescription
        }
    }

    func undoDeleteLineComment() async {
        guard let removed = lastRemovedComment, !isRestoringComment else { return }
        isRestoringComment = true
        defer { isRestoringComment = false }
        let draft = LineCommentDraft(
            path: removed.path,
            line: removed.line,
            side: removed.side,
            excerpt: removed.excerpt,
            body: removed.body
        )
        do {
            let restored = try await client.createLineComment(sessionID: id, draft)
            commentsClock &+= 1
            localCommentDeletes.removeValue(forKey: restored.id)
            localCommentUpserts[restored.id] = (restored, commentsClock)
            if let current = changes {
                changes = ChangesPatch.upserting(comment: restored, in: current)
            }
            lastRemovedComment = nil
            partProblem = nil
        } catch {
            guard !error.isCancellation else { return }
            partProblem = error.localizedDescription
        }
    }

    func dismissRemovedComment() { lastRemovedComment = nil }

    func takeBackPart(_ target: PartActionTarget) async -> Bool {
        guard target.canUndo, !inFlightPartIDs.contains(target.partID) else { return false }
        inFlightPartIDs.insert(target.partID)
        defer { inFlightPartIDs.remove(target.partID) }
        partProblem = nil
        do {
            let reply = try await client.undoPart(sessionID: id, target)
            if let work = reply.work { socket.take(work) }
            if let undoRef = reply.undoRef, !undoRef.isEmpty {
                lastPartUndo = PartUndoNotice(path: target.path, undoRef: undoRef)
            }
            await loadChanges()
            return true
        } catch {
            guard !error.isCancellation else { return false }
            if case let .refused(message, work)? = error as? APIError {
                socket.take(work)
                partProblem = message.isEmpty ? Copy.Changes.partChanged : message
                await loadChanges()
            } else if case let .serverError(statusCode: 409, message)? = error as? APIError {
                partProblem = message.isEmpty ? Copy.Changes.partChanged : message
                await loadChanges()
            } else {
                partProblem = error.localizedDescription
            }
            return false
        }
    }

    func undoLastPartUndo() async {
        guard let undo = lastPartUndo, !isUndoingPart else { return }
        isUndoingPart = true
        defer { isUndoingPart = false }
        partProblem = nil
        do {
            try await client.goBack(sessionID: id, messageID: undo.undoRef)
            lastPartUndo = nil
            await loadChanges()
        } catch {
            guard !error.isCancellation else { return }
            partProblem = error.localizedDescription
        }
    }

    func dismissPartUndo() { lastPartUndo = nil }

    func setPartIncluded(_ target: PartActionTarget, included: Bool) async {
        guard !inFlightPartIDs.contains(target.partID) else { return }
        inFlightPartIDs.insert(target.partID)
        defer { inFlightPartIDs.remove(target.partID) }
        partProblem = nil
        do {
            let reply = try await client.setPartIncluded(sessionID: id, target, included: included)
            partsClock &+= 1
            if let current = changes {
                changes = ChangesPatch.applying(excludedParts: reply.excludedParts, to: current)
            }
        } catch {
            guard !error.isCancellation else { return }
            partProblem = error.localizedDescription
        }
    }

    func setFileFine(_ file: ChangedFileItem, fine: Bool) async -> Bool {
        guard let contentHash = file.contentHash, !contentHash.isEmpty,
              !inFlightFinePaths.contains(file.path) else { return false }
        inFlightFinePaths.insert(file.path)
        defer { inFlightFinePaths.remove(file.path) }
        partProblem = nil
        do {
            let reply = try await client.setFileFine(sessionID: id, path: file.path, contentHash: contentHash, fine: fine)
            fineClock &+= 1
            if let current = changes {
                changes = ChangesPatch.applying(fine: reply, to: current)
            }
            return true
        } catch {
            guard !error.isCancellation else { return false }
            if case let .refused(_, work)? = error as? APIError {
                socket.take(work)
            }
            partProblem = error.localizedDescription
            if let apiError = error as? APIError, apiError.statusCode == 409 {
                await loadChanges()
            }
            return false
        }
    }

    func dismissPartProblem() { partProblem = nil }
    func dismissReviewProblem() { reviewProblem = nil }

    func file(_ path: String) async throws -> WorkspaceFileContent {
        try await client.fetchSessionFile(sessionID: id, relativePath: path)
    }

    /// Lines added and removed in all files together.
    var changeTotals: (added: Int, removed: Int)? {
        guard let files = changes?.files, !files.isEmpty else { return nil }
        return files.map { FileDiff.cached($0.diff) }.reduce((0, 0)) { ($0.0 + $1.added, $0.1 + $1.removed) }
    }
}

// MARK: - Review and agreed decisions

/// Chooses the default recipient for a read-only second-agent review.
struct ReviewRecipient: Equatable, Sendable {
    /// `nil` lets the helper pick its default so local sessions never route to the cloud silently.
    let agentID: String?
    let label: String
    let isLocal: Bool

    static func choose(session: SessionSummary, agents: [AgentInfo], models: [ModelInfo]) -> ReviewRecipient? {
        if session.worker.isLocal {
            return ReviewRecipient(agentID: nil, label: Copy.Review.reviewLocal, isLocal: true)
        }
        let ready = agents.filter { $0.state == .ready }
        if let other = ready.first(where: { $0.id != session.agentID }) {
            return ReviewRecipient(agentID: other.id, label: Copy.Review.reviewWith(other.name), isLocal: false)
        }
        if models.contains(where: { $0.loaded || $0.fitsInMemory }) {
            return ReviewRecipient(agentID: Worker.local, label: Copy.Review.reviewLocal, isLocal: true)
        }
        if let same = ready.first {
            return ReviewRecipient(agentID: same.id, label: Copy.Review.reviewWith(same.name), isLocal: false)
        }
        return nil
    }
}

/// Tracks confirmed and requested `ignore_space` state across overlapping reloads.
struct IgnoreSpaceState: Equatable, Sendable {
    struct Request: Equatable, Sendable {
        let requested: Bool
        let clock: UInt64
    }

    private(set) var confirmed = false
    private(set) var desired = false
    private(set) var clock: UInt64 = 0

    mutating func beginToggle() -> Request {
        desired.toggle()
        clock &+= 1
        return Request(requested: desired, clock: clock)
    }

    func startLoad() -> Request {
        Request(requested: desired, clock: clock)
    }

    mutating func finishSuccess(requested: Bool) {
        if requested == desired {
            confirmed = requested
        }
    }

    mutating func finishFailure(at requestClock: UInt64) {
        if clock == requestClock, desired != confirmed {
            desired = confirmed
        }
    }
}

/// Pure updates to a cached `WorkspaceChangesResponse` after comment, part, or fine mutations.
enum ChangesPatch {
    static func upserting(comment: LineComment, in response: WorkspaceChangesResponse) -> WorkspaceChangesResponse {
        var next = response
        if let index = next.comments.firstIndex(where: { $0.id == comment.id }) {
            next.comments[index] = comment
        } else {
            next.comments.append(comment)
        }
        return next
    }

    static func removing(commentID: String, from response: WorkspaceChangesResponse) -> WorkspaceChangesResponse {
        var next = response
        next.comments.removeAll { $0.id == commentID }
        return next
    }

    static func mergingComments(
        server: [LineComment],
        upserted: [LineComment],
        deletedIDs: Set<String>
    ) -> [LineComment] {
        var next = server.filter { !deletedIDs.contains($0.id) }
        for item in upserted where !deletedIDs.contains(item.id) {
            if let index = next.firstIndex(where: { $0.id == item.id }) {
                // Keep the server's version once drained so a local edit never resurrects a sent comment.
                if next[index].sentInMessageID == nil {
                    next[index] = item
                }
            } else {
                next.append(item)
            }
        }
        return next
    }

    static func applying(excludedParts: [String: [String]], to response: WorkspaceChangesResponse) -> WorkspaceChangesResponse {
        var files = response.files
        for fileIndex in files.indices {
            let excluded = Set(excludedParts[files[fileIndex].path] ?? [])
            for partIndex in files[fileIndex].parts.indices {
                files[fileIndex].parts[partIndex].excluded = excluded.contains(files[fileIndex].parts[partIndex].id)
            }
        }
        return replacing(files: files, in: response)
    }

    static func applying(fine: FineMarkResponse, to response: WorkspaceChangesResponse) -> WorkspaceChangesResponse {
        var files = response.files
        if let index = files.firstIndex(where: { $0.path == fine.path }) {
            files[index].isFine = fine.isFine
            if let hash = fine.contentHash, !hash.isEmpty {
                files[index].contentHash = hash
            }
        }
        return replacing(files: files, in: response)
    }

    static func merging(
        server new: WorkspaceChangesResponse,
        over current: WorkspaceChangesResponse?,
        preserveReview: Bool,
        liveReview: ChangeReview?,
        preserveComments: Bool,
        preserveExcludedParts: Bool,
        preserveFineMarks: Bool,
        upsertedComments: [LineComment]? = nil,
        deletedCommentIDs: Set<String> = []
    ) -> WorkspaceChangesResponse {
        var merged = new
        if preserveReview {
            merged.review = liveReview
        }
        guard let current else { return merged }
        if let upsertedComments {
            merged = replacing(
                comments: mergingComments(server: new.comments, upserted: upsertedComments, deletedIDs: deletedCommentIDs),
                in: merged
            )
        } else if preserveComments {
            merged = replacing(comments: current.comments, in: merged)
        }
        if preserveExcludedParts {
            let excluded = Dictionary(uniqueKeysWithValues: current.files.compactMap { file -> (String, [String])? in
                let ids = file.parts.filter(\.excluded).map(\.id)
                return ids.isEmpty ? nil : (file.path, ids)
            })
            merged = applying(excludedParts: excluded, to: merged)
        }
        if preserveFineMarks {
            let fineByPath = Dictionary(uniqueKeysWithValues: current.files.compactMap { file -> (String, (isFine: Bool, hash: String?))? in
                guard let isFine = file.isFine else { return nil }
                return (file.path, (isFine, file.contentHash))
            })
            var files = merged.files
            for index in files.indices {
                guard let local = fineByPath[files[index].path],
                      local.hash == files[index].contentHash else { continue }
                files[index].isFine = local.isFine
            }
            merged = replacing(files: files, in: merged)
        }
        return merged
    }

    static func showsSpaceToggle(in changes: WorkspaceChangesResponse, ignoreSpace: Bool) -> Bool {
        changes.isGitRepo && (ignoreSpace || (supportsStep3(changes) && !changes.files.isEmpty))
    }

    private static func replacing(comments: [LineComment], in response: WorkspaceChangesResponse) -> WorkspaceChangesResponse {
        var next = response
        next.comments = comments
        return next
    }

    private static func replacing(files: [ChangedFileItem], in response: WorkspaceChangesResponse) -> WorkspaceChangesResponse {
        WorkspaceChangesResponse(
            isGitRepo: response.isGitRepo,
            branch: response.branch,
            files: files,
            tree: response.tree,
            guardFindings: response.guardFindings,
            readFirst: response.readFirst,
            review: response.review,
            comments: response.comments
        )
    }

    static func supportsStep3(_ changes: WorkspaceChangesResponse) -> Bool {
        if changes.tree != nil || changes.readFirst != nil || changes.review != nil { return true }
        if !changes.guardFindings.isEmpty || !changes.comments.isEmpty { return true }
        return changes.files.contains { !$0.parts.isEmpty || $0.isFine != nil || $0.contentHash != nil }
    }
}

/// In-memory filter for Find inside Changes.
enum ChangesFilter {
    static func normalized(_ query: String) -> String {
        query.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func filter(_ files: [ChangedFileItem], query: String, in changes: WorkspaceChangesResponse) -> [ChangedFileItem] {
        let needle = normalized(query)
        guard !needle.isEmpty else { return files }
        return files.filter { matches($0, needle: needle, in: changes) }
    }

    static func matches(_ file: ChangedFileItem, needle: String, in changes: WorkspaceChangesResponse) -> Bool {
        if file.path.localizedStandardContains(needle) { return true }
        if file.diff.localizedStandardContains(needle) { return true }
        if changes.guardFindings.contains(where: {
            $0.path == file.path && (
                $0.name.localizedStandardContains(needle)
                || $0.fact.localizedStandardContains(needle)
                || $0.before.localizedStandardContains(needle)
                || $0.after.localizedStandardContains(needle)
            )
        }) { return true }
        if let readFirst = changes.readFirst {
            if readFirst.places.contains(where: { $0.path == file.path && $0.reason.localizedStandardContains(needle) }) {
                return true
            }
            if readFirst.touches.contains(where: {
                $0.path == file.path && ($0.detail.localizedStandardContains(needle) || $0.label.localizedStandardContains(needle))
            }) {
                return true
            }
            if readFirst.folded.contains(where: {
                $0.path == file.path && ($0.why.localizedStandardContains(needle) || $0.detail.localizedStandardContains(needle))
            }) {
                return true
            }
        }
        if changes.review?.notes.contains(where: {
            $0.path == file.path && ($0.text.localizedStandardContains(needle) || $0.kind.localizedStandardContains(needle))
        }) == true { return true }
        if changes.comments.contains(where: {
            $0.path == file.path && ($0.body.localizedStandardContains(needle) || $0.excerpt.localizedStandardContains(needle))
        }) { return true }
        return false
    }

    static func firstMatchingLine(in file: ChangedFileItem, query: String) -> String? {
        let needle = normalized(query)
        guard !needle.isEmpty else { return nil }
        let diff = FileDiff.cached(file.diff)
        for place in diff.places {
            for line in place.lines where line.text.localizedStandardContains(needle) {
                let text = line.text.trimmingCharacters(in: .whitespaces)
                return line.number.map { "\($0): \(text)" } ?? text
            }
        }
        return nil
    }
}

/// Groups ordered files by review bucket and caps inline finding and read-first lists.
struct ChangesBuckets: Equatable, Sendable {
    static let inlineLimit = 20

    struct Group: Identifiable, Equatable, Sendable {
        let bucket: ReviewBucket
        let files: [ChangedFileItem]

        var id: ReviewBucket { bucket }

        var title: String {
            switch bucket {
            case .blocked: return Copy.Changes.bucketBlocked
            case .flagged: return Copy.Changes.bucketFlagged
            case .other: return Copy.Changes.bucketOther
            case .fine: return Copy.Changes.bucketFine
            case .folded: return Copy.Changes.bucketFolded
            }
        }
    }

    let orderedFiles: [ChangedFileItem]
    let groups: [Group]
    let visibleFindings: [GuardFinding]
    let hiddenFindingsCount: Int
    let visiblePlaces: [ReadFirst.Place]
    let hiddenPlacesCount: Int
    let visibleNotes: [ChangeReview.Note]
    let hiddenNotesCount: Int

    init(
        files: [ChangedFileItem],
        guardFindings: [GuardFinding],
        readFirst: ReadFirst?,
        reviewNotes: [ChangeReview.Note] = [],
        showsAllFindings: Bool = false,
        showsAllPlaces: Bool = false,
        showsAllNotes: Bool = false,
        limit: Int = Self.inlineLimit
    ) {
        let sorted = ReviewOrder.sort(files, guardFindings: guardFindings, readFirst: readFirst)
        orderedFiles = sorted
        var byBucket: [ReviewBucket: [ChangedFileItem]] = [:]
        for file in sorted {
            let bucket = ReviewOrder.bucket(for: file, guardFindings: guardFindings, readFirst: readFirst)
            byBucket[bucket, default: []].append(file)
        }
        let order: [ReviewBucket] = [.blocked, .flagged, .other, .fine, .folded]
        groups = order.compactMap { bucket in
            guard let items = byBucket[bucket], !items.isEmpty else { return nil }
            return Group(bucket: bucket, files: items)
        }

        let orderedFindings = guardFindings.filter(\.clear) + guardFindings.filter { !$0.clear }
        let cap = max(0, limit)
        if showsAllFindings || orderedFindings.count <= cap {
            visibleFindings = orderedFindings
            hiddenFindingsCount = 0
        } else {
            visibleFindings = Array(orderedFindings.prefix(cap))
            hiddenFindingsCount = orderedFindings.count - cap
        }

        let places = readFirst?.places ?? []
        if showsAllPlaces || places.count <= cap {
            visiblePlaces = places
            hiddenPlacesCount = 0
        } else {
            visiblePlaces = Array(places.prefix(cap))
            hiddenPlacesCount = places.count - cap
        }

        if showsAllNotes || reviewNotes.count <= cap {
            visibleNotes = reviewNotes
            hiddenNotesCount = 0
        } else {
            visibleNotes = Array(reviewNotes.prefix(cap))
            hiddenNotesCount = reviewNotes.count - cap
        }
    }

    static func readFirstLineCount(in readFirst: ReadFirst) -> Int {
        struct Key: Hashable {
            let path: String
            let side: String
        }
        var byPlace: [Key: [ClosedRange<Int>]] = [:]
        for place in readFirst.places {
            let low = min(place.first, place.last)
            let high = max(place.first, place.last)
            byPlace[Key(path: place.path, side: place.side), default: []].append(low...high)
        }
        var sum = 0
        for ranges in byPlace.values {
            let sorted = ranges.sorted { ($0.lowerBound, $0.upperBound) < ($1.lowerBound, $1.upperBound) }
            guard var current = sorted.first else { continue }
            for next in sorted.dropFirst() {
                if next.lowerBound <= current.upperBound + 1 {
                    current = current.lowerBound...max(current.upperBound, next.upperBound)
                } else {
                    sum += current.upperBound - current.lowerBound + 1
                    current = next
                }
            }
            sum += current.upperBound - current.lowerBound + 1
        }
        return readFirst.total > 0 ? min(sum, readFirst.total) : sum
    }
}

/// Builds the status line under a file row in `ChangesPage`.
enum ChangesFileNote {
    static func text(
        file: ChangedFileItem,
        diff: FileDiff,
        clearFindingCount: Int,
        readFirst: ReadFirst?
    ) -> String {
        if clearFindingCount > 0 {
            return Copy.Checks.blocked(clearFindingCount)
        }
        let isDeleted = file.status.contains("D")
        let baseHow = isDeleted
            ? Copy.Summary.deleted
            : diff.isNewFile
                ? Copy.Summary.newFile
                : diff.places.count > 1 ? Copy.Summary.changedPlaces(diff.places.count) : Copy.Summary.changed
        let how = file.isOwn == false ? Copy.Changes.byOthers(baseHow) : baseHow
        let foldedReason = foldedReason(for: file.path, in: readFirst)
        if file.isFine == true {
            return foldedReason.isEmpty ? Copy.Changes.fineNote(how) : "\(Copy.Changes.fineNote(how)), \(foldedReason)"
        }
        // Match `ReviewOrder.bucket`: read-first touches and places take priority over folded notes.
        if let touch = readFirst?.touches.first(where: { $0.path == file.path }) {
            return "\(how), \(touch.label)"
        }
        if let place = readFirst?.places.first(where: { $0.path == file.path }), !place.reason.isEmpty {
            return "\(how), \(place.reason)"
        }
        if !foldedReason.isEmpty {
            return "\(how), \(foldedReason)"
        }
        return how
    }

    private static func foldedReason(for path: String, in readFirst: ReadFirst?) -> String {
        guard let folded = readFirst?.folded.first(where: { $0.path == path }) else { return "" }
        return folded.why.isEmpty ? folded.detail : Copy.Review.folded(folded.why)
    }
}

/// Computes next and previous navigation stops for Read first and changed files.
enum ChangesStopNavigator {
    static func stops(in orderedFiles: [ChangedFileItem], readFirst: ReadFirst?) -> [ChangesTarget] {
        let order = Dictionary(uniqueKeysWithValues: orderedFiles.enumerated().map { ($0.element.path, $0.offset) })
        if let places = readFirst?.places, !places.isEmpty {
            let matching = places
                .filter { order[$0.path] != nil }
                .sorted { (order[$0.path] ?? Int.max, $0.first) < (order[$1.path] ?? Int.max, $1.first) }
            if !matching.isEmpty {
                return matching.map { ChangesTarget(path: $0.path, line: $0.first, side: $0.side == "base" ? .old : .new) }
            }
        }
        return orderedFiles.map { file in
            ChangesTarget(path: file.path, line: FileDiff.cached(file.diff).firstLine, side: .new)
        }
    }

    static func next(after currentPath: String?, line currentLine: Int?, in stops: [ChangesTarget]) -> ChangesTarget? {
        guard !stops.isEmpty else { return nil }
        guard let currentPath,
              let index = index(of: currentPath, line: currentLine, in: stops) else {
            return stops[0]
        }
        return stops[(index + 1) % stops.count]
    }

    static func previous(before currentPath: String?, line currentLine: Int?, in stops: [ChangesTarget]) -> ChangesTarget? {
        guard !stops.isEmpty else { return nil }
        guard let currentPath,
              let index = index(of: currentPath, line: currentLine, in: stops) else {
            return stops[stops.count - 1]
        }
        return stops[(index - 1 + stops.count) % stops.count]
    }

    private static func index(of path: String, line: Int?, in stops: [ChangesTarget]) -> Int? {
        if let line, let exact = stops.firstIndex(where: { $0.path == path && $0.line == line }) {
            return exact
        }
        return stops.firstIndex { $0.path == path }
    }
}

/// Stable scroll-view IDs and row lookup for jumping to a file or line inside Changes.
enum ChangesScrollAnchor {
    static func fileID(_ path: String) -> String { "file:\(path)" }

    static func lineID(_ target: ChangesTarget) -> String {
        "line:\(target.path):\(target.side?.rawValue ?? "any"):\(target.line ?? -1)"
    }

    static func jumpSide(for finding: GuardFinding) -> LineComment.Side? {
        if finding.afterLine != nil { return .new }
        if finding.beforeLine != nil { return .old }
        return nil
    }

    static func matchingSplitRowOffset(in rows: [SplitRow], path: String, target: ChangesTarget?) -> Int? {
        guard let target, target.path == path, let line = target.line else { return nil }
        return rows.firstIndex { row in
            guard !row.isGap else { return false }
            switch target.side {
            case .old:
                return row.old?.number == line
            case .new:
                return row.new?.number == line
            case .context:
                return row.new?.kind == .context && row.new?.number == line
            case nil:
                return row.new?.number == line || row.old?.number == line
            }
        }
    }

    static func matchingUnifiedLineOffset(in lines: [DiffLine?], path: String, target: ChangesTarget?) -> Int? {
        guard let target, target.path == path, let line = target.line else { return nil }
        return lines.firstIndex { entry in
            guard let entry, entry.number == line else { return false }
            switch target.side {
            case .old: return entry.commentSide == .old
            case .new: return entry.commentSide == .new
            case .context: return entry.kind == .context
            case nil: return true
            }
        }
    }

    static func matches(file: ChangedFileItem, target: ChangesTarget, isSplit: Bool) -> Bool {
        guard target.path == file.path, target.line != nil else { return false }
        let diff = FileDiff.cached(file.diff)
        if isSplit, !diff.isNewFile {
            return matchingSplitRowOffset(in: SplitRows.make(diff.places), path: file.path, target: target) != nil
        }
        let lines: [DiffLine?] = diff.places.flatMap { $0.lines.map(Optional.some) }
        return matchingUnifiedLineOffset(in: lines, path: file.path, target: target) != nil
    }
}

/// Formats the collapsed single-line Agreed summary strip.
enum AgreedSummary {
    static func line(for agreed: Agreed) -> String {
        let goal = agreed.goal.trimmingCharacters(in: .whitespacesAndNewlines)
        var parts: [String] = []
        parts.append(goal.isEmpty ? Copy.Agreed.empty : goal)
        if !agreed.decisions.isEmpty {
            parts.append(Copy.Agreed.decisionsCount(agreed.decisions.count))
        }
        if !agreed.boundaries.isEmpty {
            parts.append(Copy.Agreed.boundariesCount(agreed.boundaries.count))
        }
        for check in agreed.checks {
            let trimmed = check.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { parts.append(trimmed) }
        }
        return parts.joined(separator: ", ")
    }
}

/// Editable draft for the Agreed strip, converting between text inputs and `AgreedUpdate`.
struct AgreedDraft: Equatable, Sendable {
    /// Revision loaded when editing began, kept fixed until Reload or our own sequential failed-try dismissal.
    private(set) var baseRevision: Int
    var goal: String
    var decisionsText: String
    var boundariesText: String
    var checks: [String]
    var checksText: String
    private var selectedCheckIDs: [String]?
    private var originalSelectedCheckIDs: [String]?
    private let originalGoal: String
    private let originalDecisions: [String]
    private let originalBoundaries: [String]
    private let originalChecks: [String]
    private let originalChecksText: String

    init(_ agreed: Agreed, listedChecks: [Check] = []) {
        let trimmedGoal = agreed.goal.trimmingCharacters(in: .whitespacesAndNewlines)
        baseRevision = agreed.revision
        goal = agreed.goal
        decisionsText = agreed.decisions.joined(separator: "\n")
        boundariesText = agreed.boundaries.joined(separator: "\n")
        checksText = agreed.checks.joined(separator: "\n")
        originalGoal = trimmedGoal
        originalDecisions = Self.lines(from: decisionsText)
        originalBoundaries = Self.lines(from: boundariesText)
        originalChecks = agreed.checks
        originalChecksText = checksText
        if !listedChecks.isEmpty {
            let chosenIDs = listedChecks.filter(\.isChosen).map(\.id)
            checks = chosenIDs
            selectedCheckIDs = chosenIDs
            originalSelectedCheckIDs = chosenIDs
        } else {
            checks = agreed.checks
            selectedCheckIDs = nil
            originalSelectedCheckIDs = nil
        }
    }

    /// Populates canonical check IDs once `/checks` loads while keeping any edits already typed in the form.
    mutating func syncListedChecks(_ listedChecks: [Check]) {
        guard !listedChecks.isEmpty, selectedCheckIDs == nil, checksText == originalChecksText else { return }
        let chosenIDs = listedChecks.filter(\.isChosen).map(\.id)
        checks = chosenIDs
        selectedCheckIDs = chosenIDs
        originalSelectedCheckIDs = chosenIDs
    }

    func hasConflict(with agreed: Agreed) -> Bool {
        agreed.revision != baseRevision
    }

    mutating func advanceBaseRevisionIfSequential(to refreshed: Agreed) {
        guard refreshed.revision == baseRevision + 1 else { return }
        baseRevision = refreshed.revision
    }

    func reconcilingAfterClearFailedTry(
        refreshed: Agreed,
        expectedRevision: Int,
        usingListedChecks: Bool,
        listedChecks: [Check]
    ) -> AgreedDraft {
        guard baseRevision == expectedRevision else { return self }
        if !hasChanges(usingListedChecks: usingListedChecks) {
            return AgreedDraft(refreshed, listedChecks: listedChecks)
        }
        var next = self
        next.advanceBaseRevisionIfSequential(to: refreshed)
        return next
    }

    var parsedGoal: String { goal.trimmingCharacters(in: .whitespacesAndNewlines) }
    var parsedDecisions: [String] { Self.lines(from: decisionsText) }
    var parsedBoundaries: [String] { Self.lines(from: boundariesText) }

    func resolvedChecks(usingListedChecks: Bool) -> [String] {
        if usingListedChecks { return Self.unique(selectedCheckIDs ?? checks) }
        return Self.lines(from: checksText)
    }

    func hasChecksChanged(usingListedChecks: Bool) -> Bool {
        if usingListedChecks {
            if let current = selectedCheckIDs, let original = originalSelectedCheckIDs {
                return Set(current) != Set(original)
            }
            return checks != originalChecks
        }
        return checksText != originalChecksText
    }

    func hasChanges(usingListedChecks: Bool) -> Bool {
        parsedGoal != originalGoal
            || parsedDecisions != originalDecisions
            || parsedBoundaries != originalBoundaries
            || hasChecksChanged(usingListedChecks: usingListedChecks)
    }

    func isSelected(_ check: Check) -> Bool {
        (selectedCheckIDs ?? checks).contains(check.id)
    }

    mutating func toggle(_ check: Check) {
        if var ids = selectedCheckIDs {
            if ids.contains(check.id) {
                ids.removeAll { $0 == check.id }
            } else {
                ids.append(check.id)
            }
            selectedCheckIDs = ids
            checks = ids
        } else {
            if checks.contains(check.id) {
                checks.removeAll { $0 == check.id }
            } else {
                checks.append(check.id)
            }
        }
        checksText = checks.joined(separator: "\n")
    }

    func update(revision: Int? = nil, usingListedChecks: Bool) -> AgreedUpdate {
        AgreedUpdate(
            goal: parsedGoal,
            decisions: parsedDecisions,
            boundaries: parsedBoundaries,
            checks: hasChecksChanged(usingListedChecks: usingListedChecks)
                ? resolvedChecks(usingListedChecks: usingListedChecks)
                : nil,
            revision: revision ?? baseRevision
        )
    }

    private static func lines(from text: String) -> [String] {
        text.split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
    }

    private static func unique(_ items: [String]) -> [String] {
        var seen: Set<String> = []
        return items.compactMap { item in
            let trimmed = item.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { return nil }
            return trimmed
        }
    }
}

#if HG_TESTING
extension Conversation {
    func setChangesForTesting(_ value: WorkspaceChangesResponse) { changes = value }
}
#endif
