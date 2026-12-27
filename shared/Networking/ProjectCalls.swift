import Foundation

/// Route availability discovered when calling project endpoints on older helpers.
struct ProjectCapabilities: Equatable, Sendable {
    var projects = true
    var initGit = true
    var checkpoints = true
}

/// Result of listing projects while distinguishing an older helper (404) from an empty list.
struct ProjectListResult: Equatable, Sendable {
    var projects: [ProjectRow]
    var isSupported: Bool
}

extension APIError {
    /// FastAPI sends a bare Not Found for an unregistered route. Older helpers may send no body.
    var isMissingRoute: Bool {
        guard case let .serverError(statusCode, message) = self, statusCode == 404 else { return false }
        let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty || trimmed.caseInsensitiveCompare("Not Found") == .orderedSame
    }
}

/// Project routes on the Mac helper. `ProjectWork` talks only through this protocol so tests can
/// supply a made-up helper.
protocol ProjectHelper: AnyObject, Sendable {
    func fetchProjects() async throws -> [ProjectRow]
    func fetchProject(path: String) async throws -> ProjectPicture
    func changeProject(_ change: ProjectChange, path: String) async throws -> ProjectPicture
    func fetchPiece(_ id: String, project path: String) async throws -> WorkPiece
    func setChecksByItself(_ isOn: Bool, project path: String) async throws
    func initProjectGit(path: String) async throws -> ProjectPicture
    func fetchRunning() async throws -> [ProjectProgram]
    func stopProgram(pid: Int, startedAt: String, force: Bool) async throws -> StoppedProgram
    func fetchCheckpoints(path: String) async throws -> [ProjectCheckpoint]
    func saveCheckpoint(label: String?, path: String) async throws -> ProjectCheckpoint
    func saveCheckpoint(label: String?, path: String, ignored: [String]?) async throws -> ProjectCheckpoint
    func previewCheckpoint(id: String, files: [String]?, path: String) async throws -> ProjectCheckpointPreview
    func restoreCheckpoint(id: String, files: [String]?, isUndo: Bool, path: String) async throws -> ProjectCheckpointRestore
    func carryOut(_ step: Work.Action, sessionID: String, shown work: Work?, message: String?) async throws -> Work?
    func cleanUpSession(id: String) async throws -> Work?
}

extension ProjectHelper {
    func saveCheckpoint(label: String?, path: String, ignored: [String]?) async throws -> ProjectCheckpoint {
        try await saveCheckpoint(label: label, path: path)
    }

    /// Treats any 404 from `/api/projects` as an older helper because that route takes no path.
    func fetchProjectList() async throws -> ProjectListResult {
        do {
            return ProjectListResult(projects: try await fetchProjects(), isSupported: true)
        } catch let error as APIError where error.statusCode == 404 {
            return ProjectListResult(projects: [], isSupported: false)
        }
    }
}

private struct ProjectsResponse: Decodable {
    var projects: [ProjectRow] = []

    enum CodingKeys: CodingKey { case projects }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        projects = c.kindly(all: .projects)
    }
}

private struct RunningResponse: Decodable {
    var programs: [ProjectProgram] = []

    enum CodingKeys: CodingKey { case programs }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        programs = c.kindly(all: .programs)
    }
}

private struct CheckpointsResponse: Decodable {
    var checkpoints: [ProjectCheckpoint] = []

    enum CodingKeys: CodingKey { case checkpoints }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        checkpoints = c.kindly(all: .checkpoints)
    }
}

private struct EmptyObjectBody: Encodable {}

private struct CheckpointLabelBody: Encodable {
    let label: String?

    let ignored: [String]?

    enum CodingKeys: CodingKey { case label, ignored }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(label, forKey: .label)
        try c.encodeIfPresent(ignored, forKey: .ignored)
    }
}

private struct CheckpointFilesBody: Encodable {
    let files: [String]?

    enum CodingKeys: CodingKey { case files }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(files, forKey: .files)
    }
}

private struct CheckpointRestoreBody: Encodable {
    let files: [String]?
    let isUndo: Bool

    enum CodingKeys: String, CodingKey {
        case files
        case isUndo = "is_undo"
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(files, forKey: .files)
        try c.encode(isUndo, forKey: .isUndo)
    }
}

private struct StopProgramBody: Encodable {
    let pid: Int
    let startedAt: String
    let force: Bool

