import Foundation

/// Authentication mechanism used by a Git host or issue tracker adapter.
enum TrackerAuthKind: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
    case cli
    case oauth
    case token
    case none
    case unknown

    init(from decoder: Decoder) throws {
        let raw = (try? decoder.singleValueContainer().decode(String.self))?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased() ?? ""
        self = TrackerAuthKind(rawValue: raw) ?? .unknown
    }
}

/// Sign-in state reported by `GET /api/hosts`.
enum TrackerAuthState: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
    case signedIn = "signed_in"
    case waiting
    case signedOut = "signed_out"
    case unavailable
    case error
    case unknown

    init(from decoder: Decoder) throws {
        let raw = (try? decoder.singleValueContainer().decode(String.self))?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased() ?? ""
        self = TrackerAuthState(rawValue: raw) ?? .unknown
    }
}

/// One Git host or issue tracker adapter returned by `GET /api/hosts`.
/// Secret key values are never stored or returned in this model.
struct TrackerAdapter: Codable, Equatable, Identifiable, Sendable {
    let id: String
    var name: String
    var priority: Int
    var supportsIssues: Bool
    var supportsPullRequests: Bool
    var authKind: TrackerAuthKind
    var authState: TrackerAuthState
    var signedIn: Bool
    var account: String?
    var accounts: [String]
    var hasToken: Bool
    var cli: String?
    var signInCommand: String?
    var url: String?
    var detail: String?
    var issuesEnabled: Bool?
    var signIn: AgentInfo.SignIn?

    var isPureTracker: Bool { supportsIssues && !supportsPullRequests }
    var isConnected: Bool {
        switch authState {
        case .signedIn:
            return true
        case .error, .signedOut, .unavailable, .waiting:
            return false
        case .unknown:
            return signedIn
        }
    }
    var needsAttention: Bool { authState == .error }
    var safeURL: URL? { WorkSteps.safeHTTPSURL(url) }

    var capabilityLabel: String {
        if id == "bitbucket" && issuesEnabled == false {
            return Copy.MovingIn.trackersBitbucketNoIssues
        }
        if supportsIssues && supportsPullRequests {
            return Copy.MovingIn.trackersCapIssuesAndPRs
        }
        if supportsIssues {
            return Copy.MovingIn.trackersCapIssuesOnly
        }
        if supportsPullRequests {
            return Copy.MovingIn.trackersCapPRsOnly
        }
        return ""
    }

    var statusLabel: String {
        switch authState {
        case .error:
            return detail ?? Copy.MovingIn.trackersError
        case .waiting:
            return Copy.MovingIn.trackersWaitingSignIn
        case .unavailable:
            return detail ?? Copy.MovingIn.trackersUnavailable
        case .signedIn:
            if let account { return Copy.MovingIn.trackersSignedInAs(account) }
            if hasToken && authKind == .token { return Copy.MovingIn.trackersKeySaved }
            return Copy.MovingIn.trackersSignedIn
        case .signedOut:
            return Copy.MovingIn.trackersKeyMissing
        case .unknown:
            if signedIn {
                if let account { return Copy.MovingIn.trackersSignedInAs(account) }
                return Copy.MovingIn.trackersSignedIn
            }
            return detail ?? Copy.MovingIn.trackersKeyMissing
        }
    }

    enum CodingKeys: String, CodingKey {
        case id, name, priority, account, accounts, cli, url, detail
        case supportsIssues = "supports_issues"
        case supportsPullRequests = "supports_pull_requests"
        case authKind = "auth_kind"
        case authState = "auth_state"
        case signedIn = "signed_in"
        case hasToken = "has_token"
        case signInCommand = "sign_in_command"
        case issuesEnabled = "issues_enabled"
        case signIn = "sign_in"
    }

