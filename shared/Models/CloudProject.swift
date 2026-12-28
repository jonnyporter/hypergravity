import Foundation

struct CloudBranch: Decodable, Identifiable, Equatable, Sendable {
    let name: String
    let commit: String
    let timestamp: TimeInterval?
    var id: String { name }

    var label: String {
        guard let timestamp else { return name }
        let when = Date(timeIntervalSince1970: timestamp).formatted(.relative(presentation: .numeric))
        return Copy.Cloud.commit(name, when)
    }
}

struct CloudReceipt: Decodable, Identifiable, Equatable, Sendable {
    let id: String
    let remote: String?
    let messages: [String]
    let local: String?
    var candidates: [CloudBranch]? = nil

    /// Never silently replace a chosen branch or commit after a refresh.
    func choice(_ selected: CloudBranch?) -> CloudBranch? {
        guard let candidates else { return nil }
        guard let selected else { return candidates.count == 1 ? candidates.first : nil }
        return candidates.first { $0.name == selected.name && $0.commit == selected.commit }
    }

    var status: String {
        if local != nil { return Copy.Cloud.home }
        guard let candidates else { return remote == nil ? Copy.Cloud.uncertain : Copy.Cloud.unknown }
        if candidates.isEmpty { return Copy.Cloud.none }
        if candidates.count == 1 { return candidates[0].label }
        return Copy.Cloud.branches(candidates.count)
    }

    var page: URL? {
        guard let remote, remote.range(of: #"^(session|cse)_[A-Za-z0-9_-]{6,120}\z"#,
                                       options: .regularExpression) != nil else { return nil }
        return URL(string: "https://claude.ai/code/" + remote)
    }
}

struct CloudProject: Decodable, Sendable {
    let repository: String?
    let branch: String?
    let available: Bool?
    let agreed: Bool?
    let sessions: [CloudReceipt]?
    var pushed: Bool? = nil
    var commits: Int? = nil
    var files: Int? = nil
    var warning: Bool? = nil

    var remaining: String {
        guard let commits, let files else { return Copy.Cloud.countFailed }
        return Copy.Cloud.remaining(commits, files)
    }

    var consent: Sure {
        Sure(title: Copy.Cloud.title, action: Copy.Cloud.action,
             facts: [repository, branch, Copy.Cloud.stay, Copy.Cloud.privacy].compactMap { $0 },
             undo: Copy.Sure.undo, reversible: false, destructive: false,
             warning: warning == true ? Copy.Cloud.history : nil)
    }

    var offersStart: Bool {
        available == true && repository?.isEmpty == false && branch?.isEmpty == false
    }

    func receipt(_ id: String?) -> CloudReceipt? {
        sessions?.first { $0.id == id }
    }
}