    enum CodingKeys: String, CodingKey {
        case pid, force
        case startedAt = "started_at"
    }
}

enum ProjectPath {
    /// Checks that an ID is a single path segment without pre-encoding it, because
    /// `APIClient.transfer` assigns `path` to `URLComponents.path` and encodes it once.
    static func segment(_ raw: String) throws -> String {
        guard !raw.isEmpty,
              raw != ".",
              raw != "..",
              !raw.contains("/"),
              !raw.contains("\\") else {
            throw APIError.invalidURL(raw)
        }
        return raw
    }

    static func checkpointPreview(id: String) throws -> String {
        "/api/project/checkpoints/\(try segment(id))/preview"
    }

    static func checkpointRestore(id: String) throws -> String {
        "/api/project/checkpoints/\(try segment(id))/restore"
    }

    static func cleanUpSession(id: String) throws -> String {
        "/api/sessions/\(try segment(id))/clean-up"
    }
}

extension APIClient: ProjectHelper {
    func fetchProjects() async throws -> [ProjectRow] {
        let answer: ProjectsResponse = try await send(method: "GET", path: "/api/projects", timeout: 15)
        return answer.projects
    }

    func fetchProject(path: String) async throws -> ProjectPicture {
        try await send(
            method: "GET",
            path: "/api/project",
            queryItems: [URLQueryItem(name: "path", value: path)],
            timeout: 30
        )
    }

    func changeProject(_ change: ProjectChange, path: String) async throws -> ProjectPicture {
        try await send(
            method: "PATCH",
            path: "/api/project",
            queryItems: [URLQueryItem(name: "path", value: path)],
            body: change,
            timeout: 30
        )
    }

    func initProjectGit(path: String) async throws -> ProjectPicture {
        try await send(
            method: "POST",
            path: "/api/project/init",
            queryItems: [URLQueryItem(name: "path", value: path)],
            body: EmptyObjectBody(),
            timeout: 30
        )
    }

    func fetchRunning() async throws -> [ProjectProgram] {
        let answer: RunningResponse = try await send(method: "GET", path: "/api/running", timeout: 20)
        return answer.programs
    }

    func stopProgram(pid: Int, startedAt: String, force: Bool) async throws -> StoppedProgram {
        try await send(
            method: "POST",
            path: "/api/running/stop",
            body: StopProgramBody(pid: pid, startedAt: startedAt, force: force),
            timeout: 30
        )
    }

    func fetchCheckpoints(path: String) async throws -> [ProjectCheckpoint] {
        let answer: CheckpointsResponse = try await send(
            method: "GET",
            path: "/api/project/checkpoints",
            queryItems: [URLQueryItem(name: "path", value: path)],
            timeout: 30
        )
        return answer.checkpoints
    }

    func saveCheckpoint(label: String?, path: String) async throws -> ProjectCheckpoint {
        try await saveCheckpoint(label: label, path: path, ignored: nil)
    }

    func saveCheckpoint(label: String?, path: String, ignored: [String]?) async throws -> ProjectCheckpoint {
        try await send(
            method: "POST",
            path: "/api/project/checkpoints",
            queryItems: [URLQueryItem(name: "path", value: path)],
            body: CheckpointLabelBody(label: label, ignored: ignored),
            timeout: 60
        )
    }

    func previewCheckpoint(id: String, files: [String]?, path: String) async throws -> ProjectCheckpointPreview {
        try await send(
            method: "POST",
            path: try ProjectPath.checkpointPreview(id: id),
            queryItems: [URLQueryItem(name: "path", value: path)],
            body: CheckpointFilesBody(files: files),
            timeout: 60
        )
    }

    func restoreCheckpoint(id: String, files: [String]?, isUndo: Bool, path: String) async throws -> ProjectCheckpointRestore {
        try await send(
            method: "POST",
            path: try ProjectPath.checkpointRestore(id: id),
            queryItems: [URLQueryItem(name: "path", value: path)],
            body: CheckpointRestoreBody(files: files, isUndo: isUndo),
            timeout: 120
        )
    }

    func cleanUpSession(id: String) async throws -> Work? {
        let answer: WorkAnswer = try await send(
            method: "POST",
            path: try ProjectPath.cleanUpSession(id: id),
            timeout: 60
        )
        return answer.work
    }
}