    init(
        id: String,
        name: String? = nil,
        priority: Int = 100,
        supportsIssues: Bool = false,
        supportsPullRequests: Bool = false,
        authKind: TrackerAuthKind = .unknown,
        authState: TrackerAuthState? = nil,
        signedIn: Bool? = nil,
        account: String? = nil,
        accounts: [String] = [],
        hasToken: Bool = false,
        cli: String? = nil,
        signInCommand: String? = nil,
        url: String? = nil,
        detail: String? = nil,
        issuesEnabled: Bool? = nil,
        signIn: AgentInfo.SignIn? = nil
    ) {
        self.id = id.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanName = TrackerFormat.nonEmpty(name)
        self.name = cleanName ?? Self.displayName(for: self.id)
        self.priority = priority
        self.supportsIssues = supportsIssues
        self.supportsPullRequests = supportsPullRequests
        self.authKind = authKind
        self.hasToken = hasToken
        let resolved = Self.resolvedAuth(
            authKind: authKind,
            hasToken: hasToken,
            rawSignedIn: signedIn,
            rawAuthState: authState
        )
        self.signedIn = resolved.signedIn
        self.authState = resolved.authState
        self.account = TrackerFormat.nonEmpty(account)
        self.accounts = accounts.compactMap(TrackerFormat.nonEmpty)
        self.cli = TrackerFormat.nonEmpty(cli)
        self.signInCommand = TrackerFormat.nonEmpty(signInCommand)
        self.url = Self.sanitizeURL(url)
        self.detail = TrackerFormat.nonEmpty(detail)
        self.issuesEnabled = issuesEnabled
        self.signIn = signIn
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = (c.kindly(.id) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty host adapter ID.")
        }
        id = rawID
        name = TrackerFormat.nonEmpty(c.kindly(.name)) ?? Self.displayName(for: rawID)
        priority = c.kindly(.priority) ?? 100
        supportsIssues = c.kindly(.supportsIssues) ?? false
        supportsPullRequests = c.kindly(.supportsPullRequests) ?? false
        let decodedAuthKind: TrackerAuthKind = c.kindly(.authKind) ?? .unknown
        let decodedHasToken = c.kindly(.hasToken) ?? false
        authKind = decodedAuthKind
        hasToken = decodedHasToken
        let rawSignedIn: Bool? = c.kindly(.signedIn)
        let rawAuthState: TrackerAuthState? = c.kindly(.authState)
        let resolved = Self.resolvedAuth(
            authKind: decodedAuthKind,
            hasToken: decodedHasToken,
            rawSignedIn: rawSignedIn,
            rawAuthState: rawAuthState
        )
        signedIn = resolved.signedIn
        authState = resolved.authState
        account = TrackerFormat.nonEmpty(c.kindly(.account))
        accounts = (c.kindly(all: .accounts) as [String]).compactMap(TrackerFormat.nonEmpty)
        cli = TrackerFormat.nonEmpty(c.kindly(.cli))
        signInCommand = TrackerFormat.nonEmpty(c.kindly(.signInCommand))
        url = Self.sanitizeURL(c.kindly(.url))
        detail = TrackerFormat.nonEmpty(c.kindly(.detail))
        issuesEnabled = c.kindly(.issuesEnabled)
        signIn = c.kindly(.signIn)
    }

    private static func resolvedAuth(
        authKind: TrackerAuthKind,
        hasToken: Bool,
        rawSignedIn: Bool?,
        rawAuthState: TrackerAuthState?
    ) -> (signedIn: Bool, authState: TrackerAuthState) {
        let state: TrackerAuthState
        if let rawAuthState {
            state = rawAuthState
        } else if let rawSignedIn {
            state = rawSignedIn ? .signedIn : .signedOut
        } else if authKind == .token && hasToken {
            state = .signedIn
        } else {
            state = .signedOut
        }
        return (rawSignedIn ?? (state == .signedIn), state)
    }

    static func displayName(for id: String) -> String {
        switch id.lowercased() {
        case "github": return "GitHub"
        case "gitlab": return "GitLab"
        case "forgejo": return "Forgejo"
        case "linear": return "Linear"
        case "jira": return "Jira"
        case "bitbucket": return "Bitbucket"
        case "azure_devops", "azure-devops": return "Azure DevOps"
        default: return id
        }
    }

