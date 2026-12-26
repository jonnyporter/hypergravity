import Foundation

extension APIError {
    /// True when a route is absent on an older helper (404 "Not Found" or 405).
    var isOlderHelperRoute: Bool {
        if isMissingRoute { return true }
        guard case let .serverError(statusCode, _) = self else { return false }
        return statusCode == 405
    }
}

/// Result of loading `GET /api/imports`, distinguishing an older helper (404/405) from an empty scan.
struct ImportsSnapshotResult: Equatable, Sendable {
    var snapshot: ImportsSnapshot?
    var isSupported: Bool
}

/// Result of calling `POST /api/imports/{id}/continue`, separating an older helper from a removed source file.
struct ImportContinueResult: Equatable, Sendable {
    var response: ImportContinueResponse?
    var isSupported: Bool
    var fileMissing: Bool
}

/// Result of loading `GET /api/hosts`, distinguishing an older helper (404/405) from an empty list.
struct HostsSnapshotResult: Equatable, Sendable {
    var snapshot: HostsSnapshot?
    var isSupported: Bool
}

/// Result of loading `GET /api/project/issues` with tracker selection.
struct TrackerIssuesResult: Equatable, Sendable {
    var response: TrackerIssueListResponse?
    var isSupported: Bool
    /// True when a specific tracker was requested and the helper replied without echoing `tracker`.
    var trackerIgnored: Bool = false
}

/// Result of calling `POST /api/project/issues/{number}/link-pr`.
struct LinkPullRequestResult: Equatable, Sendable {
    var response: LinkPullRequestResponse?
    var isSupported: Bool
}

/// Feature flags discovered from 404/405 answers on older helpers.
struct MovingInCapabilities: Equatable, Sendable {
    var imports = true
    var hosts = true
    var trackerIssues = true
    var linkPR = true
}

/// Validates and builds single-segment paths without pre-encoding, because `APIClient.transfer`
/// assigns `path` to `URLComponents.path` and encodes it once.
enum MovingInPath {
    static func importContinue(id: String) throws -> String {
        "/api/imports/\(try ProjectPath.segment(id))/continue"
    }

    static func hostSignIn(id: String) throws -> String {
        "/api/hosts/\(try ProjectPath.segment(id))/sign-in"
    }

    static func hostToken(id: String) throws -> String {
        "/api/hosts/\(try ProjectPath.segment(id))/token"
    }

    static func projectIssue(number: String) throws -> String {
        "/api/project/issues/\(try ProjectPath.segment(number))"
    }

    static func issueLinkPR(number: String) throws -> String {
        "\(try projectIssue(number: number))/link-pr"
    }
}

/// Import, host, and tracker routes defined in docs/plan/moving-in.md.
protocol MovingInHelper: AnyObject, Sendable {
    func fetchImports(query: String, source: ImportSource?, offset: Int, limit: Int) async throws -> ImportsSnapshot
    func scanImports() async throws -> ImportsSnapshot
    func continueImport(id: String) async throws -> ImportContinueResponse
    func clearImportIndex() async throws -> ImportClearResponse

    func fetchHosts() async throws -> HostsSnapshot
    func signInHost(id: String) async throws -> TrackerSignInResponse
    func cancelHostSignIn(id: String) async throws -> TrackerAdapter
    func saveHostToken(id: String, _ request: TrackerTokenRequest) async throws -> TrackerTokenResponse
    func updateTrackerBinding(_ update: TrackerBindingUpdate, path: String) async throws -> TrackerBinding
    func fetchTrackerIssues(path: String, tracker: String?, query: String, state: String, page: Int) async throws -> TrackerIssueListResponse
    func createTrackerIssue(_ draft: TrackerIssueDraft) async throws -> TrackerIssue
    func updateTrackerIssue(number: String, _ change: TrackerIssueChange) async throws -> TrackerIssue
    func linkPullRequest(issueNumber: String, _ request: LinkPullRequestRequest) async throws -> LinkPullRequestResponse
}

