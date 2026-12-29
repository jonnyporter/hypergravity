import Foundation

// Work in other apps: what the helper says about it, and the decisions about it that need no view.
// `docs/plan/computer.md` says what each field means. A field that is missing is no error, because an
// older helper and a newer app have to get along.

struct ComputerApp: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    let name: String
    let isRunning: Bool

    enum CodingKeys: String, CodingKey { case id, name, isRunning = "is_running" }

    static func choices(_ apps: [Self], allowed: [ComputerAllowed]) -> [Self] {
        var seen = Set(allowed.map { $0.what.lowercased() })
        return apps.filter {
            !$0.id.isEmpty && !$0.name.isEmpty && !$0.id.contains(where: { "/?#%".contains($0) })
                && $0.id != "." && $0.id != ".." && seen.insert($0.id.lowercased()).inserted
        }
    }

    init(id: String, name: String, isRunning: Bool = false) {
        (self.id, self.name, self.isRunning) = (id, name, isRunning)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.kindly(.id) ?? ""
        name = c.kindly(.name) ?? ""
        isRunning = c.kindly(.isRunning) ?? false
    }
}

struct ComputerApps: Decodable, Equatable, Sendable {
    let apps: [ComputerApp]
    enum CodingKeys: String, CodingKey { case apps }
    init(from decoder: Decoder) throws {
        apps = try decoder.container(keyedBy: CodingKeys.self).kindly(all: .apps)
    }
}

/// One of the two permissions of macOS.
struct ComputerPermission: Decodable, Equatable, Identifiable, Sendable {
    let name: String
    let isGiven: Bool
    let isNeeded: Bool
    let title: String
    let text: String
    var id: String { name }

    enum CodingKeys: String, CodingKey { case name, isGiven = "is_given", isNeeded = "is_needed", title, text }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = c.kindly(.name) ?? ""
        isGiven = c.kindly(.isGiven) ?? false
        isNeeded = c.kindly(.isNeeded) ?? false
        title = c.kindly(.title) ?? ""
        text = c.kindly(.text) ?? ""
    }
}

/// How much agents ask before they do something in an app, on the whole Mac.
enum ComputerAsks: String, CaseIterable, Identifiable, Sendable {
    case each, serious, never

    var id: Self { self }

    var title: String {
        switch self {
        case .each: Copy.Computer.asksEach
        case .serious: Copy.Computer.asksSerious
        case .never: Copy.Computer.asksNever
        }
    }

    var note: String {
        switch self {
        case .each: Copy.Computer.asksEachNote
        case .serious: Copy.Computer.asksSeriousNote
        case .never: Copy.Computer.asksNeverNote
        }
    }

    /// The choice in a few words, on the row that leads to it.
    var now: String {
        switch self {
        case .each: Copy.Computer.nowEach
        case .serious: Copy.Computer.nowSerious
        case .never: Copy.Computer.nowNever
        }
    }
}

/// `GET /api/computer`.
struct ComputerAbout: Decodable, Equatable, Sendable {
    let isThere: Bool
    /// The switch for the whole Mac. Nothing from a helper that only knows the one of each session.
    let isOn: Bool?
    /// Nothing from a helper that can't be told to ask less.
    let asks: ComputerAsks?
    let text: String
    let permissions: [ComputerPermission]

    enum CodingKeys: String, CodingKey { case isThere = "is_there", isOn = "is_on", asks, text, permissions }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        isThere = c.kindly(.isThere) ?? false
        isOn = c.kindly(.isOn)
        let word: String? = c.kindly(.asks)
        asks = word.flatMap(ComputerAsks.init)
        text = c.kindly(.text) ?? ""
        permissions = c.kindly(all: .permissions)
    }
}

/// Something the session has a yes for that is longer than one step.
struct ComputerAllowed: Decodable, Equatable, Identifiable, Sendable {
    let what: String
    let kind: String
    let name: String
    let line: String
    let until: String
    var id: String { what }

    enum CodingKeys: String, CodingKey { case what, kind, name, line, until }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        what = try c.decode(String.self, forKey: .what)
        kind = c.kindly(.kind) ?? ""
        name = c.kindly(.name) ?? ""
        line = c.kindly(.line) ?? name
        until = c.kindly(.until) ?? ""
    }

    /// How long the yes lasts. Nothing for a length the app does not know.
    var untilWords: String? {
        switch until {
        case "run": Copy.Computer.untilRun
        case "session": Copy.Computer.untilSession
        case "project": Copy.Computer.untilProject
        default: nil
        }
    }
}

