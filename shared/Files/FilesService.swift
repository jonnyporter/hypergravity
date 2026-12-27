import Foundation

// What the helper on the Mac does with files, as docs/plan/files-contract.md says it. The pages
// only know this protocol, so all of them can be tried with a made-up helper.

/// Where a file belongs: to the copy of a session, or to the folder of a project.
enum FilePlace: Hashable, Codable, Sendable {
    case session(String)
    case project(String)

    var query: URLQueryItem {
        switch self {
        case .session(let id): return URLQueryItem(name: "session", value: id)
        case .project(let folder): return URLQueryItem(name: "project", value: folder)
        }
    }
}

struct FileKey: Hashable, Codable, Sendable {
    var place: FilePlace
    /// From the folder of the place on, with `/`.
    var path: String

    var name: String { (path as NSString).lastPathComponent }
}

/// Lines beside which something has happened since the session began. Lines count from 1.
struct LineMark: Codable, Equatable, Sendable {
    enum Kind: String, Codable, Sendable { case new, changed, gone }

    var line: Int
    var count: Int
    var kind: Kind
    /// How many are gone above `line`.
    var lines: Int?
}

struct OpenedFile: Decodable, Equatable, Sendable {
    /// `env` has names with values. `secret` is any other file with keys, such as `server.pem`.
    /// Unknown kinds from newer helpers fall back to `.binary`.
    enum Kind: String, Codable, Sendable {
        case text, env, secret, picture, binary, large
        case pdf, table, document, audio, video, archive

        var isDocumentPreview: Bool {
            switch self {
            case .pdf, .table, .document, .audio, .video, .archive: return true
            case .text, .env, .secret, .picture, .binary, .large: return false
            }
        }
    }

    /// Why nobody can type in it. Only `alone` can be written all the same: it belongs to no
    /// project, so it is saved when somebody asks for it and not by itself.
    enum Reason: String, Decodable, Sendable {
        case large, binary, encoding, alone
        case readOnly = "read_only"
    }

    var path: String
    var kind: Kind
    var text: String?
    var version: String
    var canWrite = true
    var whyNot: Reason?
    var size = 0
    var isInCopy = false
    var isIgnored = false
    var isInGit = true
    var branch: String?
    var marks: [LineMark] = []
    var docMeta: DocumentMeta?

    enum CodingKeys: String, CodingKey {
        case path, kind, text, version, size, branch, marks
        case canWrite = "can_write", whyNot = "why_not", isInCopy = "is_in_copy", isIgnored = "is_ignored", isInGit = "is_in_git"
        case docMeta = "doc_meta"
    }

    init(path: String, kind: Kind, text: String?, version: String) {
        (self.path, self.kind, self.text, self.version) = (path, kind, text, version)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        kind = (try? c.decode(Kind.self, forKey: .kind)) ?? .binary
        text = try c.decodeIfPresent(String.self, forKey: .text)
        version = try c.decodeIfPresent(String.self, forKey: .version) ?? ""
        canWrite = try c.decodeIfPresent(Bool.self, forKey: .canWrite) ?? false
        whyNot = try? c.decodeIfPresent(Reason.self, forKey: .whyNot)
        size = try c.decodeIfPresent(Int.self, forKey: .size) ?? 0
        isInCopy = try c.decodeIfPresent(Bool.self, forKey: .isInCopy) ?? false
        isIgnored = try c.decodeIfPresent(Bool.self, forKey: .isIgnored) ?? false
        isInGit = try c.decodeIfPresent(Bool.self, forKey: .isInGit) ?? true
        branch = try c.decodeIfPresent(String.self, forKey: .branch)
        marks = try c.decodeIfPresent([LineMark].self, forKey: .marks) ?? []
        docMeta = try? c.decodeIfPresent(DocumentMeta.self, forKey: .docMeta)
    }
}

enum SaveAnswer: Equatable, Sendable {
    case saved(version: String, marks: [LineMark])
    /// Somebody else had changed other lines. `changes` turn what was sent into what is there.
    case merged(changes: [LineChange], version: String, marks: [LineMark], who: String?)
    /// Both changed the same lines. Nothing was written.
    case clash(theirs: String, version: String, who: String?)
    case baseNeeded
    case otherBranch(String)
}