extension MovingInHelper {
    /// Treats any 404 or 405 from `/api/imports` as an older helper because that route has no path ID.
    func fetchImportsStatus(
        query: String = "",
        source: ImportSource? = nil,
        offset: Int = 0,
        limit: Int = 50
    ) async throws -> ImportsSnapshotResult {
        do {
            let snapshot = try await fetchImports(query: query, source: source, offset: offset, limit: limit)
            return ImportsSnapshotResult(snapshot: snapshot, isSupported: true)
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            return ImportsSnapshotResult(snapshot: nil, isSupported: false)
        }
    }

    /// Distinguishes a missing `/api/imports/{id}/continue` route from a removed source file 404.
    func continueImportStatus(id: String) async throws -> ImportContinueResult {
        do {
            let response = try await continueImport(id: id)
            return ImportContinueResult(response: response, isSupported: true, fileMissing: false)
        } catch let error as APIError where error.isOlderHelperRoute {
            return ImportContinueResult(response: nil, isSupported: false, fileMissing: false)
        } catch let error as APIError {
            if case let .serverError(statusCode, message) = error,
               statusCode == 404,
               Self.isSourceFileMissing(message) {
                return ImportContinueResult(response: nil, isSupported: true, fileMissing: true)
            }
            throw error
        }
    }

    private static func isSourceFileMissing(_ message: String) -> Bool {
        let lowered = message.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return lowered == "source_file_missing"
            || lowered.contains("source file")
            || lowered.contains("original file")
            || lowered.contains("original conversation file")
            || lowered.contains("file removed")
            || lowered.contains("file missing")
            || lowered.contains("no longer on this mac")
    }

    /// Treats any 404 or 405 from `/api/hosts` as an older helper because that route has no path ID.
    func fetchHostsStatus() async throws -> HostsSnapshotResult {
        do {
            return HostsSnapshotResult(snapshot: try await fetchHosts(), isSupported: true)
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            return HostsSnapshotResult(snapshot: nil, isSupported: false)
        }
    }

    /// Treats a missing-route 404/405 from `/api/project/issues` as an older helper, rethrowing entity 404s.
    /// Flags `trackerIgnored` when a non-empty tracker was requested and the helper omitted `tracker` in its reply.
    func fetchTrackerIssuesStatus(
        path: String,
        tracker: String? = nil,
        query: String = "",
        state: String = "open",
        page: Int = 1
    ) async throws -> TrackerIssuesResult {
        let requestedTracker = tracker?.trimmingCharacters(in: .whitespacesAndNewlines)
        let hasRequestedTracker = requestedTracker.map { !$0.isEmpty } ?? false
        do {
            let response = try await fetchTrackerIssues(
                path: path,
                tracker: tracker,
                query: query,
                state: state,
                page: page
            )
            let ignored = hasRequestedTracker && response.tracker == nil
            return TrackerIssuesResult(response: response, isSupported: true, trackerIgnored: ignored)
        } catch let error as APIError where error.isOlderHelperRoute {
            return TrackerIssuesResult(response: nil, isSupported: false, trackerIgnored: false)
        }
    }

    /// Treats a missing-route 404/405 from `/link-pr` as an older helper, rethrowing missing-issue 404s.
    func linkPullRequestStatus(
        issueNumber: String,
        _ request: LinkPullRequestRequest
    ) async throws -> LinkPullRequestResult {
        do {
            let response = try await linkPullRequest(issueNumber: issueNumber, request)
            return LinkPullRequestResult(response: response, isSupported: true)
        } catch let error as APIError where error.isOlderHelperRoute {
            return LinkPullRequestResult(response: nil, isSupported: false)
        }
    }
}

extension MovingInHelper where Self: ToolsSender {
    func fetchImports(
        query: String = "",
        source: ImportSource? = nil,
        offset: Int = 0,
        limit: Int = 50
    ) async throws -> ImportsSnapshot {
        var items: [URLQueryItem] = [
            URLQueryItem(name: "offset", value: String(max(0, offset))),
            URLQueryItem(name: "limit", value: String(min(max(limit, 1), 200))),
        ]
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty {
            items.append(URLQueryItem(name: "q", value: trimmed))
        }
        if let source, source != .unknown {
            items.append(URLQueryItem(name: "source", value: source.rawValue))
        }
        return try await send(method: "GET", path: "/api/imports", queryItems: items, timeout: 20)
    }

