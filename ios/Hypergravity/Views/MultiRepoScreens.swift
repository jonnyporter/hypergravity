import SwiftUI

// MARK: - Pure view helpers (candidates for shared/Models/MultiRepo.swift when writable)

enum MultiRepoViewLogic {
    static func normalizedRelSegments(_ raw: String) -> [String] {
        raw.split(separator: "/")
            .map(String.init)
            .filter { !$0.isEmpty && $0 != "." }
    }

    /// Always prepends the repository's relative folder when non-root, even if the file path starts with the same name.
    static func fullRepoFilePath(repoRelPath: String, filePath: String) -> String {
        let relSegments = normalizedRelSegments(repoRelPath)
        guard !relSegments.isEmpty else { return filePath }
        let cleanFile = filePath.hasPrefix("/") ? String(filePath.dropFirst()) : filePath
        return "\(relSegments.joined(separator: "/"))/\(cleanFile)"
    }

    /// Joins a project wrapper root with a child repository's relative path for single-repo helper endpoints.
    static func childPath(projectRoot: String, repoRelPath: String) -> String {
        var root = projectRoot
        while root.count > 1 && root.hasSuffix("/") {
            root.removeLast()
        }
        let relSegments = normalizedRelSegments(repoRelPath)
        guard !relSegments.isEmpty else { return root }
        let rel = relSegments.joined(separator: "/")
        return root == "/" ? "/\(rel)" : "\(root)/\(rel)"
    }

    /// Deduplicated union of configured and discovered project repositories.
    static func allProjectRepos(in snapshot: ProjectReposSnapshot) -> [ProjectRepo] {
        let configuredIDs = Set(snapshot.repos.map(\.id))
        return snapshot.repos + snapshot.discoveredRepos.filter { !configuredIDs.contains($0.id) }
    }

    /// Writable Git repos with clean working trees, no blocking checks, no clash, and no lost/unclear/looking main state.
    static func readyToMergeCount(in repos: [RepoChanges]) -> Int {
        repos.filter { repo in
            guard !repo.readOnly, repo.isGitRepo, !repo.isPlain, !repo.hasChanges else { return false }
            if let checks = repo.checks {
                if checks.guardBlocked > 0 { return false }
                if ![.none, .passed].contains(checks.state) { return false }
            }
            if let clash = repo.clash, [.lines, .looking].contains(clash.state) {
                return false
            }
            if let main = repo.main, [.lost, .unclear, .looking].contains(main.state) {
                return false
            }
            return true
        }.count
    }

    /// Participating repos merged into main (or unclear/lost) eligible for undo inspection.
    static func undoTargets(in repos: [WorkRepo]) -> [WorkRepo] {
        MultiRepo.participatingRepos(in: repos).filter { repo in
            guard let state = repo.main?.state else { return false }
            return state == .inMain || state == .unclear || state == .lost
        }
    }

    /// Participating repos for `Merge into main`, filtering to unmerged repos during partial retries.
    static func mergeTargets(in repos: [WorkRepo], isPartialRetry: Bool) -> [WorkRepo] {
        let participating = MultiRepo.participatingRepos(in: repos)
        guard isPartialRetry else { return participating }
        let remaining = participating.filter { repo in
            guard let state = repo.main?.state else { return true }
            return state == .open
        }
        return remaining.isEmpty ? participating : remaining
    }

    static func activeCheckRepos(in repoChecks: [RepoChecks]) -> [RepoChecks] {
        repoChecks.filter { repo in
            repo.hasChanges || repo.checks.contains { check in
                guard let state = check.result?.state else { return false }
                return [.failed, .running, .waiting, .stopped].contains(state)
            }
        }
    }

    static func cleanCheckRepos(in repoChecks: [RepoChecks]) -> [RepoChecks] {
        let activeIDs = Set(activeCheckRepos(in: repoChecks).map(\.id))
        return repoChecks.filter { !activeIDs.contains($0.id) }
    }

    static func pushFailureBanner(
        response: PushAllResponse,
        in workRepos: [WorkRepo]
    ) -> (banner: String, detail: String?)? {
        guard !response.refused.isEmpty else { return nil }
        let names = MultiRepo.displayNames(for: workRepos)
        let ordered = workRepos.map(\.id)
        let pushedIDs = ordered.filter { response.pushed[$0] != nil && response.refused[$0] == nil }
            + response.pushed.keys.filter { !ordered.contains($0) && response.refused[$0] == nil }.sorted()
        let refusedIDs = ordered.filter { response.refused[$0] != nil }
            + response.refused.keys.filter { !ordered.contains($0) }.sorted()
        let pushedNames = pushedIDs.map { names[$0] ?? $0 }
        let firstRefusedID = refusedIDs.first ?? ""
        let refusedName = names[firstRefusedID] ?? firstRefusedID
        let detail = response.refused[firstRefusedID] ?? ""
        let note = pushedNames.isEmpty ? nil : Copy.Multi.pushRefusedNote(pushedNames)
        return (Copy.Multi.pushPartial(pushed: pushedNames, refusedName: refusedName, detail: detail), note)
    }

    static func prFailureBanner(
        response: MultiRepoPullRequestsResponse,
        in workRepos: [WorkRepo]
    ) -> String? {
        guard !response.failed.isEmpty else { return nil }
        let names = MultiRepo.displayNames(for: workRepos)
        let ordered = workRepos.map(\.id)
        let openedIDs = ordered.filter { response.opened[$0] != nil }
            + response.opened.keys.filter { !ordered.contains($0) }.sorted()
        let failedIDs = ordered.filter { response.failed[$0] != nil }
            + response.failed.keys.filter { !ordered.contains($0) }.sorted()
        let openedLabels = openedIDs.compactMap { id -> String? in
            guard let pr = response.opened[id] else { return nil }
            return "\(names[id] ?? id) #\(pr.number)"
        }
        let firstFailedID = failedIDs.first ?? ""
        let failedName = names[firstFailedID] ?? firstFailedID
        let detail = response.failed[firstFailedID] ?? ""
        return Copy.Multi.pullRequestsPartial(opened: openedLabels, failedName: failedName, detail: detail)
    }

    static func undoSkippedBanner(
        response: UndoMergeResponse,
        in workRepos: [WorkRepo],
        targetBranch: String
    ) -> (banner: String, detail: String?)? {
        guard let firstSkipped = response.skipped.keys.sorted().first else { return nil }
        let names = MultiRepo.displayNames(for: workRepos)
        let label = names[firstSkipped] ?? firstSkipped
        let detail = response.skipped[firstSkipped] ?? ""
        return (Copy.Multi.undoRefusedMoved(repo: label, branch: targetBranch), detail.isEmpty ? nil : detail)
    }
}

// MARK: - Models

/// Thin iPhone state wrapper shared per `ChatModel` so drafts, PR links, and banners survive navigation.
/// Routes all requests through `chat.client` so LAN, Tailscale, and encrypted relay behave identically.
@MainActor
final class MultiRepoSessionModel: ObservableObject {
    private static let sharedModels = NSMapTable<ChatModel, MultiRepoSessionModel>.weakToStrongObjects()

    static func shared(for chat: ChatModel) -> MultiRepoSessionModel {
        if let existing = sharedModels.object(forKey: chat) {
            return existing
        }
        let created = MultiRepoSessionModel(chat: chat)
        sharedModels.setObject(created, forKey: chat)
        return created
    }

    @Published private(set) var changes: MultiRepoChangesResponse?
    @Published private(set) var changesUpdatedAt: Date?
    @Published private(set) var didLoadChanges = false
    @Published private(set) var isLoadingChanges = false
    @Published var changesProblem: String?

    @Published private(set) var checksResponse: MultiRepoChecksResponse?
    @Published private(set) var didLoadChecks = false
    @Published private(set) var isLoadingChecks = false
    @Published var checksProblem: String?

    @Published private(set) var isUnsupported = false
    @Published var drafts = RepoCommitMessages()

    @Published private(set) var isCommitting = false
    @Published private(set) var committingRepoID: String?
    @Published private(set) var isMerging = false
    @Published private(set) var isPushing = false
    @Published private(set) var isOpeningPRs = false
    @Published private(set) var isUndoingMerge = false
    @Published private(set) var isRemovingCopy = false

    @Published var actionBanner: String?
    @Published var actionIsProblem = false
    @Published var actionDetail: String?

    @Published private(set) var openedPRs: [String: GitState.PullRequest] = [:]
    @Published private(set) var pieceByRepoID: [String: WorkPiece] = [:]
    @Published private(set) var loadingPieceRepoIDs: Set<String> = []
    @Published private(set) var clashByRepoID: [String: ClashDetail] = [:]
    @Published var clashProblem: String?
    @Published var selectedClashRepoID: String?
    /// Keeps the last landing ID observed while a merge was active after `work.landing` clears on completion.
    @Published private(set) var lastLandingID: String?

    private weak var chatRef: ChatModel?
    private var changesClock: UInt64 = 0
    private var checksClock: UInt64 = 0

    init(chat: ChatModel) {
        self.chatRef = chat
        captureLandingID(from: chat.work)
    }

    var isBusy: Bool {
        isCommitting || isMerging || isPushing || isOpeningPRs || isUndoingMerge || isRemovingCopy
    }

    var isInReach: Bool {
        chatRef?.isInReach ?? false
    }

    var sessionTitle: String {
        chatRef?.session.title ?? ""
    }

    var work: Work? {
        chatRef?.work
    }

    var projectPath: String {
        guard let chat = chatRef else { return "" }
        return ProjectWork.projectPath(of: chat.session)
    }

    var repos: [RepoChanges] {
        changes?.repos ?? []
    }

    var workRepos: [WorkRepo] {
        chatRef?.work?.repos ?? []
    }

    var targetBranch: String {
        chatRef?.work?.main?.branch
            ?? repos.first(where: { !$0.isPlain && !$0.readOnly })?.target
            ?? "main"
    }

    var effectiveLandingID: String {
        if let active = chatRef?.work?.landing?.landingID, !active.isEmpty {
            return active
        }
        return lastLandingID ?? ""
    }

    /// Stays in the multi-repo branch while loading or after transient failures; falls back only on 404 or single-repo 200 payload.
    var showsMultiRepoChanges: Bool {
        guard chatRef?.work?.isMultiRepo == true, !isUnsupported else { return false }
        if didLoadChanges, let changes { return changes.isMultiRepo }
        return true
    }

    var showsMultiRepoChecks: Bool {
        guard chatRef?.work?.isMultiRepo == true, !isUnsupported else { return false }
        if didLoadChecks, let checksResponse { return checksResponse.isMultiRepo }
        return true
    }

    func captureLandingID(from work: Work? = nil) {
        let source = work ?? chatRef?.work
        if let id = source?.landing?.landingID, !id.isEmpty {
            lastLandingID = id
        }
    }

    func clearBanner() {
        actionBanner = nil
        actionDetail = nil
        actionIsProblem = false
    }

    // MARK: - Loading

