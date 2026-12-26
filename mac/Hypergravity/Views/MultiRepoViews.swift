import Foundation
import SwiftUI

// MARK: - View-free decisions and state

/// Header subtitle formatting for sessions spanning two or more repositories.
enum MultiRepoHeaderText {
    static func multiRepoCount(in work: Work?) -> Int? {
        guard let count = work?.repos?.count, count >= 2 else { return nil }
        return count
    }

    static func subtitle(place: String, isInCopy: Bool, repoCount: Int) -> String? {
        guard repoCount >= 2 else { return nil }
        return isInCopy
            ? Copy.Multi.inCopy(place, count: repoCount)
            : Copy.Multi.plainHeader(place, count: repoCount)
    }

    static func suffix(workerName: String, isInCopy: Bool, repoCount: Int) -> String {
        let base = ", \(workerName)"
        guard repoCount >= 2 else {
            return isInCopy ? Copy.Head.inOwnCopy(base) : base
        }
        return isInCopy
            ? Copy.Multi.inCopy(base, count: repoCount)
            : Copy.Multi.plainHeader(base, count: repoCount)
    }
}

/// Added and removed line counts for one repository.
struct MultiRepoLineTotals: Equatable, Sendable {
    var added: Int
    var removed: Int
}

/// Pure eligibility predicates for multi-repo merge, push, and pull request actions.
enum MultiRepoWorkFilter {
    static func needsMerge(repo: RepoChanges, workRepo: WorkRepo?) -> Bool {
        guard !repo.readOnly, repo.isGitRepo, repo.knownKind != .plain else { return false }
        if repo.hasChanges { return true }
        let main = workRepo?.main ?? repo.main
        if main?.state == .inMain {
            return (main?.ahead ?? 0) > 0
        }
        return (main?.ahead ?? 0) > 0 || (workRepo?.changes?.openFiles ?? 0) > 0
    }

    static func needsMerge(workRepo: WorkRepo) -> Bool {
        guard workRepo.isWritableGit else { return false }
        if (workRepo.changes?.openFiles ?? 0) > 0 { return true }
        if workRepo.main?.state == .inMain {
            return (workRepo.main?.ahead ?? 0) > 0
        }
        return (workRepo.main?.ahead ?? 0) > 0
            || (workRepo.changes?.commits ?? 0) > 0
            || (workRepo.changes?.files ?? 0) > 0
    }

    static func needsPush(_ repo: WorkRepo) -> Bool {
        guard repo.isWritableGit, repo.hasRemote else { return false }
        let ahead = repo.main?.ahead ?? 0
        let openFiles = repo.changes?.openFiles ?? 0
        if repo.isPushed {
            return openFiles > 0 || ahead > 0
        }
        return ahead > 0 || (repo.changes?.commits ?? 0) > 0 || openFiles > 0 || (repo.changes?.files ?? 0) > 0
    }

    static func needsPullRequest(_ repo: WorkRepo, openedIDs: Set<String> = []) -> Bool {
        guard repo.isWritableGit, repo.hasRemote, repo.request == nil, !openedIDs.contains(repo.id) else {
            return false
        }
        let ahead = repo.main?.ahead ?? 0
        let openFiles = repo.changes?.openFiles ?? 0
        if repo.main?.state == .inMain {
            return ahead > 0 || openFiles > 0
        }
        return ahead > 0 || (repo.changes?.commits ?? 0) > 0 || openFiles > 0 || (repo.changes?.files ?? 0) > 0
    }
}

/// Maps multi-repo session actions to the confirm sheet that must appear before mutating.
enum MultiRepoActionRouting {
    static func confirmSheet(for step: Work.Step, in work: Work?) -> MultiRepoSheetKind? {
        if let sheet = WorkSteps.confirmSheet(of: step, in: work) {
            switch sheet {
            case .undoMerge: return .undoMerge
            case .pushAll: return .push
            }
        }
        if step.action == .land, work?.isMultiRepo == true {
            return .merge
        }
        return nil
    }
}

/// Display summary and folding partition for the multi-repo Changes view.
struct MultiRepoChangesSummary: Equatable, Sendable {
    let displayNames: [String: String]
    let folded: FoldedRepoChanges
    let changedCount: Int
    let unchangedCount: Int
    let participatingCount: Int
    let readyCount: Int
    let targetBranch: String
    let title: String
    let readyLine: String?
    let canShowMerge: Bool
    let totalsByRepoID: [String: MultiRepoLineTotals]
    let cleanCount: Int

    init(repos: [RepoChanges], work: Work?, showAllClean: Bool) {
        let names = MultiRepo.displayNames(for: repos)
        displayNames = names
        folded = MultiRepo.foldChanges(repos, showAllClean: showAllClean)
        changedCount = repos.filter(\.hasChanges).count
        unchangedCount = repos.count - changedCount
        cleanCount = folded.collapsed.count + folded.hiddenUnchanged.count

        var totals: [String: MultiRepoLineTotals] = [:]
        for repo in repos where !repo.isPlain {
            var added = 0
            var removed = 0
            for file in repo.files {
                let diff = FileDiff.cached(file.diff)
                added += diff.added
                removed += diff.removed
            }
            totals[repo.id] = MultiRepoLineTotals(added: added, removed: removed)
        }
        totalsByRepoID = totals

        let workRepos = work?.repos ?? []
        let participants = repos.filter { repo in
            let workRepo = workRepos.first { $0.id == repo.id }
            return MultiRepoWorkFilter.needsMerge(repo: repo, workRepo: workRepo)
        }
        participatingCount = participants.count

        let branch = work?.main?.branch
            ?? participants.compactMap(\.target).first { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
            ?? workRepos.compactMap { $0.main?.branch }.first
            ?? "main"
        targetBranch = branch

        let ready = participants.filter { repo in
            let workRepo = workRepos.first { $0.id == repo.id }
            let checks = workRepo?.checks ?? repo.checks
            let clash = workRepo?.clash ?? repo.clash
            let checksFailed = checks?.state == .failed || checks?.state == .stopped || (checks?.guardBlocked ?? 0) > 0
            let hasClash = clash?.state == .lines
            return !checksFailed && !hasClash
        }.count
        readyCount = ready

        title = Copy.Multi.changesSummary(changed: changedCount, unchanged: unchangedCount)
        readyLine = participatingCount >= 2 ? Copy.Multi.readyToMerge(ready: ready, total: participatingCount, branch: branch) : nil
        canShowMerge = !participants.isEmpty
    }
}

/// Validated pull request link for one repository row.
struct MultiRepoPullRequestLink: Equatable, Sendable {
    let number: Int
    let url: URL
}

/// Display model for one repository row in the multi-repo Main view.
struct MultiRepoMainRowSummary: Equatable, Identifiable, Sendable {
    let id: String
    let mark: StatusMark.Kind
    let title: String
    let stateText: String
    let notes: [String]
    let pullRequest: MultiRepoPullRequestLink?
    let isPushRefused: Bool
    let isMissing: Bool
    let isPlain: Bool

    static func make(repo: WorkRepo, displayName: String) -> MultiRepoMainRowSummary {
        if repo.readOnly {
            return MultiRepoMainRowSummary(
                id: repo.id,
                mark: .done,
                title: displayName,
                stateText: Copy.Multi.readOnlyNote,
                notes: [],
                pullRequest: nil,
                isPushRefused: false,
                isMissing: false,
                isPlain: false
            )
        }
        if repo.isPlain {
            return MultiRepoMainRowSummary(
                id: repo.id,
                mark: .done,
                title: displayName,
                stateText: Copy.Multi.plainRow(displayName, files: repo.changes?.files ?? 0),
                notes: [],
                pullRequest: nil,
                isPushRefused: false,
                isMissing: false,
                isPlain: true
            )
        }

        let branch = repo.main?.branch ?? "main"
        let mark: StatusMark.Kind
        let stateText: String
        var isMissing = false

        switch repo.main?.state {
        case .inMain?:
            mark = .arrived
            stateText = Copy.Multi.stateInMain(branch)
        case .lost?:
            mark = .failed
            stateText = Copy.Multi.stateMissing(repo.main?.missing ?? 0, branch: branch)
            isMissing = true
        case .unclear?:
            mark = .unfinished
            stateText = Copy.Multi.stateUnclear(branch)
        case .looking?:
            mark = .working
            stateText = Copy.Multi.stateVerifying(branch)
        case .open?, nil:
            mark = repo.hasChanges ? .ready : .done
            stateText = Copy.Multi.stateNotMerged(branch)
        }

        var notes: [String] = []
        if !repo.hasRemote {
            notes.append(Copy.Multi.noRemote)
        }
        if repo.isPushed {
            notes.append(Copy.Multi.pushed)
        } else if repo.isPushRefused {
            notes.append(Copy.Multi.pushRefused(repo.pushError))
        }
        if let checks = repo.checks {
            if checks.guardBlocked > 0 {
                notes.append(Copy.Checks.blocked(checks.guardBlocked))
            } else if checks.state == .failed {
                notes.append(Copy.Fact.checksFailed)
            }
        }
        if repo.clash?.state == .lines {
            notes.append(Copy.Fact.someClash)
        }

        let prLink: MultiRepoPullRequestLink? = repo.request.flatMap { request in
            guard let url = WorkSteps.safeHTTPSURL(request.url) else { return nil }
            return MultiRepoPullRequestLink(number: request.number, url: url)
        }

        return MultiRepoMainRowSummary(
            id: repo.id,
            mark: mark,
            title: displayName,
            stateText: stateText,
            notes: notes,
            pullRequest: prLink,
            isPushRefused: repo.isPushRefused,
            isMissing: isMissing,
            isPlain: false
        )
    }
}

/// Eligible repositories and payload builder for `Push all`.
struct MultiRepoPushPlan: Equatable, Sendable {
    let repos: [WorkRepo]
    let names: [String: String]

    var isEmpty: Bool { repos.isEmpty }

    init(workRepos: [WorkRepo]) {
        names = MultiRepo.displayNames(for: workRepos)
        repos = MultiRepo.commitOrder(MultiRepo.pushableRepos(in: workRepos).filter(MultiRepoWorkFilter.needsPush))
    }

    func request() -> PushAllRequest {
        PushAllRequest(repos: repos.map { repo in
            let expected = repo.landingState == "merged" ? repo.targetTip : repo.tip
            return PushAllRequest.Item(repoID: repo.id, expectedTip: expected ?? "")
        })
    }

    func partialBanner(for response: PushAllResponse) -> String? {
        guard !response.refused.isEmpty else { return nil }
        let orderedIDs = repos.map(\.id)
        let pushedNames = ordered(response.pushed.keys.filter { response.refused[$0] == nil }, preferred: orderedIDs)
            .map { names[$0] ?? $0 }
        guard let firstRefusedID = ordered(response.refused.keys, preferred: orderedIDs).first,
              let detail = response.refused[firstRefusedID] else { return nil }
        return Copy.Multi.pushPartial(pushed: pushedNames, refusedName: names[firstRefusedID] ?? firstRefusedID, detail: detail)
    }
}

/// Per-repository pull request drafts and payload builder for `Open pull requests`.
struct MultiRepoPullRequestDrafts: Equatable, Sendable {
    struct Draft: Equatable, Sendable {
        var title: String
        var body: String
        var isDraft: Bool
    }

    private(set) var drafts: [String: Draft]

    init(_ drafts: [String: Draft] = [:]) {
        self.drafts = drafts
    }

    subscript(repoID: String) -> Draft {
        get { drafts[repoID] ?? Draft(title: "", body: "", isDraft: false) }
        set { drafts[repoID] = newValue }
    }

    static func eligibleRepos(
        in workRepos: [WorkRepo],
        repoChanges: [RepoChanges] = [],
        openedIDs: Set<String> = []
    ) -> [WorkRepo] {
        let base = !workRepos.isEmpty ? workRepos : repoChanges.map { repo in
            WorkRepo(
                id: repo.id,
                name: repo.name,
                relPath: repo.relPath,
                kind: repo.kind,
                readOnly: repo.readOnly,
                remote: repo.remote,
                changes: Work.Changes(files: repo.files.count, openFiles: repo.files.count),
                checks: repo.checks,
                clash: repo.clash,
                main: repo.main,
                parentRepoID: repo.parentRepoID,
                tip: repo.tip, tree: repo.tree, targetTip: repo.targetTip, landingState: repo.landingState
            )
        }
        return MultiRepo.commitOrder(
            MultiRepo.pushableRepos(in: base).filter { MultiRepoWorkFilter.needsPullRequest($0, openedIDs: openedIDs) }
        )
    }

