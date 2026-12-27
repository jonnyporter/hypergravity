import Foundation
import Testing
@testable import Shared

struct PullRequestWorkTests {
    @Test(arguments: [
        ("completed", "success", "Passed"), ("passed", "neutral", "Passed"), ("passed", "skipped", "Skipped"),
        ("failed", "timed_out", "Failed"), ("failed", "cancelled", "Stopped"), ("pending", "", "Running"), ("pending", "queued", "Waiting"),
    ])
    func everyServiceEndsInOurWords(state: String, conclusion: String, shown: String) {
        let check = PullRequestCheck(name: "unit", state: state, conclusion: conclusion.isEmpty ? nil : conclusion, workflowName: "CI")
        #expect(check.result == shown)
        #expect(check.summary == "CI, \(shown)")
    }

    @Test func decodesDetailListDraftAndIssuesKindly() throws {
        let detail = try Made.decode(PullRequestDetail.self, [
            "request": [
                "number": 214,
                "title": "Add rate limit headers",
                "url": "https://github.com/sam/harbor-api/pull/214",
                "state": "open",
                "is_draft": false,
                "failed": 1,
                "waits_for": "checks",
                "unresolved_comments": 1,
                "head_sha": "sha-head-1",
                "base": "main",
                "host": "github",
            ],
            "checks": [
                ["name": "pytest", "state": "completed", "conclusion": "failure", "url": "https://github.com/sam/harbor-api/actions/1"],
                ["name": "lint", "state": "completed", "conclusion": "success", "url": "http://insecure.example.com"],
                ["name": "unit", "state": "failure", "conclusion": ""],
                ["name": "build", "state": "success", "conclusion": "   "],
                ["state": "missing-name"],
            ],
            "threads": [
                ["id": "th-1", "path": "router.ts", "line": 42, "author": "sam", "body": "Handle missing client IP", "resolved": false, "at": "2026-12-26T01:00:00Z"],
                ["id": "th-2", "author": "lee", "body": "Done", "resolved": true],
            ],
            "reviewers": ["sam", 99],
            "auto_merge": true,
            "watch_auto_fix": true,
            "watch_rounds": 2,
        ])
        #expect(detail.request?.number == 214)
        #expect(detail.request?.safeURL == URL(string: "https://github.com/sam/harbor-api/pull/214")!)
        #expect(detail.request?.statusSummary == "1 check failed, 1 unresolved comment")
        #expect(detail.base == "main")
        #expect(detail.headSHA == "sha-head-1")
        #expect(detail.checks.count == 4)
        #expect(detail.checks[0].isFailed)
        #expect(detail.checks[0].safeURL != nil)
        #expect(detail.checks[1].isPassed)
        #expect(detail.checks[1].safeURL == nil)
        #expect(detail.checks[2].isFailed)
        #expect(!detail.checks[2].isPassed)
        #expect(detail.checks[3].isPassed)
        #expect(!detail.checks[3].isFailed)
        #expect(detail.unresolvedThreads.map(\.id) == ["th-1"])
        #expect(detail.reviewers == ["sam"])
        #expect(detail.autoMerge)
        #expect(detail.watchAutoFix)
        #expect(detail.watchRounds == 2)
        #expect(!detail.watchStopped)

        let draft = try Made.decode(TextDraft.self, ["title": "Add headers", "body": "Details", "source": "local"])
        #expect(draft.title == "Add headers")
        #expect(draft.source == .local)

        let list = try Made.decode(PullRequestListResponse.self, [
            "requests": [
                ["number": 218, "title": "CSV export", "state": "open"],
                ["title": "Missing number"],
            ],
            "page": 0,
            "has_more": true,
        ])
        #expect(list.requests.map(\.number) == [218])
        #expect(list.requests[0].statusSummary == "Ready to merge")
        #expect(list.page == 1)
        #expect(list.hasMore)

        let issues = try Made.decode(IssueListResponse.self, [
            "issues": [
                ["number": 88, "title": "Handle dates before 1970", "state": "open", "labels": ["bug", 12], "url": "https://github.com/sam/harbor-api/issues/88", "body_excerpt": "Parser throws"],
                ["title": "Missing number"],
            ],
            "has_more": false,
        ])
        #expect(issues.issues.map(\.number) == [88])
        #expect(issues.issues[0].labels == ["bug"])
        #expect(issues.issues[0].safeURL != nil)
    }

