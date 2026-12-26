import Foundation
import XCTest

private actor FakeTrackersSettingsClient: MovingInHelper, TrackerBindingReading {
    struct RecordedTokenSave: Equatable, Sendable {
        let id: String
        let token: String?
        let account: String?
        let url: String?
        let clear: Bool?
    }

    struct RecordedBindingUpdate: Equatable, Sendable {
        let path: String
        let update: TrackerBindingUpdate
    }

    struct RecordedLinkPR: Equatable, Sendable {
        let issueNumber: String
        let request: LinkPullRequestRequest
    }

    var hosts: [TrackerAdapter] = []
    var hostsError: Error?
    var signInResponse: TrackerSignInResponse?
    var signInError: Error?
    var cancelResponse: TrackerAdapter?
    var tokenResponse = TrackerTokenResponse(hasToken: true, account: "sam", signedIn: true)
    var tokenError: Error?
    var binding = TrackerBinding()
    var bindingError: Error?
    var updateBindingResponse: TrackerBinding?
    var updateBindingError: Error?
    var issuesResponse = TrackerIssueListResponse()
    var issuesError: Error?
    var linkPRResponse = LinkPullRequestResponse(linked: true, url: "https://github.com/org/repo/pull/42", issue: "LIN-42", tracker: "linear")
    var linkPRError: Error?

    private(set) var hostsFetchCount = 0
    private(set) var signInCalls: [String] = []
    private(set) var cancelCalls: [String] = []
    private(set) var tokenCalls: [RecordedTokenSave] = []
    private(set) var bindingFetchPaths: [String] = []
    private(set) var bindingUpdates: [RecordedBindingUpdate] = []
    private(set) var issuesTrackers: [String?] = []
    private(set) var issuesQueries: [String] = []
    private(set) var linkPRCalls: [RecordedLinkPR] = []

    private var holdsNextHosts = false
    private var hostsGate: CheckedContinuation<Void, Never>?
    private var hostsEntered: CheckedContinuation<Void, Never>?
    private var holdsNextToken = false
    private var tokenGate: CheckedContinuation<Void, Never>?
    private var tokenEntered: CheckedContinuation<Void, Never>?
    private var holdsNextBindingUpdate = false
    private var bindingUpdateGate: CheckedContinuation<Void, Never>?
    private var bindingUpdateEntered: CheckedContinuation<Void, Never>?
    private var holdsNextLinkPR = false
    private var linkPRGate: CheckedContinuation<Void, Never>?
    private var linkPREntered: CheckedContinuation<Void, Never>?

    func holdNextHosts() { holdsNextHosts = true }
    func waitUntilHostsEntered() async {
        if hostsGate != nil { return }
        await withCheckedContinuation { hostsEntered = $0 }
    }
    func releaseHosts() {
        hostsGate?.resume()
        hostsGate = nil
    }

    func holdNextToken() { holdsNextToken = true }
    func waitUntilTokenEntered() async {
        if tokenGate != nil { return }
        await withCheckedContinuation { tokenEntered = $0 }
    }
    func releaseToken() {
        tokenGate?.resume()
        tokenGate = nil
    }

    func holdNextBindingUpdate() { holdsNextBindingUpdate = true }
    func waitUntilBindingUpdateEntered() async {
        if bindingUpdateGate != nil { return }
        await withCheckedContinuation { bindingUpdateEntered = $0 }
    }
    func releaseBindingUpdate() {
        bindingUpdateGate?.resume()
        bindingUpdateGate = nil
    }

    func holdNextLinkPR() { holdsNextLinkPR = true }
    func waitUntilLinkPREntered() async {
        if linkPRGate != nil { return }
        await withCheckedContinuation { linkPREntered = $0 }
    }
    func releaseLinkPR() {
        linkPRGate?.resume()
        linkPRGate = nil
    }

    func setHosts(_ value: [TrackerAdapter]) { hosts = value }
    func setHostsError(_ error: Error?) { hostsError = error }
    func setSignInResponse(_ value: TrackerSignInResponse?) { signInResponse = value }
    func setSignInError(_ error: Error?) { signInError = error }
    func setCancelResponse(_ value: TrackerAdapter?) { cancelResponse = value }
    func setTokenResponse(_ value: TrackerTokenResponse) { tokenResponse = value }
    func setTokenError(_ error: Error?) { tokenError = error }
    func setBinding(_ value: TrackerBinding) { binding = value }
    func setBindingError(_ error: Error?) { bindingError = error }
    func setUpdateBindingResponse(_ value: TrackerBinding?) { updateBindingResponse = value }
    func setUpdateBindingError(_ error: Error?) { updateBindingError = error }
    func setIssuesResponse(_ value: TrackerIssueListResponse) { issuesResponse = value }
    func setIssuesError(_ error: Error?) { issuesError = error }
    func setLinkPRResponse(_ value: LinkPullRequestResponse) { linkPRResponse = value }
    func setLinkPRError(_ error: Error?) { linkPRError = error }

    func fetchHosts() async throws -> HostsSnapshot {
        hostsFetchCount += 1
        if holdsNextHosts {
            holdsNextHosts = false
            await withCheckedContinuation { continuation in
                hostsGate = continuation
                hostsEntered?.resume()
                hostsEntered = nil
            }
        }
        if let hostsError { throw hostsError }
        return HostsSnapshot(hosts: hosts)
    }

    func signInHost(id: String) async throws -> TrackerSignInResponse {
        signInCalls.append(id)
        if let signInError { throw signInError }
        if let signInResponse { return signInResponse }
        return TrackerSignInResponse(signIn: AgentInfo.SignIn(state: "waiting", on: "mac", link: "https://linear.app/auth"))
    }

    func cancelHostSignIn(id: String) async throws -> TrackerAdapter {
        cancelCalls.append(id)
        if let cancelResponse { return cancelResponse }
        return TrackerAdapter(id: id, authKind: .oauth, authState: .signedOut, signedIn: false)
    }

    func saveHostToken(id: String, _ request: TrackerTokenRequest) async throws -> TrackerTokenResponse {
        tokenCalls.append(RecordedTokenSave(
            id: id,
            token: request.token,
            account: request.account,
            url: request.url,
            clear: request.clear
        ))
        if holdsNextToken {
            holdsNextToken = false
            await withCheckedContinuation { continuation in
                tokenGate = continuation
                tokenEntered?.resume()
                tokenEntered = nil
            }
        }
        if let tokenError { throw tokenError }
        return tokenResponse
    }

    func fetchTrackerBinding(path: String) async throws -> TrackerBinding {
        bindingFetchPaths.append(path)
        if let bindingError { throw bindingError }
        return binding
    }

    func updateTrackerBinding(_ update: TrackerBindingUpdate, path: String) async throws -> TrackerBinding {
        bindingUpdates.append(RecordedBindingUpdate(path: path, update: update))
        if holdsNextBindingUpdate {
            holdsNextBindingUpdate = false
            await withCheckedContinuation { continuation in
                bindingUpdateGate = continuation
                bindingUpdateEntered?.resume()
                bindingUpdateEntered = nil
            }
        }
        if let updateBindingError { throw updateBindingError }
        return updateBindingResponse ?? binding
    }

    func fetchTrackerIssues(path: String, tracker: String?, query: String, state: String, page: Int) async throws -> TrackerIssueListResponse {
        issuesTrackers.append(tracker)
        issuesQueries.append(query)
        if let issuesError { throw issuesError }
        return issuesResponse
    }

    func linkPullRequest(issueNumber: String, _ request: LinkPullRequestRequest) async throws -> LinkPullRequestResponse {
        linkPRCalls.append(RecordedLinkPR(issueNumber: issueNumber, request: request))
        if holdsNextLinkPR {
            holdsNextLinkPR = false
            await withCheckedContinuation { continuation in
                linkPRGate = continuation
                linkPREntered?.resume()
                linkPREntered = nil
            }
        }
        if let linkPRError { throw linkPRError }
        return linkPRResponse
    }

    // Unused MovingInHelper methods.
    func fetchImports(query: String, source: ImportSource?, offset: Int, limit: Int) async throws -> ImportsSnapshot { ImportsSnapshot() }
    func scanImports() async throws -> ImportsSnapshot { ImportsSnapshot() }
    func continueImport(id: String) async throws -> ImportContinueResponse { ImportContinueResponse() }
    func clearImportIndex() async throws -> ImportClearResponse { ImportClearResponse() }
    func createTrackerIssue(_ draft: TrackerIssueDraft) async throws -> TrackerIssue { TrackerIssue(key: "1", title: draft.title) }
    func updateTrackerIssue(number: String, _ change: TrackerIssueChange) async throws -> TrackerIssue { TrackerIssue(key: number) }
}