    /// Drops credentials, query parameters, and fragments before storing or displaying an adapter URL.
    static func sanitizeURL(_ raw: String?) -> String? {
        guard let trimmed = TrackerFormat.nonEmpty(raw),
              var components = URLComponents(string: trimmed),
              let scheme = components.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = components.host, !host.isEmpty else {
            return nil
        }
        components.scheme = scheme
        components.user = nil
        components.password = nil
        components.query = nil
        components.fragment = nil
        return components.url?.absoluteString
    }

    static func originChanged(from old: String?, to new: String?) -> Bool {
        ToolsWeb.originChanged(from: old, to: new)
    }
}

/// Response payload from `GET /api/hosts`.
struct HostsSnapshot: Codable, Equatable, Sendable {
    var hosts: [TrackerAdapter]

    enum CodingKeys: String, CodingKey { case hosts }

    init(hosts: [TrackerAdapter] = []) {
        self.hosts = hosts
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        hosts = c.kindly(all: .hosts)
    }
}

/// Separate Git host and issue tracker bindings stored on a project.
struct TrackerBinding: Codable, Equatable, Hashable, Sendable {
    var hostKind: String?
    var hostAccount: String?
    var hostURL: String?
    var trackerKind: String?
    var trackerProject: String?
    var trackerURL: String?
    var trackerAccount: String?

    var effectiveIssueTracker: String? { trackerKind ?? hostKind }
    var hasSeparateTracker: Bool {
        guard let trackerKind else { return false }
        return trackerKind != hostKind
    }

    func hostOriginChanged(to newURL: String?) -> Bool {
        ToolsWeb.originChanged(from: hostURL, to: newURL)
    }

    func trackerOriginChanged(to newURL: String?) -> Bool {
        ToolsWeb.originChanged(from: trackerURL, to: newURL)
    }

    enum CodingKeys: String, CodingKey {
        case hostKind = "host_kind"
        case hostAccount = "host_account"
        case hostURL = "host_url"
        case trackerKind = "tracker_kind"
        case trackerProject = "tracker_project"
        case trackerURL = "tracker_url"
        case trackerAccount = "tracker_account"
    }

    init(
        hostKind: String? = nil,
        hostAccount: String? = nil,
        hostURL: String? = nil,
        trackerKind: String? = nil,
        trackerProject: String? = nil,
        trackerURL: String? = nil,
        trackerAccount: String? = nil
    ) {
        self.hostKind = TrackerFormat.nonEmpty(hostKind)
        self.hostAccount = TrackerFormat.nonEmpty(hostAccount)
        self.hostURL = TrackerAdapter.sanitizeURL(hostURL)
        self.trackerKind = TrackerFormat.nonEmpty(trackerKind)
        self.trackerProject = TrackerFormat.nonEmpty(trackerProject)
        self.trackerURL = TrackerAdapter.sanitizeURL(trackerURL)
        self.trackerAccount = TrackerFormat.nonEmpty(trackerAccount)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        hostKind = TrackerFormat.nonEmpty(c.kindly(.hostKind))
        hostAccount = TrackerFormat.nonEmpty(c.kindly(.hostAccount))
        hostURL = TrackerAdapter.sanitizeURL(c.kindly(.hostURL))
        trackerKind = TrackerFormat.nonEmpty(c.kindly(.trackerKind))
        trackerProject = TrackerFormat.nonEmpty(c.kindly(.trackerProject))
        trackerURL = TrackerAdapter.sanitizeURL(c.kindly(.trackerURL))
        trackerAccount = TrackerFormat.nonEmpty(c.kindly(.trackerAccount))
    }
}

/// Partial update for `PATCH /api/project` host and tracker fields.
/// Only populated or explicitly cleared keys are encoded.
struct TrackerBindingUpdate: Encodable, Equatable, Sendable {
    var hostKind: String?
    var clearHostKind: Bool
    var hostAccount: String?
    var clearHostAccount: Bool
    var hostURL: String?
    var clearHostURL: Bool
    var trackerKind: String?
    var clearTrackerKind: Bool
    var trackerProject: String?
    var clearTrackerProject: Bool
    var trackerURL: String?
    var clearTrackerURL: Bool
    var trackerAccount: String?
    var clearTrackerAccount: Bool