    @Test func openRequestResponseAcceptsAllShapes() throws {
        let session = try Made.session("s9")
        let encoded = try JSONSerialization.jsonObject(with: JSONEncoder().encode(session)) as! [String: Any]
        #expect(try Made.decode(OpenRequestResponse.self, encoded).sessionID == "s9")
        #expect(try Made.decode(OpenRequestResponse.self, ["session": encoded]).sessionID == "s9")
        #expect(try Made.decode(OpenRequestResponse.self, ["session_id": "s10"]).sessionID == "s10")
        let shadowed = try Made.decode(OpenRequestResponse.self, ["id": "req-1", "session_id": "s10"])
        #expect(shadowed.session == nil)
        #expect(shadowed.sessionID == "s10")
    }

    @Test func actionBodyEncodesOnlySpecifiedFields() throws {
        let body = PullRequestActionBody(headSHA: "abc", threadID: "th-1", body: "Fixed")
        let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(body)) as? [String: Any]
        #expect(json?.count == 3)
        #expect(json?["head_sha"] as? String == "abc")
        #expect(json?["thread_id"] as? String == "th-1")
        #expect(json?["body"] as? String == "Fixed")
    }

    @Test func statusSummaryHandlesUnknownStatesDraftAndCombinedWaitReasons() {
        #expect(PullRequestSummary(number: 1, state: "open", waitsFor: "queue").statusSummary == "Waiting")
        #expect(PullRequestSummary(number: 2, state: "open", waitsFor: "blocked").statusSummary == "Waiting")
        #expect(PullRequestSummary(number: 3, state: "locked").statusSummary == "Waiting")
        #expect(PullRequestSummary(number: 4, state: "open", waitsFor: "").statusSummary == "Ready to merge")
        #expect(PullRequestSummary(number: 5, state: "open", waitsFor: "clash", unresolvedComments: 1).statusSummary == "Has a clash, 1 unresolved comment")
        #expect(PullRequestSummary(number: 6, state: "open", waitsFor: "changes", unresolvedComments: 2).statusSummary == "Changes requested, 2 unresolved comments")
        #expect(PullRequestSummary(number: 7, state: "open", isDraft: true, waitsFor: "review").statusSummary == "Draft")
        #expect(PullRequestSummary(number: 8, state: "open", isDraft: true, waitsFor: "review", unresolvedComments: 1).statusSummary == "Draft, 1 unresolved comment")
        #expect(PullRequestSummary(number: 9, state: "CLOSED").statusSummary == "Closed")
        #expect(PullRequestSummary(number: 10, state: "MERGED").statusSummary == "Merged")
        #expect(PullRequestSummary(number: 11, state: "open", waitsFor: "checks").statusSummary == "Checks running")
        #expect(PullRequestSummary(number: 12, state: "open", waitsFor: "review").statusSummary == "Needs review")
    }

    @Test func checkIDsDistinguishMatchingNamesByURLTimeAndWorkflow() throws {
        let byURL1 = PullRequestCheck(name: "test", state: "completed", conclusion: "failure", url: "https://github.com/sam/x/runs/1")
        let byURL2 = PullRequestCheck(name: "test", state: "completed", conclusion: "failure", url: "https://github.com/sam/x/runs/2")
        #expect(byURL1.id != byURL2.id)

        let byTime1 = PullRequestCheck(name: "test", state: "completed", conclusion: "failure", at: "2026-12-26T01:00:00Z")
        let byTime2 = PullRequestCheck(name: "test", state: "completed", conclusion: "failure", at: "2026-12-26T01:05:00Z")
        #expect(byTime1.id != byTime2.id)

        let byWorkflow1 = try Made.decode(PullRequestCheck.self, [
            "name": "test", "state": "completed", "conclusion": "failure", "workflow_name": "ci",
        ])
        let byWorkflow2 = try Made.decode(PullRequestCheck.self, [
            "name": "test", "state": "completed", "conclusion": "failure", "workflowName": "nightly",
        ])
        #expect(byWorkflow1.workflowName == "ci")
        #expect(byWorkflow2.workflowName == "nightly")
        #expect(byWorkflow1.id != byWorkflow2.id)
        #expect(try JSONDecoder().decode(PullRequestCheck.self, from: JSONEncoder().encode(byWorkflow1)) == byWorkflow1)
    }
}

