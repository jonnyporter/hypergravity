import Foundation

/// The real helper. What it answers stands in docs/plan/files-contract.md.
final class FilesCalls: FilesService {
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

    private static func path(_ lines: DroppedLines) -> String {
        "/api/files/dropped/" + (lines.id.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? lines.id)
    }

    func dropped(in place: FilePlace) async throws -> [DroppedLines] {
        let all: AllDropped = try await api.send(method: "GET", path: "/api/files/dropped", queryItems: [place.query])
        return all.dropped
    }

    func putBack(_ lines: DroppedLines, _ file: FileKey) async throws -> PutBackAnswer {
        try await api.send(method: "POST", path: Self.path(lines) + "/back", queryItems: [file.place.query])
    }

    func letGo(_ lines: DroppedLines, _ file: FileKey) async throws {
        let _: Anything = try await api.send(method: "DELETE", path: Self.path(lines), queryItems: [file.place.query])
    }

    // MARK: Finding

    private struct Names: Decodable { let files: [FoundFile], more: Bool }
    private struct Words: Decodable { let places: [FoundLine], more: Bool }
    private struct Entries: Decodable { let entries: [FolderFile] }

    func names(_ query: String, in place: FilePlace, limit: Int) async throws -> Found<FoundFile> {
        let found: Names = try await api.send(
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

    // MARK: While files are open

    func watch(_ files: [FileKey: String]) async { await socket.watch(files) }
    func news() async -> AsyncStream<FilesNews> { await socket.news() }
}