    enum CodingKeys: String, CodingKey {
        case hostKind = "host_kind"
        case hostAccount = "host_account"
        case hostURL = "host_url"
        case trackerKind = "tracker_kind"
        case trackerProject = "tracker_project"
        case trackerURL = "tracker_url"
        case trackerAccount = "tracker_account"
    }

    init(
        hostKind: String? = nil,
        clearHostKind: Bool = false,
        hostAccount: String? = nil,
        clearHostAccount: Bool = false,
        hostURL: String? = nil,
        clearHostURL: Bool = false,
        trackerKind: String? = nil,
        clearTrackerKind: Bool = false,
        trackerProject: String? = nil,
        clearTrackerProject: Bool = false,
        trackerURL: String? = nil,
        clearTrackerURL: Bool = false,
        trackerAccount: String? = nil,
        clearTrackerAccount: Bool = false
    ) {
        self.hostKind = hostKind
        self.clearHostKind = clearHostKind
        self.hostAccount = hostAccount
        self.clearHostAccount = clearHostAccount
        self.hostURL = hostURL
        self.clearHostURL = clearHostURL
        self.trackerKind = trackerKind
        self.clearTrackerKind = clearTrackerKind
        self.trackerProject = trackerProject
        self.clearTrackerProject = clearTrackerProject
        self.trackerURL = trackerURL
        self.clearTrackerURL = clearTrackerURL
        self.trackerAccount = trackerAccount
        self.clearTrackerAccount = clearTrackerAccount
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try Self.encodeField(TrackerFormat.nonEmpty(hostKind), clear: clearHostKind, forKey: .hostKind, in: &c)
        try Self.encodeField(TrackerFormat.nonEmpty(hostAccount), clear: clearHostAccount, forKey: .hostAccount, in: &c)
        try Self.encodeField(TrackerAdapter.sanitizeURL(hostURL), clear: clearHostURL, forKey: .hostURL, in: &c)
        try Self.encodeField(TrackerFormat.nonEmpty(trackerKind), clear: clearTrackerKind, forKey: .trackerKind, in: &c)
        try Self.encodeField(TrackerFormat.nonEmpty(trackerProject), clear: clearTrackerProject, forKey: .trackerProject, in: &c)
        try Self.encodeField(TrackerAdapter.sanitizeURL(trackerURL), clear: clearTrackerURL, forKey: .trackerURL, in: &c)
        try Self.encodeField(TrackerFormat.nonEmpty(trackerAccount), clear: clearTrackerAccount, forKey: .trackerAccount, in: &c)
    }

    private static func encodeField(
        _ value: String?,
        clear: Bool,
        forKey key: CodingKeys,
        in container: inout KeyedEncodingContainer<CodingKeys>
    ) throws {
        if clear {
            try container.encodeNil(forKey: key)
        } else if let value {
            try container.encode(value, forKey: key)
        }
    }
}

/// Write-only payload sent to `POST /api/hosts/{id}/token`.
struct TrackerTokenRequest: Encodable, Equatable, Sendable {
    var token: String?
    var account: String?
    var url: String?
    var clear: Bool?

    enum CodingKeys: String, CodingKey {
        case token, account, url, clear
    }

    init(token: String? = nil, account: String? = nil, url: String? = nil, clear: Bool? = nil) {
        self.token = token
        self.account = account
        self.url = url
        self.clear = clear
    }

    static func save(_ token: String, account: String? = nil, url: String? = nil) -> TrackerTokenRequest {
        TrackerTokenRequest(
            token: TrackerFormat.nonEmpty(token),
            account: TrackerFormat.nonEmpty(account),
            url: TrackerAdapter.sanitizeURL(url),
            clear: nil
        )
    }

    static let clear = TrackerTokenRequest(token: nil, account: nil, url: nil, clear: true)

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        if clear == true {
            try c.encode(true, forKey: .clear)
        } else {
            try c.encodeIfPresent(TrackerFormat.nonEmpty(token), forKey: .token)
            try c.encodeIfPresent(TrackerFormat.nonEmpty(account), forKey: .account)
            try c.encodeIfPresent(TrackerAdapter.sanitizeURL(url), forKey: .url)
        }
    }
}