@MainActor
struct PullRequestModelTests {
    @Test func replyDraftSurvivesFailureAndClearsOnlyOnSuccess() async {
        let initial = PullRequestDetail(
            request: PullRequestSummary(number: 214, title: "Rate limits", url: "https://github.com/sam/x/pull/214", headSHA: "sha-1"),
            threads: [PullRequestThread(id: "th-1", path: "router.ts", line: 42, author: "sam", body: "Handle missing IP")],
            base: "main",
            headSHA: "sha-1"
        )
        let refreshed = PullRequestDetail(
            request: PullRequestSummary(number: 214, title: "Rate limits", url: "https://github.com/sam/x/pull/214", headSHA: "sha-2"),
            threads: initial.threads,
            base: "main",
            headSHA: "sha-2"
        )
        let helper = FakePullRequestHelper()
        await helper.setDetail(initial)

        let work = PullRequestWork(sessionID: "s1", client: helper)
        await work.load()
        work.replyDrafts["th-1"] = "Added guard for missing IP."

        await helper.setActionError(APIError.serverError(statusCode: 409, message: "PR updated."))
        await helper.setDetail(refreshed)
        let failed = await work.postReply(threadID: "th-1")
        #expect(!failed)
        #expect(work.replyDrafts["th-1"] == "Added guard for missing IP.")
        #expect(work.problem == "PR updated.")
        #expect(work.detail?.headSHA == "sha-2")

        let firstCall = await helper.actionCalls.first
        #expect(firstCall?.action == .reply)
        #expect(firstCall?.body.headSHA == "sha-1")
        #expect(firstCall?.body.threadID == "th-1")

        await helper.setActionError(nil)
        await helper.setActionResult(refreshed)
        let ok = await work.postReply(threadID: "th-1")
        #expect(ok)
        #expect(work.replyDrafts["th-1"] == nil)
        #expect(work.problem == nil)
        let secondCall = await helper.actionCalls.last
        #expect(secondCall?.body.headSHA == "sha-2")
    }

    @Test func olderHelper404And405MarkUnsupportedWithoutError() async {
        for code in [404, 405] {
            let helper = FakePullRequestHelper()
            await helper.setFetchError(APIError.serverError(statusCode: code, message: "Not Found"))
            let work = PullRequestWork(sessionID: "s1", client: helper)
            await work.load()
            #expect(work.isUnsupported)
            #expect(work.problem == nil)
        }
    }

    @Test func safeURLRejectsNonHTTPSLinksAcrossModels() {
        #expect(PullRequestSummary(number: 1, url: "http://github.com/a/b/pull/1").safeURL == nil)
        #expect(PullRequestSummary(number: 1, url: "file:///etc/passwd").safeURL == nil)
        #expect(PullRequestSummary(number: 1, url: "javascript:alert(1)").safeURL == nil)
        #expect(PullRequestSummary(number: 1, url: "https://github.com/a/b/pull/1").safeURL != nil)
        #expect(ProjectIssue(number: 88, url: "http://example.com/issues/88").safeURL == nil)
        #expect(ProjectIssue(number: 88, url: "https://github.com/a/b/issues/88").safeURL != nil)
    }