@MainActor
final class SettingsMovingInTests: XCTestCase {
    func testSettingsPageIncludesTrackersWithoutLanguage() {
        XCTAssertTrue(SettingsPage.allCases.contains(.trackers))
        XCTAssertEqual(SettingsPage.trackers.title, Copy.MovingIn.trackersTitle)
        XCTAssertFalse(SettingsPage.allCases.map(\.rawValue).contains("language"))
    }

    func testLoadHostsGroupsAdaptersAndHandlesOlderHelper() async {
        let client = FakeTrackersSettingsClient()
        let model = TrackersSettingsModel(client: client)

        await client.setHostsError(APIError.serverError(statusCode: 404, message: "Not Found"))
        await model.loadHosts()
        XCTAssertTrue(model.hostsUnsupported)
        XCTAssertNil(model.hostsProblem)
        XCTAssertTrue(model.adapters.isEmpty)

        await client.setHostsError(nil)
        await client.setHosts([
            TrackerAdapter(id: "jira", name: "Jira", priority: 4, supportsIssues: true, supportsPullRequests: false, authKind: .token, authState: .signedOut),
            TrackerAdapter(id: "gitlab", name: "GitLab", priority: 2, supportsIssues: true, supportsPullRequests: true, authKind: .cli, authState: .signedIn, signedIn: true, account: "sam", cli: "glab"),
            TrackerAdapter(id: "linear", name: "Linear", priority: 3, supportsIssues: true, supportsPullRequests: false, authKind: .oauth, authState: .error, detail: "Sign in again."),
        ])
        await model.loadHosts()
        XCTAssertFalse(model.hostsUnsupported)
        XCTAssertTrue(model.hasLoadedHosts)
        XCTAssertEqual(model.groups.map(\.kind), [.connected, .available])
        XCTAssertEqual(model.groups[0].adapters.map(\.id), ["gitlab"])
        XCTAssertEqual(model.groups[1].adapters.map(\.id), ["linear", "jira"])

        // Silent refresh failure preserves previously loaded adapters.
        await client.setHostsError(APIError.networkError("Offline"))
        await model.loadHosts(silent: true)
        XCTAssertEqual(model.adapters.count, 3)
        XCTAssertNil(model.hostsProblem)
    }