    func scanImports() async throws -> ImportsSnapshot {
        try await send(method: "POST", path: "/api/imports/scan", queryItems: [], timeout: 120)
    }

    func continueImport(id: String) async throws -> ImportContinueResponse {
        try await send(method: "POST", path: try MovingInPath.importContinue(id: id), queryItems: [], timeout: 30)
    }

    func clearImportIndex() async throws -> ImportClearResponse {
        try await send(method: "DELETE", path: "/api/imports/index", queryItems: [], timeout: 20)
    }

    func fetchHosts() async throws -> HostsSnapshot {
        try await send(method: "GET", path: "/api/hosts", queryItems: [], timeout: 20)
    }

    func signInHost(id: String) async throws -> TrackerSignInResponse {
        try await send(method: "POST", path: try MovingInPath.hostSignIn(id: id), queryItems: [], timeout: 40)
    }

    func cancelHostSignIn(id: String) async throws -> TrackerAdapter {
        try await send(method: "DELETE", path: try MovingInPath.hostSignIn(id: id), queryItems: [], timeout: 20)
    }

    func saveHostToken(id: String, _ request: TrackerTokenRequest) async throws -> TrackerTokenResponse {
        if request.clear == true {
            return try await send(
                method: "POST",
                path: try MovingInPath.hostToken(id: id),
                queryItems: [],
                body: TrackerTokenRequest.clear,
                timeout: 20
            )
        }
        guard let trimmedToken = request.token?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmedToken.isEmpty else {
            throw APIError.serverError(statusCode: 400, message: "Enter a key to save.")
        }
        let cleanRequest = TrackerTokenRequest.save(trimmedToken, account: request.account, url: request.url)
        return try await send(
            method: "POST",
            path: try MovingInPath.hostToken(id: id),
            queryItems: [],
            body: cleanRequest,
            timeout: 20
        )
    }

    func updateTrackerBinding(_ update: TrackerBindingUpdate, path: String) async throws -> TrackerBinding {
        try await send(
            method: "PATCH",
            path: "/api/project",
            queryItems: [URLQueryItem(name: "path", value: path)],
            body: update,
            timeout: 30
        )
    }

    func fetchTrackerIssues(
        path: String,
        tracker: String? = nil,
        query: String = "",
        state: String = "open",
        page: Int = 1
    ) async throws -> TrackerIssueListResponse {
        var items: [URLQueryItem] = [
            URLQueryItem(name: "path", value: path),
            URLQueryItem(name: "state", value: state),
            URLQueryItem(name: "page", value: String(max(1, page))),
        ]
        let trimmedQuery = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedQuery.isEmpty {
            items.append(URLQueryItem(name: "q", value: trimmedQuery))
        }
        if let tracker = tracker?.trimmingCharacters(in: .whitespacesAndNewlines), !tracker.isEmpty {
            items.append(URLQueryItem(name: "tracker", value: tracker))
        }
        return try await send(method: "GET", path: "/api/project/issues", queryItems: items, timeout: 30)
    }

    func createTrackerIssue(_ draft: TrackerIssueDraft) async throws -> TrackerIssue {
        try await send(method: "POST", path: "/api/project/issues", queryItems: [], body: draft, timeout: 30)
    }

    func updateTrackerIssue(number: String, _ change: TrackerIssueChange) async throws -> TrackerIssue {
        try await send(method: "PATCH", path: try MovingInPath.projectIssue(number: number), queryItems: [], body: change, timeout: 30)
    }

    func linkPullRequest(issueNumber: String, _ request: LinkPullRequestRequest) async throws -> LinkPullRequestResponse {
        guard let sanitized = TrackerAdapter.sanitizeURL(request.prURL),
              WorkSteps.safeHTTPSURL(sanitized) != nil else {
            let safeLabel = TrackerAdapter.sanitizeURL(request.prURL) ?? "pull request URL"
            throw APIError.invalidURL(safeLabel)
        }
        let cleanRequest = LinkPullRequestRequest(path: request.path, prURL: sanitized, tracker: request.tracker)
        return try await send(
            method: "POST",
            path: try MovingInPath.issueLinkPR(number: issueNumber),
            queryItems: [],
            body: cleanRequest,
            timeout: 30
        )
    }
}

extension APIClient: MovingInHelper {}