extension TrackerTokenRequest: CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    var description: String {
        var parts: [String] = []
        if let clear { parts.append("clear: \(clear)") }
        if token != nil { parts.append("key: redacted") }
        if let account { parts.append("account: \(account)") }
        if let url { parts.append("url: \(TrackerAdapter.sanitizeURL(url) ?? "invalid")") }
        return parts.isEmpty ? "TrackerTokenRequest(empty)" : "TrackerTokenRequest(\(parts.joined(separator: ", ")))"
    }

    var debugDescription: String { description }

    var customMirror: Mirror {
        var children: [Mirror.Child] = []
        if let clear { children.append((label: "clear", value: clear)) }
        if token != nil { children.append((label: "key", value: "redacted")) }
        if let account { children.append((label: "account", value: account)) }
        if let url { children.append((label: "url", value: TrackerAdapter.sanitizeURL(url) ?? "invalid")) }
        return Mirror(self, children: children)
    }
}

/// Answer from `POST /api/hosts/{id}/token` without echoing the stored secret.
struct TrackerTokenResponse: Decodable, Equatable, Sendable {
    var hasToken: Bool
    var account: String?
    var signedIn: Bool

    enum CodingKeys: String, CodingKey {
        case account
        case hasToken = "has_token"
        case signedIn = "signed_in"
    }

    init(hasToken: Bool = false, account: String? = nil, signedIn: Bool? = nil) {
        self.hasToken = hasToken
        self.account = TrackerFormat.nonEmpty(account)
        self.signedIn = signedIn ?? hasToken
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        hasToken = c.kindly(.hasToken) ?? false
        account = TrackerFormat.nonEmpty(c.kindly(.account))
        signedIn = c.kindly(.signedIn) ?? hasToken
    }
}

private struct KindlyTrackerSignIn: Decodable {
    let value: AgentInfo.SignIn

    enum CodingKeys: String, CodingKey {
        case state, on, link, code, line
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let state = (try c.decode(String.self, forKey: .state)).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !state.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .state, in: c, debugDescription: "Sign-in state is empty.")
        }
        value = AgentInfo.SignIn(
            state: state,
            on: TrackerFormat.nonEmpty(c.kindly(.on)),
            link: TrackerFormat.nonEmpty(c.kindly(.link)),
            code: TrackerFormat.nonEmpty(c.kindly(.code)),
            line: TrackerFormat.nonEmpty(c.kindly(.line))
        )
    }
}

/// Answer from `POST /api/hosts/{id}/sign-in`.
/// Accepts a full adapter record, a wrapped `sign_in` object, or a bare `sign_in` status object.
struct TrackerSignInResponse: Decodable, Equatable, Sendable {
    var adapter: TrackerAdapter?
    var signIn: AgentInfo.SignIn?

    private enum CodingKeys: String, CodingKey {
        case signIn = "sign_in"
    }

    init(adapter: TrackerAdapter? = nil, signIn: AgentInfo.SignIn? = nil) {
        self.adapter = adapter
        self.signIn = signIn ?? adapter?.signIn
    }

    init(from decoder: Decoder) throws {
        let nestedSignIn: AgentInfo.SignIn? = {
            guard let c = try? decoder.container(keyedBy: CodingKeys.self),
                  let wrapper: KindlyTrackerSignIn = c.kindly(.signIn) else {
                return nil
            }
            return wrapper.value
        }()

        // Check TrackerAdapter before SignIn because SignIn only requires `state`.
        if var decodedAdapter = try? TrackerAdapter(from: decoder) {
            if decodedAdapter.signIn == nil { decodedAdapter.signIn = nestedSignIn }
            adapter = decodedAdapter
            signIn = decodedAdapter.signIn
            return
        }
        if let nestedSignIn {
            adapter = nil
            signIn = nestedSignIn
            return
        }
        if let bare = try? KindlyTrackerSignIn(from: decoder) {
            adapter = nil
            signIn = bare.value
            return
        }
        throw DecodingError.dataCorrupted(
            DecodingError.Context(
                codingPath: decoder.codingPath,
                debugDescription: "Expected a host adapter or sign-in status object."
            )
        )
    }
}