    mutating func prefill(for repos: [WorkRepo], sessionTitle: String, names: [String: String]) {
        let fallback = sessionTitle.trimmingCharacters(in: CharacterSet(charactersIn: ".\u{2026} "))
        for repo in repos {
            let current = drafts[repo.id]
            if let current, !current.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                continue
            }
            let repoName = names[repo.id] ?? repo.name
            let title = fallback.isEmpty ? repoName : fallback
            drafts[repo.id] = Draft(title: title, body: current?.body ?? "", isDraft: current?.isDraft ?? false)
        }
    }

    func missingTitles(for repos: [WorkRepo]) -> [WorkRepo] {
        repos.filter { self[$0.id].title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    }

    func canOpen(for repos: [WorkRepo]) -> Bool {
        !repos.isEmpty && missingTitles(for: repos).isEmpty
    }

    func request(for repos: [WorkRepo]) -> MultiRepoPullRequestsRequest {
        MultiRepoPullRequestsRequest(
            items: repos.map { repo in
                let draft = self[repo.id]
                return MultiRepoPullRequestsRequest.Item(
                    repoID: repo.id,
                    title: draft.title.trimmingCharacters(in: .whitespacesAndNewlines),
                    body: draft.body.trimmingCharacters(in: .whitespacesAndNewlines),
                    draft: draft.isDraft,
                    expectedTip: repo.tip ?? ""
                )
            }
        )
    }

    /// Drops drafts for opened pull requests and retains drafts for failed ones.
    mutating func apply(_ response: MultiRepoPullRequestsResponse) {
        for repoID in response.opened.keys where response.failed[repoID] == nil {
            drafts.removeValue(forKey: repoID)
        }
    }

    func partialBanner(
        for response: MultiRepoPullRequestsResponse,
        in repos: [WorkRepo],
        names: [String: String]
    ) -> String? {
        guard !response.failed.isEmpty else { return nil }
        let orderedIDs = repos.map(\.id)
        let openedNames = ordered(response.opened.keys.filter { response.failed[$0] == nil }, preferred: orderedIDs)
            .map { id in
                let base = names[id] ?? id
                if let number = response.opened[id]?.number {
                    return "\(base) #\(number)"
                }
                return base
            }
        guard let firstFailedID = ordered(response.failed.keys, preferred: orderedIDs).first,
              let detail = response.failed[firstFailedID] else { return nil }
        return Copy.Multi.pullRequestsPartial(opened: openedNames, failedName: names[firstFailedID] ?? firstFailedID, detail: detail)
    }
}

/// Undo eligibility, wording, and payload for `Undo merge`.
struct MultiRepoUndoPlan: Equatable, Sendable {
    let eligibility: UndoMergeEligibility
    let landingID: String
    let affectedRepos: [WorkRepo]
    let names: [String: String]

    var title: String {
        eligibility.onlySafe ? Copy.Multi.undoMergeSafeTitle : Copy.Multi.undoMergeTitle
    }

    var note: String {
        eligibility.onlySafe ? Copy.Multi.undoMergeSafeNote : Copy.Multi.undoMergeNote
    }

    init(work: Work) {
        let trimmedLandingID = (work.landingID ?? work.landing?.landingID ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        landingID = trimmedLandingID
        let baseEligibility = work.undoMergeEligibility
        if baseEligibility.isAllowed && trimmedLandingID.isEmpty {
            eligibility = .blocked(reason: Copy.Multi.undoMissingLandingID)
        } else {
            eligibility = baseEligibility
        }
        let repos = work.repos ?? []
        names = MultiRepo.displayNames(for: repos)
        affectedRepos = MultiRepo.participatingRepos(in: repos).filter { repo in
            if let state = repo.landingState { return state == "merged" }
            guard let state = repo.main?.state else { return false }
            return state == .inMain || state == .unclear || state == .lost
        }
    }

    func request() -> UndoMergeRequest {
        var tips: [String: String] = [:]
        for repo in affectedRepos { tips[repo.id] = repo.targetTip }
        return UndoMergeRequest(landingID: landingID, expectedTips: tips, onlySafe: eligibility.onlySafe)
    }
}

/// Folding partition for the per-repo Checks view.
struct MultiRepoChecksGroup: Equatable, Sendable {
    let expanded: [RepoChecks]
    let collapsed: [RepoChecks]
    let hiddenUnchanged: [RepoChecks]
    let displayNames: [String: String]

    init(repos: [RepoChecks], showAllUnchanged: Bool, limit: Int = MultiRepo.cleanOverflowLimit) {
        displayNames = MultiRepo.displayNames(
            for: repos.map { ($0.id, $0.name, $0.relPath) }
        )
        var active: [RepoChecks] = []
        var unchanged: [RepoChecks] = []
        for repo in repos {
            let hasLiveOrFailed = repo.chosen.contains { check in
                switch check.result?.state {
                case .running?, .waiting?, .failed?, .stopped?: return true
                default: return false
                }
            }
            if repo.hasChanges || hasLiveOrFailed {
                active.append(repo)
            } else {
                unchanged.append(repo)
            }
        }
        expanded = active
        if showAllUnchanged || unchanged.count <= max(0, limit) {
            collapsed = unchanged
            hiddenUnchanged = []
        } else {
            collapsed = []
            hiddenUnchanged = unchanged
        }
    }
}

/// Editable repository configuration state for Mac `PATCH /api/project`.
struct ProjectReposEditorState: Equatable, Sendable {
    struct Row: Equatable, Identifiable, Sendable {
        let id: String
        let name: String
        let relPath: String
        let kind: String
        let remote: String?
        let parentRepoID: String?
        var included: Bool
        var readOnly: Bool
        var target: String

        var knownKind: RepoKind? { RepoKind(rawValue: kind) }
        var isPlain: Bool { knownKind == .plain }
        var isSubmodule: Bool { knownKind == .submodule }
        var isGit: Bool { knownKind == .git || knownKind == .submodule }
        var hasRemote: Bool { !(remote?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "").isEmpty }
    }

    var rows: [Row]
    private(set) var originalRows: [Row]
    var showAll = false
    let displayNames: [String: String]

    static func uniqueRepoCount(in snapshot: ProjectReposSnapshot) -> Int {
        var seenIDs: Set<String> = []
        var seenPaths: Set<String> = []
        var count = 0
        for repo in snapshot.repos + snapshot.discoveredRepos {
            guard !seenIDs.contains(repo.id), !seenPaths.contains(repo.relPath) else { continue }
            seenIDs.insert(repo.id)
            seenPaths.insert(repo.relPath)
            count += 1
        }
        return count
    }

    init(snapshot: ProjectReposSnapshot) {
        var merged: [Row] = []
        var seenIDs: Set<String> = []
        var seenPaths: Set<String> = []
        var projectRepos: [ProjectRepo] = []

        func append(_ repo: ProjectRepo, included: Bool) {
            guard !seenIDs.contains(repo.id), !seenPaths.contains(repo.relPath) else { return }
            seenIDs.insert(repo.id)
            seenPaths.insert(repo.relPath)
            projectRepos.append(repo)
            merged.append(
                Row(
                    id: repo.id,
                    name: repo.name,
                    relPath: repo.relPath,
                    kind: repo.kind,
                    remote: repo.remote,
                    parentRepoID: repo.parentRepoID,
                    included: included,
                    readOnly: repo.readOnly,
                    target: repo.target ?? ""
                )
            )
        }

        for repo in snapshot.repos { append(repo, included: true) }
        for repo in snapshot.discoveredRepos { append(repo, included: false) }

        rows = merged
        originalRows = merged
        displayNames = MultiRepo.displayNames(for: projectRepos)
    }

    var isDirty: Bool {
        rows.count != originalRows.count || zip(rows, originalRows).contains { current, original in
            current.included != original.included
                || current.readOnly != original.readOnly
                || current.target.trimmingCharacters(in: .whitespacesAndNewlines)
                    != original.target.trimmingCharacters(in: .whitespacesAndNewlines)
        }
    }

    var folded: FoldedList<Row> {
        MultiRepo.foldDiscovery(rows, limit: MultiRepo.discoveryLimit, showAll: showAll)
    }

    var validationError: String? {
        let rowsByID = Dictionary(uniqueKeysWithValues: rows.map { ($0.id, $0) })
        for row in rows where row.included && !row.readOnly && row.isSubmodule {
            let name = displayNames[row.id] ?? row.name
            if row.target.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                return Copy.Multi.submoduleNeedsTarget(name)
            }
            if let parentID = row.parentRepoID,
               let parent = rowsByID[parentID],
               !parent.included {
                return Copy.Multi.submoduleNeedsParent(name, parent: displayNames[parentID] ?? parent.name)
            }
        }
        return nil
    }

    var canSave: Bool {
        isDirty && validationError == nil
    }

    func choices() -> [ProjectRepoChoice] {
        rows.map { row in
            let trimmedTarget = row.target.trimmingCharacters(in: .whitespacesAndNewlines)
            return ProjectRepoChoice(
                id: row.id,
                relPath: row.relPath,
                included: row.included,
                readOnly: row.readOnly,
                target: (row.isGit && !row.readOnly && !trimmedTarget.isEmpty) ? trimmedTarget : nil
            )
        }
    }

    mutating func applySaved(_ snapshot: ProjectReposSnapshot) {
        let wasShowingAll = showAll
        self = ProjectReposEditorState(snapshot: snapshot)
        showAll = wasShowingAll
    }
}

private func ordered(_ ids: some Sequence<String>, preferred: [String]) -> [String] {
    let set = Set(ids)
    let known = preferred.filter { set.contains($0) }
    let extra = set.subtracting(preferred).sorted()
    return known + extra
}

private func joinedRepoFolder(root: String, relPath: String) -> String {
    let cleaned = relPath.trimmingCharacters(in: CharacterSet(charactersIn: "/ "))
    guard !cleaned.isEmpty, cleaned != "." else { return root }
    return (root as NSString).appendingPathComponent(cleaned)
}

private func joinedRepoFile(relPath: String, filePath: String) -> String {
    let cleaned = relPath.trimmingCharacters(in: CharacterSet(charactersIn: "/ "))
    guard !cleaned.isEmpty, cleaned != "." else { return filePath }
    return (cleaned as NSString).appendingPathComponent(filePath)
}

// MARK: - Observable models

@MainActor
final class MultiRepoChangesModel: ObservableObject {
    @Published private(set) var response: MultiRepoChangesResponse?
    @Published private(set) var workRepos: [WorkRepo]
    @Published private(set) var openedPullRequests: [String: GitState.PullRequest] = [:]
    @Published var commitMessages = RepoCommitMessages()
    @Published var pullRequestDrafts = MultiRepoPullRequestDrafts()
    @Published private(set) var isUnsupported = false
    @Published private(set) var isLoading = false
    @Published private(set) var isBusy = false
    @Published var ignoreSpace = false
    @Published var problem: String?
    @Published var commitBanner: String?
    @Published var pushBanner: String?
    @Published var pushNotice: String?
    @Published var pullRequestBanner: String?
    @Published var undoBanner: String?

    let sessionID: String
    private let client: any MultiRepoHelper
    private let refreshWork: (() async -> Work?)?
    private var spaceState = IgnoreSpaceState()
    private var loadClock: UInt64 = 0
    private var activeLoads = 0

    init(
        sessionID: String,
        client: any MultiRepoHelper,
        initialWorkRepos: [WorkRepo] = [],
        refreshWork: (() async -> Work?)? = nil
    ) {
        self.sessionID = sessionID
        self.client = client
        self.workRepos = initialWorkRepos
        self.refreshWork = refreshWork
    }

    var repos: [RepoChanges] { response?.repos ?? [] }
    var shouldFallback: Bool { isUnsupported || (response != nil && response?.isMultiRepo == false) }

