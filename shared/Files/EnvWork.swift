import Foundation
import Observation

/// The names and values of one place, on this device. It keeps what was typed until it is in
/// the file. A hidden value is here only while somebody looks at it, and never on the disk.
@MainActor @Observable
final class EnvWork {
    /// Something that was typed and is not in the file yet.
    struct Change: Equatable, Sendable {
        let file: String
        let name: String
        let value: String
        /// Why it is not saved.
        var problem: String?
    }

    /// New values for names that have one already, or names that change how programs start. Only a
    /// person decides that.
    struct Replacement: Equatable, Sendable {
        enum Source: Equatable, Sendable { case lines(String), value(String) }
        let file: String
        let names: [String]
        /// Those that are new.
        let risky: [String]
        let source: Source
    }

    /// What stood there before the last change. Only here, and only as long as the page is open.
    struct Before: Equatable, Sendable {
        let file: String
        let name: String
        fileprivate let value: String
    }

    let place: FilePlace
    private(set) var env: EnvPlace?
    /// Why nothing can be shown.
    private(set) var problem: String?
    /// Something that was asked for did not work.
    private(set) var note: String?
    private(set) var kept: [KeptEnv] = []
    /// What changed in the last run, until somebody has decided or gone on.
    private(set) var news: [KeptEnv] = []
    /// Values that somebody wanted to see, by row.
    private(set) var seen: [String: String] = [:]
    private(set) var changes: [String: Change] = [:]
    private(set) var replacement: Replacement?
    private(set) var before: Before?
    /// So many copies got the last change too.
    private(set) var alsoIn = 0
    /// Something is typed in a field and not in the file yet.
    var isEdited = false
    /// The row whose value was just copied.
    private(set) var copied: String?

    /// Asked before a hidden value comes to this device. On the iPhone it looks at the face.
    @ObservationIgnored var mayShow: () async throws -> Bool = { true }
    /// The old value is read before it is typed over. Not where a face has to be seen for it.
    @ObservationIgnored var keepsOld = true
    /// Asks again until all code has been read. It runs beside everything else, so that nobody who
    /// types has to wait for it.
    @ObservationIgnored private var search: Task<Void, Never>?
    /// Goes up with each answer to a change. An answer from before is out of date then.
    @ObservationIgnored private var turn = 0

    @ObservationIgnored private let service: any EnvService
    @ObservationIgnored private var last: Task<Void, Never>?

    init(_ place: FilePlace, _ service: any EnvService) { (self.place, self.service) = (place, service) }

    var saving: FileWork.Saving {
        guard let change = changes.values.first else { return .saved }
        return changes.values.compactMap(\.problem).first.map(FileWork.Saving.stopped) ?? (change.problem == nil ? .underWay : .saved)
    }

    /// One thing after the other, so that the last value typed is also the last one written.
    private func then(_ work: @escaping @MainActor () async -> Void) {
        last = Task { [before = last] in
            await before?.value
            await work()
        }
    }

    func settled() async {
        while let now = last {
            await now.value
            if now == last { return }
        }
    }

    // MARK: - Looking

    func load() { then { [weak self] in await self?.loadNow() } }

    private func loadNow() async {
        do {
            let new = try await service.env(in: place)
            problem = nil
            if new.isSearching { searchOn() }
            guard new != env else { return await loadKept() }
            env = new
            await seeAgain()
        } catch {
            guard !error.isCancellation else { return }
            if env == nil {
                problem = (error as? APIError)?.isMissingRoute == true ? Copy.Docs.updateMacForEnv : error.localizedDescription
            }
        }
        await loadKept()
    }

    private func searchOn() {
        guard search == nil else { return }
        search = Task { [weak self, service, place] in
            // The helper takes its time for these answers, so there is no need to wait in between.
            for _ in 0..<60 {
                let before = self?.turn
                guard let new = try? await service.env(in: place), let self else { break }
                if before == turn, changes.isEmpty, new != env { env = new }
                if before == turn, !new.isSearching { break }
                try? await Task.sleep(for: .milliseconds(60))
            }
            self?.search = nil
        }
    }

    /// A run has ended: what did it do to the values? Those from before are known.
    func lookForNews() {
        then { [weak self] in
            guard let self else { return }
            let old = Set(kept.map(\.id)), knew = env != nil
            await loadKept()
            if knew { news = kept.filter { !old.contains($0.id) } }
        }
    }

    func forgetNews() { news = [] }

    private func loadKept() async {
        if let new = try? await service.keptEnv(in: place), new != kept { kept = new }
    }

