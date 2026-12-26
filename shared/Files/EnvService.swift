import Foundation

/// The names and values of a place, as the helper tells them. A value that is not surely
/// harmless is left out, and comes only when somebody asks for that one.
struct EnvPlace: Equatable, Sendable {
    var files: [EnvFile] = []
    var missing: [MissingName] = []
    /// The file that has the names without values, for everybody who works on the project.
    var example: String?
    /// There is an example, and nobody has made a file from it yet.
    var canMake = false
    /// The code is still being read, so more names can be missing.
    var isSearching = false

    var isEmpty: Bool { files.isEmpty && missing.isEmpty && !canMake }

    /// What belongs to the folder itself, also files that only miss names. And one is always there to
    /// write the first name into. With `only` it is that file, whoever it belongs to.
    func own(only: String? = nil) -> [EnvFile] {
        var found = files.filter { only == nil ? $0.project == nil : $0.path == only }
        for name in missing where (only == nil ? name.project == nil : name.into == only) && !found.contains(where: { $0.path == name.into }) {
            found.append(EnvFile(path: name.into))
        }
        if found.isEmpty, !canMake { found = [EnvFile(path: only ?? ".env")] }
        return found
    }

    /// A folder can hold many projects. Their files stay closed until somebody wants one.
    var ofProjects: [EnvFile] { files.filter { $0.project != nil } }
}

struct EnvFile: Equatable, Identifiable, Sendable {
    let path: String
    var isIgnored = true
    var isInGit = false
    var canWrite = true
    /// In words, when nobody can read it.
    var problem: String?
    var names: [EnvName] = []
    /// Lines that are neither a name with its value nor a comment.
    var oddLines: [Int] = []
    /// The folder of the project it belongs to, when that is one further down.
    var project: String?

    var id: String { path }

    struct Row: Equatable, Identifiable, Sendable {
        /// Stays when lines above change, also where a name stands there twice.
        let id: String
        let file: String
        let name: EnvName
    }

    static func id(_ file: String, _ name: String, _ time: Int = 1) -> String { file + "\n" + name + (time > 1 ? "\n\(time)" : "") }

    var rows: [Row] {
        var times: [String: Int] = [:]
        return names.map { name in
            times[name.name, default: 0] += 1
            return Row(id: Self.id(path, name.name, times[name.name]!), file: path, name: name)
        }
    }
}

struct EnvName: Equatable, Sendable {
    let name: String
    /// Not there when it is hidden.
    var value: String?
    var isEmpty = false
    var line = 0
    /// The comment above it.
    var note: String?
    /// It changes how programs start, such as `PATH`.
    var isRisky = false
    /// It sounds secret, and its beginning puts it into what every browser gets.
    var isPublic = false
    /// There is a character in it that nobody sees.
    var hasUnseen = false
    var isTwice = false
    /// The sessions whose own copy has another value. On the page of a copy it is the project.
    var differsIn: [String] = []
}

struct MissingName: Equatable, Identifiable, Sendable {
    enum Reason: String, Decodable, Sendable { case example, code, copy }

    let name: String
    /// The file it would go into.
    let into: String
    var why = Reason.example
    var isRisky = false
    /// Where the name stands.
    var path: String?
    var line: Int?
    var note: String?
    /// Who has a value for it: the project, or a session.
    var from: String?
    /// The folder of the project that needs it, when that is one further down.
    var project: String?

    var id: String { into + "\n" + name }
}

/// Values that changed or went away while an agent worked. The old ones are kept.
struct KeptEnv: Equatable, Identifiable, Sendable {
    let id: String
    var at: String?
    var session: String?
    var who: String?
    var names: [String] = []
    /// The whole file was gone.
    var isGone = false
}

struct EnvAnswer: Equatable, Sendable {
    var saved: [String] = []
    var oddLines: [Int] = []
    /// These have another value already, and nothing was written for them.
    var wouldChange: [String] = []
    /// The copies that got it too.
    var alsoIn: [String] = []
    var env: EnvPlace?
}

/// What is set in a file, and what goes.
struct EnvChange: Equatable, Sendable {
    var set: [String: String] = [:]
    var remove: [String] = []
    /// The value comes from another place, without going through this app.
    var take: [String: String] = [:]
    /// The value goes from here to the project and into all copies.
    var everywhere: [String] = []
    /// A name that is there already keeps its value.
    var isOnlyNew = false
}

/// An agent asks for a value. It never hears what it is, only that it is there.
struct SecretRequest: Decodable, Equatable, Identifiable, Sendable {
    struct Seen: Decodable, Equatable, Sendable { let path: String, line: Int? }

    let id: String
    let name: String
    /// In the words of the agent.
    var why: String?
    var who: String?
    /// The file it goes into.
    var path: String?
    var seenIn: Seen?

    enum CodingKeys: String, CodingKey { case id, name, why, who, path, seenIn = "seen_in" }
}

protocol EnvService: AnyObject, Sendable {
    func env(in place: FilePlace) async throws -> EnvPlace
    /// One value, because a person asked for it. Nothing keeps the answer.
    func value(of name: String, in file: FileKey) async throws -> String
    func change(_ file: FileKey, _ change: EnvChange) async throws -> EnvAnswer
    /// Lines from somewhere else. Those that would change a value are only named, until they stand in `replacing`.
    func paste(_ text: String, into file: FileKey, replacing: [String]) async throws -> EnvAnswer
    /// Makes the file from the example.
    func makeEnv(in place: FilePlace) async throws
    func keptEnv(in place: FilePlace) async throws -> [KeptEnv]
    /// - Parameter names: `nil` for all of them.
    func putBackEnv(_ id: String, _ names: [String]?, in place: FilePlace) async throws
    /// - Parameter value: `nil` when the person does not want to give one.
    func answer(_ secret: SecretRequest, _ value: String?) async throws
}