    var effectiveWorkRepos: [WorkRepo] {
        let base: [WorkRepo]
        if !workRepos.isEmpty {
            base = workRepos
        } else {
            base = repos.map { repo in
                WorkRepo(
                    id: repo.id,
                    name: repo.name,
                    relPath: repo.relPath,
                    kind: repo.kind,
                    readOnly: repo.readOnly,
                    remote: repo.remote,
                    changes: Work.Changes(files: repo.files.count, openFiles: repo.files.count),
                    checks: repo.checks,
                    clash: repo.clash,
                    main: repo.main,
                    parentRepoID: repo.parentRepoID,
                    tip: repo.tip, tree: repo.tree, targetTip: repo.targetTip, landingState: repo.landingState
                )
            }
        }
        guard !openedPullRequests.isEmpty else { return base }
        return base.map { repo in
            guard repo.request == nil, let opened = openedPullRequests[repo.id] else { return repo }
            var copy = repo
            copy.request = Work.Request(number: opened.number, url: opened.url, state: opened.state)
            return copy
        }
    }

    var pushPlan: MultiRepoPushPlan {
        MultiRepoPushPlan(workRepos: effectiveWorkRepos)
    }

    var prEligibleRepos: [WorkRepo] {
        MultiRepoPullRequestDrafts.eligibleRepos(
            in: effectiveWorkRepos,
            repoChanges: repos,
            openedIDs: Set(openedPullRequests.keys)
        )
    }

    func syncWork(_ work: Work?) {
        if let repos = work?.repos, !repos.isEmpty {
            workRepos = repos
            for repo in repos where repo.request != nil {
                openedPullRequests.removeValue(forKey: repo.id)
            }
        }
    }

    func load(sessionTitle: String = "", ignoreSpace override: Bool? = nil, skipPrefill: Set<String> = []) async {
        let spaceRequest: IgnoreSpaceState.Request
        if let override, override != spaceState.desired {
            spaceRequest = spaceState.beginToggle()
        } else {
            spaceRequest = spaceState.startLoad()
        }
        await performLoad(sessionTitle: sessionTitle, spaceRequest: spaceRequest, skipPrefill: skipPrefill)
    }

    func toggleIgnoreSpace(sessionTitle: String = "") async {
        let spaceRequest = spaceState.beginToggle()
        ignoreSpace = spaceRequest.requested
        await performLoad(sessionTitle: sessionTitle, spaceRequest: spaceRequest, skipPrefill: [])
    }

    private func performLoad(
        sessionTitle: String,
        spaceRequest: IgnoreSpaceState.Request,
        skipPrefill: Set<String>
    ) async {
        loadClock &+= 1
        let started = loadClock
        activeLoads += 1
        isLoading = true
        defer {
            activeLoads = max(0, activeLoads - 1)
            isLoading = activeLoads > 0
        }
        do {
            let fetched = try await client.fetchMultiRepoChanges(sessionID: sessionID, ignoreSpace: spaceRequest.requested)
            guard started == loadClock else { return }
            spaceState.finishSuccess(requested: spaceRequest.requested)
            isUnsupported = false
            ignoreSpace = spaceState.confirmed
            response = fetched
            if let repoList = fetched.repos {
                let toPrefill = skipPrefill.isEmpty ? repoList : repoList.filter { !skipPrefill.contains($0.id) }
                commitMessages.prefill(for: toPrefill, sessionTitle: sessionTitle)
            }
            problem = nil
        } catch {
            guard started == loadClock else { return }
            spaceState.finishFailure(at: spaceRequest.clock)
            ignoreSpace = spaceState.confirmed
            guard !error.isCancellation else { return }
            if GitDraftPolicy.isUnsupportedError(error) {
                isUnsupported = true
                problem = nil
                return
            }
            problem = error.localizedDescription
        }
    }

    func prefillPullRequests(sessionTitle: String) {
        let eligible = prEligibleRepos
        let names = MultiRepo.displayNames(for: effectiveWorkRepos)
        pullRequestDrafts.prefill(for: eligible, sessionTitle: sessionTitle, names: names)
    }

    @discardableResult
    func commitOne(_ repo: RepoChanges, sessionTitle: String = "") async -> Bool {
        guard !isBusy, let item = commitMessages.payload(for: repo) else { return false }
        isBusy = true
        problem = nil
        commitBanner = nil
        defer { isBusy = false }
        do {
            let result = try await client.commitRepos(sessionID: sessionID, MultiRepoCommitRequest(repoCommits: [item]))
            commitMessages.apply(result)
            commitBanner = commitMessages.partialCommitBanner(for: result, in: repos)
            let committedIDs = Set(result.commits.keys.filter { result.failed[$0] == nil })
            await load(sessionTitle: sessionTitle, skipPrefill: committedIDs)
            if let updated = await refreshWork?() { syncWork(updated) }
            return result.allSucceeded
        } catch {
            guard !error.isCancellation else { return false }
            problem = error.localizedDescription
            return false
        }
    }

    @discardableResult
    func commitAll(sessionTitle: String = "") async -> Bool {
        guard !isBusy, commitMessages.canCommitAll(for: repos) else { return false }
        let items = commitMessages.payload(for: repos)
        guard !items.isEmpty else { return false }
        isBusy = true
        problem = nil
        commitBanner = nil
        defer { isBusy = false }
        do {
            let result = try await client.commitRepos(sessionID: sessionID, MultiRepoCommitRequest(repoCommits: items))
            commitMessages.apply(result)
            commitBanner = commitMessages.partialCommitBanner(for: result, in: repos)
            let committedIDs = Set(result.commits.keys.filter { result.failed[$0] == nil })
            await load(sessionTitle: sessionTitle, skipPrefill: committedIDs)
            if let updated = await refreshWork?() { syncWork(updated) }
            return result.allSucceeded
        } catch {
            guard !error.isCancellation else { return false }
            problem = error.localizedDescription
            return false
        }
    }

    @discardableResult
    func pushAll() async -> PushAllResponse? {
        let plan = pushPlan
        guard !isBusy, !plan.isEmpty else { return nil }
        isBusy = true
        problem = nil
        pushBanner = nil
        pushNotice = nil
        defer { isBusy = false }
        do {
            let result = try await client.pushAll(sessionID: sessionID, plan.request())
            pushBanner = plan.partialBanner(for: result)
            if result.allSucceeded && !result.pushed.isEmpty {
                pushNotice = Copy.Multi.pushedAll(result.pushed.count)
            }
            if let updated = await refreshWork?() { syncWork(updated) }
            return result
        } catch {
            guard !error.isCancellation else { return nil }
            problem = error.localizedDescription
            return nil
        }
    }

    @discardableResult
    func openPullRequests() async -> MultiRepoPullRequestsResponse? {
        let eligible = prEligibleRepos
        guard !isBusy, pullRequestDrafts.canOpen(for: eligible) else { return nil }
        let names = MultiRepo.displayNames(for: effectiveWorkRepos)
        isBusy = true
        problem = nil
        pullRequestBanner = nil
        defer { isBusy = false }
        do {
            let result = try await client.openPullRequests(sessionID: sessionID, pullRequestDrafts.request(for: eligible))
            for (repoID, pr) in result.opened where result.failed[repoID] == nil {
                openedPullRequests[repoID] = pr
            }
            pullRequestDrafts.apply(result)
            pullRequestBanner = pullRequestDrafts.partialBanner(for: result, in: eligible, names: names)
            if let updated = await refreshWork?() { syncWork(updated) }
            return result
        } catch {
            guard !error.isCancellation else { return nil }
            problem = error.localizedDescription
            return nil
        }
    }

    func landAll(why: String?, sessionTitle: String = "") async -> (work: Work?, succeeded: Bool) {
        guard !isBusy else { return (nil, false) }
        guard response != nil else {
            problem = problem ?? Copy.Multi.changesNotLoaded
            return (nil, false)
        }
        let missing = commitMessages.missingMessages(for: repos)
        guard missing.isEmpty else {
            let names = MultiRepo.displayNames(for: repos)
            problem = Copy.Multi.mergeMissingMessages(missing.map { names[$0.id] ?? $0.name })
            return (nil, false)
        }
        isBusy = true
        problem = nil
        defer { isBusy = false }
        let messages = commitMessages.landMessages(for: repos)
        var tips: [String: RepoExpectedTip] = [:]
        for repo in repos where repo.isGitRepo && !repo.readOnly && !repo.isPlain {
            if let tip = repo.tip, let tree = repo.tree {
                tips[repo.id] = RepoExpectedTip(tip: tip, tree: tree, targetTip: repo.targetTip)
            }
        }
        let request = MultiRepoLandRequest(
            why: why,
            repoMessages: messages.isEmpty ? nil : messages,
            expectedTips: tips.isEmpty ? nil : tips
        )
        do {
            let updated = try await client.landRepos(sessionID: sessionID, request)
            await load(sessionTitle: sessionTitle)
            return (updated, true)
        } catch {
            if case let .refused(_, refreshed)? = error as? APIError {
                if !error.isCancellation { problem = error.localizedDescription }
                return (refreshed, false)
            }
            if !error.isCancellation { problem = error.localizedDescription }
            return (nil, false)
        }
    }

    func undoMerge(work: Work) async -> (response: UndoMergeResponse?, refreshedWork: Work?) {
        let plan = MultiRepoUndoPlan(work: work)
        guard !isBusy, plan.eligibility.isAllowed else {
            problem = plan.eligibility.blockReason
            return (nil, nil)
        }
        isBusy = true
        problem = nil
        undoBanner = nil
        defer { isBusy = false }
        do {
            let result = try await client.undoMerge(sessionID: sessionID, plan.request())
            if !result.skipped.isEmpty {
                let orderedIDs = plan.affectedRepos.map(\.id)
                let revertedNames = ordered(result.reverted, preferred: orderedIDs).map { plan.names[$0] ?? $0 }
                if let firstSkippedID = ordered(result.skipped.keys, preferred: orderedIDs).first,
                   let detail = result.skipped[firstSkippedID] {
                    undoBanner = Copy.Multi.undoSkipped(
                        reverted: revertedNames,
                        skippedName: plan.names[firstSkippedID] ?? firstSkippedID,
                        detail: detail
                    )
                }
            } else {
                undoBanner = Copy.Multi.undoDone
            }
            return (result, result.work)
        } catch {
            if case let .refused(_, refreshed)? = error as? APIError {
                if !error.isCancellation { problem = error.localizedDescription }
                return (nil, refreshed)
            }
            if !error.isCancellation { problem = error.localizedDescription }
            return (nil, nil)
        }
    }
}

@MainActor
final class MultiRepoChecksModel: ObservableObject {
    @Published private(set) var response: MultiRepoChecksResponse?
    @Published private(set) var isUnsupported = false
    @Published private(set) var isLoading = false
    @Published var problem: String?

    let sessionID: String
    private let client: any MultiRepoHelper
    private var loadClock: UInt64 = 0
    private var activeLoads = 0

    init(sessionID: String, client: any MultiRepoHelper) {
        self.sessionID = sessionID
        self.client = client
    }

    var shouldFallback: Bool { isUnsupported || (response != nil && response?.isMultiRepo == false) }

    func load() async {
        loadClock &+= 1
        let started = loadClock
        activeLoads += 1
        isLoading = true
        defer {
            activeLoads = max(0, activeLoads - 1)
            isLoading = activeLoads > 0
        }
        do {
            let fetched = try await client.fetchMultiRepoChecks(sessionID: sessionID)
            guard started == loadClock else { return }
            isUnsupported = false
            response = fetched
            problem = nil
        } catch {
            guard started == loadClock else { return }
            guard !error.isCancellation else { return }
            if GitDraftPolicy.isUnsupportedError(error) {
                isUnsupported = true
                problem = nil
                return
            }
            problem = error.localizedDescription
        }
    }
}

@MainActor
final class MultiRepoProjectReposModel: ObservableObject {
    @Published private(set) var snapshot: ProjectReposSnapshot?
    @Published var editor: ProjectReposEditorState?
    @Published private(set) var isUnsupported = false
    @Published private(set) var isLoading = false
    @Published private(set) var isSaving = false
    @Published var problem: String?
    @Published var savedNotice: String?

