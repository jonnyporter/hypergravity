import Foundation

/// The real helper. What it answers stands in docs/plan/files-contract.md.
final class FilesCalls: FilesService, EnvService {
    private let api: APIClient
    private let socket: FilesSocket

    init(_ api: APIClient) {
        self.api = api
        socket = FilesSocket(api)
    }

    /// The network may be back, or the app is in front again.
    func wake() { Task { [socket] in await socket.wake() } }

    // MARK: One file

    func open(_ file: FileKey, asText: Bool) async throws -> OpenedFile {
        let path = [URLQueryItem(name: "path", value: file.path)] + (asText ? [URLQueryItem(name: "as_text", value: "true")] : [])
        return try await api.send(method: "GET", path: "/api/files/open", queryItems: [file.place.query] + path)
    }

    private struct Save: Encodable {
        let path, text, version: String
        let base: String?
        enum CodingKeys: String, CodingKey { case path, text, base, version = "based_on" }
    }

    func save(_ file: FileKey, _ text: String, basedOn version: String, base: String?) async throws -> SaveAnswer {
        try await api.send(method: "PUT", path: "/api/files/save", queryItems: [file.place.query], body: Save(path: file.path, text: text, version: version, base: base))
    }

    private struct Where: Decodable { let path: String }
    private struct Taken: Decodable { let undo: String }

    private struct New: Encodable {
        let path, text: String
        let isFolder: Bool
        enum CodingKeys: String, CodingKey { case path, text, isFolder = "is_folder" }
    }

    func make(_ file: FileKey, text: String, isFolder: Bool) async throws -> String {
        let made: Where = try await api.send(
            method: "POST", path: "/api/files/new", queryItems: [file.place.query], body: New(path: file.path, text: text, isFolder: isFolder)
        )
        return made.path
    }

    func rename(_ file: FileKey, to path: String) async throws -> String {
        let new: Where = try await api.send(method: "POST", path: "/api/files/rename", queryItems: [file.place.query], body: ["path": file.path, "to": path])
        return new.path
    }

    func undo(_ id: String, in place: FilePlace) async throws -> String {
        let back: Where = try await api.send(method: "POST", path: "/api/files/undo", queryItems: [place.query], body: ["undo": id])
        return back.path
    }

    func delete(_ file: FileKey) async throws -> String {
        let taken: Taken = try await api.send(method: "POST", path: "/api/files/delete", queryItems: [file.place.query], body: ["path": file.path])
        return taken.undo
    }

    // MARK: Lines that somebody took out

    private struct AllDropped: Decodable { let dropped: [DroppedLines] }
    private struct Anything: Decodable { init(from decoder: Decoder) {} }

    func dropped(in place: FilePlace) async throws -> [DroppedLines] {
        let all: AllDropped = try await api.send(method: "GET", path: "/api/files/dropped", queryItems: [place.query])
        return all.dropped
    }

    func putBack(_ lines: DroppedLines, _ file: FileKey) async throws -> PutBackAnswer {
        let path = try APIClient.safePathSegment(lines.id, under: "/api/files/dropped") + "/back"
        return try await api.send(method: "POST", path: path, queryItems: [file.place.query])
    }

    func letGo(_ lines: DroppedLines, _ file: FileKey) async throws {
        let path = try APIClient.safePathSegment(lines.id, under: "/api/files/dropped")
        let _: Anything = try await api.send(method: "DELETE", path: path, queryItems: [file.place.query])
    }

    // MARK: Finding

    private struct FoundNames: Decodable { let files: [FoundFile], more: Bool }
    private struct Words: Decodable { let places: [FoundLine], more: Bool }
    private struct Entries: Decodable { let entries: [FolderFile] }

    func names(_ query: String, in place: FilePlace, limit: Int) async throws -> Found<FoundFile> {
        let found: FoundNames = try await api.send(
            method: "GET", path: "/api/files/names",
            queryItems: [place.query, URLQueryItem(name: "query", value: query), URLQueryItem(name: "limit", value: String(limit))]
        )
        return Found(items: found.files, hasMore: found.more)
    }

    func words(_ search: WordSearch, in place: FilePlace, limit: Int) async throws -> Found<FoundLine> {
        let choices = [("case", search.matchesCase), ("regex", search.isPattern), ("whole", search.isWhole)].filter(\.1).map { URLQueryItem(name: $0.0, value: "true") }
        let found: Words = try await api.send(
            method: "GET", path: "/api/files/words",
            queryItems: [place.query, URLQueryItem(name: "query", value: search.words), URLQueryItem(name: "limit", value: String(limit))] + choices
        )
        return Found(items: found.places, hasMore: found.more)
    }

    func folder(_ file: FileKey) async throws -> [FolderFile] {
        let path = file.path.isEmpty ? [] : [URLQueryItem(name: "path", value: file.path)]
        let found: Entries = try await api.send(method: "GET", path: "/api/files/folder", queryItems: [file.place.query] + path)
        return found.entries
    }

    // MARK: Document, table, archive, and raw previews

    func table(_ file: FileKey, sheet: String?, offset: Int, limit: Int) async throws -> TablePage {
        var items = [
            file.place.query,
            URLQueryItem(name: "path", value: file.path),
            URLQueryItem(name: "offset", value: String(max(0, offset))),
            URLQueryItem(name: "limit", value: String(max(1, min(limit, 500)))),
        ]
        if let sheet, !sheet.isEmpty {
            items.append(URLQueryItem(name: "sheet", value: sheet))
        }
        return try await api.send(method: "GET", path: "/api/files/table", queryItems: items, timeout: 30)
    }

