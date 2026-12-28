import Foundation

extension APIClient {
    func cloudFolders() async throws -> [String] {
        try await send(method: "GET", path: "/api/cloud/folders")
    }

    func cloudProject(_ folder: String, inspect: Bool = false) async throws -> CloudProject {
        struct Query: Encodable { let folder: String; let inspect: Bool }
        return try await send(method: "POST", path: "/api/cloud/list", body: Query(folder: folder, inspect: inspect), timeout: 120)
    }

    func pushCloud(_ folder: String, project: CloudProject) async throws {
        guard let repository = project.repository, let branch = project.branch else { throw APIError.notConfigured }
        let body = ["folder": folder, "repository": repository, "branch": branch]
        let _: [String: String] = try await send(method: "POST", path: "/api/cloud/push", body: body, timeout: 320)
    }

    func startCloud(_ folder: String, project: CloudProject, text: String, agree: Bool) async throws -> CloudReceipt {
        struct Body: Encodable {
            let folder, repository, branch, text: String
            let agree: Bool
        }
        guard project.offersStart, let repository = project.repository, let branch = project.branch,
              project.agreed == true || agree else { throw APIError.notConfigured }
        let body = Body(folder: folder, repository: repository, branch: branch, text: text, agree: agree)
        return try await send(method: "POST", path: "/api/cloud/start", body: body, timeout: 240)
    }

    func sendCloud(_ id: String, text: String) async throws -> CloudReceipt {
        try await send(method: "POST", path: "/api/cloud/send", body: ["id": id, "text": text], timeout: 90)
    }

    func bringCloud(_ id: String, branch: String, commit: String?) async throws -> SessionSummary {
        var body = ["id": id, "branch": branch]
        body["commit"] = commit
        return try await send(method: "POST", path: "/api/cloud/bring", body: body, timeout: 360)
    }
}