    func loadChanges(ignoreSpace: Bool = false) async {
        guard let chat = chatRef else { return }
        captureLandingID(from: chat.work)
        changesClock &+= 1
        let started = changesClock
        isLoadingChanges = true
        defer { if changesClock == started { isLoadingChanges = false } }
        do {
            let answer = try await chat.client.fetchMultiRepoChanges(sessionID: chat.session.id, ignoreSpace: ignoreSpace)
            guard changesClock == started else { return }
            changes = answer
            didLoadChanges = true
            changesUpdatedAt = Date()
            changesProblem = nil
            if let repos = answer.repos, repos.count >= 2 {
                drafts.prefill(for: repos, sessionTitle: chat.session.title)
            }
        } catch {
            guard changesClock == started, !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                isUnsupported = true
                changesProblem = nil
                return
            }
            changesProblem = error.localizedDescription
        }
    }

    func loadChecks() async {
        guard let chat = chatRef else { return }
        checksClock &+= 1
        let started = checksClock
        isLoadingChecks = true
        defer { if checksClock == started { isLoadingChecks = false } }
        do {
            let answer = try await chat.client.fetchMultiRepoChecks(sessionID: chat.session.id)
            guard checksClock == started else { return }
            checksResponse = answer
            didLoadChecks = true
            checksProblem = nil
        } catch {
            guard checksClock == started, !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                isUnsupported = true
                checksProblem = nil
                return
            }
            checksProblem = error.localizedDescription
        }
    }

    func loadPiece(for repo: WorkRepo) async {
        guard let chat = chatRef else { return }
        guard let pieceID = repo.main?.piece, !pieceID.isEmpty else { return }
        guard !loadingPieceRepoIDs.contains(repo.id) else { return }
        loadingPieceRepoIDs.insert(repo.id)
        defer { loadingPieceRepoIDs.remove(repo.id) }
        let childRoot = MultiRepoViewLogic.childPath(projectRoot: projectPath, repoRelPath: repo.relPath)
        do {
            let piece = try await chat.client.fetchPiece(pieceID, project: childRoot)
            pieceByRepoID[repo.id] = piece
        } catch {
            guard !error.isCancellation else { return }
            setBanner(error.localizedDescription, isProblem: true)
        }
    }

    func loadClash(for repo: WorkRepo, other: Work.Clash.Other) async {
        guard let chat = chatRef else { return }
        guard other.kind == .lines, other.isMain || other.sessionID != nil else {
            clashByRepoID[repo.id] = ClashDetail(wholeFiles: other.files)
            clashProblem = nil
            return
        }
        do {
            let detail = try await chat.client.fetchClash(
                sessionID: chat.session.id,
                repo: repo.id,
                with: other.isMain ? nil : other.sessionID
            )
            clashByRepoID[repo.id] = detail
            clashProblem = nil
        } catch {
            guard !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                isUnsupported = true
                clashProblem = nil
                return
            }
            clashProblem = error.localizedDescription
        }
    }

    func refreshSessionState() async {
        guard let chat = chatRef else { return }
        await chat.socket.refreshNow()
        captureLandingID(from: chat.work)
    }

    /// Always fetches live per-repo tips from child repository paths without reusing cached SHAs.
    func loadExpectedTips(for targets: [WorkRepo]) async -> [String: String] {
        guard let chat = chatRef else { return [:] }
        let client = chat.client
        let wrapperRoot = projectPath
        let sessionID = chat.session.id
        var tips: [String: String] = [:]

        await withTaskGroup(of: (String, String?, WorkPiece?).self) { group in
            for repo in targets {
                let childRoot = MultiRepoViewLogic.childPath(projectRoot: wrapperRoot, repoRelPath: repo.relPath)
                let pieceID = repo.main?.piece
                let state = repo.main?.state
                let isMerged = state == .inMain || state == .unclear || state == .lost
                group.addTask {
                    var loadedPiece: WorkPiece?
                    if isMerged, let pieceID, !pieceID.isEmpty,
                       let piece = try? await client.fetchPiece(pieceID, project: childRoot) {
                        loadedPiece = piece
                        if let landed = piece.landedBy?.id, !landed.isEmpty {
                            return (repo.id, landed, loadedPiece)
                        }
                    }
                    if let project = try? await client.fetchProject(path: childRoot) {
                        if let pieceID, !pieceID.isEmpty,
                           let tip = project.pieces.first(where: { $0.id == pieceID })?.tip,
                           !tip.isEmpty {
                            return (repo.id, tip, loadedPiece)
                        }
                        if let tip = project.pieces.first(where: { $0.session == sessionID })?.tip,
                           !tip.isEmpty {
                            return (repo.id, tip, loadedPiece)
                        }
                    }
                    return (repo.id, nil, loadedPiece)
                }
            }
            for await (repoID, tip, piece) in group {
                if let piece { pieceByRepoID[repoID] = piece }
                if let tip, !tip.isEmpty { tips[repoID] = tip }
            }
        }
        return tips
    }

    // MARK: - Mutations

    func commitOne(_ repo: RepoChanges) async {
        guard !isBusy else { return }
        guard let item = drafts.payload(for: repo) else {
            setBanner(Copy.Multi.missingMessage, isProblem: true)
            return
        }
        await performCommit(items: [item], singleRepoID: repo.id)
    }

    func commitAll() async {
        guard !isBusy else { return }
        guard drafts.canCommitAll(for: repos) else {
            setBanner(Copy.Multi.missingMessage, isProblem: true)
            return
        }
        let items = drafts.payload(for: repos)
        guard !items.isEmpty else { return }
        await performCommit(items: items, singleRepoID: nil)
    }

    private func performCommit(items: [RepoCommitItem], singleRepoID: String?) async {
        guard let chat = chatRef else { return }
        isCommitting = true
        committingRepoID = singleRepoID
        defer {
            isCommitting = false
            committingRepoID = nil
        }
        do {
            let response = try await chat.client.commitRepos(
                sessionID: chat.session.id,
                MultiRepoCommitRequest(repoCommits: items)
            )
            drafts.apply(response)
            if let banner = drafts.partialCommitBanner(for: response, in: repos) {
                setBanner(banner, isProblem: true)
            } else {
                clearBanner()
            }
        } catch {
            guard !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                isUnsupported = true
                return
            }
            handleRefusalOrError(error)
        }
        await refreshAfterMutation()
    }

    @discardableResult
    func land(why expectedWhy: String? = nil) async -> Bool {
        guard !isBusy, let chat = chatRef, let work = chat.work else { return false }
        let messages = drafts.landMessages(for: repos)
        let why = expectedWhy ?? work.why
        isMerging = true
        defer { isMerging = false }
        do {
            let updated = try await chat.client.landRepos(
                sessionID: chat.session.id,
                MultiRepoLandRequest(
                    why: why,
                    repoMessages: messages.isEmpty ? nil : messages
                )
            )
            if let updated {
                chat.socket.take(updated)
                captureLandingID(from: updated)
                if updated.state == .needsYou {
                    setBanner(updated.line.isEmpty ? Copy.Row.changedMeanwhile : updated.line, isProblem: true)
                    await refreshAfterMutation()
                    return false
                }
            }
            clearBanner()
            await refreshAfterMutation()
            return true
        } catch {
            guard !error.isCancellation else { return false }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                isUnsupported = true
                return false
            }
            handleRefusalOrError(error)
            await refreshAfterMutation()
            return false
        }
    }

    @discardableResult
    func push(targets: [WorkRepo], expectedTips: [String: String]) async -> Bool {
        guard !isBusy, !targets.isEmpty, let chat = chatRef else { return false }
        var items: [PushAllRequest.Item] = []
        for repo in targets {
            guard let tip = expectedTips[repo.id], !tip.isEmpty else {
                setBanner(Copy.Multi.missingExpectedTip, isProblem: true)
                return false
            }
            items.append(PushAllRequest.Item(repoID: repo.id, expectedTip: tip))
        }
        isPushing = true
        defer { isPushing = false }
        do {
            let response = try await chat.client.pushAll(
                sessionID: chat.session.id,
                PushAllRequest(repos: items)
            )
            if let failure = MultiRepoViewLogic.pushFailureBanner(response: response, in: workRepos) {
                setBanner(failure.banner, isProblem: true, detail: failure.detail)
            } else {
                clearBanner()
            }
            await refreshAfterMutation()
            return response.allSucceeded
        } catch {
            guard !error.isCancellation else { return false }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                isUnsupported = true
                return false
            }
            handleRefusalOrError(error)
            await refreshAfterMutation()
            return false
        }
    }

    @discardableResult
    func openPullRequests(items: [MultiRepoPullRequestsRequest.Item]) async -> Bool {
        guard !isBusy, !items.isEmpty, let chat = chatRef else { return false }
        isOpeningPRs = true
        defer { isOpeningPRs = false }
        do {
            let response = try await chat.client.openPullRequests(
                sessionID: chat.session.id,
                MultiRepoPullRequestsRequest(items: items)
            )
            for (repoID, pr) in response.opened {
                openedPRs[repoID] = pr
            }
            if let banner = MultiRepoViewLogic.prFailureBanner(response: response, in: workRepos) {
                setBanner(banner, isProblem: true)
            } else {
                clearBanner()
            }
            await refreshAfterMutation()
            return response.allSucceeded
        } catch {
            guard !error.isCancellation else { return false }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                isUnsupported = true
                return false
            }
            handleRefusalOrError(error)
            await refreshAfterMutation()
            return false
        }
    }

    @discardableResult
    func undoMerge(landingID: String, expectedTips: [String: String], onlySafe: Bool) async -> Bool {
        guard !isBusy, let chat = chatRef else { return false }
        let trimmedID = landingID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedID.isEmpty else {
            setBanner(Copy.Multi.missingLandingID, isProblem: true)
            return false
        }
        guard !expectedTips.isEmpty else {
            setBanner(Copy.Multi.missingExpectedTip, isProblem: true)
            return false
        }
        isUndoingMerge = true
        defer { isUndoingMerge = false }
        do {
            let response = try await chat.client.undoMerge(
                sessionID: chat.session.id,
                UndoMergeRequest(landingID: trimmedID, expectedTips: expectedTips, onlySafe: onlySafe)
            )
            if let work = response.work {
                chat.socket.take(work)
                captureLandingID(from: work)
            }
            if let skipped = MultiRepoViewLogic.undoSkippedBanner(response: response, in: workRepos, targetBranch: targetBranch) {
                setBanner(skipped.banner, isProblem: true, detail: skipped.detail)
            } else {
                lastLandingID = nil
                clearBanner()
            }
            await refreshAfterMutation()
            return response.skipped.isEmpty
        } catch {
            guard !error.isCancellation else { return false }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                isUnsupported = true
                return false
            }
            handleRefusalOrError(error)
            await refreshAfterMutation()
            return false
        }
    }

    func removeCopy() async {
        guard !isBusy, let chat = chatRef else { return }
        isRemovingCopy = true
        defer { isRemovingCopy = false }
        do {
            _ = try await chat.client.cleanUpSession(id: chat.session.id)
            clearBanner()
            await refreshAfterMutation()
        } catch {
            guard !error.isCancellation else { return }
            handleRefusalOrError(error)
        }
    }

    private func handleRefusalOrError(_ error: Error) {
        if case let .refused(message, updated)? = error as? APIError {
            chatRef?.socket.take(updated)
            captureLandingID(from: updated)
            setBanner(message.isEmpty ? Copy.Row.changedMeanwhile : message, isProblem: true)
        } else {
            setBanner(error.localizedDescription, isProblem: true)
        }
    }

    private func setBanner(_ text: String, isProblem: Bool, detail: String? = nil) {
        actionBanner = text
        actionIsProblem = isProblem
        actionDetail = detail
    }

    private func refreshAfterMutation() async {
        pieceByRepoID = [:]
        clashByRepoID = [:]
        guard let chat = chatRef else { return }
        await chat.socket.refreshNow()
        captureLandingID(from: chat.work)
        await loadChanges()
        await chat.refreshChanges(silent: true)
    }
}

/// Read-only repository snapshot loader for the iPhone Project screen.
@MainActor
final class MultiRepoProjectModel: ObservableObject {
    @Published private(set) var snapshot: ProjectReposSnapshot?
    @Published private(set) var isLoading = false
    @Published private(set) var problem: String?
    @Published private(set) var isUnsupported = false