    func testSignInAndCancelSupportOAuthWaitingFailureAndOlderHelper() async {
        let client = FakeTrackersSettingsClient()
        let model = TrackersSettingsModel(client: client)
        await client.setHosts([
            TrackerAdapter(id: "linear", name: "Linear", priority: 3, supportsIssues: true, authKind: .oauth, authState: .signedOut),
        ])
        await model.loadHosts()

        await client.setSignInResponse(TrackerSignInResponse(
            signIn: AgentInfo.SignIn(state: "waiting", on: "mac", link: "https://linear.app/auth", code: "AB-12", line: "Finish in browser.")
        ))
        await model.signIn(adapterID: "linear")
        XCTAssertEqual(model.adapter(id: "linear")?.authState, .waiting)
        XCTAssertEqual(model.adapter(id: "linear")?.signIn?.code, "AB-12")
        XCTAssertTrue(model.hasWaitingSignIn)

        await client.setSignInResponse(TrackerSignInResponse(
            signIn: AgentInfo.SignIn(state: "failed", line: "Sign-in timed out.")
        ))
        await model.signIn(adapterID: "linear")
        XCTAssertEqual(model.adapter(id: "linear")?.authState, .error)
        XCTAssertEqual(model.adapterProblems["linear"], "Sign-in timed out.")
        XCTAssertFalse(model.hasWaitingSignIn)

        await client.setCancelResponse(TrackerAdapter(id: "linear", name: "Linear", authKind: .oauth, authState: .signedOut, signedIn: false))
        await model.cancelSignIn(adapterID: "linear")
        XCTAssertEqual(model.adapter(id: "linear")?.authState, .signedOut)
        XCTAssertNil(model.adapterProblems["linear"])
        XCTAssertNil(model.adapter(id: "linear")?.signIn)

        await client.setSignInError(APIError.serverError(statusCode: 404, message: "Not Found"))
        await model.signIn(adapterID: "linear")
        XCTAssertTrue(model.hostsUnsupported)
    }