    let path: String
    private let client: any MultiRepoHelper

    init(path: String, client: any MultiRepoHelper) {
        self.path = path
        self.client = client
    }

    var shouldShow: Bool {
        guard !isUnsupported, let snapshot, snapshot.hasMultiRepoSupport, editor != nil else { return false }
        return ProjectReposEditorState.uniqueRepoCount(in: snapshot) >= 2
    }

    func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            let fetched = try await client.fetchProjectRepos(path: path)
            isUnsupported = false
            snapshot = fetched
            let hasMultiple = ProjectReposEditorState.uniqueRepoCount(in: fetched) >= 2
            editor = fetched.hasMultiRepoSupport && hasMultiple ? ProjectReposEditorState(snapshot: fetched) : nil
            problem = nil
        } catch {
            guard !error.isCancellation else { return }
            if GitDraftPolicy.isUnsupportedError(error) {
                isUnsupported = true
                problem = nil
                return
            }
            // Do not display a repositories error on older helpers or non-multi-repo projects.
            if snapshot == nil { return }
            problem = error.localizedDescription
        }
    }

    @discardableResult
    func save() async -> Bool {
        guard !isSaving, let current = editor else { return false }
        if let validationError = current.validationError {
            problem = validationError
            return false
        }
        guard current.isDirty else { return false }
        isSaving = true
        problem = nil
        savedNotice = nil
        defer { isSaving = false }
        do {
            let updated = try await client.updateProjectRepos(current.choices(), path: path)
            snapshot = updated
            if var nextEditor = editor {
                nextEditor.applySaved(updated)
                editor = nextEditor
            } else {
                editor = ProjectReposEditorState(snapshot: updated)
            }
            savedNotice = Copy.Multi.savedRepositories
            return true
        } catch {
            guard !error.isCancellation else { return false }
            if GitDraftPolicy.isUnsupportedError(error) {
                isUnsupported = true
                return false
            }
            problem = error.localizedDescription
            return false
        }
    }
}

// MARK: - Confirm sheets

enum MultiRepoSheetKind: String, Identifiable {
    case merge
    case push
    case pullRequests
    case undoMerge

    var id: String { rawValue }
}

private enum MultiRepoChangesSheetKind: String, Identifiable {
    case merge
    case push
    case pullRequests

    var id: String { rawValue }
}

struct MultiRepoMergeConfirmSheet: View {
    @Environment(\.dismiss) private var dismiss
    @ObservedObject var model: MultiRepoChangesModel
    let repos: [RepoChanges]
    let targetBranch: String
    let why: String?
    let sessionTitle: String
    let onTakeWork: (Work) -> Void
    let onRefreshChanges: () -> Void

    var body: some View {
        let workRepos = model.effectiveWorkRepos
        let hasLoadedChanges = model.response != nil
        let participants: [RepoChanges] = hasLoadedChanges
            ? repos.filter { repo in
                let workRepo = workRepos.first { $0.id == repo.id }
                return MultiRepoWorkFilter.needsMerge(repo: repo, workRepo: workRepo)
            }
            : workRepos.filter(MultiRepoWorkFilter.needsMerge(workRepo:)).map { repo in
                RepoChanges(
                    id: repo.id,
                    name: repo.name,
                    relPath: repo.relPath,
                    kind: repo.kind,
                    remote: repo.remote,
                    readOnly: repo.readOnly,
                    isGitRepo: repo.isGit,
                    main: repo.main,
                    parentRepoID: repo.parentRepoID,
                    tip: repo.tip, tree: repo.tree, targetTip: repo.targetTip, landingState: repo.landingState
                )
            }
        let names = MultiRepo.displayNames(for: participants)
        let missing = hasLoadedChanges ? model.commitMessages.missingMessages(for: participants) : []
        VStack(alignment: .leading, spacing: 0) {
            AskText(
                title: Copy.Multi.confirmMergeTitle(participants.count, branch: targetBranch),
                text: Copy.Multi.confirmMergeNote
            )
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(participants) { repo in
                        let displayName = names[repo.id] ?? repo.name
                        VStack(alignment: .leading, spacing: 4) {
                            HStack(spacing: 8) {
                                Text(verbatim: displayName)
                                    .type(.macRowStrong)
                                    .foregroundStyle(HG.ink)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                                Spacer(minLength: 0)
                                Text(verbatim: repo.target ?? targetBranch)
                                    .type(.macMonoSmall)
                                    .foregroundStyle(HG.muted)
                            }
                            if hasLoadedChanges, repo.needsCommitBox {
                                GitField(
                                    label: Copy.Multi.commitMessageFor(displayName),
                                    text: Binding(
                                        get: { model.commitMessages[repo.id] },
                                        set: { model.commitMessages[repo.id] = $0 }
                                    ),
                                    lines: 1...3
                                )
                            } else if !repo.hasRemote {
                                Text(Copy.Multi.noRemote)
                                    .type(.macNote)
                                    .foregroundStyle(HG.muted)
                            }
                        }
                        .padding(.top, 8)
                        .overlay(alignment: .top) { Rule() }
                    }
                }
            }
            .frame(maxHeight: 280)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.top, 14)

            if !hasLoadedChanges && model.isLoading {
                Text(Copy.Changes.checking)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .padding(.top, 12)
            } else if !hasLoadedChanges {
                VStack(alignment: .leading, spacing: 8) {
                    WorkProblem(text: model.problem ?? Copy.Multi.changesNotLoaded)
                    Button(Copy.Changes.tryAgain) {
                        Task { await model.load(sessionTitle: sessionTitle) }
                    }
                    .buttonStyle(.macPill(isFilled: false, height: 28))
                    .disabled(model.isLoading || model.isBusy)
                }
                .padding(.top, 12)
            } else if !missing.isEmpty {
                WorkProblem(text: Copy.Multi.mergeMissingMessages(missing.map { names[$0.id] ?? $0.name }))
                    .padding(.top, 12)
            } else if let problem = model.problem {
                WorkProblem(text: problem)
                    .padding(.top, 12)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Agreed.cancel) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                    .disabled(model.isBusy)
                Button(model.isBusy ? Copy.Multi.merging : Copy.Multi.confirmMergeButton(participants.count)) {
                    Task {
                        let outcome = await model.landAll(why: why, sessionTitle: sessionTitle)
                        if let updated = outcome.work { onTakeWork(updated) }
                        onRefreshChanges()
                        if outcome.succeeded { dismiss() }
                    }
                }
                .buttonStyle(.macPill())
                .keyboardShortcut(.defaultAction)
                .disabled(model.isBusy || model.isLoading || !hasLoadedChanges || participants.isEmpty || !missing.isEmpty)
            }
            .padding(.top, 22)
        }
        .padding(26)
        .frame(width: 460, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }
}

struct MultiRepoPushConfirmSheet: View {
    @Environment(\.dismiss) private var dismiss
    @ObservedObject var model: MultiRepoChangesModel
    let onRefreshChanges: () -> Void

    var body: some View {
        let plan = model.pushPlan
        VStack(alignment: .leading, spacing: 0) {
            AskText(
                title: Copy.Multi.confirmPushTitle(plan.repos.count),
                text: Copy.Multi.confirmPushNote
            )
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(plan.repos) { repo in
                        HStack(spacing: 10) {
                            Text(verbatim: plan.names[repo.id] ?? repo.name)
                                .type(.macRow)
                                .foregroundStyle(HG.ink)
                                .lineLimit(1)
                                .truncationMode(.middle)
                            Spacer(minLength: 0)
                            Text(verbatim: repo.remote ?? "")
                                .type(.macMonoSmall)
                                .foregroundStyle(HG.muted)
                                .lineLimit(1)
                                .truncationMode(.middle)
                        }
                        .frame(minHeight: 38)
                        .overlay(alignment: .top) { Rule() }
                    }
                }
            }
            .frame(maxHeight: 240)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.top, 14)

            if let problem = model.problem {
                WorkProblem(text: problem).padding(.top, 12)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Agreed.cancel) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                    .disabled(model.isBusy)
                Button(model.isBusy ? Copy.Multi.pushing : Copy.Multi.confirmPushButton(plan.repos.count)) {
                    Task {
                        let result = await model.pushAll()
                        onRefreshChanges()
                        if result != nil { dismiss() }
                    }
                }
                .buttonStyle(.macPill())
                .keyboardShortcut(.defaultAction)
                .disabled(model.isBusy || plan.isEmpty)
            }
            .padding(.top, 22)
        }
        .padding(26)
        .frame(width: 440, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }
}

struct MultiRepoPullRequestsConfirmSheet: View {
    @Environment(\.dismiss) private var dismiss
    @ObservedObject var model: MultiRepoChangesModel
    let sessionTitle: String
    let onRefreshChanges: () -> Void

    var body: some View {
        let eligible = model.prEligibleRepos
        let names = MultiRepo.displayNames(for: model.effectiveWorkRepos)
        let missing = model.pullRequestDrafts.missingTitles(for: eligible)
        VStack(alignment: .leading, spacing: 0) {
            AskText(
                title: Copy.Multi.openPullRequestsTitle(eligible.count),
                text: Copy.Multi.openPullRequestsNote
            )
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    ForEach(eligible) { repo in
                        let displayName = names[repo.id] ?? repo.name
                        VStack(alignment: .leading, spacing: 8) {
                            Text(verbatim: displayName)
                                .type(.macRowStrong)
                                .foregroundStyle(HG.ink)
                            GitField(
                                label: Copy.Multi.pullRequestTitle(displayName),
                                text: Binding(
                                    get: { model.pullRequestDrafts[repo.id].title },
                                    set: { model.pullRequestDrafts[repo.id].title = $0 }
                                )
                            )
                            GitField(
                                label: Copy.Multi.pullRequestBody,
                                text: Binding(
                                    get: { model.pullRequestDrafts[repo.id].body },
                                    set: { model.pullRequestDrafts[repo.id].body = $0 }
                                ),
                                lines: 2...4
                            )
                            SwitchRow(
                                title: Copy.Multi.openAsDraft,
                                hasRule: false,
                                isOn: Binding(
                                    get: { model.pullRequestDrafts[repo.id].isDraft },
                                    set: { model.pullRequestDrafts[repo.id].isDraft = $0 }
                                )
                            )
                        }
                        .padding(.top, 10)
                        .overlay(alignment: .top) { Rule() }
                    }
                    if eligible.count >= 2 {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(Copy.Multi.relatedPullRequests)
                                .type(.macNote)
                                .foregroundStyle(HG.dim)
                            Text(eligible.map { names[$0.id] ?? $0.name }.joined(separator: ", "))
                                .type(.macNote)
                                .foregroundStyle(HG.muted)
                        }
                        .padding(.top, 6)
                    }
                }
            }
            .frame(maxHeight: 340)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.top, 14)

            if let banner = model.pullRequestBanner {
                ProblemLine(text: banner) { model.pullRequestBanner = nil }
                    .padding(.top, 12)
            }
            if let firstMissing = missing.first {
                WorkProblem(text: Copy.Multi.blankPullRequestTitle(names[firstMissing.id] ?? firstMissing.name))
                    .padding(.top, 12)
            } else if let problem = model.problem {
                WorkProblem(text: problem).padding(.top, 12)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Agreed.cancel) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                    .disabled(model.isBusy)
                if !eligible.isEmpty {
                    Button(model.isBusy ? Copy.Multi.openingPullRequests : Copy.Multi.openPullRequestsButton(eligible.count)) {
                        Task {
                            let result = await model.openPullRequests()
                            onRefreshChanges()
                            if result?.allSucceeded == true { dismiss() }
                        }
                    }
                    .buttonStyle(.macPill())
                    .keyboardShortcut(.defaultAction)
                    .disabled(model.isBusy || !model.pullRequestDrafts.canOpen(for: eligible))
                }
            }
            .padding(.top, 22)
        }
        .padding(26)
        .frame(width: 480, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
        .onAppear { model.prefillPullRequests(sessionTitle: sessionTitle) }
    }
}