    private var clock: UInt64 = 0

    func load(client: APIClient?, path: String) async {
        guard let client else { return }
        clock &+= 1
        let started = clock
        isLoading = true
        defer { if clock == started { isLoading = false } }
        do {
            let loaded = try await client.fetchProjectRepos(path: path)
            guard clock == started else { return }
            snapshot = loaded
            isUnsupported = !loaded.hasMultiRepoSupport
            problem = nil
        } catch {
            guard clock == started, !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                isUnsupported = true
                problem = nil
                return
            }
            problem = error.localizedDescription
        }
    }
}

// MARK: - Helpers

private enum MultiRepoSheetKind: Identifiable {
    case merge(isPartialRetry: Bool)
    case undoMerge(onlySafe: Bool)
    case push(targets: [WorkRepo])
    case pullRequests(targets: [WorkRepo])

    var id: String {
        switch self {
        case let .merge(isPartialRetry): return "merge:\(isPartialRetry)"
        case let .undoMerge(onlySafe): return "undo:\(onlySafe)"
        case let .push(targets): return "push:\(targets.map(\.id).joined(separator: ","))"
        case let .pullRequests(targets): return "pr:\(targets.map(\.id).joined(separator: ","))"
        }
    }
}

private struct MultiRepoBanner: View {
    let text: String
    let isProblem: Bool
    var detail: String?
    let onDismiss: () -> Void

    @State private var showsDetail = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            NoticeLine(text: text, isProblem: isProblem, onClose: onDismiss)
            if let detail, !detail.isEmpty {
                Button(showsDetail ? Copy.Multi.hideDetails : Copy.Multi.showDetails) {
                    showsDetail.toggle()
                }
                .plainButton(HG.muted)
                if showsDetail {
                    Text(verbatim: detail)
                        .type(Sized.note)
                        .foregroundStyle(isProblem ? HG.bad : HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }
}

private struct MultiRepoWorkNotice: View {
    @ObservedObject var chat: ChatModel

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let notice = chat.socket.notice {
                NoticeLine(text: notice.text, isProblem: notice.isProblem) { chat.socket.putAwayNotice() }
            }
            if let work = chat.work, work.state == .needsYou, !work.line.isEmpty {
                WorkProblem(text: work.line)
            }
        }
    }
}

/// Live output box for running checks inside `MultiRepoChecksContent`.
/// Mirrors `ChecksView`'s private `LiveOutput` because `ChecksView.swift` is outside this piece.
private struct MultiRepoLiveOutput: View {
    @ObservedObject var output: CheckOutput
    let check: String?
    let before: String

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var end = PageEnd()