    func archive(_ file: FileKey, offset: Int, limit: Int) async throws -> ArchivePage {
        let items = [
            file.place.query,
            URLQueryItem(name: "path", value: file.path),
            URLQueryItem(name: "offset", value: String(max(0, offset))),
            URLQueryItem(name: "limit", value: String(max(1, min(limit, 500)))),
        ]
        return try await api.send(method: "GET", path: "/api/files/archive", queryItems: items, timeout: 30)
    }

    func archiveEntry(_ file: FileKey, member: String) async throws -> ArchiveEntryContent {
        let items = [
            file.place.query,
            URLQueryItem(name: "path", value: file.path),
            URLQueryItem(name: "member", value: member),
        ]
        var entry: ArchiveEntryContent = try await api.send(method: "GET", path: "/api/files/archive/entry", queryItems: items, timeout: 30)
        entry.path = file.path
        return entry
    }

    func rawRange(_ file: FileKey, start: Int64, length: Int) async throws -> RawByteRange {
        try await api.fetchByteRange(
            path: "/api/files/raw",
            queryItems: [file.place.query, URLQueryItem(name: "path", value: file.path)],
            start: start,
            length: length,
            timeout: 30
        )
    }

    func downloadRaw(
        _ file: FileKey,
        expectedSize: Int64?,
        onProgress: (@Sendable (Int64, Int64?) -> Void)?
    ) async throws -> URL {
        let ext = (file.path as NSString).pathExtension
        return try await api.downloadFile(
            path: "/api/files/raw",
            queryItems: [file.place.query, URLQueryItem(name: "path", value: file.path)],
            fileExtension: ext,
            expectedSize: expectedSize,
            maxBytes: RawDownloadPolicy.hardCapBytes,
            onProgress: onProgress
        )
    }

    // MARK: Names with values

    func env(in place: FilePlace) async throws -> EnvPlace { try await api.send(method: "GET", path: "/api/env", queryItems: [place.query]) }

    private struct Value: Decodable { let value: String }

    func value(of name: String, in file: FileKey) async throws -> String {
        let value: Value = try await api.send(method: "POST", path: "/api/env/show", queryItems: [file.place.query], body: ["path": file.path, "name": name])
        return value.value
    }

    private struct Change: Encodable {
        let path: String
        let set: [String: String]
        let remove: [String]
        let take: [String: String]
        let everywhere: [String]
        let onlyNew: Bool
        enum CodingKeys: String, CodingKey { case path, set, remove, take, everywhere, onlyNew = "only_new" }
    }

    func change(_ file: FileKey, _ change: EnvChange) async throws -> EnvAnswer {
        try await api.send(
            method: "POST", path: "/api/env/save", queryItems: [file.place.query],
            body: Change(path: file.path, set: change.set, remove: change.remove, take: change.take, everywhere: change.everywhere, onlyNew: change.isOnlyNew)
        )
    }

    private struct Pasted: Encodable { let path, text: String, replaces: [String] }

    func paste(_ text: String, into file: FileKey, replacing: [String]) async throws -> EnvAnswer {
        try await api.send(method: "POST", path: "/api/env/paste", queryItems: [file.place.query], body: Pasted(path: file.path, text: text, replaces: replacing))
    }

    func makeEnv(in place: FilePlace) async throws {
        let _: Anything = try await api.send(method: "POST", path: "/api/env/make", queryItems: [place.query], body: [String: String]())
    }

    func keptEnv(in place: FilePlace) async throws -> [KeptEnv] { try await api.send(method: "GET", path: "/api/env/kept", queryItems: [place.query]) }

    private struct Names: Encodable {
        let names: [String]?
        enum CodingKeys: CodingKey { case names }
        // `null` means all of them, so it has to be said.
        func encode(to encoder: Encoder) throws {
            var box = encoder.container(keyedBy: CodingKeys.self)
            try box.encode(names, forKey: .names)
        }
    }

    func putBackEnv(_ id: String, _ names: [String]?, in place: FilePlace) async throws {
        let path = try APIClient.safePathSegment(id, under: "/api/env/kept") + "/back"
        let _: Anything = try await api.send(method: "POST", path: path, queryItems: [place.query], body: Names(names: names))
    }

    private struct Given: Encodable { let value: String?, refused: Bool? }

    func answer(_ secret: SecretRequest, _ value: String?) async throws {
        let path = try APIClient.safePathSegment(secret.id, under: "/api/secrets")
        let _: Anything = try await api.send(method: "POST", path: path, body: Given(value: value, refused: value == nil ? true : nil))
    }

    // MARK: While files are open

    func watch(_ files: [FileKey: String]) async { await socket.watch(files) }
    func news() async -> AsyncStream<FilesNews> { await socket.news() }
}

extension APIClient {
    /// The page of a tool's app, checked by the helper.
    func mcpApp(serverID: String, uri: String, sessionID: String) async throws -> MCPAppDescriptor {
        try await send(
            method: "GET", path: "/api/tools/mcp-app",
            queryItems: [URLQueryItem(name: "server", value: serverID), URLQueryItem(name: "uri", value: uri), URLQueryItem(name: "session", value: sessionID)]
        )
    }
}

struct AppToolReply: Decodable, Sendable {
    let status: String
    let output: String
}

extension APIClient {
    private struct AppCall: Encodable {
        let session, server, uri, tool, arguments: String
    }

    func callAppTool(_ request: SandboxToolRequest, uri: String, session: String) async throws -> AppToolReply {
        let call = AppCall(session: session, server: request.serverID, uri: uri,
                           tool: request.toolName, arguments: request.argumentsJSON)
        return try await send(method: "POST", path: "/api/tools/mcp-app/call", body: call, timeout: 250)
    }
}