struct ComputerPictureNames: Decodable, Equatable, Sendable {
    var before: String?
    var after: String?
    var asked: String?

    /// The one that shows best how it stands.
    var best: String? { after ?? before ?? asked }
}

/// One step of an agent in an app, however it ended.
struct ComputerStep: Decodable, Equatable, Identifiable, Sendable {
    let n: Int
    let at: String
    let call: String
    let app: ComputerApp?
    let action: String
    let line: String
    let status: String
    let why: String?
    let stakes: [String]
    let answer: String?
    let pictures: ComputerPictureNames
    var id: Int { n }

    enum CodingKeys: String, CodingKey { case n, at, call, app, action = "do", line, status, why, stakes, answer, pictures }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        n = try c.decode(Int.self, forKey: .n)
        at = c.kindly(.at) ?? ""
        call = c.kindly(.call) ?? ""
        app = c.kindly(.app)
        action = c.kindly(.action) ?? ""
        line = c.kindly(.line) ?? ""
        status = c.kindly(.status) ?? ""
        why = c.kindly(.why)
        stakes = c.kindly(all: .stakes)
        answer = c.kindly(.answer)
        pictures = c.kindly(.pictures) ?? ComputerPictureNames()
    }
}

// MARK: - The work list

struct ComputerWorkList: Decodable, Equatable, Sendable {
    struct Item: Decodable, Equatable, Sendable {
        let text: String
        let state: String
        let note: String?
        enum CodingKeys: String, CodingKey { case text, state, note }
        init(text: String, state: String, note: String? = nil) { (self.text, self.state, self.note) = (text, state, note) }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            text = c.kindly(.text) ?? ""
            state = c.kindly(.state) ?? "open"
            note = c.kindly(.note)
        }
    }

    let items: [Item]
    /// The helper's own count, in words. It counts, not the app.
    let words: String

    enum CodingKeys: String, CodingKey { case items, words }

    init(items: [Item], words: String) { (self.items, self.words) = (items, words) }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        items = c.kindly(all: .items)
        words = c.kindly(.words) ?? ""
    }

    /// Done, now and open. "Now" is the first open item, and only while somebody is at it.
    func parts(isWorking: Bool) -> (done: [Item], now: Item?, open: [Item]) {
        let done = items.filter { $0.state != "open" }
        var open = items.filter { $0.state == "open" }
        let now = isWorking && !open.isEmpty ? open.removeFirst() : nil
        return (done, now, open)
    }
}

// MARK: - The state of a session

/// What the session waits for. `other` is one that this app does not know yet.
enum ComputerWait: Equatable, Sendable {
    case yes, person, handOver, password, permission, unlock, other

    init?(_ word: String?) {
        switch word {
        case nil, "": return nil
        case "yes": self = .yes
        case "person": self = .person
        case "hand_over": self = .handOver
        case "password": self = .password
        case "permission": self = .permission
        case "unlock": self = .unlock
        default: self = .other
        }
    }
}

/// The state, as `computer_changed` brings it, and with what is allowed and the last steps as the routes do.
struct ComputerState: Decodable, Equatable, Sendable {
    /// Absent on a helper that only supports single tasks.
    let live: Bool?
    /// Per-session Slingshot strictness override when running live.
    let strict: Bool?
    let isThere: Bool
    let isOn: Bool
    let isWorking: Bool
    let app: ComputerApp?
    let now: String
    let waitsFor: ComputerWait?
    let workList: ComputerWorkList?
    /// `nil` when the event left them out, so what was known stays.
    var allowed: [ComputerAllowed]?
    var steps: [ComputerStep]?

    enum CodingKeys: String, CodingKey {
        case live, strict, isThere = "is_there", isOn = "is_on", isWorking = "is_working", app, now
        case waitsFor = "waits_for", workList = "work_list", allowed, steps
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        isThere = c.kindly(.isThere) ?? false
        isOn = c.kindly(.isOn) ?? false
        live = c.kindly(.live)
        strict = c.kindly(.strict)
        isWorking = c.kindly(.isWorking) ?? false
        app = c.kindly(.app)
        now = c.kindly(.now) ?? ""
        waitsFor = ComputerWait(c.kindly(.waitsFor))
        workList = c.kindly(.workList)
        allowed = c.contains(.allowed) ? c.kindly(all: .allowed) : nil
        steps = c.contains(.steps) ? c.kindly(all: .steps) : nil
    }