    var body: some View {
        let blocks = (check ?? output.latest).flatMap { output.blocks[$0] } ?? []
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                if blocks.isEmpty {
                    line(before.isEmpty ? Copy.Checks.printsNothing : before, before.isEmpty ? HG.dim : HG.ink)
                }
                ForEach(blocks) { line($0.text, HG.ink) }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .standsAt(end)
        }
        .keeps(end)
        .frame(maxWidth: .infinity, minHeight: 120, maxHeight: 260)
        .overlay(alignment: .bottom) {
            if !end.isAtEnd {
                Button(Copy.Checks.toEnd) { end.go(animated: !reduceMotion) }
                    .mainButton(isFilled: false, size: .small)
                    .background { Capsule(style: .circular).fill(HG.background) }
                    .padding(.bottom, 10)
            }
        }
        .codeSurface()
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Checks.output)
    }

    private func line(_ text: String, _ color: Color) -> some View {
        Text(verbatim: text.isEmpty ? " " : text)
            .type(.monoSmall)
            .foregroundStyle(color)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// MARK: - Grouped Changes screen content

struct MultiRepoChangesContent: View {
    @ObservedObject var chat: ChatModel
    @ObservedObject var model: MultiRepoSessionModel
    let canRestore: Bool

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.verticalSizeClass) private var heightClass
    @Environment(\.bottomSpace) private var bottomSpace

    @State private var expandedIDs: Set<String> = []
    @State private var collapsedByUserIDs: Set<String> = []
    @State private var openFileKey: String?
    @State private var showAllClean = false
    @State private var activeSheet: MultiRepoSheetKind?
    @State private var goesOn = false

    private var isBottomInPage: Bool { typeSize.isAccessibilitySize || heightClass == .compact }

    private var repos: [RepoChanges] { model.repos }
    private var names: [String: String] { MultiRepo.displayNames(for: repos) }
    private var folded: FoldedRepoChanges { MultiRepo.foldChanges(repos, showAllClean: showAllClean) }
    private var dirtyRepos: [RepoChanges] { repos.filter(\.needsCommitBox) }
    private var writableGitRepos: [RepoChanges] { repos.filter { !$0.readOnly && $0.isGitRepo && !$0.isPlain } }
    private var pushTargets: [WorkRepo] { MultiRepo.pushableRepos(in: model.workRepos) }
    private var readyToMergeCount: Int { MultiRepoViewLogic.readyToMergeCount(in: repos) }
    private var isPartialRetry: Bool {
        chat.work?.reason == .notLanded && chat.work?.undoMergeEligibility.onlySafe == true
    }

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    header
                    MultiRepoWorkNotice(chat: chat)
                        .padding(.horizontal, Space.side)
                        .padding(.bottom, 8)
                    if let banner = model.actionBanner {
                        MultiRepoBanner(text: banner, isProblem: model.actionIsProblem, detail: model.actionDetail) {
                            model.clearBanner()
                        }
                        .padding(.horizontal, Space.side)
                        .padding(.bottom, 10)
                    }
                    if model.changes == nil {
                        loadingOrErrorState
                    } else {
                        topActions
                            .padding(.horizontal, Space.side)
                            .padding(.bottom, 12)
                        LazyVStack(alignment: .leading, spacing: 0) {
                            ForEach(folded.expanded) { repo in
                                repoGroup(repo, startsExpanded: true)
                            }
                            ForEach(folded.collapsed) { repo in
                                repoGroup(repo, startsExpanded: false)
                            }
                            if folded.hasHiddenUnchanged {
                                Button(Copy.Multi.unchangedShowAll(folded.hiddenUnchanged.count)) {
                                    showAllClean = true
                                }
                                .plainButton()
                                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                                .padding(.horizontal, Space.side)
                                .overlay(alignment: .top) { Rule() }
                            } else if showAllClean, folded.collapsed.count > MultiRepo.cleanOverflowLimit {
                                Button(Copy.Multi.showFewer) { showAllClean = false }
                                    .plainButton()
                                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                                    .padding(.horizontal, Space.side)
                                    .overlay(alignment: .top) { Rule() }
                            }
                        }
                        .opacity(chat.isInReach ? 1 : 0.65)
                    }
                    if isBottomInPage {
                        bottomActions
                            .padding(.horizontal, Space.side)
                            .padding(.top, 24)
                    }
                }
                .frame(maxWidth: ScreenWidth.column, alignment: .leading)
                .frame(maxWidth: .infinity)
                .padding(.bottom, 24)
                .goesOnBelow($goesOn, room: 24)
            }
            .scrollBounceBehavior(.basedOnSize)
            .scrollDismissesKeyboard(.interactively)
            .pullForNews { await model.loadChanges() }

            if !isBottomInPage {
                bottomActions
                    .padding(.horizontal, Space.side)
                    .padding(.top, 10)
                    .padding(.bottom, bottomSpace)
                    .frame(maxWidth: ScreenWidth.column)
                    .frame(maxWidth: .infinity)
                    .ruledOff(goesOn)
            }
        }
        .sheet(item: $activeSheet) { sheet in
            sheetView(sheet)
        }
    }

    @ViewBuilder
    private var loadingOrErrorState: some View {
        VStack(alignment: .leading, spacing: 10) {
            if model.isLoadingChanges {
                HStack(spacing: 10) {
                    TurningArc(size: 16, lineWidth: 1.8)
                    Text(Copy.Multi.checkingRepos).type(.small).foregroundStyle(HG.muted)
                }
            } else if !chat.isInReach || model.changesProblem != nil {
                ButtonPair {
                    Button(Copy.Changes.tryAgain) {
                        chat.socket.reconnectNow()
                        Task { await model.loadChanges() }
                    }
                    .buttonStyle(.pill(.outlined, height: 48))
                    if !chat.isInReach {
                        Button(Copy.Changes.connection) { navigator.open(.connection) }
                            .buttonStyle(.pill(.outlined, height: 48))
                    }
                }
            }
        }
        .padding(.horizontal, Space.side)
        .padding(.top, 8)
    }

    private var header: some View {
        let changedCount = repos.filter(\.hasChanges).count
        let unchangedCount = max(0, repos.count - changedCount)
        return VStack(alignment: .leading, spacing: 6) {
            Text(model.changes == nil ? Copy.Multi.checkingRepos : Copy.Multi.changesSummary(changed: changedCount, unchanged: unchangedCount))
                .type(.headline)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            if writableGitRepos.count >= 2 {
                Text(Copy.Multi.readyToMerge(ready: readyToMergeCount, total: writableGitRepos.count, branch: model.targetBranch))
                    .type(.small)
                    .foregroundStyle(HG.muted)
            }
            if !chat.isInReach {
                offlineRow
            } else if let problem = model.changesProblem {
                ProblemText(problem)
                if model.changes != nil {
                    Button(Copy.Changes.tryAgain) { Task { await model.loadChanges() } }
                        .plainButton(HG.accentText, isStrong: true)
                }
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, Space.side)
        .padding(.top, 12)
        .padding(.bottom, 12)
    }

    private var offlineRow: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let updatedAt = model.changesUpdatedAt {
                Text(Copy.Changes.asOf(updatedAt.formatted(Date.FormatStyle(date: .omitted, time: .shortened).locale(AppLanguage.locale))))
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
            } else {
                Text(Copy.Multi.cachedOffline)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
            }
            if model.changes != nil {
                Flow(spacing: 16, lineSpacing: 4) {
                    Button(Copy.Changes.tryAgain) {
                        chat.socket.reconnectNow()
                        Task { await model.loadChanges() }
                    }
                    .plainButton(HG.accentText)
                    Button(Copy.Changes.connection) { navigator.open(.connection) }
                        .plainButton()
                }
            }
        }
    }

    private var topActions: some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0))
            : AnyLayout(Flow(spacing: 16, lineSpacing: 0))
        return layout {
            if !dirtyRepos.isEmpty {
                Button(model.isCommitting ? Copy.Multi.committing : Copy.Multi.commitAll) {
                    Task { await model.commitAll() }
                }
                .plainButton(HG.accentText, isStrong: true)
                .disabled(!chat.isInReach || model.isBusy || !model.drafts.canCommitAll(for: repos))
            }
            Button(ChoiceWords.askAgent) { navigator.ask(ChoiceWords.aboutChanges, in: chat) }
                .plainButton()
            if canRestore {
                Button(Copy.Restore.name) { navigator.open(.chatRestore(chat)) }
                    .plainButton()
            }
        }
    }

    private func isRepoExpanded(_ repo: RepoChanges, startsExpanded: Bool) -> Bool {
        if startsExpanded { return !collapsedByUserIDs.contains(repo.id) }
        return expandedIDs.contains(repo.id)
    }

    private func toggleRepo(_ repo: RepoChanges, startsExpanded: Bool) {
        if startsExpanded {
            if collapsedByUserIDs.contains(repo.id) {
                collapsedByUserIDs.remove(repo.id)
            } else {
                collapsedByUserIDs.insert(repo.id)
            }
        } else {
            if expandedIDs.contains(repo.id) {
                expandedIDs.remove(repo.id)
            } else {
                expandedIDs.insert(repo.id)
            }
        }
    }

    private func repoGroup(_ repo: RepoChanges, startsExpanded: Bool) -> some View {
        let label = names[repo.id] ?? repo.name
        let expanded = isRepoExpanded(repo, startsExpanded: startsExpanded)
        let diffs = repo.files.map { FileDiff.cached($0.diff) }
        let added = diffs.reduce(0) { $0 + $1.added }
        let removed = diffs.reduce(0) { $0 + $1.removed }

        return VStack(alignment: .leading, spacing: 0) {
            Rule()
            Button { toggleRepo(repo, startsExpanded: startsExpanded) } label: {
                repoHeader(repo, label: label, added: added, removed: removed, expanded: expanded)
            }
            .buttonStyle(.row)
            .padding(.horizontal, Space.side)

            if expanded {
                if repo.clash?.state == .lines {
                    Text(Copy.Multi.clashSameLines)
                        .type(Sized.note)
                        .foregroundStyle(HG.bad)
                        .padding(.horizontal, Space.side)
                        .padding(.bottom, 8)
                }
                if repo.readOnly {
                    Text(Copy.Multi.readOnlyNote)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .padding(.horizontal, Space.side)
                        .padding(.bottom, 10)
                } else if !repo.isPlain && !repo.hasRemote && repo.isGitRepo {
                    Text(Copy.Multi.noRemote)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .padding(.horizontal, Space.side)
                        .padding(.bottom, 8)
                }

                ForEach(Array(repo.files.enumerated()), id: \.element.id) { index, file in
                    if repo.isPlain {
                        plainFileRow(repo: repo, file: file, hasRule: index > 0)
                    } else {
                        let key = "\(repo.id)::\(file.path)"
                        let isOpen = openFileKey == key
                        let fullPath = MultiRepoViewLogic.fullRepoFilePath(repoRelPath: repo.relPath, filePath: file.path)
                        FileRow(
                            file: file,
                            isOpen: isOpen,
                            hasRule: index > 0 && openFileKey != "\(repo.id)::\(repo.files[index - 1].path)",
                            reasonText: nil,
                            reasonIsBad: false,
                            supportsStep3: false,
                            startsExpanded: false,
                            isInReach: chat.isInReach,
                            inFlightPartIDs: [],
                            isFineBusy: false,
                            comments: [],
                            guardFindings: [],
                            reviewNotes: [],
                            isReviewStale: false,
                            onToggle: { openFileKey = isOpen ? nil : key },
                            onShowFile: { navigator.open(.chatFile(chat, path: fullPath)) },
                            onTakeBackPart: { _ in },
                            onSetPartIncluded: { _, _ in },
                            onCreateComment: { _, _ in nil },
                            onUpdateComment: { _, _ in nil },
                            onDeleteComment: { _ in nil },
                            onToggleFine: {}
                        )
                    }
                }

                if repo.isPlain, repo.hasChanges, canRestore {
                    Button(Copy.Multi.undoChanges) {
                        navigator.open(.chatRestore(chat))
                    }
                    .plainButton(HG.accentText, isStrong: true)
                    .padding(.horizontal, Space.side)
                    .padding(.vertical, 6)
                    .disabled(!chat.isInReach)
                }

                if repo.needsCommitBox {
                    commitBox(repo, label: label)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 10)
                        .padding(.bottom, 14)
                }
            }
        }
    }

    private func repoHeader(_ repo: RepoChanges, label: String, added: Int, removed: Int, expanded: Bool) -> some View {
        let meta = repoMetaText(repo)
        let titleView = Text(verbatim: repo.readOnly ? Copy.Multi.readOnlyRow(label) : (repo.isPlain ? Copy.Multi.plainRow(label, files: repo.files.count) : (!repo.hasChanges && !expanded ? Copy.Multi.cleanRow(label, branch: repo.target) : label)))
            .type(.rowStrong)
            .foregroundStyle(HG.ink)
            .lineLimit(typeSize.isAccessibilitySize ? 2 : 1)
            .truncationMode(.middle)
        let chevron = Chevron(direction: expanded ? .down : .forward, width: 6, lineWidth: 1.6)
            .foregroundStyle(HG.dim)
            .frame(width: 14, alignment: .center)

        return Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 8) {
                        chevron
                        titleView
                    }
                    if let meta, !meta.isEmpty {
                        Text(verbatim: meta)
                            .type(Sized.note)
                            .foregroundStyle(repoMetaColor(repo))
                            .padding(.leading, 22)
                    }
                    if !repo.isPlain, added > 0 || removed > 0 {
                        ChangeCounts(added: added, removed: removed, style: Sized.fact)
                            .padding(.leading, 22)
                    }
                }
                .frame(maxWidth: .infinity, minHeight: 48, alignment: .leading)
                .padding(.vertical, 10)
            } else {
                HStack(spacing: 8) {
                    chevron
                    VStack(alignment: .leading, spacing: 2) {
                        titleView
                        if let meta, !meta.isEmpty {
                            Text(verbatim: meta)
                                .type(Sized.note)
                                .foregroundStyle(repoMetaColor(repo))
                                .lineLimit(1)
                                .truncationMode(.tail)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    if !repo.isPlain, added > 0 || removed > 0 {
                        ChangeCounts(added: added, removed: removed, style: Sized.fact)
                    }
                }
                .frame(minHeight: 48)
                .padding(.vertical, 6)
            }
        }
        .contentShape(Rectangle())
    }

    private func repoMetaText(_ repo: RepoChanges) -> String? {
        if repo.readOnly || repo.isPlain { return nil }
        var parts: [String] = []
        if let target = repo.target, !target.isEmpty { parts.append(target) }
        if !repo.hasRemote { parts.append(Copy.Multi.localOnlyLabel) }
        if let checks = repo.checks {
            switch checks.state {
            case .passed:
                parts.append(checks.passed > 0 ? Copy.Fact.passed(checks.passed) : Copy.Fact.checksPassed)
            case .failed:
                parts.append(checks.failed > 0 ? Copy.Fact.failed(checks.failed) : Copy.Fact.checksFailed)
            case .running:
                parts.append(Copy.Fact.checksRun)
            case .waiting:
                parts.append(Copy.Fact.checksWait)
            default:
                break
            }
        }
        if repo.clash?.state == .lines {
            parts.append(Copy.Fact.someClash)
        }
        return parts.isEmpty ? nil : parts.joined(separator: ", ")
    }

    private func repoMetaColor(_ repo: RepoChanges) -> Color {
        if repo.clash?.state == .lines || repo.checks?.state == .failed {
            return HG.bad
        }
        return HG.muted
    }

    private func plainFileRow(repo: RepoChanges, file: ChangedFileItem, hasRule: Bool) -> some View {
        let fullPath = MultiRepoViewLogic.fullRepoFilePath(repoRelPath: repo.relPath, filePath: file.path)
        return Button {
            navigator.open(.chatFile(chat, path: fullPath))
        } label: {
            HStack(spacing: 12) {
                Text(verbatim: file.fileName)
                    .type(.mono)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Chevron().foregroundStyle(HG.dim)
            }
            .padding(.horizontal, Space.side)
            .frame(minHeight: 48)
            .overlay(alignment: .top) { if hasRule { Rule().padding(.horizontal, Space.side) } }
        }
        .buttonStyle(.row)
    }

    private func commitBox(_ repo: RepoChanges, label: String) -> some View {
        let binding = Binding<String>(
            get: { model.drafts[repo.id] },
            set: { model.drafts[repo.id] = $0 }
        )
        let isEmpty = model.drafts[repo.id].trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        let isCommittingThis = model.isCommitting && model.committingRepoID == repo.id
        return VStack(alignment: .leading, spacing: 8) {
            WordField(label: Copy.Multi.commitMessageFor(label), text: binding, lines: 1...6)
            Button(isCommittingThis ? Copy.Multi.committing : Copy.Multi.commit) {
                Task { await model.commitOne(repo) }
            }
            .plainButton(HG.accentText, isStrong: true)
            .disabled(!chat.isInReach || model.isBusy || isEmpty)
        }
    }

    @ViewBuilder
    private var bottomActions: some View {
        if model.changes == nil {
            EmptyView()
        } else if !dirtyRepos.isEmpty {
            Button(model.isCommitting ? Copy.Multi.committing : Copy.Multi.commitAll) {
                Task { await model.commitAll() }
            }
            .buttonStyle(.pill(.filled))
            .disabled(!chat.isInReach || model.isBusy || !model.drafts.canCommitAll(for: repos))
        } else if chat.work?.offers(.land) != nil {
            Button(model.isMerging ? Copy.Multi.merging : Copy.Workers.mergeInto(model.targetBranch)) {
                model.clearBanner()
                activeSheet = .merge(isPartialRetry: isPartialRetry)
            }
            .buttonStyle(.pill(.filled))
            .disabled(!chat.isInReach || model.isBusy)
        } else if !pushTargets.isEmpty {
            ButtonPair(spacing: 12) {
                Button(Copy.Multi.openPullRequests) {
                    model.clearBanner()
                    activeSheet = .pullRequests(targets: pushTargets)
                }
                .buttonStyle(.pill(.outlined))
                .disabled(!chat.isInReach || model.isBusy)
                Button(model.isPushing ? Copy.Multi.pushing : Copy.Multi.pushAll) {
                    model.clearBanner()
                    activeSheet = .push(targets: pushTargets)
                }
                .buttonStyle(.pill(.outlined))
                .disabled(!chat.isInReach || model.isBusy)
            }
        }
    }

    @ViewBuilder
    private func sheetView(_ sheet: MultiRepoSheetKind) -> some View {
        switch sheet {
        case let .merge(isPartialRetry):
            MultiRepoMergeConfirmSheet(model: model, isPartialRetry: isPartialRetry)
        case let .undoMerge(onlySafe):
            MultiRepoUndoMergeSheet(model: model, onlySafe: onlySafe)
        case let .push(targets):
            MultiRepoPushConfirmSheet(model: model, targets: targets)
        case let .pullRequests(targets):
            MultiRepoPRConfirmSheet(model: model, targets: targets)
        }
    }
}

// MARK: - Grouped Commit screen content

struct MultiRepoCommitContent: View {
    @ObservedObject var chat: ChatModel
    @ObservedObject var model: MultiRepoSessionModel

    @EnvironmentObject private var navigator: Navigator
    @State private var activeSheet: MultiRepoSheetKind?

    private var orderedDirty: [RepoChanges] {
        MultiRepo.commitOrder(model.repos).filter(\.needsCommitBox)
    }

    private var names: [String: String] {
        MultiRepo.displayNames(for: model.repos)
    }

    private var pushTargets: [WorkRepo] {
        MultiRepo.pushableRepos(in: model.workRepos)
    }

    private var isPartialRetry: Bool {
        chat.work?.reason == .notLanded && chat.work?.undoMergeEligibility.onlySafe == true
    }

