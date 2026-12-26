import Foundation

/// Multi-repository helper routes. `WorkCalls.swift` conforms `APIClient`.
protocol MultiRepoHelper: AnyObject, Sendable {
    func fetchProjectRepos(path: String) async throws -> ProjectReposSnapshot
    func updateProjectRepos(_ choices: [ProjectRepoChoice], path: String) async throws -> ProjectReposSnapshot
    func fetchMultiRepoChanges(sessionID: String, ignoreSpace: Bool) async throws -> MultiRepoChangesResponse
    func fetchMultiRepoChecks(sessionID: String) async throws -> MultiRepoChecksResponse
    func fetchClash(sessionID: String, repo: String?, with other: String?) async throws -> ClashDetail
    func commitRepos(sessionID: String, _ request: MultiRepoCommitRequest) async throws -> MultiRepoCommitResponse
    func pushAll(sessionID: String, _ request: PushAllRequest) async throws -> PushAllResponse
    func openPullRequests(sessionID: String, _ request: MultiRepoPullRequestsRequest) async throws -> MultiRepoPullRequestsResponse
    func undoMerge(sessionID: String, _ request: UndoMergeRequest) async throws -> UndoMergeResponse
    func landRepos(sessionID: String, _ request: MultiRepoLandRequest) async throws -> Work?
}