    @Test func watchAndAutoMergeSendHeadSHAAndEnabledFlag() async {
        let initial = PullRequestDetail(
            request: PullRequestSummary(number: 214, headSHA: "sha-9"),
            base: "main",
            headSHA: "sha-9"
        )
        let helper = FakePullRequestHelper()
        await helper.setDetail(initial)
        await helper.setActionResult(initial)
        let work = PullRequestWork(sessionID: "s1", client: helper)
        await work.load()
        #expect(await work.setWatch(true))
        #expect(await work.setAutoMerge(false))
        let calls = await helper.actionCalls
        #expect(calls.map(\.action) == [.watch, .autoMerge])
        #expect(calls.map(\.body.headSHA) == ["sha-9", "sha-9"])
        #expect(calls.map(\.body.enabled) == [true, false])
    }

    @Test func postReplyPreservesDraftEditedWhileInFlight() async {
        let initial = PullRequestDetail(
            request: PullRequestSummary(number: 214, title: "Rate limits", headSHA: "sha-1"),
            threads: [PullRequestThread(id: "th-1", path: "router.ts", line: 42, author: "sam", body: "Handle missing IP")],
            base: "main",
            headSHA: "sha-1"
        )
        let helper = FakePullRequestHelper()
        await helper.setDetail(initial)
        await helper.setActionResult(initial)
        await helper.suspendNextAction()

        let work = PullRequestWork(sessionID: "s1", client: helper)
        await work.load()
        work.replyDrafts["th-1"] = "Fixed IP check"

        let task = Task { await work.postReply(threadID: "th-1") }
        await helper.waitUntilActionStarted()
        work.replyDrafts["th-1"] = "Fixed IP check and added test"
        await helper.resumeAction(with: .success(initial))

        #expect(await task.value)
        #expect(work.replyDrafts["th-1"] == "Fixed IP check and added test")
    }

    @Test func partialActionResponseRefreshesInsteadOfWipingDetail() async {
        let initial = PullRequestDetail(
            request: PullRequestSummary(number: 214, title: "Rate limits", headSHA: "sha-1"),
            checks: [PullRequestCheck(name: "pytest", state: "completed", conclusion: "success")],
            threads: [PullRequestThread(id: "th-1", author: "sam", body: "Note")],
            reviewers: ["sam"],
            base: "main",
            headSHA: "sha-1"
        )
        let refreshed = PullRequestDetail(
            request: PullRequestSummary(number: 214, title: "Rate limits", headSHA: "sha-2"),
            checks: initial.checks,
            threads: initial.threads,
            reviewers: initial.reviewers,
            base: "main",
            headSHA: "sha-2"
        )
        let helper = FakePullRequestHelper()
        await helper.setDetail(initial)
        await helper.setActionResult(PullRequestDetail(base: "main", headSHA: "sha-2"))

        let work = PullRequestWork(sessionID: "s1", client: helper)
        await work.load()
        await helper.setDetail(refreshed)
        #expect(await work.perform(.updateBase, base: "main"))
        #expect(work.detail?.request?.number == 214)
        #expect(work.detail?.checks.count == 1)
        #expect(work.detail?.threads.count == 1)
        #expect(work.detail?.reviewers == ["sam"])
        #expect(work.detail?.headSHA == "sha-2")
        #expect(await helper.fetchCount == 2)
    }

    @Test func staleDraftResponseDoesNotOverwriteNewerDraftOrProblem() async {
        let helper = FakePullRequestHelper()
        await helper.suspendDraft(for: .commit)
        await helper.setDraftResult(TextDraft(title: "PR draft", body: "Body", source: .local), for: .pullRequest)

        let work = PullRequestWork(sessionID: "s1", client: helper)
        let staleTask = Task { await work.draft(kind: .commit) }
        await helper.waitUntilDraftStarted()

        let fresh = await work.draft(kind: .pullRequest)
        #expect(fresh?.title == "PR draft")
        #expect(work.textDraft?.title == "PR draft")

        await helper.resumeDraft(with: .failure(APIError.serverError(statusCode: 500, message: "Old error")))
        #expect(await staleTask.value == nil)
        #expect(work.textDraft?.title == "PR draft")
        #expect(work.problem == nil)
    }