    /// Whoever looks at a value sees the one that is there now.
    private func seeAgain() async {
        let rows = Dictionary((env?.files ?? []).flatMap(\.rows).map { ($0.id, $0) }) { a, _ in a }
        for id in seen.keys {
            guard let row = rows[id], row.name.value == nil, !row.name.isEmpty else {
                seen[id] = nil
                continue
            }
            if let value = try? await service.value(of: row.name.name, in: key(row.file)), seen[id] != nil { seen[id] = value }
        }
    }

    private func key(_ file: String) -> FileKey { FileKey(place: place, path: file) }

    /// What can be read in a row now. `nil` is a hidden value.
    func visible(_ row: EnvFile.Row) -> String? { changes[row.id]?.value ?? row.name.value ?? seen[row.id] ?? (row.name.isEmpty ? "" : nil) }

    /// Shows a hidden value, or hides it again.
    func look(_ row: EnvFile.Row) {
        if seen.removeValue(forKey: row.id) != nil { return }
        attempt { [self] in
            guard let value = try await read(row) else { return }
            seen[row.id] = value
        }
    }

    private func read(_ row: EnvFile.Row) async throws -> String? {
        if let value = visible(row) { return value }
        guard try await mayShow() else { return nil }
        return try await service.value(of: row.name.name, in: key(row.file))
    }

    func copy(_ row: EnvFile.Row) {
        attempt { [self] in
            guard let value = try await read(row) else { return }
            Clipboard.copySecret(value)
            copied = row.id
            Task {
                try? await Task.sleep(for: .seconds(1.6))
                if copied == row.id { copied = nil }
            }
        }
    }

    /// All values are dots again: the page was closed, or the app went to the back.
    func hide() {
        seen = [:]
        before = nil
    }

    // MARK: - Changing

    func save(_ row: EnvFile.Row, _ value: String) { set(row.name.name, value, in: row.file, row.id, over: row) }

    func fill(_ missing: MissingName, _ value: String) { set(missing.name, value, in: missing.into, EnvFile.id(missing.into, missing.name)) }

    /// A new name. One that is there already keeps its value until somebody says so.
    func add(_ name: String, _ value: String, to file: String) { set(name, value, in: file, EnvFile.id(file, name), isNew: true) }

    private func set(_ name: String, _ value: String, in file: String, _ id: String, isNew: Bool = false, over row: EnvFile.Row? = nil) {
        let known = row.flatMap { visible($0) }
        let change = Change(file: file, name: name, value: value)
        changes[id] = change
        note = nil
        then { [weak self] in
            guard let self else { return }
            do {
                let old = row == nil ? nil : await self.old(name, file, known)
                let answer = try await service.change(key(file), EnvChange(set: [name: value], isOnlyNew: isNew))
                before = old.map { Before(file: file, name: name, value: $0) }
                // Typed over meanwhile: that one has its own turn.
                guard changes[id] == change else { return }
                changes[id] = nil
                if seen[id] != nil { seen[id] = value }
                if answer.wouldChange.contains(name) { ask(file, [name], .value(value)) }
                take(answer)
            } catch {
                if changes[id] == change { changes[id]?.problem = error.localizedDescription }
            }
        }
    }

    private func ask(_ file: String, _ names: [String], _ source: Replacement.Source) {
        let there = Set(env?.files.first { $0.path == file }?.names.map(\.name) ?? [])
        replacement = Replacement(file: file, names: names, risky: names.filter { !there.contains($0) }, source: source)
    }

    /// What stood there. Without a value there is nothing to go back to.
    private func old(_ name: String, _ file: String, _ known: String?) async -> String? {
        if let known { return known.isEmpty ? nil : known }
        return keepsOld ? try? await service.value(of: name, in: key(file)) : nil
    }

    /// The value that the project or a session has. It does not come to this app.
    func take(_ name: String, from: String, into file: String) { attempt { [self] in take(try await service.change(key(file), EnvChange(take: [name: from]))) } }

    /// The project and all copies get the value from here.
    func useEverywhere(_ name: String, in file: String) { attempt { [self] in take(try await service.change(key(file), EnvChange(everywhere: [name]))) } }

    private func take(_ answer: EnvAnswer) {
        turn += 1
        alsoIn = answer.alsoIn.count
        if let line = answer.oddLines.first { note = Copy.Env.oddLine(line) }
        if let new = answer.env { env = new } else { load() }
    }

    func retry() {
        for (id, change) in changes where change.problem != nil { set(change.name, change.value, in: change.file, id) }
        if env == nil { load() }
    }

    /// What was typed is given up, and the row shows what is in the file.
    func giveUp(_ id: String) { changes[id] = nil }