    var body: some View {
        ScreenPage {
            VStack(alignment: .leading, spacing: 0) {
                MultiRepoWorkNotice(chat: chat)
                    .padding(.top, 12)

                if model.changes == nil {
                    VStack(alignment: .leading, spacing: 10) {
                        Text(Copy.Multi.checkingRepos)
                            .type(.headline)
                            .foregroundStyle(HG.ink)
                            .accessibilityAddTraits(.isHeader)
                        if !chat.isInReach {
                            Text(Copy.Multi.cachedOffline).type(.small).foregroundStyle(HG.muted)
                        } else if let problem = model.changesProblem {
                            ProblemText(problem)
                        }
                        if model.isLoadingChanges {
                            HStack(spacing: 10) {
                                TurningArc(size: 16, lineWidth: 1.8)
                                Text(Copy.Multi.checkingRepos).type(.small).foregroundStyle(HG.muted)
                            }
                        } else {
                            ButtonPair {
                                Button(Copy.Changes.tryAgain) {
                                    chat.socket.reconnectNow()
                                    Task { await model.loadChanges() }
                                }
                                .buttonStyle(.pill(.outlined, height: 48))
                                if !chat.isInReach {
                                    Button(Copy.Changes.connection) { navigator.open(.connection) }
                                        .buttonStyle(.pill(.outlined, height: 48))
                                }
                            }
                        }
                    }
                    .padding(.top, 12)
                } else {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(orderedDirty.isEmpty ? Copy.Multi.noChanges : Copy.Multi.changesSummary(changed: orderedDirty.count, unchanged: max(0, model.repos.count - orderedDirty.count)))
                            .type(.headline)
                            .foregroundStyle(HG.ink)
                            .accessibilityAddTraits(.isHeader)
                        if !orderedDirty.isEmpty {
                            Text(Copy.Multi.confirmMergeTargetsNote)
                                .type(.small)
                                .foregroundStyle(HG.muted)
                        }
                    }
                    .padding(.top, 12)
                    .padding(.bottom, 16)

                    if let banner = model.actionBanner {
                        MultiRepoBanner(text: banner, isProblem: model.actionIsProblem, detail: model.actionDetail) {
                            model.clearBanner()
                        }
                        .padding(.bottom, 12)
                    }

                    LazyVStack(alignment: .leading, spacing: 18) {
                        ForEach(orderedDirty) { repo in
                            let label = names[repo.id] ?? repo.name
                            let binding = Binding<String>(
                                get: { model.drafts[repo.id] },
                                set: { model.drafts[repo.id] = $0 }
                            )
                            VStack(alignment: .leading, spacing: 6) {
                                Rule()
                                Text(verbatim: label)
                                    .type(.rowStrong)
                                    .foregroundStyle(HG.ink)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                                    .padding(.top, 10)
                                if !repo.hasRemote {
                                    Text(Copy.Multi.noRemote)
                                        .type(Sized.note)
                                        .foregroundStyle(HG.muted)
                                }
                                WordField(label: Copy.Multi.commitMessageFor(label), text: binding, lines: 2...8)
                                    .padding(.top, 4)
                            }
                        }
                    }
                    .opacity(chat.isInReach ? 1 : 0.65)

                    if orderedDirty.isEmpty, !pushTargets.isEmpty {
                        VStack(spacing: 0) {
                            Button {
                                model.clearBanner()
                                activeSheet = .push(targets: pushTargets)
                            } label: {
                                LinkRowLabel(title: Copy.Multi.pushAll, hasRule: false)
                            }
                            .buttonStyle(.row)
                            .disabled(!chat.isInReach || model.isBusy)
                            Button {
                                model.clearBanner()
                                activeSheet = .pullRequests(targets: pushTargets)
                            } label: {
                                LinkRowLabel(title: Copy.Multi.openPullRequests)
                            }
                            .buttonStyle(.row)
                            .disabled(!chat.isInReach || model.isBusy)
                        }
                        .padding(.top, 8)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, Space.side)
        } bottom: {
            if model.changes == nil {
                EmptyView()
            } else if !orderedDirty.isEmpty {
                Button(model.isCommitting ? Copy.Multi.committing : Copy.Multi.commitAll) {
                    Task { await model.commitAll() }
                }
                .buttonStyle(.pill(.filled))
                .disabled(!chat.isInReach || model.isBusy || !model.drafts.canCommitAll(for: model.repos))
            } else if chat.work?.offers(.land) != nil {
                Button(model.isMerging ? Copy.Multi.merging : Copy.Workers.mergeInto(model.targetBranch)) {
                    model.clearBanner()
                    activeSheet = .merge(isPartialRetry: isPartialRetry)
                }
                .buttonStyle(.pill(.filled))
                .disabled(!chat.isInReach || model.isBusy)
            } else {
                Button(Copy.Changes.done) { navigator.back(to: { $0 == .chat(chat) }) }
                    .buttonStyle(.pill(.outlined))
            }
        }
        .pullForNews { await model.loadChanges() }
        .sheet(item: $activeSheet) { sheet in
            switch sheet {
            case let .merge(isPartialRetry):
                MultiRepoMergeConfirmSheet(model: model, isPartialRetry: isPartialRetry)
            case let .undoMerge(onlySafe):
                MultiRepoUndoMergeSheet(model: model, onlySafe: onlySafe)
            case let .push(targets):
                MultiRepoPushConfirmSheet(model: model, targets: targets)
            case let .pullRequests(targets):
                MultiRepoPRConfirmSheet(model: model, targets: targets)
            }
        }
    }
}

// MARK: - Grouped Checks screen content

struct MultiRepoChecksContent: View {
    @ObservedObject var chat: ChatModel
    @ObservedObject var model: MultiRepoSessionModel
    let onStep: (Work.Step) -> Void

    @EnvironmentObject private var navigator: Navigator
    @State private var expandedCleanIDs: Set<String> = []
    @State private var collapsedActiveIDs: Set<String> = []
    @State private var openCheckID: String?
    @State private var showAllClean = false

    private var repoChecks: [RepoChecks] { model.checksResponse?.repos ?? [] }
    private var names: [String: String] {
        MultiRepo.displayNames(for: repoChecks.map { (id: $0.id, name: $0.name, relPath: $0.relPath) })
    }
    private var activeRepos: [RepoChecks] { MultiRepoViewLogic.activeCheckRepos(in: repoChecks) }
    private var cleanRepos: [RepoChecks] { MultiRepoViewLogic.cleanCheckRepos(in: repoChecks) }

    private var runningCheck: Check? {
        for repo in repoChecks {
            if let match = repo.chosen.first(where: { $0.result?.state == .running }) {
                return match
            }
        }
        return nil
    }

