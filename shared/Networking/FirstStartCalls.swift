import Foundation

/// Result of loading suggested folders while distinguishing an older helper (404).
struct SuggestedFoldersResult: Equatable, Sendable {
    var folders: [SuggestedFolder]
    var looking: Bool
    var isSupported: Bool
}

/// Result of loading starter sentences while distinguishing an older helper (404).
struct FolderStartersResult: Equatable, Sendable {
    var response: FolderStartersResponse
    var isSupported: Bool

    var starters: [FolderStarter] { response.starters }
}

/// First-start routes on the Mac helper. Keeping them behind a protocol lets tests supply a
/// made-up helper and exercise 404 fallbacks without a network.
protocol FirstStartHelper: AnyObject, Sendable {
    func fetchSuggestedFolders() async throws -> SuggestedFoldersResponse
    func fetchFolderStarters(path: String) async throws -> FolderStartersResponse
    func fetchWorkspaces(path: String?) async throws -> WorkspaceResponse
}

extension FirstStartHelper {
    /// Loads suggested folders, falling back on 404 to recent paths and optionally `quick_paths`.
    func loadSuggestedFolders(
        fallbackPaths: [String] = [],
        useQuickPaths: Bool = false
    ) async throws -> SuggestedFoldersResult {
        do {
            let response = try await fetchSuggestedFolders()
            return SuggestedFoldersResult(
                folders: response.folders,
                looking: response.looking,
                isSupported: true
            )
        } catch let error as APIError where error.statusCode == 404 {
            let quickPaths: [QuickPath]
            if useQuickPaths && fallbackPaths.allSatisfy({ $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }) {
                do {
                    quickPaths = try await fetchWorkspaces(path: nil).quickPaths
                } catch let fallbackError where fallbackError.isCancellation {
                    throw fallbackError
                } catch let fallbackError as APIError where fallbackError.statusCode == 401 {
                    throw fallbackError
                } catch {
                    quickPaths = []
                }
            } else {
                quickPaths = []
            }
            return SuggestedFoldersResult(
                folders: FirstStartState.fallbackFolders(from: fallbackPaths, quickPaths: quickPaths),
                looking: false,
                isSupported: false
            )
        }
    }

    /// Loads folder starters, falling back to three deterministic starters on a missing-route 404.
    func loadFolderStarters(
        for path: String,
        kind: SuggestedFolder.Kind = .other,
        openFiles: Int? = nil,
        hasChecks: Bool = false
    ) async throws -> FolderStartersResult {
        do {
            let response = try await fetchFolderStarters(path: path)
            return FolderStartersResult(response: response, isSupported: true)
        } catch let error as APIError where error.isMissingRoute {
            return FolderStartersResult(
                response: FirstStartState.fallbackStarters(
                    for: path,
                    kind: kind,
                    openFiles: openFiles,
                    hasChecks: hasChecks
                ),
                isSupported: false
            )
        }
    }
}

extension APIClient: FirstStartHelper {
    func fetchSuggestedFolders() async throws -> SuggestedFoldersResponse {
        try await send(method: "GET", path: "/api/workspaces/suggested", timeout: 10)
    }

    func fetchFolderStarters(path: String) async throws -> FolderStartersResponse {
        try await send(
            method: "GET",
            path: "/api/workspaces/starters",
            queryItems: [URLQueryItem(name: "path", value: path)],
            timeout: 10
        )
    }
}
