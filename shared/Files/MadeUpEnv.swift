#if DEBUG || HG_TESTING
import Foundation

/// A helper that is not there, for the page with keys: for tests, and to look at the page. All
/// values in it are made up.
actor MadeUpEnv: EnvService {
    private(set) var texts: [String: String]
    private(set) var kept: [KeptEnv]
    private var old: [String: [String: String]]
    private let missing: [MissingName]
    private let example: (path: String, text: String)?
    private(set) var asked: [String] = []
    private var failures: [APIError] = []
    private var delay: Duration = .zero
    private var env: Bool?

    init(_ texts: [String: String] = [:], example: String? = nil, missing: [MissingName] = [], kept: [(KeptEnv, [String: String])] = []) {
        (self.texts, self.missing) = (texts, missing)
        self.example = example.map { (".env.example", $0) }
        self.kept = kept.map(\.0)
        old = Dictionary(uniqueKeysWithValues: kept.map { ($0.0.id, $0.1) })
    }

    func set(failures: [APIError]) { self.failures = failures }
    func set(delay: Duration) { self.delay = delay }
    /// The next answers come without the names that the code reads, and take this long.
    func search(_ count: Int, each: Duration) { (searches, wait) = (count, each) }
    /// No answer of a search comes as long as this is on.
    func hold(_ isOn: Bool) { isHeld = isOn }
    private var isHeld = false
    private var searches = 0
    private var wait: Duration = .zero
    private var atOnce = 0
    private(set) var mostAtOnce = 0

    /// Somebody else writes the file.
    func write(_ path: String, _ text: String?) { texts[path] = text }

    /// An agent has changed values, and the old ones are kept.
    func keep(_ change: KeptEnv, _ values: [String: String]) { kept.append(change); old[change.id] = values }

    private func turn() async throws {
        if delay > .zero { try? await Task.sleep(for: delay) }
        if !failures.isEmpty { throw failures.removeFirst() }
    }

    // MARK: Reading

    private struct Line { let name: String, value: String, isPlain: Bool }

    private static func read(_ line: String) -> Line? {
        guard !line.hasPrefix("#"), let (name, value) = EnvLines.split(line) else { return nil }
        return Line(name: name, value: value, isPlain: isHarmless(value))
    }

    static func isHarmless(_ value: String) -> Bool {
        if ["true", "false", "development", "test", ""].contains(value.lowercased()) || (Double(value) != nil && value.count < 12) { return true }
        guard let url = URL(string: value), let host = url.host() else { return false }
        return ["localhost", "127.0.0.1"].contains(host) && url.password() == nil
    }

    private func file(_ path: String, _ text: String) -> EnvFile {
        let lines = Lines.split(text)
        var file = EnvFile(path: path), note: [String] = []
        let all = lines.compactMap { Self.read($0)?.name }
        for (index, line) in lines.enumerated() {
            if line.hasPrefix("#") { note.append(line.trimmingCharacters(in: CharacterSet(charactersIn: "# "))); continue }
            defer { note = [] }
            if line.trimmingCharacters(in: .whitespaces).isEmpty { continue }
            guard let found = Self.read(line) else { file.oddLines.append(index + 1); continue }
            let isPublic = found.name.hasPrefix("NEXT_PUBLIC_") || found.name.hasPrefix("VITE_")
            file.names.append(EnvName(
                name: found.name, value: found.isPlain ? found.value : nil, isEmpty: found.value.isEmpty, line: index + 1,
                note: note.isEmpty ? nil : note.joined(separator: " "), isRisky: found.name == "NODE_OPTIONS",
                isPublic: isPublic && (found.name.contains("SECRET") || found.name.contains("TOKEN")),
                isTwice: all.filter { $0 == found.name }.count > 1, differsIn: found.name == "DATABASE_URL" ? ["s2"] : []
            ))
        }
        return file
    }

    private var now: EnvPlace {
        let files = texts.map { file($0.key, $0.value) }.sorted { $0.path < $1.path }
        let there = Set(files.flatMap(\.names).filter { !$0.isEmpty }.map(\.name))
        var missing = missing
        for name in example.map({ Lines.split($0.text).compactMap { Self.read($0)?.name } }) ?? [] where !missing.contains(where: { $0.name == name }) {
            missing.append(MissingName(name: name, into: ".env", why: .example, path: example?.path))
        }
        let canMake = texts[".env"] == nil && example != nil
        return EnvPlace(files: files, missing: canMake ? [] : missing.filter { !there.contains($0.name) }, example: example?.path, canMake: canMake)
    }

    func env(in place: FilePlace) async throws -> EnvPlace {
        atOnce += 1
        mostAtOnce = max(mostAtOnce, atOnce)
        defer { atOnce -= 1 }
        try await turn()
        guard searches > 0 else { return now }
        let isFirst = env == nil
        env = true
        searches -= 1
        // The first answer comes at once.
        if !isFirst { try? await Task.sleep(for: wait) }
        while isHeld, !isFirst { try? await Task.sleep(for: .milliseconds(5)) }
        var place = now
        (place.missing, place.isSearching) = (place.missing.filter { $0.why != .code }, true)
        return place
    }

    func value(of name: String, in file: FileKey) async throws -> String {
        try await turn()
        asked.append(name)
        guard let line = Lines.split(texts[file.path] ?? "").compactMap(Self.read).last(where: { $0.name == name }) else {
            throw APIError.serverError(statusCode: 404, message: Copy.Screen.labelIsnTIn("\(name)", "\(file.path)"))
        }
        return line.value
    }

    // MARK: Writing

    private func put(_ values: [(String, String)], _ path: String) {
        var lines = Lines.split(texts[path] ?? "")
        if lines.last == "" { lines.removeLast() }
        for (name, value) in values {
            let line = name + "=" + (value.contains(where: { $0.isWhitespace || $0 == "#" }) ? "\"\(value)\"" : value)
            if let index = lines.lastIndex(where: { Self.read($0)?.name == name }) { lines[index] = line } else { lines.append(line) }
        }
        texts[path] = Lines.join(lines + [""])
    }

    private func value(_ name: String, _ path: String) -> String? { Lines.split(texts[path] ?? "").compactMap(Self.read).last { $0.name == name }?.value }

    func change(_ file: FileKey, _ change: EnvChange) async throws -> EnvAnswer {
        try await turn()
        var answer = EnvAnswer()
        for (name, new) in change.set.sorted(by: { $0.key < $1.key }) {
            if change.isOnlyNew, let old = value(name, file.path), !old.isEmpty, old != new { answer.wouldChange.append(name); continue }
            put([(name, new)], file.path)
            answer.saved.append(name)
        }
        for name in change.take.keys.sorted() { put([(name, "made_up_from_elsewhere")], file.path); answer.saved.append(name) }
        if !change.remove.isEmpty {
            texts[file.path] = Lines.join(Lines.split(texts[file.path] ?? "").filter { line in Self.read(line).map { !change.remove.contains($0.name) } ?? true })
        }
        answer.env = now
        return answer
    }

    func paste(_ text: String, into file: FileKey, replacing: [String]) async throws -> EnvAnswer {
        try await turn()
        var answer = EnvAnswer()
        for line in Lines.split(text).compactMap(Self.read) {
            let old = value(line.name, file.path)
            if old == line.value { continue }
            if let old, !old.isEmpty, !replacing.contains(line.name) { answer.wouldChange.append(line.name); continue }
            put([(line.name, line.value)], file.path)
            answer.saved.append(line.name)
        }
        answer.env = now
        return answer
    }

    func makeEnv(in place: FilePlace) async throws {
        try await turn()
        if let example, texts[".env"] == nil { texts[".env"] = example.text }
    }

    func keptEnv(in place: FilePlace) async throws -> [KeptEnv] { kept }

    func answer(_ secret: SecretRequest, _ value: String?) async throws {
        try await turn()
        if let value { put([(secret.name, value)], secret.path ?? ".env") }
    }

    func putBackEnv(_ id: String, _ names: [String]?, in place: FilePlace) async throws {
        try await turn()
        put((old[id] ?? [:]).filter { names?.contains($0.key) ?? true }.sorted { $0.key < $1.key }, ".env")
        kept.removeAll { $0.id == id }
    }

    /// A small shop. None of these keys opens anything.
    static var example: MadeUpEnv {
        MadeUpEnv(
            [".env": """
            # Payments
            STRIPE_KEY=made_up_4eC39HqLyjWDarjtT1zdp7dc
            STRIPE_WEBHOOK_SECRET=made_up_whsec_8f2b1c
            NEXT_PUBLIC_MAPS_TOKEN=made_up_maps_51HxQ

            # Where the orders are
            DATABASE_URL=postgres://orders:made-up@db.example.com:5432/orders
            REDIS_URL=redis://localhost:6379
            PORT=3000
            DEBUG=true

            """],
            example: "STRIPE_KEY=\nMAIL_FROM=\nPORT=3000\n",
            missing: [MissingName(name: "MAIL_TOKEN", into: ".env", why: .code, path: "src/mail.ts", line: 4)],
            kept: [(KeptEnv(id: "k1", at: "2026-12-25T21:02:00Z", session: "s1", who: "Codex", names: ["PORT", "REDIS_URL"]), ["PORT": "8080", "REDIS_URL": "redis://localhost:6380"])]
        )
    }
}
#endif