    func testTokenDraftValidationRedactionOriginWarningSaveAndRemove() async {
        let client = FakeTrackersSettingsClient()
        let model = TrackersSettingsModel(client: client)
        let jira = TrackerAdapter(
            id: "jira",
            name: "Jira",
            priority: 4,
            supportsIssues: true,
            authKind: .token,
            authState: .signedIn,
            signedIn: true,
            account: "old-user",
            hasToken: true,
            url: "https://jira.example.com/rest"
        )
        await client.setHosts([jira])
        await model.loadHosts()

        let draft = TrackerTokenDraft(token: "secret-key-999", account: "sam", url: "https://user:pw@jira.example.com?k=1")
        XCTAssertFalse(String(describing: draft).contains("secret-key-999"))
        XCTAssertFalse(String(reflecting: draft).contains("secret-key-999"))
        XCTAssertFalse(String(describing: draft).contains("pw"))
        XCTAssertFalse(String(describing: draft).contains("k=1"))

        // Origin warning fires only on valid host/scheme/port changes with existing credentials.
        XCTAssertFalse(TrackerTokenDraft.showsOriginWarning(for: jira, url: ""))
        XCTAssertFalse(TrackerTokenDraft.showsOriginWarning(for: jira, url: "https://jira.example.com/api"))
        XCTAssertFalse(TrackerTokenDraft.showsOriginWarning(for: jira, url: "jira.example.com"))
        XCTAssertFalse(TrackerTokenDraft.showsOriginWarning(for: jira, url: "not a url"))
        XCTAssertTrue(TrackerTokenDraft.showsOriginWarning(for: jira, url: "https://other.example.com"))

        // Blank key and unsafe URLs (including loopback HTTP and schemeless hosts) fail locally.
        let emptyErr = await model.saveToken(adapterID: "jira", token: "   ", account: "sam", url: "")
        XCTAssertEqual(emptyErr, TrackerValidationError.emptyKey.message)
        let httpErr = await model.saveToken(adapterID: "jira", token: "secret-key-999", account: "sam", url: "http://jira.example.com")
        XCTAssertEqual(httpErr, TrackerValidationError.invalidURL.message)
        let loopbackErr = await model.saveToken(adapterID: "jira", token: "secret-key-999", account: "sam", url: "http://127.0.0.1:8080")
        XCTAssertEqual(loopbackErr, TrackerValidationError.invalidURL.message)
        let localhostErr = await model.saveToken(adapterID: "jira", token: "secret-key-999", account: "sam", url: "http://localhost:3000")
        XCTAssertEqual(localhostErr, TrackerValidationError.invalidURL.message)
        let schemelessErr = await model.saveToken(adapterID: "jira", token: "secret-key-999", account: "sam", url: "foo")
        XCTAssertEqual(schemelessErr, TrackerValidationError.invalidURL.message)
        let credErr = await model.saveToken(adapterID: "jira", token: "secret-key-999", account: "sam", url: "https://u:p@jira.example.com")
        XCTAssertEqual(credErr, TrackerValidationError.invalidURL.message)
        let callsBeforeValid = await client.tokenCalls.count
        XCTAssertEqual(callsBeforeValid, 0)

        // Valid save sends trimmed key and sanitized URL, updates adapter without keeping secret.
        await client.setTokenResponse(TrackerTokenResponse(hasToken: true, account: "sam", signedIn: true))
        let saveErr = await model.saveToken(adapterID: "jira", token: "  secret-key-999  ", account: "sam", url: "https://other.example.com/")
        XCTAssertNil(saveErr)
        let recorded = await client.tokenCalls
        XCTAssertEqual(recorded.count, 1)
        XCTAssertEqual(recorded[0].token, "secret-key-999")
        XCTAssertEqual(recorded[0].url, "https://other.example.com")
        XCTAssertEqual(model.adapter(id: "jira")?.url, "https://other.example.com")
        XCTAssertEqual(model.adapter(id: "jira")?.account, "sam")
        XCTAssertTrue(model.adapter(id: "jira")?.hasToken == true)
        XCTAssertNil(model.adapterProblems["jira"])

        // Failed save surfaces scrubbed error and preserves existing state.
        await client.setTokenError(APIError.serverError(statusCode: 500, message: "Keychain locked."))
        let failedErr = await model.saveToken(adapterID: "jira", token: "new-key", account: "sam", url: "")
        XCTAssertEqual(failedErr, "Keychain locked.")
        XCTAssertEqual(model.adapterProblems["jira"], "Keychain locked.")
        XCTAssertEqual(model.adapter(id: "jira")?.account, "sam")
        XCTAssertEqual(model.adapter(id: "jira")?.url, "https://other.example.com")
        XCTAssertEqual(model.adapter(id: "jira")?.hasToken, true)
        XCTAssertEqual(model.adapter(id: "jira")?.authState, .signedIn)

        // Remove clears token exclusively without sending a token string.
        await client.setTokenError(nil)
        await client.setTokenResponse(TrackerTokenResponse(hasToken: false, account: nil, signedIn: false))
        await model.removeToken(adapterID: "jira")
        let allCalls = await client.tokenCalls
        XCTAssertEqual(allCalls.last?.clear, true)
        XCTAssertNil(allCalls.last?.token)
        XCTAssertEqual(model.adapter(id: "jira")?.hasToken, false)
        XCTAssertEqual(model.adapter(id: "jira")?.authState, .signedOut)
    }