struct MultiRepoUndoMergeConfirmSheet: View {
    @Environment(\.dismiss) private var dismiss
    @ObservedObject var model: MultiRepoChangesModel
    let work: Work
    let onTakeWork: (Work) -> Void
    let onRefreshChanges: () -> Void

    var body: some View {
        let plan = MultiRepoUndoPlan(work: work)
        VStack(alignment: .leading, spacing: 0) {
            AskText(title: plan.title, text: plan.note)
            if !plan.affectedRepos.isEmpty {
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(plan.affectedRepos) { repo in
                            HStack(spacing: 10) {
                                Text(verbatim: plan.names[repo.id] ?? repo.name)
                                    .type(.macRow)
                                    .foregroundStyle(HG.ink)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                                Spacer(minLength: 0)
                                Text(verbatim: repo.main?.branch ?? "main")
                                    .type(.macMonoSmall)
                                    .foregroundStyle(HG.muted)
                            }
                            .frame(minHeight: 38)
                            .overlay(alignment: .top) { Rule() }
                        }
                    }
                }
                .frame(maxHeight: 220)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 14)
            }

            if let reason = plan.eligibility.blockReason {
                WorkProblem(text: reason).padding(.top, 12)
            } else if let problem = model.problem {
                WorkProblem(text: problem).padding(.top, 12)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Agreed.cancel) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                    .disabled(model.isBusy)
                Button(model.isBusy ? Copy.Multi.undoing : Copy.Multi.undoMerge) {
                    Task {
                        let outcome = await model.undoMerge(work: work)
                        if let refreshed = outcome.refreshedWork { onTakeWork(refreshed) }
                        onRefreshChanges()
                        if outcome.response != nil { dismiss() }
                    }
                }
                .buttonStyle(.macPill(removes: true))
                .keyboardShortcut(.defaultAction)
                .disabled(model.isBusy || !plan.eligibility.isAllowed)
            }
            .padding(.top, 22)
        }
        .padding(26)
        .frame(width: 440, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }
}

// MARK: - Multi-repo Changes view

