#if DEBUG || HG_TESTING
import Foundation

/// A helper that only exists in memory. It keeps to the contract, can be slow, can fail, and
/// lets a test write into a file as an agent does.
actor MadeUpFiles: FilesService {
    struct File {
        /// As the bytes are on the disk: with a BOM, other line ends and all.
        var raw: String
        var mode = 0o644
        /// What the session began with.
        var first: String
        var kind = OpenedFile.Kind.text
        var whyNot: OpenedFile.Reason?
        var isInCopy = true
        var isIgnored = false
    }

    private(set) var files: [FileKey: File] = [:]
    private var versions: [String: String] = [:]
    private var trash: [String: (FileKey, File)] = [:]
    private var listeners: [UUID: AsyncStream<FilesNews>.Continuation] = [:]
    private(set) var watched: [FileKey: String] = [:]
    private(set) var saves = 0

    /// How long each answer takes.
    var delay = Duration.zero
    /// The next answers fail with these.
    var failures: [APIError] = []
    /// Forgets the texts of versions at once, so that it has to ask for them.
    var forgets = false
    var branch = "session/dates"

    init(_ files: [FileKey: File] = [:]) { self.files = files }

    func set(delay: Duration) { self.delay = delay }
    func set(failures: [APIError]) { self.failures = failures }
    func set(forgets: Bool) { self.forgets = forgets }

    static func file(_ text: String, _ change: (inout File) -> Void = { _ in }) -> File {
        var file = File(raw: text, first: text)
        change(&file)
        return file
    }

    func put(_ key: FileKey, _ file: File) { files[key] = file }

    // MARK: Letters and line ends

    static func plain(_ raw: String) -> String {
        var text = raw.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n")
        if text.unicodeScalars.first == "\u{FEFF}" { text.unicodeScalars.removeFirst() }
        return text
    }

    private static func raw(_ text: String, like old: String) -> String {
        let end = old.contains("\r\n") ? "\r\n" : "\n"
        return (old.unicodeScalars.first == "\u{FEFF}" ? "\u{FEFF}" : "") + text.replacingOccurrences(of: "\n", with: end)
    }

    static func version(_ raw: String) -> String {
        String(raw.utf8.reduce(into: UInt64(0xcbf2_9ce4_8422_2325)) { $0 = ($0 ^ UInt64($1)) &* 0x0000_0100_0000_01b3 }, radix: 16)
    }

    func text(_ key: FileKey) -> String { files[key].map { Self.plain($0.raw) } ?? "" }

    /// The marks at the places of the new text.
    private func marks(_ key: FileKey) -> [LineMark] {
        guard let file = files[key] else { return [] }
        return Lines.pieces(from: Lines.split(Self.plain(file.first)), to: Lines.split(Self.plain(file.raw))).map { piece in
            if piece.new.isEmpty { return LineMark(line: piece.new.lowerBound + 1, count: 0, kind: .gone, lines: piece.old.count) }
            return LineMark(line: piece.new.lowerBound + 1, count: piece.new.count, kind: piece.old.isEmpty ? .new : .changed)
        }
    }

    // MARK: Answers

    private func wait() async throws {
        if delay > .zero { try? await Task.sleep(for: delay) }
        if !failures.isEmpty { throw failures.removeFirst() }
    }

    func open(_ key: FileKey, asText: Bool) async throws -> OpenedFile {
        try await wait()
        guard let file = files[key] else { throw APIError.serverError(statusCode: 404, message: "\(key.name) is not there.") }
        let text = Self.plain(file.raw), version = Self.version(file.raw)
        if !forgets { versions[version] = text }
        let shows = file.kind == .text || asText && (file.kind == .env || file.kind == .secret)
        var opened = OpenedFile(path: key.path, kind: file.kind, text: shows ? text : nil, version: version)
        opened.canWrite = file.whyNot == nil || file.whyNot == .alone
        opened.whyNot = file.whyNot
        opened.size = file.raw.utf8.count
        opened.isInCopy = file.isInCopy
        opened.isIgnored = file.isIgnored
        opened.branch = branch
        opened.marks = marks(key)
        return opened
    }

    func save(_ key: FileKey, _ text: String, basedOn version: String, base: String?) async throws -> SaveAnswer {
        try await wait()
        saves += 1
        guard let file = files[key] else { throw APIError.serverError(statusCode: 404, message: "\(key.name) is not there.") }
        let disk = Self.plain(file.raw), now = Self.version(file.raw)
        if version == now, base == nil || base == disk {
            write(key, text, from: now, who: nil)
            return .saved(version: Self.version(files[key]!.raw), marks: marks(key))
        }
        guard let start = base ?? versions[version] else { return .baseNeeded }
        let merge = Merge(base: Lines.split(start), mine: Lines.split(text), theirs: Lines.split(disk))
        guard merge.isClean else { return .clash(theirs: disk, version: now, who: "Codex") }
        let changes = merge.changes()
        write(key, Lines.join(Lines.applying(changes, to: merge.mine)), from: now, who: nil)
        return .merged(changes: changes, version: Self.version(files[key]!.raw), marks: marks(key), who: "Codex")
    }

    /// Somebody writes the file: an agent when there is a name.
    func write(_ key: FileKey, _ text: String, from: String? = nil, who: String?) {
        guard let file = files[key] else { return }
        let old = Self.plain(file.raw), before = Self.version(file.raw)
        files[key]!.raw = Self.raw(text, like: file.raw)
        let now = Self.version(files[key]!.raw)
        if !forgets { versions[now] = text }
        guard now != before, watched[key] != nil else { return }
        let changes = Lines.changes(from: Lines.split(old), to: Lines.split(text))
        tell(key, .changed(from: before, version: now, changes: changes, marks: marks(key), who: who))
    }

    /// Changes the lines as they are now, in one step, so that nothing gets in between.
    func change(_ key: FileKey, who: String?, _ change: @Sendable (inout [String]) -> Void) {
        var lines = Lines.split(text(key))
        change(&lines)
        write(key, Lines.join(lines), who: who)
    }

    func tell(_ key: FileKey, _ news: FileNews) { listeners.values.forEach { $0.yield(.about(key, news)) } }
    func tellConnected() { listeners.values.forEach { $0.yield(.connected) } }

    func watch(_ files: [FileKey: String]) { watched = files }

    func news() -> AsyncStream<FilesNews> {
        AsyncStream { continuation in
            let id = UUID()
            listeners[id] = continuation
            continuation.onTermination = { [weak self] _ in Task { await self?.stop(id) } }
        }
    }

    private func stop(_ id: UUID) { listeners[id] = nil }

    func make(_ key: FileKey, text: String, isFolder: Bool) async throws -> String {
        try await wait()
        guard files[key] == nil else { throw APIError.serverError(statusCode: 400, message: "\(key.name) is there already.") }
        if !isFolder { files[key] = File(raw: text, first: "") }
        return key.path
    }

    func rename(_ key: FileKey, to path: String) async throws -> String {
        try await wait()
        guard let file = files.removeValue(forKey: key) else { throw APIError.serverError(statusCode: 404, message: "") }
        files[FileKey(place: key.place, path: path)] = file
        tell(key, .gone(to: path))
        return path
    }

    func delete(_ key: FileKey) async throws -> String {
        try await wait()
        guard let file = files.removeValue(forKey: key) else { throw APIError.serverError(statusCode: 404, message: "") }
        trash[key.path] = (key, file)
        tell(key, .gone(to: nil))
        return key.path
    }

    func undo(_ id: String, in place: FilePlace) async throws -> String {
        guard let (key, file) = trash.removeValue(forKey: id) else { throw APIError.serverError(statusCode: 404, message: "") }
        files[key] = file
        tell(key, .changed(from: nil, version: Self.version(file.raw), changes: nil, marks: marks(key), who: nil))
        return key.path
    }

    func putBack(_ lines: DroppedLines, _ key: FileKey) async throws -> SaveAnswer {
        try await wait()
        write(key, text(key) + Lines.join(lines.lines) + "\n", who: nil)
        return .saved(version: Self.version(files[key]!.raw), marks: marks(key))
    }

    func letGo(_ lines: DroppedLines, _ key: FileKey) async throws { try await wait() }

    // MARK: Finding

    func names(_ query: String, in place: FilePlace, limit: Int) async throws -> Found<FoundFile> {
        try await wait()
        let words = query.lowercased()
        let found = files.keys.filter { $0.place == place }.sorted { $0.path < $1.path }.compactMap { key -> FoundFile? in
            var at: [Int] = [], rest = words[...]
            for (index, letter) in key.path.lowercased().enumerated() where letter == rest.first { at.append(index); rest.removeFirst() }
            return rest.isEmpty ? FoundFile(path: key.path, at: at, isChanged: files[key]!.first != files[key]!.raw) : nil
        }
        return Found(items: Array(found.prefix(limit)), hasMore: found.count > limit)
    }

    func words(_ search: WordSearch, in place: FilePlace, limit: Int) async throws -> Found<FoundLine> {
        try await wait()
        var found: [FoundLine] = []
        for key in files.keys.filter({ $0.place == place && files[$0]!.kind == .text }).sorted(by: { $0.path < $1.path }) {
            for (index, line) in Lines.split(text(key)).enumerated() {
                let range = (line as NSString).range(of: search.words, options: search.matchesCase ? [] : .caseInsensitive)
                if range.length > 0 { found.append(FoundLine(path: key.path, line: index + 1, text: line, at: [range.location, range.length])) }
            }
        }
        return Found(items: Array(found.prefix(limit)), hasMore: found.count > limit)
    }

    func folder(_ folder: FileKey) async throws -> [FolderFile] {
        try await wait()
        let head = folder.path.isEmpty ? "" : folder.path + "/"
        var entries: [String: FolderFile] = [:]
        for key in files.keys where key.place == folder.place && key.path.hasPrefix(head) {
            let rest = key.path.dropFirst(head.count), name = String(rest.prefix { $0 != "/" }), file = files[key]!
            let state: FolderFile.State? = file.first == file.raw ? nil : file.first.isEmpty ? .new : .changed
            let isFolder = name.count < rest.count
            entries[name] = FolderFile(name: name, path: head + name, isFolder: isFolder, isIgnored: file.isIgnored, state: entries[name]?.state ?? state)
        }
        return entries.values.sorted { ($0.isFolder ? 0 : 1, $0.name) < ($1.isFolder ? 0 : 1, $1.name) }
    }
}
#endif