    @Test func headBoundActionsRefuseLocallyWithoutHeadSHA() async {
        let helper = FakePullRequestHelper()
        await helper.setActionResult(PullRequestDetail(request: PullRequestSummary(number: 214, headSHA: "sha-1"), headSHA: "sha-1"))
        let work = PullRequestWork(sessionID: "s1", client: helper)

        let headBound: [PullRequestAction] = [.merge, .squash, .ready, .close, .reopen, .autoMerge, .updateBase]
        for action in headBound {
            #expect(!(await work.perform(action)))
            #expect(work.problem == Copy.Row.changedMeanwhile)
        }
        #expect(await helper.actionCalls.isEmpty)

        // Blank explicit headSHA does not fall back to detail.headSHA.
        await helper.setDetail(PullRequestDetail(request: PullRequestSummary(number: 214, headSHA: "sha-1"), headSHA: "sha-1"))
        await work.load()
        #expect(!(await work.perform(.merge, headSHA: "   ")))
        #expect(work.problem == Copy.Row.changedMeanwhile)
        #expect(await helper.actionCalls.isEmpty)

        // Local watch toggle does not require headSHA.
        let noHead = PullRequestWork(sessionID: "s2", client: helper)
        #expect(await noHead.setWatch(true))
        #expect(await helper.actionCalls.map(\.action) == [.watch])
    }

    @Test func actionDuringInitialLoadClearsIsLoading() async {
        let updated = PullRequestDetail(
            request: PullRequestSummary(number: 214, title: "Rate limits", headSHA: "sha-2"),
            base: "main",
            headSHA: "sha-2"
        )
        let helper = FakePullRequestHelper()
        await helper.suspendNextFetch()
        await helper.setActionResult(updated)

        let work = PullRequestWork(sessionID: "s1", client: helper)
        let loadTask = Task { await work.load() }
        await helper.waitUntilFetchStarted()
        #expect(work.isLoading)

        #expect(await work.perform(.merge, headSHA: "sha-1"))
        #expect(!work.isLoading)
        #expect(work.detail?.headSHA == "sha-2")

        await helper.resumeFetch(with: .failure(APIError.serverError(statusCode: 500, message: "Late error")))
        await loadTask.value
        #expect(!work.isLoading)
        #expect(work.detail?.headSHA == "sha-2")

        // Non-409 action failure during initial load also clears isLoading once fetch settles.
        let helper2 = FakePullRequestHelper()
        await helper2.suspendNextFetch()
        await helper2.setActionError(APIError.serverError(statusCode: 500, message: "Failed"))
        let work2 = PullRequestWork(sessionID: "s2", client: helper2)
        let loadTask2 = Task { await work2.load() }
        await helper2.waitUntilFetchStarted()
        #expect(work2.isLoading)

        #expect(!(await work2.perform(.merge, headSHA: "sha-1")))
        await helper2.resumeFetch(with: .success(updated))
        await loadTask2.value
        #expect(!work2.isLoading)
    }
}