    func testProjectBindingDiffClearOriginRefreshAndOlderHelper() async {
        let client = FakeTrackersSettingsClient()
        let model = TrackersSettingsModel(client: client)
        let projects = [
            ProjectRow(path: "/work/harbor", name: "harbor"),
            ProjectRow(path: "/work/notes", name: "notes"),
        ]
        await client.setHosts([
            TrackerAdapter(id: "linear", name: "Linear", priority: 3, supportsIssues: true, authKind: .oauth, authState: .signedIn, signedIn: true),
            TrackerAdapter(id: "jira", name: "Jira", priority: 4, supportsIssues: true, authKind: .token, authState: .signedIn, signedIn: true, hasToken: true, url: "https://jira.example.com"),
        ])
        await model.loadHosts()

        await client.setBinding(TrackerBinding(
            hostKind: "github",
            hostAccount: "sam",
            hostURL: "https://github.com/org/harbor",
            trackerKind: "jira",
            trackerProject: "PAY",
            trackerURL: "https://jira.example.com/team",
            trackerAccount: "sam@example.com"
        ))
        await model.syncProjects(projects)
        XCTAssertEqual(model.selectedProjectPath, "/work/harbor")
        XCTAssertEqual(model.binding?.hostKind, "github")
        XCTAssertEqual(model.binding?.trackerKind, "jira")
        XCTAssertFalse(model.bindingHasChanges)

        // Saving with no edits sends no PATCH.
        let noopSaved = await model.saveBinding()
        XCTAssertTrue(noopSaved)
        let noopUpdates = await client.bindingUpdates.count
        XCTAssertEqual(noopUpdates, 0)

        // Editing only trackerProject sends only tracker_project and preserves host_*.
        model.bindingDraft.trackerProject = "PAY2"
        XCTAssertTrue(model.bindingHasChanges)
        await client.setUpdateBindingResponse(TrackerBinding(
            hostKind: "github",
            hostAccount: "sam",
            hostURL: "https://github.com/org/harbor",
            trackerKind: "jira",
            trackerProject: "PAY2",
            trackerURL: "https://jira.example.com/team",
            trackerAccount: "sam@example.com"
        ))
        let projectSaved = await model.saveBinding()
        XCTAssertTrue(projectSaved)
        let firstUpdate = await client.bindingUpdates.last?.update
        XCTAssertEqual(firstUpdate, TrackerBindingUpdate(trackerProject: "PAY2"))

        // Origin change shows warning and refreshes hosts after saving.
        let fetchesBeforeOrigin = await client.hostsFetchCount
        model.bindingDraft.trackerURL = "https://other.example.com"
        XCTAssertTrue(model.bindingShowsOriginWarning)
        await client.setUpdateBindingResponse(TrackerBinding(
            hostKind: "github",
            trackerKind: "jira",
            trackerProject: "PAY2",
            trackerURL: "https://other.example.com",
            trackerAccount: "sam@example.com"
        ))
        let originSaved = await model.saveBinding()
        XCTAssertTrue(originSaved)
        let fetchesAfterOrigin = await client.hostsFetchCount
        XCTAssertEqual(fetchesAfterOrigin, fetchesBeforeOrigin + 1)

        // Clearing fields encodes explicit null clears.
        model.bindingDraft.trackerKind = nil
        model.bindingDraft.trackerProject = ""
        await client.setUpdateBindingResponse(TrackerBinding(
            hostKind: "github",
            trackerKind: nil,
            trackerProject: nil,
            trackerURL: "https://other.example.com",
            trackerAccount: "sam@example.com"
        ))
        let clearedSaved = await model.saveBinding()
        XCTAssertTrue(clearedSaved)
        let clearUpdate = await client.bindingUpdates.last?.update
        XCTAssertEqual(clearUpdate, TrackerBindingUpdate(clearTrackerKind: true, clearTrackerProject: true))

        // Older helper silently dropping tracker_kind surfaces update notice instead of claiming success.
        model.bindingDraft.trackerKind = "linear"
        await client.setUpdateBindingResponse(TrackerBinding(hostKind: "github"))
        let ignoredSaved = await model.saveBinding()
        XCTAssertFalse(ignoredSaved)
        XCTAssertEqual(model.bindingProblem, Copy.MovingIn.trackersUpdateMac)

        // Switching to a project where GET /api/project returns route-missing 404 flags unsupported.
        await client.setBindingError(APIError.serverError(statusCode: 404, message: "Not Found"))
        await model.selectProject("/work/notes")
        XCTAssertTrue(model.bindingUnsupported)
        XCTAssertNil(model.bindingProblem)

        // Folder-missing 404 detail keeps bindingUnsupported false and surfaces the message.
        await client.setBindingError(APIError.serverError(statusCode: 404, message: "No such folder"))
        await model.loadBinding()
        XCTAssertFalse(model.bindingUnsupported)
        XCTAssertEqual(model.bindingProblem, "No such folder")
    }