// MARK: - How the helper writes it

extension EnvPlace: Decodable {
    private enum Key: String, CodingKey { case files, missing, example, canMake = "can_make", isSearching = "is_searching" }

    init(from decoder: Decoder) throws {
        let box = try decoder.container(keyedBy: Key.self)
        files = try box.decodeIfPresent([EnvFile].self, forKey: .files) ?? []
        missing = try box.decodeIfPresent([MissingName].self, forKey: .missing) ?? []
        example = try box.decodeIfPresent(String.self, forKey: .example)
        canMake = try box.decodeIfPresent(Bool.self, forKey: .canMake) ?? false
        isSearching = try box.decodeIfPresent(Bool.self, forKey: .isSearching) ?? false
    }
}

extension EnvFile: Decodable {
    private enum Key: String, CodingKey { case path, names, problem, project, canWrite = "can_write", isIgnored = "is_ignored", isInGit = "is_in_git", oddLines = "odd_lines" }

    init(from decoder: Decoder) throws {
        let box = try decoder.container(keyedBy: Key.self)
        path = try box.decode(String.self, forKey: .path)
        names = try box.decodeIfPresent([EnvName].self, forKey: .names) ?? []
        isIgnored = try box.decodeIfPresent(Bool.self, forKey: .isIgnored) ?? true
        isInGit = try box.decodeIfPresent(Bool.self, forKey: .isInGit) ?? false
        canWrite = try box.decodeIfPresent(Bool.self, forKey: .canWrite) ?? true
        problem = try box.decodeIfPresent(String.self, forKey: .problem)
        oddLines = try box.decodeIfPresent([Int].self, forKey: .oddLines) ?? []
        project = try box.decodeIfPresent(String.self, forKey: .project)
    }
}

extension EnvName: Decodable {
    private enum Key: String, CodingKey {
        case name, value, line, note, isEmpty = "is_empty", isRisky = "is_risky", isPublic = "is_public", hasUnseen = "has_unseen", isTwice = "is_twice", differsIn = "differs_in"
    }

    init(from decoder: Decoder) throws {
        let box = try decoder.container(keyedBy: Key.self)
        name = try box.decode(String.self, forKey: .name)
        value = try box.decodeIfPresent(String.self, forKey: .value)
        line = try box.decodeIfPresent(Int.self, forKey: .line) ?? 0
        note = try box.decodeIfPresent(String.self, forKey: .note).flatMap { $0.isEmpty ? nil : $0 }
        isEmpty = try box.decodeIfPresent(Bool.self, forKey: .isEmpty) ?? false
        isRisky = try box.decodeIfPresent(Bool.self, forKey: .isRisky) ?? false
        isPublic = try box.decodeIfPresent(Bool.self, forKey: .isPublic) ?? false
        hasUnseen = try box.decodeIfPresent(Bool.self, forKey: .hasUnseen) ?? false
        isTwice = try box.decodeIfPresent(Bool.self, forKey: .isTwice) ?? false
        differsIn = try box.decodeIfPresent([String].self, forKey: .differsIn) ?? []
    }
}

extension MissingName: Decodable {
    private enum Key: String, CodingKey { case name, into, why, path, line, note, from, project, isRisky = "is_risky" }

    init(from decoder: Decoder) throws {
        let box = try decoder.container(keyedBy: Key.self)
        name = try box.decode(String.self, forKey: .name)
        into = try box.decodeIfPresent(String.self, forKey: .into) ?? ".env"
        why = (try? box.decodeIfPresent(Reason.self, forKey: .why)) ?? .code
        isRisky = try box.decodeIfPresent(Bool.self, forKey: .isRisky) ?? false
        path = try box.decodeIfPresent(String.self, forKey: .path)
        line = try box.decodeIfPresent(Int.self, forKey: .line)
        from = try box.decodeIfPresent(String.self, forKey: .from)
        project = try box.decodeIfPresent(String.self, forKey: .project)
        note = try box.decodeIfPresent(String.self, forKey: .note).flatMap { $0.isEmpty ? nil : $0 }
    }
}

extension KeptEnv: Decodable {
    private enum Key: String, CodingKey { case id, at, session, who, names, isGone = "is_gone" }

    init(from decoder: Decoder) throws {
        let box = try decoder.container(keyedBy: Key.self)
        id = try box.decode(String.self, forKey: .id)
        at = try box.decodeIfPresent(String.self, forKey: .at)
        session = try box.decodeIfPresent(String.self, forKey: .session)
        who = try box.decodeIfPresent(String.self, forKey: .who)
        names = try box.decodeIfPresent([String].self, forKey: .names) ?? []
        isGone = try box.decodeIfPresent(Bool.self, forKey: .isGone) ?? false
    }
}

extension EnvAnswer: Decodable {
    private enum Key: String, CodingKey { case saved, env, wouldChange = "would_change", alsoIn = "also_in", oddLines = "odd_lines" }

    init(from decoder: Decoder) throws {
        let box = try decoder.container(keyedBy: Key.self)
        saved = try box.decodeIfPresent([String].self, forKey: .saved) ?? []
        oddLines = try box.decodeIfPresent([Int].self, forKey: .oddLines) ?? []
        wouldChange = try box.decodeIfPresent([String].self, forKey: .wouldChange) ?? []
        alsoIn = try box.decodeIfPresent([String].self, forKey: .alsoIn) ?? []
        env = try box.decodeIfPresent(EnvPlace.self, forKey: .env)
    }
}