    /// An agent is at an app, so which one is said and Stop is at hand.
    var appAtWork: ComputerApp? { isWorking ? app : nil }
}

/// Everything about one session, kept up to date by the routes and the events.
struct ComputerModel: Equatable, Sendable {
    var about: ComputerAbout?
    private(set) var state: ComputerState?
    private(set) var steps: [ComputerStep] = []
    private(set) var workList: ComputerWorkList?
    private(set) var allowed: [ComputerAllowed] = []
    /// Pictures that the helper has said it has now, so a view that found none asks again.
    private(set) var arrived: Set<String> = []

    mutating func take(_ new: ComputerState) {
        state = new
        workList = new.workList
        if let allowed = new.allowed { self.allowed = allowed }
        for step in new.steps ?? [] { take(step) }
    }

    /// A step is told once and stays as it is, so the same number again changes nothing.
    mutating func take(_ step: ComputerStep) {
        let place = steps.firstIndex { $0.n >= step.n } ?? steps.endIndex
        if place < steps.endIndex, steps[place].n == step.n { steps[place] = step } else { steps.insert(step, at: place) }
    }

    mutating func take(_ list: ComputerWorkList) { workList = list }
    mutating func arrived(_ name: String) { arrived.insert(name) }

    /// The steps that belong to tool calls, in order, so they stand there in the conversation.
    func steps(of calls: some Sequence<String>) -> [ComputerStep] {
        let wanted = Set(calls)
        return steps.filter { wanted.contains($0.call) }
    }
}

// MARK: - The switch of a session

enum ComputerSwitch: Equatable, Sendable {
    /// An older helper, or nothing known yet.
    case hidden
    /// Not possible on this Mac, and why.
    case unavailable(String)
    /// It can be switched, but macOS does not allow it yet.
    case permissionMissing(isOn: Bool, permission: ComputerPermission)
    case on, off

    init(about: ComputerAbout?, state: ComputerState?) {
        guard let about else { self = .hidden; return }
        if !about.isThere { self = .unavailable(about.text); return }
        guard let state else { self = .hidden; return }
        if let missing = about.permissions.first(where: { $0.isNeeded && !$0.isGiven }) {
            self = .permissionMissing(isOn: state.isOn, permission: missing)
        } else {
            self = state.isOn ? .on : .off
        }
    }

    var isOn: Bool {
        switch self {
        case .on: true
        case let .permissionMissing(isOn, _): isOn
        default: false
        }
    }
}

// MARK: - A question

/// A question about work in other apps, out of `arguments_json` of an approval. `nil` for every other approval.
struct ComputerQuestion: Equatable, Sendable {
    enum Kind: Equatable, Sendable {
        case app, site, files, clipboard, typing, script, step
        /// One that this app does not know. Title and line say enough.
        case other
    }