    func testIssuesTrackerSelectorIgnoredTrackerAndExplicitPRLinkBack() async {
        let client = FakeTrackersSettingsClient()
        let model = TrackersSettingsModel(client: client)
        await client.setBinding(TrackerBinding(hostKind: "github", trackerKind: "linear", trackerProject: "LIN"))
        await model.selectProject("/work/harbor")

        // When helper omits `tracker` despite requesting one, refuse to mix Git host issues.
        await client.setIssuesResponse(TrackerIssueListResponse(
            issues: [TrackerIssue(key: "1", number: 1, title: "Wrong host issue")],
            tracker: nil
        ))
        await model.loadIssues()
        XCTAssertTrue(model.issuesTrackerIgnored)
        XCTAssertTrue(model.issues.isEmpty)
        XCTAssertEqual(model.issuesProblem, Copy.MovingIn.trackersUpdateMac)

        let tracked = await client.issuesTrackers
        XCTAssertEqual(tracked, ["linear"])

        // Valid tracker response loads string-keyed tainted issue.
        await client.setIssuesResponse(TrackerIssueListResponse(
            issues: [TrackerIssue(key: "LIN-42", title: "Fix retry loop", tracker: "linear", tainted: true)],
            page: 1,
            hasMore: false,
            tracker: "linear",
            issuesEnabled: true
        ))
        await model.loadIssues()
        XCTAssertFalse(model.issuesTrackerIgnored)
        XCTAssertEqual(model.issues.count, 1)
        XCTAssertEqual(model.issues[0].key, "LIN-42")
        XCTAssertTrue(model.issues[0].tainted)

        // Validation blocks bad issue keys and non-HTTPS or credentialed PR URLs before sending.
        let badKey = await model.linkPullRequest(issueKey: "../bad", prURL: "https://github.com/org/repo/pull/42")
        XCTAssertEqual(badKey, TrackerValidationError.invalidIssueKey.message)
        let httpPR = await model.linkPullRequest(issueKey: "LIN-42", prURL: "http://github.com/org/repo/pull/42")
        XCTAssertEqual(httpPR, TrackerValidationError.invalidPRURL.message)
        let credPR = await model.linkPullRequest(issueKey: "LIN-42", prURL: "https://u:p@github.com/org/repo/pull/42")
        XCTAssertEqual(credPR, TrackerValidationError.invalidPRURL.message)
        let linkCallsBefore = await client.linkPRCalls.count
        XCTAssertEqual(linkCallsBefore, 0)

        // Explicit valid PR link strips query/fragment and updates row only when linked == true.
        await client.setLinkPRResponse(LinkPullRequestResponse(linked: false, issue: "LIN-42", tracker: "linear"))
        let unlinkedErr = await model.linkPullRequest(issueKey: "LIN-42", prURL: "https://github.com/org/repo/pull/42?diff=split#top")
        XCTAssertNotNil(unlinkedErr)
        XCTAssertNil(model.issues[0].linkedPRURL)

        await client.setLinkPRResponse(LinkPullRequestResponse(
            linked: true,
            url: "https://github.com/org/repo/pull/42",
            issue: "LIN-42",
            tracker: "linear"
        ))
        let linkedErr = await model.linkPullRequest(issueKey: "LIN-42", prURL: "https://github.com/org/repo/pull/42?diff=split#top")
        XCTAssertNil(linkedErr)
        XCTAssertEqual(model.issues[0].linkedPRURL, "https://github.com/org/repo/pull/42")
        let lastLink = await client.linkPRCalls.last
        XCTAssertEqual(lastLink?.issueNumber, "LIN-42")
        XCTAssertEqual(lastLink?.request.prURL, "https://github.com/org/repo/pull/42")
        XCTAssertEqual(lastLink?.request.tracker, "linear")

        // Route-missing 404 flags linkPRUnsupported; entity 404 leaves it false.
        await client.setLinkPRError(APIError.serverError(statusCode: 404, message: "Issue not found."))
        let entityErr = await model.linkPullRequest(issueKey: "LIN-404", prURL: "https://github.com/org/repo/pull/42")
        XCTAssertEqual(entityErr, "Issue not found.")
        XCTAssertFalse(model.linkPRUnsupported)

        await client.setLinkPRError(APIError.serverError(statusCode: 404, message: "Not Found"))
        let routeErr = await model.linkPullRequest(issueKey: "LIN-42", prURL: "https://github.com/org/repo/pull/42")
        XCTAssertEqual(routeErr, Copy.MovingIn.trackersUpdateMac)
        XCTAssertTrue(model.linkPRUnsupported)
    }

    func testBindConnectionGenerationResetsCachedState() async {
        let client = FakeTrackersSettingsClient()
        let model = TrackersSettingsModel()
        model.bind(client: client, connectionGeneration: 1)

        await client.setHosts([TrackerAdapter(id: "gitlab", name: "GitLab", authKind: .cli, signedIn: true)])
        await client.setBinding(TrackerBinding(hostKind: "gitlab", trackerKind: "gitlab"))
        await model.loadHosts()
        await model.selectProject("/work/harbor")
        XCTAssertEqual(model.adapters.count, 1)
        XCTAssertNotNil(model.binding)

        model.bind(client: client, connectionGeneration: 2)
        XCTAssertTrue(model.adapters.isEmpty)
        XCTAssertNil(model.binding)
        XCTAssertFalse(model.hasLoadedHosts)
    }