    func remove(_ row: EnvFile.Row) {
        attempt { [self] in
            let old = await self.old(row.name.name, row.file, visible(row))
            take(try await service.change(key(row.file), EnvChange(remove: [row.name.name])))
            seen[row.id] = nil
            before = old.map { Before(file: row.file, name: row.name.name, value: $0) }
        }
    }

    /// Takes the last change back, also when it took a name out.
    func undo() {
        guard let before else { return }
        self.before = nil
        set(before.name, before.value, in: before.file, EnvFile.id(before.file, before.name))
    }

    func forgetNote() { note = nil }

    /// Many lines at once. New names are saved right away, the others are asked about.
    func paste(_ text: String, into file: String) {
        attempt { [self] in
            let answer = try await service.paste(text, into: key(file), replacing: [])
            take(answer)
            if !answer.wouldChange.isEmpty {
                ask(file, answer.wouldChange, .lines(text))
            } else if answer.saved.isEmpty && answer.oddLines.isEmpty {
                note = Copy.Env.nothingToPaste
            }
        }
    }

    func replace(_ isWanted: Bool) {
        guard let replacement else { return }
        self.replacement = nil
        guard isWanted else { return }
        switch replacement.source {
        case .lines(let text): attempt { [self] in take(try await service.paste(text, into: key(replacement.file), replacing: replacement.names)) }
        case .value(let value): for name in replacement.names { set(name, value, in: replacement.file, EnvFile.id(replacement.file, name)) }
        }
    }

    enum Put: Equatable, Sendable { case saved, taken, failed(String) }

    /// The file for a name: the one that has it, otherwise `.env`, otherwise the first one there is.
    func home(of name: String) -> String {
        let files = env?.files ?? []
        return files.first { $0.names.contains { $0.name == name } }?.path ?? files.first { $0.path == ".env" }?.path ?? files.first?.path ?? ".env"
    }

    /// For a second value beside the one that is there, such as "STRIPE_KEY_2".
    func freeName(_ name: String) -> String {
        let there = Set((env?.files ?? []).flatMap(\.names).map(\.name))
        return (2...).lazy.map { "\(name)_\($0)" }.first { !there.contains($0) }!
    }

    /// A value from a message. The answer comes when it is in the file, or can't be.
    func put(_ name: String, _ value: String, replaces: Bool) async -> Put {
        if env == nil { load() }
        await settled()
        do {
            let answer = try await service.change(key(home(of: name)), EnvChange(set: [name: value], isOnlyNew: !replaces))
            take(answer)
            return answer.wouldChange.contains(name) ? .taken : .saved
        } catch { return .failed(error.localizedDescription) }
    }

    /// - Returns: why it did not work.
    func answer(_ secret: SecretRequest, _ value: String?) async -> String? {
        do { try await service.answer(secret, value) } catch { return error.localizedDescription }
        load()
        return nil
    }

    func make() {
        attempt { [self] in
            try await service.makeEnv(in: place)
            await loadNow()
        }
    }

    func putBack(_ old: KeptEnv) {
        attempt { [self] in
            try await service.putBackEnv(old.id, nil, in: place)
            kept.removeAll { $0.id == old.id }
            news.removeAll { $0.id == old.id }
            await loadNow()
        }
    }

    private func attempt(_ work: @escaping @MainActor () async throws -> Void) {
        note = nil
        then { [weak self] in
            do { try await work() } catch {
                if !error.isCancellation { self?.note = error.localizedDescription }
            }
        }
    }
}

/// Lines like those of a `.env` file, in a text from somewhere else.
enum EnvLines {
    private static let line = try! NSRegularExpression(pattern: #"^[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_.-]*)[ \t]*=(.*)$"#, options: .anchorsMatchLines)
    private static let name = try! NSRegularExpression(pattern: "^[A-Za-z_][A-Za-z0-9_.-]*$")

    static func isName(_ text: String) -> Bool { name.firstMatch(in: text, range: NSRange(location: 0, length: (text as NSString).length)) != nil }

    /// - Returns: how many lines have a name with a value.
    static func count(_ text: String) -> Int { line.numberOfMatches(in: text, range: NSRange(location: 0, length: (text as NSString).length)) }

    /// A single "NAME=value" that was put into the field for a name.
    static func split(_ text: String) -> (name: String, value: String)? {
        let letters = text as NSString
        guard let found = line.firstMatch(in: text, range: NSRange(location: 0, length: letters.length)) else { return nil }
        var value = letters.substring(with: found.range(at: 2)).trimmingCharacters(in: .whitespaces)
        if value.count > 1, let first = value.first, "\"'".contains(first), value.last == first { value = String(value.dropFirst().dropLast()) }
        return (letters.substring(with: found.range(at: 1)), value)
    }
}