    var body: some View {
        let foldedClean = MultiRepo.foldDiscovery(cleanRepos, limit: MultiRepo.cleanOverflowLimit, showAll: showAllClean)
        let summary = chat.work?.checks.map { checksSummary($0) } ?? Copy.Checks.name
        WorkPage {
            VStack(alignment: .leading, spacing: 0) {
                WorkHead(title: summary, note: model.checksProblem)

                if model.checksResponse == nil {
                    VStack(alignment: .leading, spacing: 10) {
                        if model.isLoadingChecks {
                            HStack(spacing: 10) {
                                TurningArc(size: 16, lineWidth: 1.8)
                                Text(Copy.Checks.looking).type(.small).foregroundStyle(HG.muted)
                            }
                        } else if !chat.isInReach || model.checksProblem != nil {
                            ButtonPair {
                                Button(Copy.Changes.tryAgain) {
                                    chat.socket.reconnectNow()
                                    Task { await model.loadChecks() }
                                }
                                .buttonStyle(.pill(.outlined, height: 48))
                                if !chat.isInReach {
                                    Button(Copy.Changes.connection) { navigator.open(.connection) }
                                        .buttonStyle(.pill(.outlined, height: 48))
                                }
                            }
                        }
                    }
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 16)
                } else {
                    if chat.work?.checks?.state == .running || runningCheck != nil {
                        MultiRepoLiveOutput(
                            output: chat.checks.socket.checkOutput,
                            check: runningCheck?.id,
                            before: CheckOutput.tidy(runningCheck?.result?.output ?? "")
                        )
                        .padding(.horizontal, Sized.side)
                        .padding(.top, 16)
                    }

                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(activeRepos) { repo in
                            repoSection(repo, startsExpanded: true)
                        }
                        ForEach(foldedClean.visible) { repo in
                            repoSection(repo, startsExpanded: false)
                        }
                        if foldedClean.hasFolded {
                            Button(Copy.Multi.unchangedShowAll(foldedClean.hiddenCount)) {
                                showAllClean = true
                            }
                            .plainButton()
                            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                            .padding(.horizontal, Sized.side)
                            .overlay(alignment: .top) { Rule() }
                        }
                    }
                    .padding(.top, 16)
                    .opacity(chat.isInReach ? 1 : 0.65)
                }
            }
        } foot: {
            VStack(alignment: .leading, spacing: 12) {
                if let problem = chat.checks.problem { WorkProblem(text: problem) }
                footerButtons
            }
        }
        .pullForNews { await model.loadChecks() }
        .onChange(of: chat.work?.checks) { _, _ in Task { await model.loadChecks() } }
    }

    private func checksSummary(_ checks: Work.Checks) -> String {
        switch checks.state {
        case .passed: return checks.passed > 0 ? Copy.Fact.passed(checks.passed) : Copy.Fact.checksPassed
        case .failed: return checks.failed > 0 ? Copy.Fact.failed(checks.failed) : Copy.Fact.checksFailed
        case .running: return Copy.Checks.runningSome
        case .waiting: return Copy.Checks.waiting
        case .stopped: return Copy.Checks.stopped
        case .looking: return Copy.Checks.looking
        case .old: return Copy.Checks.old
        case .none: return Copy.Checks.nothing
        }
    }

    private func isExpanded(_ repo: RepoChecks, startsExpanded: Bool) -> Bool {
        startsExpanded ? !collapsedActiveIDs.contains(repo.id) : expandedCleanIDs.contains(repo.id)
    }

    private func toggle(_ repo: RepoChecks, startsExpanded: Bool) {
        if startsExpanded {
            if collapsedActiveIDs.contains(repo.id) { collapsedActiveIDs.remove(repo.id) } else { collapsedActiveIDs.insert(repo.id) }
        } else {
            if expandedCleanIDs.contains(repo.id) { expandedCleanIDs.remove(repo.id) } else { expandedCleanIDs.insert(repo.id) }
        }
    }

    private func repoSection(_ repo: RepoChecks, startsExpanded: Bool) -> some View {
        let label = names[repo.id] ?? repo.name
        let expanded = isExpanded(repo, startsExpanded: startsExpanded)
        let chosen = repo.chosen
        return VStack(alignment: .leading, spacing: 0) {
            Rule()
            Button { toggle(repo, startsExpanded: startsExpanded) } label: {
                HStack(spacing: 8) {
                    Chevron(direction: expanded ? .down : .forward, width: 6, lineWidth: 1.6)
                        .foregroundStyle(HG.dim)
                        .frame(width: 14, alignment: .center)
                    Text(verbatim: label)
                        .type(Sized.strong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if !repo.hasChanges {
                        Text(Copy.Multi.noChanges)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                            .fixedSize()
                    }
                }
                .padding(.horizontal, Sized.side)
                .frame(minHeight: 48)
            }
            .buttonStyle(.row)

            if expanded {
                if chosen.isEmpty {
                    Text(repo.hasChanges ? Copy.Checks.choose : Copy.Multi.noChanges)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .padding(.horizontal, Sized.side)
                        .padding(.bottom, 12)
                } else {
                    ForEach(chosen) { check in
                        let time = check.result?.seconds.map { DurationFormatter.short(seconds: $0) }
                        let trailing = [check.outcome, check.outcome == nil ? nil : time].compactMap { $0 }.joined(separator: ", ")
                        VStack(alignment: .leading, spacing: 0) {
                            WorkLine(
                                mark: check.mark,
                                title: check.name,
                                note: check.words,
                                isNoteCode: true,
                                trailing: trailing.isEmpty ? nil : trailing,
                                isStrong: true,
                                hasRule: false
                            )
                            if let output = check.result?.output, !output.isEmpty {
                                let isOpen = openCheckID == "\(repo.id)::\(check.id)"
                                let lines = output.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline).count
                                Button(isOpen ? Copy.Checks.hideOutput : Copy.Checks.showOutput(CountWords.lines(lines))) {
                                    openCheckID = isOpen ? nil : "\(repo.id)::\(check.id)"
                                }
                                .plainButton()
                                .padding(.leading, WorkLine.indent)
                                if isOpen {
                                    CodeLines(text: output)
                                        .padding(.bottom, 12)
                                }
                            }
                        }
                        .padding(.horizontal, Sized.side)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private var footerButtons: some View {
        let state = chat.work?.checks?.state
        if state == .running || state == .waiting {
            WorkButtons {} main: {
                Button(Copy.Checks.stop) { Task { await chat.checks.stop() } }
                    .mainButton(isFilled: false)
                    .disabled(!chat.isInReach || chat.checks.isSending)
            }
        } else if state == .failed, let fix = chat.work?.steps(on: .checks).first {
            WorkButtons {
                Button(Copy.Checks.runAgain) { Task { await chat.checks.run() } }
                    .disabled(!chat.isInReach || chat.checks.isSending)
            } main: {
                Button(fix.title) { onStep(fix) }
                    .mainButton(isFilled: true)
                    .disabled(!chat.isInReach || chat.steps.running != nil)
            }
        } else {
            WorkButtons {} main: {
                Button(Copy.Checks.run) { Task { await chat.checks.run() } }
                    .mainButton(isFilled: true)
                    .disabled(!chat.isInReach || chat.checks.isSending)
            }
        }
    }
}

// MARK: - Multi-repo Clash screen content

struct MultiRepoClashContent: View {
    @ObservedObject var chat: ChatModel
    @ObservedObject var model: MultiRepoSessionModel
    let ourName: String
    let onStep: (Work.Step) -> Void

    private var clashingRepos: [WorkRepo] {
        model.workRepos.filter { $0.isWritableGit && ($0.clash?.state == .lines || $0.clash?.state == .sameFile) }
    }

    private var names: [String: String] {
        MultiRepo.displayNames(for: model.workRepos)
    }

    private var selectedRepo: WorkRepo? {
        clashingRepos.first { $0.id == model.selectedClashRepoID } ?? clashingRepos.first
    }

    var body: some View {
        let branch = model.targetBranch
        WorkPage {
            VStack(alignment: .leading, spacing: 0) {
                if clashingRepos.count > 1 {
                    Flow(spacing: 16, lineSpacing: 4) {
                        ForEach(clashingRepos) { repo in
                            let isOn = repo.id == selectedRepo?.id
                            Button(names[repo.id] ?? repo.name) {
                                model.selectedClashRepoID = repo.id
                            }
                            .plainButton(isOn ? HG.ink : HG.muted, isStrong: isOn)
                            .accessibilityAddTraits(isOn ? .isSelected : [])
                        }
                    }
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 8)
                }

                if let repo = selectedRepo,
                   let other = repo.clash?.first(.lines) ?? repo.clash?.first(.sameFile) {
                    if let detail = model.clashByRepoID[repo.id] {
                        let words = ClashWords(detail, with: other, branch: repo.main?.branch ?? branch)
                        WorkHead(title: words.title, note: words.note)
                        ForEach(words.files.filter { !$0.places.isEmpty }) { file in
                            VStack(alignment: .leading, spacing: 0) {
                                Text(verbatim: file.path)
                                    .type(.monoSmall)
                                    .foregroundStyle(HG.muted)
                                    .lineLimit(1)
                                    .truncationMode(.head)
                                    .padding(.horizontal, Sized.side)
                                    .padding(.vertical, 10)
                                ForEach(file.places) { place in
                                    if place.id != file.places.first?.id { Rule() }
                                    ClashPlace(place: place, ourName: ourName, otherName: other.label(repo.main?.branch ?? branch))
                                }
                            }
                            .background(HG.code)
                            .overlay(alignment: .top) { Rule() }
                            .overlay(alignment: .bottom) { Rule() }
                            .padding(.top, 16)
                        }
                        let whole = words.files.filter(\.places.isEmpty)
                        if !whole.isEmpty {
                            VStack(spacing: 0) {
                                ForEach(whole) { file in
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(verbatim: file.path).type(Sized.mono).foregroundStyle(HG.ink)
                                        if other.kind == .lines {
                                            Text(Copy.Clash.wholeNote).type(Sized.note).foregroundStyle(HG.muted)
                                        }
                                    }
                                    .fixedSize(horizontal: false, vertical: true)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .padding(.vertical, 8)
                                    .frame(minHeight: Sized.lineHeight)
                                    .overlay(alignment: .top) { Rule() }
                                    .accessibilityElement(children: .combine)
                                }
                                Rule()
                            }
                            .padding(.horizontal, Sized.side)
                            .padding(.top, 20)
                        }
                    } else {
                        WorkHead(title: Copy.Clash.looking)
                    }
                } else {
                    WorkHead(title: Copy.Clash.gone)
                }
            }
        } foot: {
            VStack(alignment: .leading, spacing: 12) {
                if let problem = model.clashProblem { WorkProblem(text: problem) }
                if let fix = chat.work?.steps(on: .clash).first {
                    WorkButtons {} main: {
                        Button(fix.title) { onStep(fix) }
                            .mainButton(isFilled: true)
                            .disabled(!chat.isInReach || chat.steps.running != nil)
                    }
                }
            }
        }
        .task(id: selectedRepo?.id) {
            if let repo = selectedRepo,
               let other = repo.clash?.first(.lines) ?? repo.clash?.first(.sameFile) {
                await model.loadClash(for: repo, other: other)
            }
        }
    }
}

// MARK: - Multi-repo Main proof screen content

struct MultiRepoMainContent: View {
    @ObservedObject var chat: ChatModel
    @ObservedObject var model: MultiRepoSessionModel
    let work: Work
    var isQuiet = false
    let onStep: (Work.Step) -> Void

    @Environment(\.openURL) private var openURL
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var showAll = false
    @State private var expandedLostIDs: Set<String> = []
    @State private var activeSheet: MultiRepoSheetKind?

    private var allRepos: [WorkRepo] { work.repos ?? [] }
    private var names: [String: String] { MultiRepo.displayNames(for: allRepos) }
    private var folded: FoldedList<WorkRepo> { MultiRepo.foldWorkRepos(allRepos, showAll: showAll) }
    private var pushTargets: [WorkRepo] { MultiRepo.pushableRepos(in: allRepos) }
    private var allVerifiedInMain: Bool { MultiRepo.weakestMainState(in: allRepos) == .inMain }

    var body: some View {
        let words = MainWords(work, isOwnCopy: chat.session.isInCopy)
        WorkPage {
            VStack(alignment: .leading, spacing: 0) {
                WorkHead(title: words.title, note: words.notes.joined(separator: " "), since: words.since)

                if let banner = model.actionBanner {
                    MultiRepoBanner(text: banner, isProblem: model.actionIsProblem, detail: model.actionDetail) {
                        model.clearBanner()
                    }
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 12)
                }

                if !words.steps.isEmpty {
                    VStack(alignment: .leading, spacing: 0) {
                        if words.since == nil, words.steps.allSatisfy({ $0.mark == nil }) {
                            Text(Copy.Main.stepsAhead)
                                .type(Sized.note)
                                .foregroundStyle(HG.muted)
                                .padding(.bottom, 8)
                        }
                        ForEach(words.steps) { step in
                            WorkLine(mark: step.mark, title: step.title)
                        }
                        Rule()
                    }
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 20)
                }

                VStack(alignment: .leading, spacing: 0) {
                    Text(Copy.Multi.repositoriesHeading)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .accessibilityAddTraits(.isHeader)
                        .padding(.bottom, 6)
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(folded.visible.enumerated()), id: \.element.id) { index, repo in
                            repoRow(repo, hasRule: index > 0)
                        }
                        if folded.hasFolded {
                            Button(Copy.Multi.unchangedShowAll(folded.hiddenCount)) {
                                showAll = true
                            }
                            .plainButton()
                            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                            .overlay(alignment: .top) { Rule() }
                        }
                    }
                    Rule()
                }
                .padding(.horizontal, Sized.side)
                .padding(.top, 24)
                .opacity(chat.isInReach ? 1 : 0.65)
            }
        } foot: {
            footerButtons
        }
        .sheet(item: $activeSheet) { sheet in
            switch sheet {
            case let .merge(isPartialRetry):
                MultiRepoMergeConfirmSheet(model: model, isPartialRetry: isPartialRetry)
            case let .undoMerge(onlySafe):
                MultiRepoUndoMergeSheet(model: model, onlySafe: onlySafe)
            case let .push(targets):
                MultiRepoPushConfirmSheet(model: model, targets: targets)
            case let .pullRequests(targets):
                MultiRepoPRConfirmSheet(model: model, targets: targets)
            }
        }
    }

    private func repoRow(_ repo: WorkRepo, hasRule: Bool) -> some View {
        let label = names[repo.id] ?? repo.name
        let prLink: (number: Int, url: URL)? = {
            if let opened = model.openedPRs[repo.id], let url = WorkSteps.safeHTTPSURL(opened.url) {
                return (opened.number, url)
            }
            if let existing = repo.request, let url = WorkSteps.safeHTTPSURL(existing.url) {
                return (existing.number, url)
            }
            return nil
        }()
        let isLostExpanded = expandedLostIDs.contains(repo.id)
        let status = repoStatus(repo)

        return VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                StatusMark(kind: status.mark, size: 13)
                    .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1 }
                VStack(alignment: .leading, spacing: 2) {
                    Text(verbatim: label)
                        .type(Sized.strong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(typeSize.isAccessibilitySize ? 2 : 1)
                        .truncationMode(.middle)
                    Text(verbatim: status.note)
                        .type(Sized.note)
                        .foregroundStyle(status.isBad ? HG.bad : HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                    if let pushError = repo.pushError, repo.isPushRefused, !pushError.isEmpty {
                        Text(verbatim: pushError)
                            .type(Sized.note)
                            .foregroundStyle(HG.bad)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if !typeSize.isAccessibilitySize, !repo.isPlain, let changes = repo.changes, changes.added + changes.removed > 0 {
                    ChangeCounts(added: changes.added, removed: changes.removed, style: Sized.fact)
                }
            }
            if typeSize.isAccessibilitySize, !repo.isPlain, let changes = repo.changes, changes.added + changes.removed > 0 {
                ChangeCounts(added: changes.added, removed: changes.removed, style: Sized.fact)
                    .padding(.leading, WorkLine.indent)
            }

            let actionLayout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0))
                : AnyLayout(Flow(spacing: 16, lineSpacing: 0))
            actionLayout {
                if let prLink {
                    Button(Copy.PullRequest.tab(prLink.number)) { openURL(prLink.url) }
                        .plainButton(HG.accentText, isStrong: true)
                }
                if repo.isPushRefused, repo.isWritableGit, repo.hasRemote {
                    Button(Copy.Multi.retryRepo(label)) {
                        model.clearBanner()
                        activeSheet = .push(targets: [repo])
                    }
                    .plainButton(HG.accentText, isStrong: true)
                    .disabled(!chat.isInReach || model.isBusy)
                    Button(Copy.Multi.openPullRequest) {
                        model.clearBanner()
                        activeSheet = .pullRequests(targets: [repo])
                    }
                    .plainButton()
                    .disabled(!chat.isInReach || model.isBusy)
                }
                if repo.main?.state == .lost, repo.main?.piece != nil {
                    Button(isLostExpanded ? Copy.Multi.hideMissingLines : Copy.Multi.showMissingLines) {
                        if isLostExpanded {
                            expandedLostIDs.remove(repo.id)
                        } else {
                            expandedLostIDs.insert(repo.id)
                            Task { await model.loadPiece(for: repo) }
                        }
                    }
                    .plainButton()
                }
            }
            .padding(.leading, WorkLine.indent)

            if isLostExpanded {
                if let piece = model.pieceByRepoID[repo.id], !piece.lost.isEmpty {
                    VStack(alignment: .leading, spacing: 14) {
                        ForEach(piece.lost) { LostLines(lost: $0) }
                    }
                    .padding(.vertical, 8)
                } else if model.loadingPieceRepoIDs.contains(repo.id) {
                    HStack(spacing: 8) {
                        TurningArc(size: 12, lineWidth: 1.6)
                        Text(Copy.Project.scanning).type(Sized.note).foregroundStyle(HG.muted)
                    }
                    .padding(.leading, WorkLine.indent)
                }
            }
        }
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    private func repoStatus(_ repo: WorkRepo) -> (mark: StatusMark.Kind, note: String, isBad: Bool) {
        if repo.readOnly {
            return (.done, Copy.Multi.readOnlyNote, false)
        }
        if repo.isPlain {
            return (.done, Copy.Multi.plainRow(names[repo.id] ?? repo.name, files: repo.changes?.files ?? 0), false)
        }
        let branch = repo.main?.branch ?? model.targetBranch
        var parts: [String] = []
        var mark: StatusMark.Kind = .done
        var isBad = false
        switch repo.main?.state {
        case .inMain?:
            mark = .arrived
            parts.append(Copy.Multi.stateInMain(branch))
        case .lost?:
            mark = .failed
            isBad = true
            parts.append(Copy.Multi.stateMissing(repo.main?.missing ?? 0, branch: branch))
        case .unclear?:
            mark = .unfinished
            parts.append(Copy.Multi.stateUnclear(branch))
        case .looking?:
            mark = .working
            parts.append(Copy.Multi.stateVerifying(branch))
        case .open?, nil:
            mark = .ready
            parts.append(Copy.Multi.stateNotMerged(branch))
        }
        if !repo.hasRemote {
            parts.append(Copy.Multi.noRemote)
        } else if repo.isPushRefused {
            mark = .failed
            isBad = true
            parts.append(Copy.Multi.pushRefused(repo.pushError))
        } else if repo.isPushed {
            parts.append(Copy.Multi.pushed)
        }
        return (mark, parts.joined(separator: ", "), isBad)
    }

    @ViewBuilder
    private var footerButtons: some View {
        let eligibility = work.undoMergeEligibility
        let isPartial = work.reason == .notLanded && eligibility.isAllowed && eligibility.onlySafe
        VStack(alignment: .leading, spacing: 10) {
            if let reason = eligibility.blockReason,
               work.offers(.undoMerge) != nil || allVerifiedInMain {
                Text(reason)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            WorkButtons {
                if eligibility.isAllowed {
                    Button(isPartial ? Copy.Multi.revertMerged : Copy.Multi.undoMerge) {
                        model.clearBanner()
                        activeSheet = .undoMerge(onlySafe: eligibility.onlySafe)
                    }
                    .disabled(!chat.isInReach || model.isBusy)
                }
                if !pushTargets.isEmpty, allVerifiedInMain {
                    Button(Copy.Multi.pushAll) {
                        model.clearBanner()
                        activeSheet = .push(targets: pushTargets)
                    }
                    .disabled(!chat.isInReach || model.isBusy)
                    Button(Copy.Multi.openPullRequests) {
                        model.clearBanner()
                        activeSheet = .pullRequests(targets: pushTargets)
                    }
                    .disabled(!chat.isInReach || model.isBusy)
                }
                if allVerifiedInMain, work.offers(.cleanUp) != nil {
                    Button(model.isRemovingCopy ? Copy.Project.removing : Copy.Project.removeCopy) {
                        Task { await model.removeCopy() }
                    }
                    .disabled(!chat.isInReach || model.isBusy)
                }
            } main: {
                if work.offers(.land) != nil {
                    let title = isPartial ? Copy.Multi.retryRemaining : Copy.Workers.mergeInto(model.targetBranch)
                    Button(model.isMerging ? Copy.Multi.merging : title) {
                        model.clearBanner()
                        activeSheet = .merge(isPartialRetry: isPartial)
                    }
                    .mainButton(isFilled: !isQuiet)
                    .disabled(!chat.isInReach || model.isBusy)
                } else if let fix = work.steps(on: .main).first(where: { [.stop, .fixClash, .fixChecks].contains($0.action) }) {
                    Button(fix.title) { onStep(fix) }
                        .mainButton(isFilled: fix.action != .stop && !isQuiet)
                        .disabled(!chat.isInReach || chat.steps.running != nil)
                }
            }
        }
    }
}