    func testHostMutationSurvivesConcurrentPollAndProjectSwitchResetsInFlightFlags() async {
        let client = FakeTrackersSettingsClient()
        let model = TrackersSettingsModel(client: client)
        let oldJira = TrackerAdapter(id: "jira", name: "Jira", authKind: .token, authState: .signedIn, signedIn: true, account: "old", hasToken: true)
        await client.setHosts([oldJira])
        await model.loadHosts()

        // Poll completing mid-save must neither leave Jira busy nor swallow the save error.
        await client.setTokenError(APIError.serverError(statusCode: 500, message: "Keychain locked."))
        await client.holdNextToken()
        let failingSave = Task {
            await model.saveToken(adapterID: "jira", token: "secret-1", account: "new", url: "")
        }
        await client.waitUntilTokenEntered()
        await model.loadHosts(silent: true)
        await client.releaseToken()
        let saveErr = await failingSave.value
        XCTAssertEqual(saveErr, "Keychain locked.")
        XCTAssertEqual(model.adapterProblems["jira"], "Keychain locked.")
        XCTAssertTrue(model.busyAdapterIDs.isEmpty)

        // Slow poll started before a successful save must not overwrite the saved adapter.
        await client.setTokenError(nil)
        await client.setTokenResponse(TrackerTokenResponse(hasToken: true, account: "new", signedIn: true))
        await client.holdNextHosts()
        let stalePoll = Task { await model.loadHosts(silent: true) }
        await client.waitUntilHostsEntered()
        let okErr = await model.saveToken(adapterID: "jira", token: "secret-2", account: "new", url: "")
        XCTAssertNil(okErr)
        await client.releaseHosts()
        await stalePoll.value
        XCTAssertEqual(model.adapter(id: "jira")?.account, "new")
        XCTAssertTrue(model.busyAdapterIDs.isEmpty)

        // Switching projects during saveBinding resets isSavingBinding and ignores stale reply.
        await client.setBinding(TrackerBinding(hostKind: "github", trackerKind: "jira", trackerProject: "PAY"))
        await model.selectProject("/work/harbor")
        model.bindingDraft.trackerProject = "PAY2"
        await client.setUpdateBindingResponse(TrackerBinding(hostKind: "github", trackerKind: "jira", trackerProject: "PAY2"))
        await client.holdNextBindingUpdate()
        let staleSave = Task { await model.saveBinding() }
        await client.waitUntilBindingUpdateEntered()
        await client.setBinding(TrackerBinding(hostKind: "github", trackerKind: "linear", trackerProject: "LIN"))
        await model.selectProject("/work/notes")
        XCTAssertFalse(model.isSavingBinding)
        await client.releaseBindingUpdate()
        let staleSaved = await staleSave.value
        XCTAssertFalse(staleSaved)
        XCTAssertEqual(model.binding?.trackerKind, "linear")

        // Switching projects during linkPullRequest resets isLinkingPR and returns non-nil error.
        await client.holdNextLinkPR()
        let staleLink = Task {
            await model.linkPullRequest(issueKey: "LIN-7", prURL: "https://github.com/org/repo/pull/7")
        }
        await client.waitUntilLinkPREntered()
        await client.setBinding(TrackerBinding(hostKind: "github", trackerKind: "jira", trackerProject: "OPS"))
        await model.selectProject("/work/ops")
        XCTAssertFalse(model.isLinkingPR)
        await client.releaseLinkPR()
        let staleLinkResult = await staleLink.value
        XCTAssertNotNil(staleLinkResult)
        XCTAssertNil(model.linkPRNotice)
    }

    func testTrailingSlashURLsFallbackOriginWarningAndValidateBeforePrompt() async {
        let client = FakeTrackersSettingsClient()
        let model = TrackersSettingsModel(client: client)
        await client.setHosts([
            TrackerAdapter(id: "gitlab", name: "GitLab", supportsIssues: true, supportsPullRequests: true, authKind: .cli, authState: .signedIn, signedIn: true, url: "https://gitlab.example.com"),
        ])
        await model.loadHosts()
        await client.setBinding(TrackerBinding(
            hostKind: "gitlab",
            trackerKind: nil,
            trackerURL: "https://gitlab.example.com/",
            trackerAccount: nil
        ))
        await model.selectProject("/work/harbor")

        // Trailing slash from helper does not mark an untouched binding dirty.
        XCTAssertFalse(model.bindingHasChanges)

        // Invalid or schemeless URLs fail validation without raising the origin-change warning.
        model.bindingDraft.trackerURL = "gitlab.example.com"
        XCTAssertFalse(model.bindingShowsOriginWarning)
        XCTAssertFalse(model.validateBindingDraft())
        XCTAssertEqual(model.bindingProblem, TrackerValidationError.invalidURL.message)

        // Fallback Git-host binding warns and refreshes hosts on origin change; trailing-slash reply succeeds.
        let fetchesBefore = await client.hostsFetchCount
        model.bindingDraft.trackerURL = "https://other.example.com"
        XCTAssertTrue(model.validateBindingDraft())
        XCTAssertTrue(model.bindingShowsOriginWarning)
        await client.setUpdateBindingResponse(TrackerBinding(
            hostKind: "gitlab",
            trackerKind: nil,
            trackerURL: "https://other.example.com/"
        ))
        let saved = await model.saveBinding()
        XCTAssertTrue(saved)
        XCTAssertEqual(model.bindingNotice, Copy.MovingIn.trackersBindingSaved)
        let fetchesAfter = await client.hostsFetchCount
        XCTAssertEqual(fetchesAfter, fetchesBefore + 1)

        // Clearing tracker_kind uses the cleared notice.
        await client.setBinding(TrackerBinding(hostKind: "gitlab", trackerKind: "jira"))
        await model.loadBinding()
        model.bindingDraft.trackerKind = nil
        await client.setUpdateBindingResponse(TrackerBinding(hostKind: "gitlab", trackerKind: nil))
        let cleared = await model.saveBinding()
        XCTAssertTrue(cleared)
        XCTAssertEqual(model.bindingNotice, Copy.MovingIn.trackersBindingCleared)
    }

