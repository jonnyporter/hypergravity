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
    /// The answers of so many saves get lost on the way, after the file was written.
    var loses = 0
    var branch = "session/dates"
    private struct Taken { let key: FileKey, line: Int, instead: [String], branch: String, lines: DroppedLines }
    private var taken: [Taken] = []

    init(_ files: [FileKey: File] = [:]) { self.files = files }

    func set(delay: Duration) { self.delay = delay }
    func set(failures: [APIError]) { self.failures = failures }
    func set(forgets: Bool) { self.forgets = forgets }
    func set(loses: Int) { self.loses = loses }
    func set(branch: String) { self.branch = branch }

    static func file(_ text: String, _ change: (inout File) -> Void = { _ in }) -> File {
        var file = File(raw: text, first: text)
        change(&file)
        return file
    }

    func put(_ key: FileKey, _ file: File) { files[key] = file }

    /// A small project, for pictures of the pages. It is the same in every place.
    static let example = MadeUpFiles(isExample: true)

    private init(isExample: Bool) { example = isExample ? Self.project : [:] }

    private var example: [String: File] = [:]

    /// A session that is asked for the first time has the example.
    private func fill(_ place: FilePlace) {
        guard !example.isEmpty, !files.keys.contains(where: { $0.place == place }) else { return }
        for (path, file) in example { files[FileKey(place: place, path: path)] = file }
    }

    private static var project: [String: File] {
        let dates = """
        from datetime import date, datetime

        # Dates come from three systems, and each writes them in its own way.
        FORMATS = ["%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y"]


        class UnknownDate(ValueError):
            \"\"\"The text is no date that we know.\"\"\"


        def parse(text: str, default: date | None = None) -> date:
            for form in FORMATS:
                try:
                    return datetime.strptime(text.strip(), form).date()
                except ValueError:
                    continue
            if default is not None:
                return default
            raise UnknownDate(f"{text!r} is no date")


        def week(day: date) -> tuple[int, int]:
            year, number, _ = day.isocalendar()
            return year, number


        def days_between(first: date, last: date) -> int:
            return abs((last - first).days) + 1

        """
        let first = dates.replacingOccurrences(of: ", default: date | None = None", with: "")
            .replacingOccurrences(of: "    if default is not None:\n        return default\n", with: "")
            .replacingOccurrences(of: "\n\ndef days_between(first: date, last: date) -> int:\n    return abs((last - first).days) + 1\n", with: "")
        let billing = """
        import Stripe from "stripe";

        const key = process.env.STRIPE_KEY;
        if (!key) throw new Error("STRIPE_KEY is missing");

        export const stripe = new Stripe(key, { apiVersion: "2026-03-01" });

        /** Takes the money for one order. */
        export async function charge(order: { id: string; total: number }) {
          return stripe.paymentIntents.create({
            amount: Math.round(order.total * 100),
            currency: "usd",
            metadata: { order: order.id },
          });
        }

        """
        let tests = """
        from datetime import date

        import pytest

        from src.dates import UnknownDate, parse


        @pytest.mark.parametrize("text", ["2026-12-25", "25.12.2026", "12/25/2026"])
        def test_known_forms(text):
            assert parse(text) == date(2026, 12, 25)


        def test_unknown():
            with pytest.raises(UnknownDate):
                parse("yesterday")

        """
        return [
            "src/dates.py": file(dates) { $0.first = first },
            "src/billing.ts": file(billing),
            "src/importer.py": file("from .dates import parse\n\n\ndef read(rows):\n    return [(parse(row[0]), row[1]) for row in rows]\n") { $0.first = "" },
            "tests/test_dates.py": file(tests),
            "docs/notes.md": file("# Notes\n\nDates come from three systems. The oldest one writes `25.12.2026`, and nobody can change that any more, so we read all forms and write only one.\n"),
            "package.json": file("{\n  \"name\": \"orders\",\n  \"private\": true,\n  \"scripts\": { \"dev\": \"vite\", \"test\": \"vitest\" }\n}\n"),
            "pyproject.toml": file("[project]\nname = \"orders\"\nversion = \"1.4.0\"\n"),
            "README.md": file("# Orders\n"),
            "assets/logo.png": file("PNG") { $0.kind = .binary; $0.whyNot = .binary },
            ".env": file("# Payments\nSTRIPE_KEY=sk_test_made_up\nPORT=3000\n") { $0.kind = .env; $0.isIgnored = true },
            ".env.example": file("# Payments\nSTRIPE_KEY=\nPORT=3000\nMAIL_TOKEN=\n"),
            ".gitignore": file(".env\nnode_modules/\n"),
            "node_modules/stripe/index.js": file("module.exports = {}\n") { $0.isIgnored = true },
        ]
    }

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
        fill(key.place)
        guard let file = files[key] else { throw APIError.serverError(statusCode: 404, message: Copy.Screen.labelIsNotThere("\(key.name)")) }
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
        let answer = try saveNow(key, text, version, base)
        for one in taken where one.key == key && Lines.split(self.text(key)).contains(one.lines.lines) { forget(one) }
        if loses > 0 {
            loses -= 1
            throw APIError.networkError("lost")
        }
        return answer
    }

    private func saveNow(_ key: FileKey, _ text: String, _ version: String, _ base: String?) throws -> SaveAnswer {
        saves += 1
        guard let file = files[key] else { throw APIError.serverError(statusCode: 404, message: Copy.Screen.labelIsNotThere("\(key.name)")) }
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
        guard files[key] == nil else { throw APIError.serverError(statusCode: 400, message: Copy.Screen.labelIsThereAlready("\(key.name)")) }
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

    /// An agent takes out lines that the person typed, and may write something else there.
    func drop(_ key: FileKey, _ range: Range<Int>, instead: [String] = [], who: String?) {
        var lines = Lines.split(text(key))
        let gone = DroppedLines(id: UUID().uuidString, path: key.path, lines: Array(lines[range]), who: who)
        lines.replaceSubrange(range, with: instead)
        write(key, Lines.join(lines), who: who)
        taken.append(Taken(key: key, line: range.lowerBound, instead: instead, branch: branch, lines: gone))
        tell(key, .dropped(gone))
    }

    private func forget(_ one: Taken) {
        taken.removeAll { $0.lines.id == one.lines.id }
        tell(one.key, .dropped(DroppedLines(id: one.lines.id, path: one.key.path, lines: [])))
    }

    func dropped(in place: FilePlace) async throws -> [DroppedLines] { taken.filter { $0.key.place == place }.map(\.lines) }

    func putBack(_ lines: DroppedLines, _ key: FileKey) async throws -> PutBackAnswer {
        try await wait()
        guard let one = taken.first(where: { $0.lines.id == lines.id }) else { return .back }
        guard one.branch == branch else { return .otherBranch(branch) }
        var mine = Lines.split(text(key)), base = mine
        let start = min(one.line, mine.count), there = start..<min(start + one.instead.count, mine.count)
        mine.replaceSubrange(there, with: lines.lines)
        guard one.instead.isEmpty else {
            base.removeSubrange(there)
            return .clash(mine: Lines.join(mine), base: Lines.join(base), theirs: text(key), version: Self.version(files[key]!.raw), who: lines.who)
        }
        write(key, Lines.join(mine), who: nil)
        forget(one)
        return .back
    }

    func letGo(_ lines: DroppedLines, _ key: FileKey) async throws {
        try await wait()
        if let one = taken.first(where: { $0.lines.id == lines.id }) { forget(one) }
    }

    // MARK: Finding

    func names(_ query: String, in place: FilePlace, limit: Int) async throws -> Found<FoundFile> {
        try await wait()
        fill(place)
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
        fill(place)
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
        fill(folder.place)
        let head = folder.path.isEmpty ? "" : folder.path + "/"
        var entries: [String: FolderFile] = [:]
        for key in files.keys where key.place == folder.place && key.path.hasPrefix(head) {
            let rest = key.path.dropFirst(head.count), name = String(rest.prefix { $0 != "/" }), file = files[key]!
            let state: FolderFile.State? = file.first == file.raw ? nil : file.first.isEmpty ? .new : .changed
            let isFolder = name.count < rest.count
            entries[name] = FolderFile(
                name: name, path: head + name, isFolder: isFolder, isIgnored: file.isIgnored,
                state: isFolder ? entries[name]?.state ?? state.map { _ in .changed } : state,
                size: isFolder ? nil : Int64(file.raw.utf8.count)
            )
        }
        return entries.values.sorted { ($0.isFolder ? 0 : 1, $0.name) < ($1.isFolder ? 0 : 1, $1.name) }
    }
}
#endif