struct MultiRepoChangesView<Fallback: View>: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize

    @StateObject private var model: MultiRepoChangesModel
    let session: SessionSummary
    let conversation: Conversation
    let work: Work?
    let isQuiet: Bool
    let width: CGFloat
    let widest: CGFloat
    let onWidth: (CGFloat) -> Void
    let onTakeWork: (Work) -> Void
    let onRefreshChanges: () -> Void
    @ViewBuilder let fallback: () -> Fallback

    @AppStorage("SideBySide") private var isSplit = true
    @State private var collapsedRepoIDs: Set<String> = []
    @State private var openFileKey: String?
    @State private var showAllClean = false
    @State private var activeSheet: MultiRepoChangesSheetKind?

    init(
        model: @autoclosure @escaping () -> MultiRepoChangesModel,
        session: SessionSummary,
        conversation: Conversation,
        work: Work?,
        isQuiet: Bool,
        width: CGFloat,
        widest: CGFloat,
        onWidth: @escaping (CGFloat) -> Void,
        onTakeWork: @escaping (Work) -> Void,
        onRefreshChanges: @escaping () -> Void,
        @ViewBuilder fallback: @escaping () -> Fallback
    ) {
        _model = StateObject(wrappedValue: model())
        self.session = session
        self.conversation = conversation
        self.work = work
        self.isQuiet = isQuiet
        self.width = width
        self.widest = widest
        self.onWidth = onWidth
        self.onTakeWork = onTakeWork
        self.onRefreshChanges = onRefreshChanges
        self.fallback = fallback
    }

    var body: some View {
        Group {
            if model.shouldFallback {
                fallback()
            } else {
                multiBody
            }
        }
        .task {
            model.syncWork(work)
            await model.load(sessionTitle: session.title)
        }
        .onChange(of: work?.repos) { _, _ in
            model.syncWork(work)
        }
        .onChange(of: work?.changes) { _, _ in
            Task { await model.load(sessionTitle: session.title) }
        }
    }

    private var multiBody: some View {
        let repos = model.repos
        let summary = MultiRepoChangesSummary(repos: repos, work: work, showAllClean: showAllClean)
        return ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                if model.response == nil {
                    if let problem = model.problem {
                        VStack(alignment: .leading, spacing: 12) {
                            WorkProblem(text: problem)
                            Button(Copy.Changes.tryAgain) { Task { await model.load(sessionTitle: session.title) } }
                                .buttonStyle(.macPill(isFilled: false, height: 28))
                        }
                        .padding(20)
                    } else {
                        Text(Copy.Changes.checking)
                            .type(.macRow)
                            .foregroundStyle(HG.muted)
                            .padding(20)
                    }
                } else {
                    header(summary, repos: repos)
                        .padding(.horizontal, 20)
                        .padding(.top, 20)
                        .padding(.bottom, 16)

                    banners

                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(summary.folded.expanded) { repo in
                            expandedRepoSection(
                                repo,
                                displayName: summary.displayNames[repo.id] ?? repo.name,
                                totals: summary.totalsByRepoID[repo.id]
                            )
                        }
                        ForEach(summary.folded.collapsed) { repo in
                            cleanRepoRow(repo, displayName: summary.displayNames[repo.id] ?? repo.name)
                        }
                        if summary.folded.hasHiddenUnchanged {
                            Button(Copy.Multi.unchangedShowAll(summary.folded.hiddenUnchanged.count)) {
                                showAllClean = true
                            }
                            .buttonStyle(.macQuiet(HG.muted, .macRow, height: 42))
                            .padding(.horizontal, 20)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .overlay(alignment: .top) { Rule() }
                        } else if showAllClean && summary.cleanCount > MultiRepo.cleanOverflowLimit {
                            Button(Copy.Multi.showFewer) {
                                showAllClean = false
                            }
                            .buttonStyle(.macQuiet(HG.muted, .macRow, height: 38))
                            .padding(.horizontal, 20)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .overlay(alignment: .top) { Rule() }
                        }
                        Rule()
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.bottom, 20)
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if model.response != nil {
                footer(summary, repos: repos)
            }
        }
        .sheet(item: $activeSheet) { sheet in
            switch sheet {
            case .merge:
                MultiRepoMergeConfirmSheet(
                    model: model,
                    repos: repos,
                    targetBranch: summary.targetBranch,
                    why: work?.why,
                    sessionTitle: session.title,
                    onTakeWork: onTakeWork,
                    onRefreshChanges: onRefreshChanges
                )
            case .push:
                MultiRepoPushConfirmSheet(model: model, onRefreshChanges: onRefreshChanges)
            case .pullRequests:
                MultiRepoPullRequestsConfirmSheet(
                    model: model,
                    sessionTitle: session.title,
                    onRefreshChanges: onRefreshChanges
                )
            }
        }
    }

    private func header(_ summary: MultiRepoChangesSummary, repos: [RepoChanges]) -> some View {
        let canCommitAll = model.commitMessages.canCommitAll(for: repos)
        let actionLayout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(Flow(spacing: 16, lineSpacing: 4))
        return VStack(alignment: .leading, spacing: 8) {
            Text(summary.title)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            if let readyLine = summary.readyLine {
                Text(readyLine)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            actionLayout {
                if repos.contains(where: \.needsCommitBox) {
                    Button(model.isBusy ? Copy.Multi.committing : Copy.Multi.commitAll) {
                        Task {
                            _ = await model.commitAll(sessionTitle: session.title)
                            onRefreshChanges()
                        }
                    }
                    .disabled(!app.isConnected || model.isBusy || !canCommitAll)
                }
                if !model.pushPlan.isEmpty {
                    Button(Copy.Multi.pushAll) { activeSheet = .push }
                        .disabled(!app.isConnected || model.isBusy)
                }
                if !model.prEligibleRepos.isEmpty {
                    Button(Copy.Multi.openPullRequests) { activeSheet = .pullRequests }
                        .disabled(!app.isConnected || model.isBusy)
                }
                MoreMenu(label: Copy.Places.moreActions) {
                    Button(model.ignoreSpace ? Copy.Changes.showSpaces : Copy.Changes.hideSpaces) {
                        Task { await model.toggleIgnoreSpace(sessionTitle: session.title) }
                    }
                    .disabled(!app.isConnected || model.isLoading)
                    if summary.changedCount > 0 {
                        Button(Copy.Multi.askAboutChanges) { ask() }
                        if widest >= ChangesPage.splitWidth {
                            let shows = isSplit && width >= ChangesPage.splitWidth
                            Button(shows ? Copy.Multi.singleColumn : Copy.Multi.sideBySide) {
                                isSplit = !shows
                                if !shows, width < ChangesPage.splitWidth { onWidth(ChangesPage.splitWidth) }
                            }
                        }
                    }
                    Divider()
                    Button(Copy.Multi.restore) { window.ask = .restore(session.id, before: nil) }
                }
            }
            .buttonStyle(.macQuiet())
            .padding(.top, 2)
        }
    }

    @ViewBuilder
    private var banners: some View {
        let hasAny = model.problem != nil
            || model.commitBanner != nil
            || model.pushBanner != nil
            || model.pushNotice != nil
            || model.pullRequestBanner != nil
            || model.undoBanner != nil
        if hasAny {
            VStack(alignment: .leading, spacing: 8) {
                if let problem = model.problem {
                    ProblemLine(text: problem) { model.problem = nil }
                }
                if let banner = model.commitBanner {
                    ProblemLine(text: banner) { model.commitBanner = nil }
                }
                if let banner = model.pushBanner {
                    ProblemLine(text: banner) { model.pushBanner = nil }
                }
                if let notice = model.pushNotice {
                    ProblemLine(text: notice, isProblem: false) { model.pushNotice = nil }
                }
                if let banner = model.pullRequestBanner {
                    ProblemLine(text: banner) { model.pullRequestBanner = nil }
                }
                if let banner = model.undoBanner {
                    ProblemLine(text: banner, isProblem: false) { model.undoBanner = nil }
                }
            }
            .padding(.horizontal, 20)
            .padding(.bottom, 10)
        }
    }

    private func expandedRepoSection(_ repo: RepoChanges, displayName: String, totals: MultiRepoLineTotals?) -> some View {
        let isOpen = !collapsedRepoIDs.contains(repo.id)
        let repoNotes = sectionNotes(for: repo)
        return VStack(alignment: .leading, spacing: 0) {
            Button {
                if isOpen { collapsedRepoIDs.insert(repo.id) } else { collapsedRepoIDs.remove(repo.id) }
            } label: {
                HStack(spacing: 12) {
                    Chevron(direction: isOpen ? .down : .forward, width: isOpen ? 9 : 4.5, lineWidth: 1.4)
                        .foregroundStyle(HG.dim)
                        .frame(width: 9)
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            Text(verbatim: repo.isPlain ? Copy.Multi.plainRow(displayName, files: repo.files.count) : displayName)
                                .type(.macRowStrong)
                                .foregroundStyle(HG.ink)
                                .lineLimit(1)
                                .truncationMode(.middle)
                            if !repo.isPlain, let branch = repo.branch, !branch.isEmpty {
                                Text(verbatim: branch)
                                    .type(.macMonoSmall)
                                    .foregroundStyle(HG.dim)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                            }
                        }
                        if !repoNotes.isEmpty {
                            Text(repoNotes.joined(separator: ", "))
                                .type(.macNote)
                                .foregroundStyle(HG.muted)
                                .lineLimit(2)
                        }
                    }
                    Spacer(minLength: 0)
                    if let totals, !repo.isPlain {
                        ChangeCounts(added: totals.added, removed: totals.removed)
                    }
                }
                .padding(.horizontal, 20)
                .padding(.vertical, 10)
                .frame(minHeight: 50)
                .overlay(alignment: .top) { Rule() }
            }
            .buttonStyle(.row)

            if isOpen {
                if repo.isPlain {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(repo.files) { file in
                            Text(verbatim: file.path)
                                .type(.macMonoSmall)
                                .foregroundStyle(HG.muted)
                                .lineLimit(1)
                                .truncationMode(.middle)
                        }
                    }
                    .padding(.leading, 41)
                    .padding(.trailing, 20)
                    .padding(.bottom, 12)
                } else {
                    let repoFolder = joinedRepoFolder(root: session.workspacePath, relPath: repo.relPath)
                    ForEach(repo.files) { file in
                        let fileKey = "\(repo.id)::\(file.path)"
                        let fullRel = joinedRepoFile(relPath: repo.relPath, filePath: file.path)
                        ChangedFile(
                            file: file,
                            folder: repoFolder,
                            isOpen: openFileKey == fileKey,
                            isSplit: isSplit && width >= ChangesPage.splitWidth,
                            guardFindings: [],
                            readFirst: nil,
                            reviewNotes: [],
                            isReviewStale: false,
                            comments: [],
                            findMatch: nil,
                            supportsStep3: false,
                            isInReach: app.isConnected,
                            isFineInFlight: false,
                            isLoadingChanges: model.isLoading,
                            whyLineUnsupported: false,
                            currentStopLine: nil,
                            currentStopSide: nil,
                            draftStore: Bindable(conversation).commentDrafts,
                            scrollTarget: nil,
                            partActions: nil,
                            onToggle: { openFileKey = openFileKey == fileKey ? nil : fileKey },
                            onWhole: {
                                window.door.open(FileSpot(path: fullRel, line: FileDiff.cached(file.diff).firstLine), FileDoor.isAlone)
                            },
                            onFine: { _ in },
                            onCommentFocusChange: { _, _ in },
                            onWhyLine: { _, line in
                                window.openWhyLine(
                                    path: session.copyOf ?? session.workspacePath,
                                    file: fullRel,
                                    line: line,
                                    sessionID: session.id
                                )
                            }
                        )
                    }
                    if repo.needsCommitBox {
                        VStack(alignment: .leading, spacing: 10) {
                            GitField(
                                label: Copy.Multi.commitMessageFor(displayName),
                                text: Binding(
                                    get: { model.commitMessages[repo.id] },
                                    set: { model.commitMessages[repo.id] = $0 }
                                ),
                                lines: 1...4
                            )
                            HStack(spacing: 10) {
                                Button(model.isBusy ? Copy.Multi.committing : Copy.Multi.commit) {
                                    Task {
                                        _ = await model.commitOne(repo, sessionTitle: session.title)
                                        onRefreshChanges()
                                    }
                                }
                                .buttonStyle(.macPill(isFilled: false, height: 28))
                                .disabled(
                                    !app.isConnected
                                        || model.isBusy
                                        || model.commitMessages.payload(for: repo) == nil
                                )
                                if !repo.hasRemote {
                                    Text(Copy.Multi.noRemote)
                                        .type(.macNote)
                                        .foregroundStyle(HG.muted)
                                }
                            }
                        }
                        .padding(.horizontal, 20)
                        .padding(.vertical, 12)
                        .overlay(alignment: .top) { Rule() }
                    }
                }
            }
        }
    }

    private func cleanRepoRow(_ repo: RepoChanges, displayName: String) -> some View {
        let text: String
        if repo.readOnly {
            text = Copy.Multi.readOnlyRow(displayName)
        } else if repo.isPlain {
            text = Copy.Multi.plainRow(displayName, files: repo.files.count)
        } else {
            text = Copy.Multi.cleanRow(displayName, branch: repo.branch)
        }
        return HStack(spacing: 10) {
            Text(verbatim: text)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .lineLimit(1)
                .truncationMode(.middle)
            Spacer(minLength: 0)
            if !repo.isPlain && !repo.readOnly && !repo.hasRemote {
                Text(Copy.Multi.noRemoteShort)
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                    .fixedSize()
            }
        }
        .padding(.horizontal, 20)
        .frame(minHeight: 40)
        .overlay(alignment: .top) { Rule() }
    }

    private func sectionNotes(for repo: RepoChanges) -> [String] {
        if repo.readOnly { return [Copy.Multi.readOnlyNote] }
        if repo.isPlain { return [] }
        var notes: [String] = []
        if !repo.hasRemote { notes.append(Copy.Multi.noRemote) }
        if let checks = repo.checks {
            if checks.guardBlocked > 0 {
                notes.append(Copy.Checks.blocked(checks.guardBlocked))
            } else if checks.state == .failed {
                notes.append(Copy.Fact.checksFailed)
            }
        }
        if repo.clash?.state == .lines { notes.append(Copy.Fact.someClash) }
        if repo.main?.state == .lost {
            notes.append(Copy.Multi.stateMissing(repo.main?.missing ?? 0, branch: repo.main?.branch ?? "main"))
        }
        return notes
    }

    private func footer(_ summary: MultiRepoChangesSummary, repos: [RepoChanges]) -> some View {
        HStack(spacing: 12) {
            if let readyLine = summary.readyLine {
                Text(readyLine)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            Spacer(minLength: 0)
            if summary.canShowMerge {
                Button(Copy.Multi.mergeInto(summary.targetBranch)) { activeSheet = .merge }
                    .buttonStyle(.macPill(isFilled: !isQuiet))
                    .disabled(!app.isConnected || model.isBusy)
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity)
        .background(HG.background)
        .overlay(alignment: .top) { Rule() }
    }

    private func ask() {
        if conversation.draft.isEmpty {
            conversation.draft = Copy.Screen.labelReviewTheChangesInThisFolderAnd
        }
        if width >= 0, window.hasSide { window.focus() }
    }
}

// MARK: - Multi-repo Checks view

struct MultiRepoChecksView<Fallback: View>: View {
    @Environment(\.isMacInReach) private var isMacInReach
    @StateObject private var model: MultiRepoChecksModel
    @ObservedObject var checks: ChecksWork
    let work: Work?
    let project: String
    let path: String
    var isQuiet = false
    var elsewhere: Set<Work.Action> = []
    var running: Work.Action?
    let onStep: (Work.Step) -> Void
    @ViewBuilder let fallback: () -> Fallback

    @State private var openCheckKey: String?
    @State private var showAllUnchanged = false
    @State private var showsAllFindings = false

    init(
        model: @autoclosure @escaping () -> MultiRepoChecksModel,
        checks: ChecksWork,
        work: Work?,
        project: String,
        path: String,
        isQuiet: Bool = false,
        elsewhere: Set<Work.Action> = [],
        running: Work.Action? = nil,
        onStep: @escaping (Work.Step) -> Void,
        @ViewBuilder fallback: @escaping () -> Fallback
    ) {
        _model = StateObject(wrappedValue: model())
        self.checks = checks
        self.work = work
        self.project = project
        self.path = path
        self.isQuiet = isQuiet
        self.elsewhere = elsewhere
        self.running = running
        self.onStep = onStep
        self.fallback = fallback
    }

    var body: some View {
        Group {
            if model.shouldFallback {
                fallback()
            } else {
                multiBody
            }
        }
        .task {
            await checks.look()
            await model.load()
        }
        .onChange(of: work?.checks) { _, _ in
            Task {
                await checks.look()
                await model.load()
            }
        }
        .onDisappear { checks.stopChoosing() }
    }

    private var multiBody: some View {
        let response = model.response
        let list = response?.checkList ?? checks.list
        let words = ChecksWords(list, work: work?.checks, project: project)
        let isFirstChoice = words.stage == .choose
        let isChoosing = checks.ticked != nil || isFirstChoice
        let group = MultiRepoChecksGroup(repos: response?.repos ?? [], showAllUnchanged: showAllUnchanged)
        let findings = list?.guardFindings ?? []
        let chosen = list?.chosen ?? []
        let runningCheck = chosen.first { $0.result?.state == .running }
        return WorkPage(scrolls: isChoosing || words.stage != .running) {
            VStack(alignment: .leading, spacing: 0) {
                if isChoosing {
                    WorkHead(
                        title: isFirstChoice ? words.title : Copy.Checks.chooseAgain,
                        note: isFirstChoice ? words.note : Copy.Checks.chooseAgainNote(project)
                    )
                    choices(list)
                } else {
                    if words.isBlocked {
                        blockedHead(title: words.title, note: words.note)
                    } else {
                        WorkHead(
                            title: words.title,
                            note: words.note,
                            since: words.stage == .running ? work?.checks?.at.flatMap(TimestampFormatter.parse) : nil
                        )
                    }
                    if words.stage == .nothing {
                        ownCommand(isAlone: true).padding(.top, 20)
                    } else {
                        if words.stage != .old && !findings.isEmpty {
                            guardSection(findings, isBlocked: words.isBlocked)
                        }
                        if let failure = words.firstFailure {
                            VStack(alignment: .leading, spacing: 6) {
                                Text(chosen.count > 1 ? Copy.Checks.firstFailure(in: failure.check) : Copy.Checks.firstFailure)
                                    .type(Sized.note)
                                    .foregroundStyle(HG.muted)
                                    .accessibilityAddTraits(.isHeader)
                                CodeLines(text: failure.text)
                            }
                            .padding(.horizontal, Sized.side)
                            .padding(.top, 20)
                        }
                        if let repos = response?.repos, !repos.isEmpty {
                            LazyVStack(alignment: .leading, spacing: 0) {
                                ForEach(group.expanded) { repo in
                                    repoSection(repo, displayName: group.displayNames[repo.id] ?? repo.name)
                                }
                                ForEach(group.collapsed) { repo in
                                    unchangedRow(displayName: group.displayNames[repo.id] ?? repo.name)
                                }
                                if !group.hiddenUnchanged.isEmpty {
                                    Button(Copy.Multi.unchangedShowAll(group.hiddenUnchanged.count)) {
                                        showAllUnchanged = true
                                    }
                                    .buttonStyle(.macQuiet(HG.muted, .macRow, height: 42))
                                    .padding(.horizontal, Sized.side)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .overlay(alignment: .top) { Rule() }
                                } else if showAllUnchanged && (group.collapsed.count + group.hiddenUnchanged.count) > MultiRepo.cleanOverflowLimit {
                                    Button(Copy.Multi.showFewer) {
                                        showAllUnchanged = false
                                    }
                                    .buttonStyle(.macQuiet(HG.muted, .macRow, height: 38))
                                    .padding(.horizontal, Sized.side)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .overlay(alignment: .top) { Rule() }
                                }
                                Rule()
                            }
                            .padding(.top, 16)
                        }
                        if words.stage == .running {
                            MultiRepoLiveOutput(
                                output: checks.socket.checkOutput,
                                check: runningCheck?.id,
                                before: CheckOutput.tidy(runningCheck?.result?.output ?? "")
                            )
                            .padding(.horizontal, Sized.side)
                            .padding(.top, 16)
                        }
                        if let list, !words.stage.isUnderWay {
                            let moreCount = max(0, list.checks.count - list.chosen.count)
                            Button(Copy.Checks.chooseOthers(moreCount)) { checks.startChoosing() }
                                .plainButton()
                                .padding(.horizontal, Sized.side)
                                .padding(.top, 12)
                        }
                    }
                }
            }
        } foot: {
            VStack(alignment: .leading, spacing: 12) {
                if let problem = model.problem ?? checks.problem { WorkProblem(text: problem) }
                buttons(words, isChoosing: isChoosing, list: list)
            }
        }
    }

    private func blockedHead(title: String, note: String?) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text.marked(title, code: Sized.mono)
                .type(Sized.title)
                .foregroundStyle(HG.bad)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            if let note, !note.isEmpty {
                Text.marked(note, code: Sized.mono)
                    .type(Sized.row)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, Sized.side)
        .padding(.top, Sized.top)
    }

    private func guardSection(_ findings: [GuardFinding], isBlocked: Bool) -> some View {
        let section = ChecksGuardSection(findings: findings, showsAll: showsAllFindings)
        return VStack(alignment: .leading, spacing: 12) {
            if !isBlocked {
                Text(Copy.Checks.guardWarnings)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .accessibilityAddTraits(.isHeader)
            }
            ForEach(Array(section.visible.enumerated()), id: \.offset) { index, finding in
                guardFindingRow(finding, hasRule: index > 0 || !isBlocked)
            }
            if section.hiddenCount > 0 {
                Button(Copy.Checks.showMoreFindings(section.hiddenCount)) { showsAllFindings = true }
                    .plainButton()
            }
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 20)
    }

    private func guardFindingRow(_ finding: GuardFinding, hasRule: Bool) -> some View {
        let label = finding.clear ? Copy.Checks.guardBlockedLabel : Copy.Checks.guardWarningLabel
        let color = finding.clear ? HG.bad : HG.muted
        let pathText = finding.line.map { "\(finding.path):\($0)" } ?? finding.path
        return VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                StatusMark(kind: finding.clear ? .failed : .unfinished, size: 12)
                    .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1 }
                VStack(alignment: .leading, spacing: 2) {
                    Text(label).type(Sized.note).foregroundStyle(color)
                    FileLink(spot: FileSpot(path: finding.path, line: finding.line)) {
                        Text(verbatim: pathText)
                            .type(Sized.mono)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                            .truncationMode(.head)
                    }
                    if !finding.name.isEmpty {
                        Text(verbatim: finding.name)
                            .type(Sized.mono)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            if !finding.fact.isEmpty {
                Text(verbatim: finding.fact)
                    .type(Sized.note)
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.leading, WorkLine.indent)
            }
            if !finding.before.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text(finding.beforeLine.map(Copy.Checks.guardBeforeLine) ?? Copy.Checks.guardBefore)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                    CodeLines(text: finding.before)
                }
                .padding(.leading, WorkLine.indent)
            }
            if !finding.after.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text(finding.afterLine.map(Copy.Checks.guardAfterLine) ?? Copy.Checks.guardAfter)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                    CodeLines(text: finding.after)
                }
                .padding(.leading, WorkLine.indent)
            }
        }
        .padding(.top, hasRule ? 12 : 0)
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    private func choices(_ list: CheckList?) -> some View {
        VStack(spacing: 0) {
            ForEach(list?.checks ?? []) { check in
                Toggle(isOn: isTicked(check.id)) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(check.name).type(Sized.strong).foregroundStyle(HG.ink)
                        Text(verbatim: check.words).type(Sized.mono).foregroundStyle(HG.muted)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                }
                .switchLook()
                .padding(.vertical, 10)
                .overlay(alignment: .top) { Rule() }
                .padding(.horizontal, Sized.side)
            }
            ownCommand(isAlone: false)
                .padding(.top, 16)
                .overlay(alignment: .top) { Rule().padding(.horizontal, Sized.side) }
        }
        .padding(.top, 20)
    }

    private func ownCommand(isAlone: Bool) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if !isAlone { Text(Copy.Checks.own).type(Sized.note).foregroundStyle(HG.muted).accessibilityHidden(true) }
            TextField(Copy.Checks.own, text: $checks.own, prompt: Text(verbatim: "make test").foregroundStyle(HG.dim), axis: .vertical)
                .textFieldStyle(.plain)
                .lineLimit(1...4)
                .type(Sized.mono)
                .foregroundStyle(HG.ink)
                .autocorrectionDisabled()
                .padding(.horizontal, 14)
                .padding(.vertical, 12)
                .codeSurface()
        }
        .padding(.horizontal, Sized.side)
    }

    private func isTicked(_ id: String) -> Binding<Bool> {
        Binding {
            checks.ticked?.contains(id) == true
        } set: { isOn in
            var ticked = checks.ticked ?? []
            if isOn { ticked.insert(id) } else { ticked.remove(id) }
            checks.ticked = ticked
        }
    }

    private func repoSection(_ repo: RepoChecks, displayName: String) -> some View {
        let chosen = repo.chosen
        let ordered = chosen.filter { $0.mark == .failed } + chosen.filter { $0.mark != .failed }
        return VStack(alignment: .leading, spacing: 0) {
            MacLabel(displayName, trailing: chosen.isEmpty ? Copy.Checks.choose : nil)
                .padding(.horizontal, Sized.side)
                .padding(.top, 14)
                .padding(.bottom, 6)
                .overlay(alignment: .top) { Rule() }
            ForEach(ordered) { check in
                checkRow(check, repoID: repo.id)
                    .padding(.horizontal, Sized.side)
            }
        }
    }

    @ViewBuilder
    private func checkRow(_ check: Check, repoID: String) -> some View {
        let key = "\(repoID)::\(check.id)"
        let time = check.result?.seconds.map { DurationFormatter.short(seconds: $0) }
        VStack(alignment: .leading, spacing: 0) {
            WorkLine(
                mark: check.mark,
                title: check.name,
                note: check.words,
                isNoteCode: true,
                trailing: [check.outcome, check.outcome == nil ? nil : time].compactMap { $0 }.joined(separator: ", "),
                isStrong: true
            )
            if let explanation = check.result?.explanation, !explanation.isEmpty {
                Text.marked(explanation, code: Sized.mono)
                    .type(Sized.note)
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.leading, WorkLine.indent)
                    .padding(.bottom, 8)
            }
            if let result = check.result, result.state == .failed, !result.failures.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(Array(result.failures.prefix(8).enumerated()), id: \.offset) { _, name in
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            StatusMark(kind: .failed, size: 10).alignmentGuide(.firstTextBaseline) { $0[.bottom] - 0.5 }
                            if let spot = FileSpot(name) {
                                FileLink(spot: spot) { Text(verbatim: name).type(Sized.mono).foregroundStyle(HG.ink) }
                            } else {
                                Text(verbatim: name).type(Sized.mono).foregroundStyle(HG.ink).textSelection(.enabled)
                            }
                        }
                    }
                    if result.failures.count > 8 {
                        Text(Copy.Checks.moreFailed(result.failures.count - 8)).type(Sized.note).foregroundStyle(HG.muted)
                    }
                }
                .padding(.leading, WorkLine.indent)
                .padding(.bottom, 6)
            }
            if let output = check.result?.output, !output.isEmpty {
                let isOpen = openCheckKey == key
                let count = output.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline).count
                Button(isOpen ? Copy.Checks.hideOutput : Copy.Checks.showOutput(CountWords.lines(count))) {
                    openCheckKey = isOpen ? nil : key
                }
                .plainButton()
                .padding(.leading, WorkLine.indent)
                if isOpen {
                    OutputBox(text: output, limit: 60).padding(.bottom, 14)
                }
            }
        }
    }

    private func unchangedRow(displayName: String) -> some View {
        HStack(spacing: 10) {
            Text(verbatim: displayName)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .lineLimit(1)
                .truncationMode(.middle)
            Spacer(minLength: 0)
            Text(Copy.Multi.noChanges)
                .type(.macNote)
                .foregroundStyle(HG.dim)
                .fixedSize()
        }
        .padding(.horizontal, Sized.side)
        .frame(minHeight: 40)
        .overlay(alignment: .top) { Rule() }
    }

    @ViewBuilder
    private func buttons(_ words: ChecksWords, isChoosing: Bool, list: CheckList?) -> some View {
        if isChoosing {
            let hasChosen = list?.chosen.isEmpty == false
            WorkButtons {
                if hasChosen { Button(Copy.Checks.cancel) { checks.stopChoosing() } }
            } main: {
                Button(checks.hasChoice || !hasChosen ? Copy.Checks.useThese : Copy.Checks.useNone) {
                    Task { await checks.choose(); await model.load() }
                }
                .mainButton(isFilled: !isQuiet)
                .disabled(checks.isSending || !isMacInReach || !(checks.hasChoice || hasChosen))
            }
        } else {
            let again = Button(Copy.Checks.runAgain) { Task { await checks.run(); await model.load() } }
                .disabled(checks.isSending || !isMacInReach)
            switch words.stage {
            case .looking, .choose:
                EmptyView()
            case .nothing:
                let lookAgain = Button(Copy.Checks.lookAgain) { Task { await checks.look(); await model.load() } }
                    .disabled(checks.isSending || !isMacInReach)
                if checks.hasChoice {
                    WorkButtons { lookAgain } main: {
                        Button(Copy.Checks.useOwn) { Task { await checks.choose(); await model.load() } }
                            .mainButton(isFilled: !isQuiet)
                            .disabled(checks.isSending || !isMacInReach)
                    }
                } else {
                    WorkButtons {} main: { lookAgain.mainButton(isFilled: false) }
                }
            case .waiting, .running:
                if work?.reason != .checking || !elsewhere.contains(.stop) {
                    WorkButtons {} main: {
                        Button(Copy.Checks.stop) { Task { await checks.stop(); await model.load() } }
                            .mainButton(isFilled: false)
                            .disabled(checks.isSending || !isMacInReach)
                    }
                }
            case .notRun, .old:
                if !elsewhere.contains(.check) {
                    WorkButtons {} main: {
                        Button(Copy.Checks.run) { Task { await checks.run(); await model.load() } }
                            .mainButton(isFilled: !isQuiet)
                            .disabled(checks.isSending || !isMacInReach)
                    }
                }
            case .stopped, .passed, .failed:
                if words.stage == .failed, let fix = work?.steps(on: .checks, besides: elsewhere).first {
                    WorkButtons { again } main: {
                        Button(fix.title) { onStep(fix) }
                            .mainButton(isFilled: !isQuiet)
                            .disabled(running != nil || !isMacInReach)
                    }
                } else {
                    WorkButtons {} main: { again.mainButton(isFilled: false) }
                }
            }
        }
    }
}