    struct Field: Decodable, Equatable, Sendable {
        let name: String
        let value: String
        let length: Int?
        enum CodingKeys: String, CodingKey { case name, value, length }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            name = c.kindly(.name) ?? ""
            value = c.kindly(.value) ?? ""
            length = c.kindly(.length)
        }
    }

    struct ReadText: Decodable, Equatable, Sendable {
        let source: String
        let text: String
    }

    struct Choice: Equatable, Identifiable, Sendable {
        let decision: ApprovalDecision
        let words: String
        /// The one filled button of the card.
        let isFilled: Bool
        var id: String { decision.rawValue }
    }

    let kind: Kind
    let title: String
    let text: String
    let app: ComputerApp?
    let apps: [ComputerApp]
    let window: String
    let fields: [Field]
    /// The whole text that would be typed, or the whole script.
    let writes: String?
    let script: String?
    let file: String?
    let site: String?
    let address: String?
    let read: String?
    let readTexts: [ReadText]
    let picture: String?
    /// What will be pressed, in parts of the picture's width and height.
    let frame: CGRect?
    let choices: [Choice]

    init?(_ approval: ApprovalRequest) {
        self.init(json: approval.argumentsJSON)
    }

    init?(json: String) {
        guard let data = json.data(using: .utf8), let raw = try? JSONDecoder().decode(Raw.self, from: data),
              let kind = raw.kind, let title = raw.title, !title.isEmpty, let choices = raw.choices else { return nil }
        self.kind = switch kind {
        case "app": .app
        case "site": .site
        case "files": .files
        case "clipboard": .clipboard
        case "typing": .typing
        case "script": .script
        case "step": .step
        default: .other
        }
        self.title = title
        text = raw.text ?? ""
        app = raw.app
        apps = raw.apps ?? []
        window = raw.window ?? ""
        fields = raw.fields ?? []
        writes = raw.writes
        script = raw.script
        file = raw.file
        site = raw.site.flatMap { $0.isEmpty ? nil : $0 }
        address = raw.address.flatMap { $0.isEmpty ? nil : $0 }
        read = raw.read
        readTexts = raw.read_texts ?? []
        picture = raw.picture
        frame = raw.frame.flatMap(Self.place)
        var filled = false
        var seen = Set<String>()
        var known = choices.compactMap { choice -> Choice? in
            guard !choice.words.isEmpty, seen.insert(choice.decision).inserted else { return nil }
            guard let decision = ApprovalDecision(rawValue: choice.decision) else { return nil }
            let isFilled = !filled && decision != .reject
            if isFilled { filled = true }
            return Choice(decision: decision, words: choice.words, isFilled: isFilled)
        }
        // Never invent a yes for a newer helper's question.
        if !known.contains(where: { $0.decision == .reject }) {
            known.append(Choice(decision: .reject, words: Copy.Models.no, isFilled: false))
        }
        self.choices = known
    }

    private static func place(_ parts: [Double]) -> CGRect? {
        guard parts.count == 4, parts.allSatisfy({ $0.isFinite && $0 >= 0 && $0 <= 1 }), parts[2] > 0, parts[3] > 0
        else { return nil }
        return CGRect(x: parts[0], y: parts[1], width: parts[2], height: parts[3])
    }

    private struct Raw: Decodable {
        struct Choice: Decodable { let decision: String; let words: String }
        let kind: String?
        let title: String?
        let text: String?
        let app: ComputerApp?
        let apps: [ComputerApp]?
        let window: String?
        let fields: [Field]?
        let writes: String?
        let script: String?
        let file: String?
        let site: String?
        let address: String?
        let read: String?
        let read_texts: [ReadText]?
        let picture: String?
        let frame: [Double]?
        let choices: [Choice]?
    }

    /// Short enough to be read and answered in the conversation of a phone. Whatever is sent, run or was read from others
    /// has a page of its own, with the buttons below all of it.
    var fitsInConversation: Bool {
        switch kind {
        case .app, .clipboard, .typing: return picture == nil && read == nil && lines.isEmpty
        case .site, .files, .script, .step, .other: return false
        }
    }

    /// The lines of what will happen, for whoever can't see the picture, and all of what would be typed or run.
    var lines: [(name: String, value: String)] {
        var lines: [(String, String)] = []
        if let site { lines.append((Copy.Computer.site, site)) }
        if let address { lines.append((Copy.Computer.address, address)) }
        if let file { lines.append((Copy.Computer.file, file)) }
        for field in fields {
            var value = field.value
            if let length = field.length, length > value.count { value += "\n" + Copy.Computer.goesOn(length) }
            lines.append((field.name, value))
        }
        if let writes { lines.append((Copy.Computer.writes, writes)) }
        if let script { lines.append((Copy.Computer.script, script)) }
        return lines
    }
}

/// Whether the yes that a card shows still stands. It belongs to one question, with its picture and its step.
enum ComputerStanding: Equatable, Sendable {
    case open
    /// A newer question for the same step: the card says so, and the old button can't be pressed.
    case changed(ApprovalRequest)
    case gone

    init(shown: ApprovalRequest, pending: [ApprovalRequest]) {
        if let same = pending.first(where: { $0.id == shown.id }) {
            self = same.argumentsJSON == shown.argumentsJSON ? .open : .changed(same)
        } else if let newer = pending.last(where: { $0.toolCallID == shown.toolCallID && $0.sessionID == shown.sessionID }) {
            self = .changed(newer)
        } else {
            self = .gone
        }
    }
}