// MARK: - Confirm sheets

struct MultiRepoMergeConfirmSheet: View {
    @ObservedObject var model: MultiRepoSessionModel
    let isPartialRetry: Bool
    @Environment(\.dismiss) private var dismiss
    @State private var capturedWhy: String?

    init(model: MultiRepoSessionModel, isPartialRetry: Bool = false) {
        self.model = model
        self.isPartialRetry = isPartialRetry
        _capturedWhy = State(initialValue: model.work?.why)
    }

    private var targets: [WorkRepo] {
        MultiRepoViewLogic.mergeTargets(in: model.workRepos, isPartialRetry: isPartialRetry)
    }

    private var names: [String: String] {
        MultiRepo.displayNames(for: model.workRepos)
    }

    private var changesByID: [String: RepoChanges] {
        Dictionary(model.repos.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
    }

    var body: some View {
        let preview = MultiRepo.foldDiscovery(targets, limit: 8)
        BottomSheet(title: Copy.Multi.confirmMergeTitle(targets.count, branch: model.targetBranch)) {
            SheetText(Copy.Multi.confirmMergeNote)
            SheetText(Copy.Multi.confirmMergeTargetsNote)
            VStack(alignment: .leading, spacing: 8) {
                ForEach(preview.visible) { repo in
                    let label = names[repo.id] ?? repo.name
                    let branch = repo.main?.branch ?? model.targetBranch
                    let msg = model.drafts[repo.id].trimmingCharacters(in: .whitespacesAndNewlines)
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 8) {
                            Text(verbatim: label)
                                .type(Sized.strong)
                                .foregroundStyle(HG.ink)
                                .lineLimit(1)
                                .truncationMode(.middle)
                            Spacer(minLength: 8)
                            Text(verbatim: branch)
                                .type(Sized.note)
                                .foregroundStyle(HG.muted)
                        }
                        if !msg.isEmpty, changesByID[repo.id]?.needsCommitBox == true {
                            Text(verbatim: msg)
                                .type(Sized.note)
                                .foregroundStyle(HG.muted)
                                .lineLimit(2)
                        }
                    }
                    .padding(.top, 6)
                    .overlay(alignment: .top) { Rule() }
                }
                if preview.hasFolded {
                    Text(CountWords.more(preview.hiddenCount))
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                }
            }
            .padding(.top, 14)

            if let banner = model.actionBanner, model.actionIsProblem {
                WorkProblem(text: banner)
                    .padding(.top, 14)
            }

            VStack(spacing: 12) {
                Button(model.isMerging ? Copy.Multi.merging : Copy.Multi.confirmMergeButton(targets.count)) {
                    Task {
                        if await model.land(why: capturedWhy) { dismiss() }
                    }
                }
                .buttonStyle(.pill(.filled))
                .disabled(!model.isInReach || model.isBusy || targets.isEmpty)
                Button(Copy.Git.notNow) { dismiss() }
                    .buttonStyle(.pill(.outlined))
                    .disabled(model.isMerging)
            }
            .padding(.top, 20)
        }
        .interactiveDismissDisabled(model.isMerging)
    }
}

struct MultiRepoUndoMergeSheet: View {
    @ObservedObject var model: MultiRepoSessionModel
    let onlySafe: Bool
    @Environment(\.dismiss) private var dismiss

    @State private var expectedTips: [String: String] = [:]
    @State private var isLoadingTips = true

    private var targets: [WorkRepo] {
        let merged = MultiRepoViewLogic.undoTargets(in: model.workRepos)
        return onlySafe ? merged.filter { !$0.isPushed } : merged
    }

    private var names: [String: String] {
        MultiRepo.displayNames(for: model.workRepos)
    }

    private var landingID: String {
        model.effectiveLandingID
    }

    private var hasAllTips: Bool {
        !targets.isEmpty && targets.allSatisfy { !(expectedTips[$0.id] ?? "").isEmpty }
    }

    private var canConfirm: Bool {
        !landingID.isEmpty && hasAllTips && !isLoadingTips && model.isInReach && !model.isBusy
    }

    var body: some View {
        let preview = MultiRepo.foldDiscovery(targets, limit: 8)
        BottomSheet(title: onlySafe ? Copy.Multi.undoMergeSafeTitle : Copy.Multi.undoMergeTitle) {
            SheetText(onlySafe ? Copy.Multi.undoMergeSafeNote : Copy.Multi.undoMergeNote)
            SheetText(Copy.Multi.confirmUndoTargetsNote)
            VStack(alignment: .leading, spacing: 6) {
                ForEach(preview.visible) { repo in
                    HStack(spacing: 8) {
                        Text(verbatim: names[repo.id] ?? repo.name)
                            .type(Sized.strong)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Spacer(minLength: 8)
                        Text(verbatim: repo.main?.branch ?? model.targetBranch)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                    }
                    .padding(.top, 6)
                    .overlay(alignment: .top) { Rule() }
                }
                if preview.hasFolded {
                    Text(CountWords.more(preview.hiddenCount))
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                }
            }
            .padding(.top, 14)

            if isLoadingTips {
                HStack(spacing: 8) {
                    TurningArc(size: 14, lineWidth: 1.8)
                    Text(Copy.Multi.checkingRepos).type(Sized.note).foregroundStyle(HG.muted)
                }
                .padding(.top, 12)
            } else if landingID.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    WorkProblem(text: Copy.Multi.missingLandingID)
                    Button(Copy.Changes.tryAgain) {
                        Task { await reloadStateAndTips() }
                    }
                    .plainButton(HG.accentText, isStrong: true)
                    .disabled(!model.isInReach || model.isBusy)
                }
                .padding(.top, 12)
            } else if !hasAllTips {
                VStack(alignment: .leading, spacing: 6) {
                    WorkProblem(text: Copy.Multi.missingExpectedTip)
                    Button(Copy.Changes.tryAgain) {
                        Task { await reloadStateAndTips() }
                    }
                    .plainButton(HG.accentText, isStrong: true)
                    .disabled(!model.isInReach || model.isBusy)
                }
                .padding(.top, 12)
            }

            if let banner = model.actionBanner, model.actionIsProblem {
                WorkProblem(text: banner)
                    .padding(.top, 12)
            }

            VStack(spacing: 12) {
                Button(onlySafe ? Copy.Multi.revertMerged : Copy.Multi.undoMerge) {
                    Task {
                        if await model.undoMerge(landingID: landingID, expectedTips: expectedTips, onlySafe: onlySafe) {
                            dismiss()
                        }
                    }
                }
                .buttonStyle(.pill(.removing))
                .disabled(!canConfirm)
                Button(Copy.Git.notNow) { dismiss() }
                    .buttonStyle(.pill(.outlined))
                    .disabled(model.isUndoingMerge)
            }
            .padding(.top, 20)
        }
        .interactiveDismissDisabled(model.isUndoingMerge)
        .task { await reloadTips() }
    }

    private func reloadTips() async {
        isLoadingTips = true
        expectedTips = await model.loadExpectedTips(for: targets)
        isLoadingTips = false
    }

    private func reloadStateAndTips() async {
        isLoadingTips = true
        await model.refreshSessionState()
        expectedTips = await model.loadExpectedTips(for: targets)
        isLoadingTips = false
    }
}