/// Issue row supporting both numeric Git host issues and string tracker keys (such as `LIN-42`).
struct TrackerIssue: Codable, Equatable, Hashable, Identifiable, Sendable {
    let key: String
    var number: Int?
    var title: String
    var state: String
    var labels: [String]
    var url: String
    var bodyExcerpt: String
    var tracker: String?
    var tainted: Bool
    var linkedPRURL: String?

    var id: String { key }
    var safeURL: URL? { WorkSteps.safeHTTPSURL(url) }
    var safeLinkedPRURL: URL? { WorkSteps.safeHTTPSURL(linkedPRURL) }

    enum CodingKeys: String, CodingKey {
        case key, number, title, state, labels, url, tracker, tainted
        case bodyExcerpt = "body_excerpt"
        case linkedPRURL = "linked_pr_url"
    }

    init(
        key: String,
        number: Int? = nil,
        title: String = "",
        state: String = "open",
        labels: [String] = [],
        url: String = "",
        bodyExcerpt: String = "",
        tracker: String? = nil,
        tainted: Bool = true,
        linkedPRURL: String? = nil
    ) {
        self.key = key.trimmingCharacters(in: .whitespacesAndNewlines)
        self.number = number
        self.title = title.trimmingCharacters(in: .whitespacesAndNewlines)
        self.state = TrackerFormat.nonEmpty(state) ?? "open"
        self.labels = labels.compactMap(TrackerFormat.nonEmpty)
        self.url = url.trimmingCharacters(in: .whitespacesAndNewlines)
        self.bodyExcerpt = bodyExcerpt.trimmingCharacters(in: .whitespacesAndNewlines)
        self.tracker = TrackerFormat.nonEmpty(tracker)
        self.tainted = tainted
        self.linkedPRURL = TrackerFormat.nonEmpty(linkedPRURL)
    }