private actor FakePullRequestHelper: PullRequestHelper {
    struct ActionCall: Equatable, Sendable {
        let action: PullRequestAction
        let body: PullRequestActionBody
    }

    private var detail = PullRequestDetail()
    private var fetchError: Error?
    private var actionError: Error?
    private var actionResult = PullRequestDetail()
    private(set) var actionCalls: [ActionCall] = []
    private(set) var fetchCount = 0

    private var shouldSuspendFetch = false
    private var fetchDidStart = false
    private var fetchStartedWaiter: CheckedContinuation<Void, Never>?
    private var fetchContinuation: CheckedContinuation<PullRequestDetail, Error>?

    private var shouldSuspendAction = false
    private var actionDidStart = false
    private var actionStartedWaiter: CheckedContinuation<Void, Never>?
    private var actionContinuation: CheckedContinuation<PullRequestDetail, Error>?

    private var suspendedDraftKind: TextDraft.Kind?
    private var draftResults: [TextDraft.Kind: TextDraft] = [:]
    private var draftDidStart = false
    private var draftStartedWaiter: CheckedContinuation<Void, Never>?
    private var draftContinuation: CheckedContinuation<TextDraft, Error>?

    func setDetail(_ detail: PullRequestDetail) { self.detail = detail }
    func setFetchError(_ error: Error?) { fetchError = error }
    func setActionError(_ error: Error?) { actionError = error }
    func setActionResult(_ result: PullRequestDetail) { actionResult = result }
    func setDraftResult(_ draft: TextDraft, for kind: TextDraft.Kind) { draftResults[kind] = draft }

    func suspendNextFetch() {
        shouldSuspendFetch = true
        fetchDidStart = false
    }

    func waitUntilFetchStarted() async {
        if fetchDidStart { return }
        await withCheckedContinuation { fetchStartedWaiter = $0 }
    }

    func resumeFetch(with result: Result<PullRequestDetail, Error>) {
        let cont = fetchContinuation
        fetchContinuation = nil
        cont?.resume(with: result)
    }

    func suspendNextAction() {
        shouldSuspendAction = true
        actionDidStart = false
    }

    func waitUntilActionStarted() async {
        if actionDidStart { return }
        await withCheckedContinuation { actionStartedWaiter = $0 }
    }

    func resumeAction(with result: Result<PullRequestDetail, Error>) {
        let cont = actionContinuation
        actionContinuation = nil
        cont?.resume(with: result)
    }

    func suspendDraft(for kind: TextDraft.Kind) {
        suspendedDraftKind = kind
        draftDidStart = false
    }

    func waitUntilDraftStarted() async {
        if draftDidStart { return }
        await withCheckedContinuation { draftStartedWaiter = $0 }
    }

    func resumeDraft(with result: Result<TextDraft, Error>) {
        let cont = draftContinuation
        draftContinuation = nil
        cont?.resume(with: result)
    }

    func draftGitText(sessionID: String, kind: TextDraft.Kind) async throws -> TextDraft {
        if suspendedDraftKind == kind {
            suspendedDraftKind = nil
            draftDidStart = true
            let waiter = draftStartedWaiter
            draftStartedWaiter = nil
            waiter?.resume()
            return try await withCheckedThrowingContinuation { draftContinuation = $0 }
        }
        return draftResults[kind] ?? TextDraft(title: "Draft", body: "", source: .local)
    }

    func fetchPullRequest(sessionID: String) async throws -> PullRequestDetail {
        fetchCount += 1
        if shouldSuspendFetch {
            shouldSuspendFetch = false
            fetchDidStart = true
            let waiter = fetchStartedWaiter
            fetchStartedWaiter = nil
            waiter?.resume()
            return try await withCheckedThrowingContinuation { fetchContinuation = $0 }
        }
        if let fetchError { throw fetchError }
        return detail
    }

    func performPullRequestAction(sessionID: String, action: PullRequestAction, body: PullRequestActionBody) async throws -> PullRequestDetail {
        actionCalls.append(ActionCall(action: action, body: body))
        if shouldSuspendAction {
            shouldSuspendAction = false
            actionDidStart = true
            let waiter = actionStartedWaiter
            actionStartedWaiter = nil
            waiter?.resume()
            return try await withCheckedThrowingContinuation { actionContinuation = $0 }
        }
        if let actionError { throw actionError }
        return actionResult
    }

    func fetchProjectRequests(path: String, view: RequestView, page: Int) async throws -> PullRequestListResponse {
        PullRequestListResponse()
    }

    func openPullRequestSession(path: String, number: Int, ownCopy: Bool) async throws -> OpenRequestResponse {
        OpenRequestResponse(sessionID: "s-pr")
    }

    func fetchProjectIssues(path: String, query: String, state: String, page: Int) async throws -> IssueListResponse {
        IssueListResponse()
    }

    func createProjectIssue(_ draft: IssueDraft) async throws -> ProjectIssue {
        ProjectIssue(number: 1, title: draft.title)
    }

    func updateProjectIssue(number: Int, _ change: IssueChange) async throws -> ProjectIssue {
        ProjectIssue(number: number, state: change.state ?? "open")
    }
}