struct MultiRepoPushConfirmSheet: View {
    @ObservedObject var model: MultiRepoSessionModel
    let targets: [WorkRepo]
    @Environment(\.dismiss) private var dismiss

    @State private var expectedTips: [String: String] = [:]
    @State private var isLoadingTips = true

    private var names: [String: String] {
        MultiRepo.displayNames(for: model.workRepos)
    }

    private var hasAllTips: Bool {
        !targets.isEmpty && targets.allSatisfy { !(expectedTips[$0.id] ?? "").isEmpty }
    }

    var body: some View {
        let preview = MultiRepo.foldDiscovery(targets, limit: 8)
        BottomSheet(title: Copy.Multi.confirmPushTitle(targets.count)) {
            SheetText(Copy.Multi.confirmPushNote)
            SheetText(Copy.Multi.confirmPushTargetsNote)
            VStack(alignment: .leading, spacing: 6) {
                ForEach(preview.visible) { repo in
                    HStack(spacing: 8) {
                        Text(verbatim: names[repo.id] ?? repo.name)
                            .type(Sized.strong)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Spacer(minLength: 8)
                        Text(verbatim: repo.remote ?? Copy.Multi.noRemote)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                    .padding(.top, 6)
                    .overlay(alignment: .top) { Rule() }
                }
                if preview.hasFolded {
                    Text(CountWords.more(preview.hiddenCount))
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                }
            }
            .padding(.top, 14)

            if isLoadingTips {
                HStack(spacing: 8) {
                    TurningArc(size: 14, lineWidth: 1.8)
                    Text(Copy.Multi.checkingRepos).type(Sized.note).foregroundStyle(HG.muted)
                }
                .padding(.top, 12)
            } else if !hasAllTips {
                VStack(alignment: .leading, spacing: 6) {
                    WorkProblem(text: Copy.Multi.missingExpectedTip)
                    Button(Copy.Changes.tryAgain) {
                        Task { await reloadTips() }
                    }
                    .plainButton(HG.accentText, isStrong: true)
                    .disabled(!model.isInReach || model.isBusy)
                }
                .padding(.top, 12)
            }

            if let banner = model.actionBanner, model.actionIsProblem {
                WorkProblem(text: banner)
                    .padding(.top, 12)
            }

            VStack(spacing: 12) {
                Button(model.isPushing ? Copy.Multi.pushing : Copy.Multi.confirmPushButton(targets.count)) {
                    Task {
                        if await model.push(targets: targets, expectedTips: expectedTips) {
                            dismiss()
                        }
                    }
                }
                .buttonStyle(.pill(.filled))
                .disabled(!model.isInReach || model.isBusy || isLoadingTips || !hasAllTips)
                Button(Copy.Git.notNow) { dismiss() }
                    .buttonStyle(.pill(.outlined))
                    .disabled(model.isPushing)
            }
            .padding(.top, 20)
        }
        .interactiveDismissDisabled(model.isPushing)
        .task { await reloadTips() }
    }

    private func reloadTips() async {
        isLoadingTips = true
        expectedTips = await model.loadExpectedTips(for: targets)
        isLoadingTips = false
    }
}

struct MultiRepoPRConfirmSheet: View {
    @ObservedObject var model: MultiRepoSessionModel
    let targets: [WorkRepo]
    @Environment(\.dismiss) private var dismiss

    @State private var titles: [String: String] = [:]
    @State private var bodies: [String: String] = [:]
    @State private var drafts: [String: Bool] = [:]
    @State private var expectedTips: [String: String] = [:]
    @State private var isLoadingTips = true

    private var names: [String: String] {
        MultiRepo.displayNames(for: model.workRepos)
    }

    private var hasAllTitles: Bool {
        !targets.isEmpty && targets.allSatisfy {
            !(titles[$0.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }
    }

    private var hasAllTips: Bool {
        !targets.isEmpty && targets.allSatisfy { !(expectedTips[$0.id] ?? "").isEmpty }
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Multi.openPullRequestsTitle(targets.count), isQuiet: true, onBack: { dismiss() })
            ScreenPage {
                VStack(alignment: .leading, spacing: 14) {
                    Text(Copy.Multi.openPullRequestsNote)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                    if isLoadingTips {
                        HStack(spacing: 8) {
                            TurningArc(size: 14, lineWidth: 1.8)
                            Text(Copy.Multi.checkingRepos).type(Sized.note).foregroundStyle(HG.muted)
                        }
                    } else if !hasAllTips {
                        VStack(alignment: .leading, spacing: 6) {
                            WorkProblem(text: Copy.Multi.missingExpectedTip)
                            Button(Copy.Changes.tryAgain) {
                                Task { await reloadTips() }
                            }
                            .plainButton(HG.accentText, isStrong: true)
                            .disabled(!model.isInReach || model.isBusy)
                        }
                    }
                    if let banner = model.actionBanner, model.actionIsProblem {
                        WorkProblem(text: banner)
                    }
                    LazyVStack(alignment: .leading, spacing: 18) {
                        ForEach(targets) { repo in
                            let label = names[repo.id] ?? repo.name
                            VStack(alignment: .leading, spacing: 8) {
                                Rule()
                                Text(verbatim: label)
                                    .type(.rowStrong)
                                    .foregroundStyle(HG.ink)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                                    .padding(.top, 8)
                                WordField(
                                    label: Copy.Multi.pullRequestTitle(label),
                                    text: Binding(
                                        get: { titles[repo.id] ?? "" },
                                        set: { titles[repo.id] = $0 }
                                    )
                                )
                                WordField(
                                    label: Copy.Multi.pullRequestBody,
                                    text: Binding(
                                        get: { bodies[repo.id] ?? "" },
                                        set: { bodies[repo.id] = $0 }
                                    ),
                                    lines: 2...6
                                )
                                Toggle(isOn: Binding(
                                    get: { drafts[repo.id] ?? false },
                                    set: { drafts[repo.id] = $0 }
                                )) {
                                    Text(Copy.Multi.openAsDraft).type(.row).foregroundStyle(HG.ink)
                                }
                                .toggleStyle(SwitchStyle())
                            }
                        }
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 12)
            } bottom: {
                VStack(spacing: 12) {
                    Button(model.isOpeningPRs ? Copy.Multi.openingPullRequests : Copy.Multi.openPullRequestsButton(targets.count)) {
                        Task {
                            let items = targets.compactMap { repo -> MultiRepoPullRequestsRequest.Item? in
                                guard let tip = expectedTips[repo.id], !tip.isEmpty else { return nil }
                                return MultiRepoPullRequestsRequest.Item(
                                    repoID: repo.id,
                                    title: (titles[repo.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines),
                                    body: (bodies[repo.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines),
                                    draft: drafts[repo.id] ?? false,
                                    expectedTip: tip
                                )
                            }
                            if await model.openPullRequests(items: items) {
                                dismiss()
                            }
                        }
                    }
                    .buttonStyle(.pill(.filled))
                    .disabled(!model.isInReach || model.isBusy || isLoadingTips || !hasAllTips || !hasAllTitles)
                    Button(Copy.Git.notNow) { dismiss() }
                        .buttonStyle(.pill(.outlined))
                        .disabled(model.isOpeningPRs)
                }
            }
        }
        .screen()
        .preferredColorScheme(.dark)
        .interactiveDismissDisabled(model.isOpeningPRs)
        .task {
            let fallback = model.sessionTitle
            for repo in targets where titles[repo.id] == nil {
                let draft = model.drafts[repo.id].trimmingCharacters(in: .whitespacesAndNewlines)
                titles[repo.id] = draft.isEmpty ? fallback : draft
            }
            await reloadTips()
        }
    }

    private func reloadTips() async {
        isLoadingTips = true
        expectedTips = await model.loadExpectedTips(for: targets)
        isLoadingTips = false
    }
}

// MARK: - Project screen read-only Repositories sheet

struct MultiRepoProjectSheet: View {
    let snapshot: ProjectReposSnapshot
    let isOffline: Bool
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var showAll = false

    private var allRepos: [ProjectRepo] {
        MultiRepoViewLogic.allProjectRepos(in: snapshot)
    }

    private var configuredIDs: Set<String> {
        Set(snapshot.repos.map(\.id))
    }

    private var names: [String: String] {
        MultiRepo.displayNames(for: allRepos)
    }

    var body: some View {
        let folded = MultiRepo.foldDiscovery(allRepos, showAll: showAll)
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Multi.repositoriesHeading, isQuiet: true, onBack: { dismiss() })
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    Text(Copy.Multi.discoveryNote(allRepos.count))
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 12)
                    Text(Copy.Multi.changeOnMac)
                        .type(Sized.note)
                        .foregroundStyle(HG.dim)
                        .padding(.top, 4)
                        .padding(.bottom, 16)

                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(folded.visible.enumerated()), id: \.element.id) { index, repo in
                            repoRow(repo, hasRule: index > 0)
                        }
                        if folded.hasFolded {
                            Button(Copy.Multi.showAll(folded.totalCount)) {
                                showAll = true
                            }
                            .plainButton()
                            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                            .overlay(alignment: .top) { Rule() }
                        } else if showAll, allRepos.count > MultiRepo.discoveryLimit {
                            Button(Copy.Multi.showFewer) { showAll = false }
                                .plainButton()
                                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                                .overlay(alignment: .top) { Rule() }
                        }
                    }
                    .opacity(isOffline ? 0.65 : 1)
                    Rule()
                }
                .padding(.horizontal, Space.side)
            } bottom: {
                Button(Copy.Changes.done) { dismiss() }
                    .buttonStyle(.pill(.outlined))
            }
        }
        .screen()
        .preferredColorScheme(.dark)
    }

    private func repoRow(_ repo: ProjectRepo, hasRule: Bool) -> some View {
        let label = names[repo.id] ?? repo.name
        let isIncluded = configuredIDs.contains(repo.id)
        let trailing = repo.readOnly ? Copy.Multi.readOnlyNote : (isIncluded ? Copy.Multi.includedLabel : Copy.Multi.notIncludedLabel)
        let meta = repoNote(repo)

        return Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 2) {
                    Text(verbatim: label)
                        .type(Sized.strong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(2)
                        .truncationMode(.middle)
                    if let meta, !meta.isEmpty {
                        Text(verbatim: meta)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                    }
                    Text(verbatim: trailing)
                        .type(Sized.note)
                        .foregroundStyle(HG.dim)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 10)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(verbatim: label)
                            .type(Sized.strong)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        if let meta, !meta.isEmpty {
                            Text(verbatim: meta)
                                .type(Sized.note)
                                .foregroundStyle(HG.muted)
                                .lineLimit(1)
                                .truncationMode(.tail)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    Text(verbatim: trailing)
                        .type(Sized.note)
                        .foregroundStyle(HG.dim)
                        .fixedSize()
                }
                .padding(.vertical, 10)
                .frame(minHeight: 48)
            }
        }
        .overlay(alignment: .top) { if hasRule { Rule() } }
        .accessibilityElement(children: .combine)
    }

    private func repoNote(_ repo: ProjectRepo) -> String? {
        if repo.isPlain { return Copy.Multi.plainFolderLabel }
        var parts: [String] = []
        if repo.isSubmodule { parts.append(Copy.Multi.submoduleLabel) }
        if let target = repo.target, !target.isEmpty { parts.append(target) }
        if !repo.hasRemote { parts.append(Copy.Multi.localOnlyLabel) }
        return parts.isEmpty ? nil : parts.joined(separator: ", ")
    }
}