    func testShowMoreUsesLoadedQueryClearsQueryOnSwitchAndSkipsBindingWhenHostsUnsupported() async {
        let client = FakeTrackersSettingsClient()
        let model = TrackersSettingsModel(client: client)
        let projects = [
            ProjectRow(path: "/work/harbor", name: "harbor"),
            ProjectRow(path: "/work/notes", name: "notes"),
        ]
        await client.setBinding(TrackerBinding(hostKind: "github", trackerKind: "linear"))
        await model.selectProject("/work/harbor")

        await client.setIssuesResponse(TrackerIssueListResponse(
            issues: [TrackerIssue(key: "LIN-1", title: "First", tracker: "linear")],
            page: 1,
            hasMore: true,
            tracker: "linear"
        ))
        model.issueQuery = ""
        await model.loadIssues(page: 1, append: false, query: model.issueQuery)

        // Typing into issueQuery without submitting must not affect Show more pagination.
        model.issueQuery = "auth"
        await client.setIssuesResponse(TrackerIssueListResponse(
            issues: [TrackerIssue(key: "LIN-2", title: "Second", tracker: "linear")],
            page: 2,
            hasMore: false,
            tracker: "linear"
        ))
        await model.loadIssues(page: 2, append: true)
        let queries = await client.issuesQueries
        XCTAssertEqual(queries, ["", ""])
        XCTAssertEqual(model.issues.map(\.key), ["LIN-1", "LIN-2"])

        // Switching projects clears both live and loaded issue queries.
        await model.selectProject("/work/notes")
        XCTAssertEqual(model.issueQuery, "")
        XCTAssertEqual(model.loadedIssuesQuery, "")

        // When /api/hosts returns 404, syncProjects skips GET /api/project completely.
        let pathsBefore = await client.bindingFetchPaths.count
        await client.setHostsError(APIError.serverError(statusCode: 404, message: "Not Found"))
        await model.loadHosts()
        XCTAssertTrue(model.hostsUnsupported)
        await model.syncProjects(projects)
        let pathsAfter = await client.bindingFetchPaths.count
        XCTAssertEqual(pathsAfter, pathsBefore)
    }

    func testSignInTerminalSignedInAndDismissingFailedSignInLine() async {
        let client = FakeTrackersSettingsClient()
        let model = TrackersSettingsModel(client: client)
        await client.setHosts([
            TrackerAdapter(id: "linear", name: "Linear", priority: 3, supportsIssues: true, authKind: .oauth, authState: .signedOut),
        ])
        await model.loadHosts()

        await client.setSignInResponse(TrackerSignInResponse(signIn: AgentInfo.SignIn(state: "signed_in")))
        await model.signIn(adapterID: "linear")
        XCTAssertEqual(model.adapter(id: "linear")?.authState, .signedIn)
        XCTAssertEqual(model.adapter(id: "linear")?.signedIn, true)
        XCTAssertNil(model.adapter(id: "linear")?.signIn)
        XCTAssertNil(model.adapterProblems["linear"])

        await client.setSignInResponse(TrackerSignInResponse(signIn: AgentInfo.SignIn(state: "failed", line: "Sign-in timed out.")))
        await model.signIn(adapterID: "linear")
        XCTAssertEqual(model.adapterProblems["linear"], "Sign-in timed out.")
        XCTAssertEqual(model.adapter(id: "linear")?.signIn?.hasFailed, true)

        model.dismissAdapterProblem(id: "linear")
        XCTAssertNil(model.adapterProblems["linear"])
        XCTAssertNil(model.adapter(id: "linear")?.signIn)
    }
}