    init(_ issue: ProjectIssue, tracker: String? = nil) {
        self.init(
            key: String(issue.number),
            number: issue.number,
            title: issue.title,
            state: issue.state,
            labels: issue.labels,
            url: issue.url,
            bodyExcerpt: issue.bodyExcerpt,
            tracker: tracker,
            tainted: true
        )
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedNumber: Int? = c.kindly(.number)
        let rawKey = TrackerFormat.nonEmpty(c.kindly(.key))
        let resolvedKey = rawKey ?? decodedNumber.map(String.init)
        guard let resolvedKey, !resolvedKey.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .key, in: c, debugDescription: "Issue missing key and number.")
        }
        key = resolvedKey
        number = decodedNumber
        title = (c.kindly(.title) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        state = TrackerFormat.nonEmpty(c.kindly(.state)) ?? "open"
        labels = (c.kindly(all: .labels) as [String]).compactMap(TrackerFormat.nonEmpty)
        url = (c.kindly(.url) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        bodyExcerpt = (c.kindly(.bodyExcerpt) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        tracker = TrackerFormat.nonEmpty(c.kindly(.tracker))
        // Treat fetched issue text as untrusted outside content unless explicitly stated otherwise.
        tainted = c.kindly(.tainted) ?? true
        linkedPRURL = TrackerFormat.nonEmpty(c.kindly(.linkedPRURL))
    }
}

/// Response payload from `GET /api/project/issues` with optional tracker metadata.
struct TrackerIssueListResponse: Decodable, Equatable, Sendable {
    var issues: [TrackerIssue]
    var page: Int
    var hasMore: Bool
    var tracker: String?
    var issuesEnabled: Bool?

    enum CodingKeys: String, CodingKey {
        case issues, page, tracker
        case hasMore = "has_more"
        case issuesEnabled = "issues_enabled"
    }

    init(
        issues: [TrackerIssue] = [],
        page: Int = 1,
        hasMore: Bool = false,
        tracker: String? = nil,
        issuesEnabled: Bool? = nil
    ) {
        self.issues = issues
        self.page = max(1, page)
        self.hasMore = hasMore
        self.tracker = TrackerFormat.nonEmpty(tracker)
        self.issuesEnabled = issuesEnabled
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        issues = c.kindly(all: .issues)
        page = max(1, c.kindly(.page) ?? 1)
        hasMore = c.kindly(.hasMore) ?? false
        tracker = TrackerFormat.nonEmpty(c.kindly(.tracker))
        issuesEnabled = c.kindly(.issuesEnabled)
    }
}

/// Request body for `POST /api/project/issues` with optional `tracker` selector.
struct TrackerIssueDraft: Encodable, Equatable, Sendable {
    let path: String
    let title: String
    var body: String
    var labels: [String]
    var tracker: String?

    init(path: String, title: String, body: String = "", labels: [String] = [], tracker: String? = nil) {
        self.path = path
        self.title = title
        self.body = body
        self.labels = labels
        self.tracker = TrackerFormat.nonEmpty(tracker)
    }
}

/// Request body for `PATCH /api/project/issues/{number}` with optional `tracker` selector.
struct TrackerIssueChange: Encodable, Equatable, Sendable {
    let path: String
    var state: String?
    var labels: [String]?
    var tracker: String?

    init(path: String, state: String? = nil, labels: [String]? = nil, tracker: String? = nil) {
        self.path = path
        self.state = TrackerFormat.nonEmpty(state)
        self.labels = labels
        self.tracker = TrackerFormat.nonEmpty(tracker)
    }
}

/// Explicit request body for `POST /api/project/issues/{number}/link-pr`.
struct LinkPullRequestRequest: Encodable, Equatable, Sendable {
    let path: String
    let prURL: String
    var tracker: String?

    enum CodingKeys: String, CodingKey {
        case path, tracker
        case prURL = "pr_url"
    }

    init(path: String, prURL: String, tracker: String? = nil) {
        self.path = path
        self.prURL = TrackerAdapter.sanitizeURL(prURL) ?? ""
        self.tracker = TrackerFormat.nonEmpty(tracker)
    }
}

/// Response payload from `POST /api/project/issues/{number}/link-pr`.
struct LinkPullRequestResponse: Decodable, Equatable, Sendable {
    var linked: Bool
    var url: String?
    var issue: String?
    var tracker: String?

    var safeURL: URL? { WorkSteps.safeHTTPSURL(url) }

    enum CodingKeys: String, CodingKey {
        case linked, url, issue, tracker
        case prURL = "pr_url"
    }

    init(linked: Bool = false, url: String? = nil, issue: String? = nil, tracker: String? = nil) {
        self.linked = linked
        self.url = TrackerFormat.nonEmpty(url)
        self.issue = TrackerFormat.nonEmpty(issue)
        self.tracker = TrackerFormat.nonEmpty(tracker)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        linked = c.kindly(.linked) ?? false
        url = TrackerFormat.nonEmpty(c.kindly(.url) ?? c.kindly(.prURL))
        issue = TrackerFormat.nonEmpty(c.kindly(.issue))
        tracker = TrackerFormat.nonEmpty(c.kindly(.tracker))
    }
}

/// View-independent filtering, grouping, and selection for host and tracker adapters.
struct TrackerListModel: Equatable, Sendable {
    enum Filter: String, CaseIterable, Equatable, Sendable {
        case all
        case connected
        case issues
        case pullRequests = "pull_requests"
    }

    enum GroupKind: String, CaseIterable, Identifiable, Equatable, Sendable {
        case connected
        case available

        var id: String { rawValue }
    }

    struct Group: Identifiable, Equatable, Sendable {
        let kind: GroupKind
        let adapters: [TrackerAdapter]

        var id: GroupKind { kind }
    }

    struct Capabilities: Equatable, Sendable {
        let canSignInCLI: Bool
        let canSignInOAuth: Bool
        let canSaveToken: Bool
        let canBindProject: Bool
        let canLinkPR: Bool
        let macOnlyNote: String?

        static func forDevice(_ device: AgentInfo.Device, isReachable: Bool = true) -> Capabilities {
            guard isReachable else {
                return Capabilities(
                    canSignInCLI: false,
                    canSignInOAuth: false,
                    canSaveToken: false,
                    canBindProject: false,
                    canLinkPR: false,
                    macOnlyNote: nil
                )
            }
            let isMac = device == .mac
            return Capabilities(
                canSignInCLI: isMac,
                canSignInOAuth: isMac,
                canSaveToken: isMac,
                canBindProject: isMac,
                canLinkPR: true,
                macOnlyNote: isMac ? nil : Copy.MovingIn.macOnly
            )
        }

        func canManageAuth(for adapter: TrackerAdapter) -> Bool {
            switch adapter.authKind {
            case .cli: return canSignInCLI
            case .oauth: return canSignInOAuth
            case .token: return canSaveToken
            case .none, .unknown: return false
            }
        }
    }

    var adapters: [TrackerAdapter]
    var query: String
    var filter: Filter
    var selectedID: String?

    init(
        adapters: [TrackerAdapter] = [],
        query: String = "",
        filter: Filter = .all,
        selectedID: String? = nil
    ) {
        self.adapters = adapters
        self.query = query
        self.filter = filter
        self.selectedID = selectedID
        reconcileSelection()
    }

    var trimmedQuery: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }

    var filteredAdapters: [TrackerAdapter] {
        let needle = trimmedQuery
        let filtered = adapters.filter { adapter in
            switch filter {
            case .all: break
            case .connected: if !adapter.isConnected { return false }
            case .issues: if !adapter.supportsIssues { return false }
            case .pullRequests: if !adapter.supportsPullRequests { return false }
            }
            guard !needle.isEmpty else { return true }
            let fields: [String?] = [
                adapter.name,
                adapter.id,
                adapter.account,
                adapter.cli,
                adapter.safeURL?.host,
                adapter.capabilityLabel,
            ]
            return fields.contains { $0?.localizedStandardContains(needle) == true }
        }
        return Self.sorted(filtered)
    }

    var groups: [Group] {
        let sorted = filteredAdapters
        let connected = sorted.filter(\.isConnected)
        let available = sorted.filter { !$0.isConnected }
        var result: [Group] = []
        if !connected.isEmpty { result.append(Group(kind: .connected, adapters: connected)) }
        if !available.isEmpty { result.append(Group(kind: .available, adapters: available)) }
        return result
    }

    var groupedDisplayAdapters: [TrackerAdapter] {
        groups.flatMap(\.adapters)
    }

    var selectedAdapter: TrackerAdapter? {
        guard let selectedID else { return nil }
        return filteredAdapters.first { $0.id == selectedID }
    }

    mutating func setQuery(_ newQuery: String) {
        query = newQuery
        reconcileSelection()
    }

    mutating func setFilter(_ newFilter: Filter) {
        filter = newFilter
        reconcileSelection()
    }

    mutating func select(_ id: String?) {
        guard let id else {
            selectedID = nil
            return
        }
        selectedID = filteredAdapters.contains(where: { $0.id == id }) ? id : nil
    }

    mutating func moveSelection(offset: Int) {
        let ordered = groupedDisplayAdapters
        guard !ordered.isEmpty else {
            selectedID = nil
            return
        }
        guard let selectedID, let index = ordered.firstIndex(where: { $0.id == selectedID }) else {
            self.selectedID = offset >= 0 ? ordered.first?.id : ordered.last?.id
            return
        }
        let target = min(max(index + offset, 0), ordered.count - 1)
        self.selectedID = ordered[target].id
    }

    private mutating func reconcileSelection() {
        guard let current = selectedID else { return }
        if !filteredAdapters.contains(where: { $0.id == current }) {
            selectedID = nil
        }
    }

    private static func sorted(_ list: [TrackerAdapter]) -> [TrackerAdapter] {
        list.sorted { lhs, rhs in
            let leftRank = rank(lhs)
            let rightRank = rank(rhs)
            if leftRank != rightRank { return leftRank < rightRank }
            if lhs.priority != rhs.priority { return lhs.priority < rhs.priority }
            let nameOrder = lhs.name.localizedCaseInsensitiveCompare(rhs.name)
            if nameOrder != .orderedSame { return nameOrder == .orderedAscending }
            return lhs.id < rhs.id
        }
    }

    private static func rank(_ adapter: TrackerAdapter) -> Int {
        if adapter.authState == .error { return 0 }
        if adapter.authState == .waiting { return 1 }
        if adapter.isConnected { return 2 }
        return 3
    }
}

private enum TrackerFormat {
    static func nonEmpty(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }
}