/// Streams running check output while `LiveOutput` stays private in `ChecksView.swift`.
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
        .frame(maxWidth: .infinity, minHeight: 120, maxHeight: .infinity)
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

// MARK: - Multi-repo Main proof view

struct MultiRepoMainView: View {
    @Environment(\.isMacInReach) private var isMacInReach
    @StateObject private var changesModel: MultiRepoChangesModel
    @ObservedObject var main: MainWork
    let work: Work
    let sessionTitle: String
    let path: String
    var isOwnCopy = false
    var isQuiet = false
    var elsewhere: Set<Work.Action> = []
    var running: Work.Action?
    let onTakeWork: (Work) -> Void
    let onRefreshChanges: () -> Void
    let onStep: (Work.Step) -> Void

    @State private var showAllQuiet = false
    @State private var activeSheet: MultiRepoSheetKind?

    init(
        changesModel: @autoclosure @escaping () -> MultiRepoChangesModel,
        main: MainWork,
        work: Work,
        sessionTitle: String,
        path: String,
        isOwnCopy: Bool = false,
        isQuiet: Bool = false,
        elsewhere: Set<Work.Action> = [],
        running: Work.Action? = nil,
        onTakeWork: @escaping (Work) -> Void,
        onRefreshChanges: @escaping () -> Void,
        onStep: @escaping (Work.Step) -> Void
    ) {
        _changesModel = StateObject(wrappedValue: changesModel())
        self.main = main
        self.work = work
        self.sessionTitle = sessionTitle
        self.path = path
        self.isOwnCopy = isOwnCopy
        self.isQuiet = isQuiet
        self.elsewhere = elsewhere
        self.running = running
        self.onTakeWork = onTakeWork
        self.onRefreshChanges = onRefreshChanges
        self.onStep = onStep
    }

    var body: some View {
        let words = MainWords(work, piece: main.piece, isOwnCopy: isOwnCopy)
        let allRepos = work.repos ?? []
        let names = MultiRepo.displayNames(for: allRepos)
        let folded = MultiRepo.foldWorkRepos(allRepos, showAll: showAllQuiet)
        let undoPlan = MultiRepoUndoPlan(work: work)
        return WorkPage {
            VStack(alignment: .leading, spacing: 0) {
                WorkHead(title: words.title, note: words.notes.joined(separator: " "), since: words.since)
                if !words.steps.isEmpty {
                    VStack(alignment: .leading, spacing: 0) {
                        if words.since == nil, words.steps.allSatisfy({ $0.mark == nil }) {
                            Text(Copy.Main.stepsAhead)
                                .type(Sized.note)
                                .foregroundStyle(HG.muted)
                                .accessibilityAddTraits(.isHeader)
                                .padding(.bottom, 8)
                        }
                        ForEach(words.steps) { step in
                            WorkLine(mark: step.mark, title: step.title)
                        }
                        Rule()
                    }
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 24)
                }
                if !words.facts.isEmpty {
                    VStack(spacing: 0) {
                        ForEach(words.facts) { fact in
                            HStack(alignment: .firstTextBaseline, spacing: 16) {
                                Text(fact.title).foregroundStyle(HG.muted).fixedSize()
                                Text(fact.value)
                                    .foregroundStyle(HG.ink)
                                    .multilineTextAlignment(.trailing)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .frame(maxWidth: .infinity, alignment: .trailing)
                            }
                            .type(Sized.row)
                            .padding(.vertical, 8)
                            .frame(minHeight: Sized.lineHeight)
                            .overlay(alignment: .top) { Rule() }
                            .accessibilityElement(children: .combine)
                        }
                        Rule()
                    }
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 24)
                }

                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(folded.visible) { repo in
                        let row = MultiRepoMainRowSummary.make(repo: repo, displayName: names[repo.id] ?? repo.name)
                        repoRow(row)
                    }
                    if folded.hasFolded {
                        Button(Copy.Multi.unchangedShowAll(folded.hiddenCount)) {
                            showAllQuiet = true
                        }
                        .buttonStyle(.macQuiet(HG.muted, .macRow, height: 42))
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .overlay(alignment: .top) { Rule() }
                    } else if showAllQuiet && allRepos.count > MultiRepo.cleanOverflowLimit {
                        Button(Copy.Multi.showFewer) {
                            showAllQuiet = false
                        }
                        .buttonStyle(.macQuiet(HG.muted, .macRow, height: 38))
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .overlay(alignment: .top) { Rule() }
                    }
                    Rule()
                }
                .padding(.horizontal, Sized.side)
                .padding(.top, 24)