extension SaveAnswer: Decodable {
    private enum CodingKeys: String, CodingKey { case state, version, marks, changes, who, theirs, branch }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let version = try c.decodeIfPresent(String.self, forKey: .version) ?? ""
        let marks = try c.decodeIfPresent([LineMark].self, forKey: .marks) ?? []
        let who = try c.decodeIfPresent(String.self, forKey: .who)
        switch try c.decode(String.self, forKey: .state) {
        case "saved": self = .saved(version: version, marks: marks)
        case "merged": self = .merged(changes: try c.decode([LineChange].self, forKey: .changes), version: version, marks: marks, who: who)
        case "clash": self = .clash(theirs: try c.decode(String.self, forKey: .theirs), version: version, who: who)
        case "base_needed": self = .baseNeeded
        case "other_branch": self = .otherBranch(try c.decodeIfPresent(String.self, forKey: .branch) ?? "")
        case let other: throw DecodingError.dataCorruptedError(forKey: .state, in: c, debugDescription: other)
        }
    }
}

/// Lines that a person typed and that somebody else took out. Without `lines` they are there
/// again, or were let go.
struct DroppedLines: Decodable, Equatable, Identifiable, Sendable {
    let id: String
    var path: String?
    let lines: [String]
    var who: String?
}

enum PutBackAnswer: Equatable, Sendable {
    case back
    /// Somebody has written something else in their place. Nothing was written. `mine` is the
    /// text with the lines in it, `base` the one with neither.
    case clash(mine: String, base: String, theirs: String, version: String, who: String?)
    /// They belong to a branch that is not there now.
    case otherBranch(String)
}

extension PutBackAnswer: Decodable {
    private enum CodingKeys: String, CodingKey { case state, version, who, theirs, mine, branch, places }
    private struct Place: Decodable { let theirs: [Int] }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        switch try c.decode(String.self, forKey: .state) {
        case "clash":
            let theirs = try c.decode(String.self, forKey: .theirs)
            // From the bottom to the top, so that the numbers stay right.
            let places = try c.decodeIfPresent([Place].self, forKey: .places) ?? []
            let gone = places.compactMap { $0.theirs.count == 2 ? LineChange(line: $0.theirs[0], count: $0.theirs[1], lines: []) : nil }.sorted { $0.line < $1.line }
            self = .clash(
                mine: try c.decode(String.self, forKey: .mine), base: Lines.join(Lines.applying(gone, to: Lines.split(theirs))), theirs: theirs,
                version: try c.decode(String.self, forKey: .version), who: try c.decodeIfPresent(String.self, forKey: .who)
            )
        case "other_branch": self = .otherBranch(try c.decodeIfPresent(String.self, forKey: .branch) ?? "")
        default: self = .back
        }
    }
}

/// What happened to a file that is open.
enum FileNews: Sendable {
    /// Without `changes` the file has to be opened again.
    case changed(from: String?, version: String, changes: [LineChange]?, marks: [LineMark], who: String?)
    case gone(to: String?)
    case branch(String)
    case dropped(DroppedLines)
}

enum FilesNews: Sendable {
    case about(FileKey, FileNews)
    /// The connection was away and is back. Anything may have happened.
    case connected
}

struct FoundFile: Decodable, Equatable, Identifiable, Sendable {
    let path: String
    /// The letters that matched.
    var at: [Int] = []
    var isChanged = false
    var kind: OpenedFile.Kind?
    var id: String { path }

    enum CodingKeys: String, CodingKey { case path, at, kind, isChanged = "is_changed" }
}

struct FoundLine: Decodable, Equatable, Identifiable, Sendable {
    let path: String
    let line: Int
    let text: String
    /// The first letter that matched, and how many.
    let at: [Int]
    var id: String { "\(path):\(line):\(at.first ?? 0)" }
}

struct Found<Item: Decodable & Sendable>: Sendable {
    var items: [Item]
    /// There is more than was asked for.
    var hasMore: Bool
}

struct FolderFile: Decodable, Equatable, Identifiable, Sendable {
    enum State: String, Decodable, Sendable { case new, changed }