                if work.main?.state == .lost, let lost = main.piece?.lost, !lost.isEmpty {
                    VStack(alignment: .leading, spacing: 20) {
                        ForEach(lost) { LostLines(lost: $0) }
                    }
                    .padding(.top, 24)
                }
            }
        } foot: {
            VStack(alignment: .leading, spacing: 12) {
                if let banner = changesModel.undoBanner {
                    ProblemLine(text: banner, isProblem: false) { changesModel.undoBanner = nil }
                }
                if let banner = changesModel.pushBanner {
                    ProblemLine(text: banner) { changesModel.pushBanner = nil }
                }
                if let notice = changesModel.pushNotice {
                    ProblemLine(text: notice, isProblem: false) { changesModel.pushNotice = nil }
                }
                if let banner = changesModel.pullRequestBanner {
                    ProblemLine(text: banner) { changesModel.pullRequestBanner = nil }
                }
                if let problem = changesModel.problem ?? main.problem {
                    WorkProblem(text: problem)
                }
                if work.offers(.undoMerge) != nil, let blockReason = undoPlan.eligibility.blockReason {
                    Text(blockReason)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                buttons(undoPlan: undoPlan)
            }
        }
        .task(id: work.main) {
            changesModel.syncWork(work)
            await main.look(work.main, project: path)
            await changesModel.load(sessionTitle: sessionTitle)
        }
        .onChange(of: work.repos) { _, _ in
            changesModel.syncWork(work)
        }
        .sheet(item: $activeSheet) { sheet in
            switch sheet {
            case .merge:
                MultiRepoMergeConfirmSheet(
                    model: changesModel,
                    repos: changesModel.repos,
                    targetBranch: work.main?.branch ?? "main",
                    why: work.why,
                    sessionTitle: sessionTitle,
                    onTakeWork: onTakeWork,
                    onRefreshChanges: onRefreshChanges
                )
            case .push:
                MultiRepoPushConfirmSheet(model: changesModel, onRefreshChanges: onRefreshChanges)
            case .pullRequests:
                MultiRepoPullRequestsConfirmSheet(
                    model: changesModel,
                    sessionTitle: sessionTitle,
                    onRefreshChanges: onRefreshChanges
                )
            case .undoMerge:
                MultiRepoUndoMergeConfirmSheet(
                    model: changesModel,
                    work: work,
                    onTakeWork: onTakeWork,
                    onRefreshChanges: onRefreshChanges
                )
            }
        }
    }

    private func repoRow(_ row: MultiRepoMainRowSummary) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            WorkLine(
                mark: row.mark,
                title: row.title,
                note: row.notes.isEmpty ? nil : row.notes.joined(separator: ". "),
                trailing: row.isPlain ? nil : row.stateText,
                isStrong: true
            )
            if row.isPlain {
                Text(row.stateText)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .padding(.leading, WorkLine.indent)
                    .padding(.bottom, 6)
            }
            if let pr = row.pullRequest {
                Button(Copy.Multi.openPullRequestLink(pr.number)) { Outside.open(pr.url) }
                    .plainButton(HG.accentText)
                    .padding(.leading, WorkLine.indent)
                    .padding(.bottom, 6)
            }
        }
    }

    @ViewBuilder
    private func buttons(undoPlan: MultiRepoUndoPlan) -> some View {
        let steps = work.steps(on: .main, besides: elsewhere)
        let primary = steps.first { [.land, .stop, .fixClash, .fixChecks].contains($0.action) }
        let others = steps.filter { $0 != primary && $0.action != .pushAll && $0.action != .undoMerge }
        let showPush = !changesModel.pushPlan.isEmpty
        let showPRs = !changesModel.prEligibleRepos.isEmpty
        let showUndo = work.offers(.undoMerge) != nil || undoPlan.eligibility.isAllowed

        WorkButtons {
            ForEach(others) { step in
                Button(step.title) { onStep(step) }
            }
            if showPush {
                Button(Copy.Multi.pushAll) { activeSheet = .push }
            }
            if showPRs {
                Button(Copy.Multi.openPullRequests) { activeSheet = .pullRequests }
            }
            if showUndo {
                Button(Copy.Multi.undoMerge) { activeSheet = .undoMerge }
                    .disabled(!undoPlan.eligibility.isAllowed)
            }
        } main: {
            if let primary {
                Button(primary.title) {
                    if primary.action == .land {
                        activeSheet = .merge
                    } else {
                        onStep(primary)
                    }
                }
                .mainButton(isFilled: primary.action != .stop && !primary.isQuiet && !isQuiet)
            }
        }
        .disabled(running != nil || changesModel.isBusy || !isMacInReach)
    }
}

// MARK: - Project Repositories section (Mac only)

struct MultiRepoProjectReposSection: View {
    @StateObject private var model: MultiRepoProjectReposModel
    let isReadOnly: Bool
    let onSaved: () -> Void

    @State private var isExpanded = true

    init(
        model: @autoclosure @escaping () -> MultiRepoProjectReposModel,
        isReadOnly: Bool,
        onSaved: @escaping () -> Void
    ) {
        _model = StateObject(wrappedValue: model())
        self.isReadOnly = isReadOnly
        self.onSaved = onSaved
    }

    var body: some View {
        Group {
            if model.shouldShow, let editor = model.editor {
                sectionBody(editor)
                    .overlay(alignment: .bottom) { Rule() }
                    .disabled(isReadOnly)
            }
        }
        .task { await model.load() }
    }

    private func sectionBody(_ editor: ProjectReposEditorState) -> some View {
        let folded = editor.folded
        let total = editor.rows.count
        return VStack(alignment: .leading, spacing: 10) {
            Button {
                isExpanded.toggle()
            } label: {
                HStack(spacing: 10) {
                    Chevron(direction: isExpanded ? .down : .forward, width: isExpanded ? 9 : 4.5, lineWidth: 1.4)
                        .foregroundStyle(HG.dim)
                        .frame(width: 9)
                    Text(Copy.Multi.repositoriesHeading)
                        .type(.macRowStrong)
                        .foregroundStyle(HG.ink)
                    Text(Copy.Multi.repositories(total))
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                    Spacer(minLength: 0)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.row)

            if isExpanded {
                Text(Copy.Multi.discoveryNote(total))
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)

                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(folded.visible) { row in
                            repoEditorRow(row, displayName: editor.displayNames[row.id] ?? row.name)
                        }
                        if folded.hasFolded {
                            Button(Copy.Multi.showAll(folded.totalCount)) {
                                model.editor?.showAll = true
                            }
                            .buttonStyle(.macQuiet(HG.muted, .macRow, height: 36))
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .overlay(alignment: .top) { Rule() }
                        } else if editor.showAll && total > MultiRepo.discoveryLimit {
                            Button(Copy.Multi.showFewer) {
                                model.editor?.showAll = false
                            }
                            .buttonStyle(.macQuiet(HG.muted, .macRow, height: 36))
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .overlay(alignment: .top) { Rule() }
                        }
                    }
                }
                .frame(maxHeight: 240)

                if let validationError = editor.validationError {
                    WorkProblem(text: validationError)
                } else if let problem = model.problem {
                    ProblemLine(text: problem) { model.problem = nil }
                } else if let saved = model.savedNotice {
                    Text(saved).type(.macNote).foregroundStyle(HG.muted)
                }

                HStack(spacing: 12) {
                    Button(model.isSaving ? Copy.Multi.saving : Copy.Multi.saveRepositories) {
                        Task {
                            if await model.save() { onSaved() }
                        }
                    }
                    .buttonStyle(.macPill(isFilled: false, height: 28))
                    .disabled(model.isSaving || !editor.canSave)
                    Spacer(minLength: 0)
                }
            }
        }
        .padding(.horizontal, 24)
        .padding(.vertical, 12)
        .frame(maxWidth: 720, alignment: .leading)
        .frame(maxWidth: .infinity)
    }

    private func repoEditorRow(_ row: ProjectReposEditorState.Row, displayName: String) -> some View {
        let meta = repoMeta(row)
        return VStack(alignment: .leading, spacing: 6) {
            Toggle(isOn: bindingForRow(row.id, \.included, fallback: row.included)) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(verbatim: displayName)
                        .type(.macRowStrong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    if !meta.isEmpty {
                        Text(meta.joined(separator: ", "))
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .toggleStyle(MacSwitchStyle())
            .accessibilityLabel(Copy.Phrase.includeRepository("\(Copy.Multi.includeSwitch)", "\(displayName)"))

            if row.included {
                VStack(alignment: .leading, spacing: 6) {
                    Toggle(Copy.Multi.readOnlySwitch, isOn: bindingForRow(row.id, \.readOnly, fallback: row.readOnly))
                        .toggleStyle(MacSwitchStyle())
                    if row.isGit && !row.readOnly {
                        HStack(spacing: 10) {
                            Text(Copy.Multi.targetBranch)
                                .type(.macNote)
                                .foregroundStyle(HG.muted)
                            TextField(
                                Copy.Multi.targetBranch,
                                text: bindingForRow(row.id, \.target, fallback: row.target),
                                prompt: Text(verbatim: Copy.Transcript.branchExample).foregroundStyle(HG.dim)
                            )
                            .textFieldStyle(.plain)
                            .type(.macMonoSmall)
                            .foregroundStyle(HG.ink)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .frame(maxWidth: 200)
                            .overlay { RoundedRectangle(cornerRadius: 6).strokeBorder(HG.dim, lineWidth: 1) }
                        }
                    }
                }
                .padding(.leading, 12)
            }
        }
        .padding(.vertical, 8)
        .overlay(alignment: .top) { Rule() }
    }

    private func repoMeta(_ row: ProjectReposEditorState.Row) -> [String] {
        var parts: [String] = []
        if row.relPath != row.name && !row.relPath.isEmpty { parts.append(row.relPath) }
        if row.isPlain {
            parts.append(Copy.Multi.plainKind)
        } else if row.isSubmodule {
            parts.append(Copy.Multi.submoduleKind)
        }
        if row.readOnly {
            parts.append(Copy.Multi.readOnlyKind)
        } else if row.isGit && !row.hasRemote {
            parts.append(Copy.Multi.noRemoteShort)
        }
        return parts
    }

    private func bindingForRow<Value>(
        _ id: String,
        _ keyPath: WritableKeyPath<ProjectReposEditorState.Row, Value>,
        fallback: Value
    ) -> Binding<Value> {
        Binding(
            get: {
                guard let editor = model.editor,
                      let index = editor.rows.firstIndex(where: { $0.id == id }) else {
                    return fallback
                }
                return editor.rows[index][keyPath: keyPath]
            },
            set: { value in
                guard let index = model.editor?.rows.firstIndex(where: { $0.id == id }) else { return }
                model.editor?.rows[index][keyPath: keyPath] = value
                model.savedNotice = nil
            }
        )
    }
}