    let name: String
    let path: String
    let isFolder: Bool
    var isIgnored = false
    var state: State?
    /// In bytes, and in seconds since 1970. An older helper says neither.
    var size: Int64?
    var changedAt: Double?
    /// It only came along with a message, and nobody has changed it.
    var isGiven: Bool?
    var id: String { path }

    enum CodingKeys: String, CodingKey {
        case name, path, state, size, isFolder = "is_folder", isIgnored = "is_ignored", changedAt = "changed_at", isGiven = "is_given"
    }
}

struct WordSearch: Equatable, Sendable {
    var words = ""
    var matchesCase = false
    var isPattern = false
    var isWhole = false
}

struct RawByteRange: Equatable, Sendable {
    let data: Data
    let start: Int64
    let totalSize: Int64?
    let contentType: String?
}

protocol FilesService: AnyObject, Sendable {
    func open(_ file: FileKey, asText: Bool) async throws -> OpenedFile
    func save(_ file: FileKey, _ text: String, basedOn version: String, base: String?) async throws -> SaveAnswer
    /// - Returns: the path as it is on the disk, like the two below.
    @discardableResult func make(_ file: FileKey, text: String, isFolder: Bool) async throws -> String
    @discardableResult func rename(_ file: FileKey, to path: String) async throws -> String
    @discardableResult func undo(_ id: String, in place: FilePlace) async throws -> String
    /// Into the Trash. What comes back takes it out again.
    func delete(_ file: FileKey) async throws -> String
    /// All in this place that nobody has put back or let go yet.
    func dropped(in place: FilePlace) async throws -> [DroppedLines]
    func putBack(_ lines: DroppedLines, _ file: FileKey) async throws -> PutBackAnswer
    func letGo(_ lines: DroppedLines, _ file: FileKey) async throws

    func names(_ query: String, in place: FilePlace, limit: Int) async throws -> Found<FoundFile>
    func words(_ search: WordSearch, in place: FilePlace, limit: Int) async throws -> Found<FoundLine>
    func folder(_ file: FileKey) async throws -> [FolderFile]

    /// Paged table rows, read-only archive listings/entries, and raw byte streaming for previews.
    func table(_ file: FileKey, sheet: String?, offset: Int, limit: Int) async throws -> TablePage
    func archive(_ file: FileKey, offset: Int, limit: Int) async throws -> ArchivePage
    func archiveEntry(_ file: FileKey, member: String) async throws -> ArchiveEntryContent
    func rawRange(_ file: FileKey, start: Int64, length: Int) async throws -> RawByteRange
    func downloadRaw(_ file: FileKey, expectedSize: Int64?, onProgress: (@Sendable (Int64, Int64?) -> Void)?) async throws -> URL

    /// Which files are open, each with the version that is shown. News about them come in `news`.
    func watch(_ files: [FileKey: String]) async
    /// One stream for each who listens.
    func news() async -> AsyncStream<FilesNews>
}

extension FilesService {
    func table(_ file: FileKey, sheet: String?, offset: Int, limit: Int) async throws -> TablePage {
        throw APIError.serverError(statusCode: 404, message: Copy.Docs.updateMacForPreviews)
    }

    func archive(_ file: FileKey, offset: Int, limit: Int) async throws -> ArchivePage {
        throw APIError.serverError(statusCode: 404, message: Copy.Docs.updateMacForPreviews)
    }

    func archiveEntry(_ file: FileKey, member: String) async throws -> ArchiveEntryContent {
        throw APIError.serverError(statusCode: 404, message: Copy.Docs.updateMacForPreviews)
    }

    func rawRange(_ file: FileKey, start: Int64, length: Int) async throws -> RawByteRange {
        throw APIError.serverError(statusCode: 404, message: Copy.Docs.updateMacForPreviews)
    }

    func downloadRaw(_ file: FileKey, expectedSize: Int64?, onProgress: (@Sendable (Int64, Int64?) -> Void)?) async throws -> URL {
        throw APIError.serverError(statusCode: 404, message: Copy.Docs.updateMacForPreviews)
    }
}
