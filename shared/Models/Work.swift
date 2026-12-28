import Foundation

/// Where a session stands, why, and the one next step. The Mac decides all of it and writes the
/// sentences, so every device says the same.
///
/// Everything in it is read kindly: what this version does not know is left out, and the rest
/// still shows.
struct Work: Codable, Equatable, Hashable, Sendable {
    enum State: String, Codable, CaseIterable, Sendable {
        case needsYou = "needs_you"
        case ready, working, done
    }

    enum Reason: String, Sendable {
        case approval, question, secret
        case landing, writing, checking, waiting
        case lost, limit, clash, failed, stopped
        case notLanded = "not_landed"
        case checksFailed = "checks_failed"
        case testsBent = "tests_bent"
        case roundsExhausted = "rounds_exhausted"
        case requestOpen = "request_open"
        case `guard` = "guard"
        case unchecked, checked, committed, changed, answered
        case noChecks = "no_checks"
        case inMain = "in_main"
        case new
    }

    let state: State
    /// As the Mac calls it.
    var why: String
    /// One sentence, with code between backticks.
    var line: String
    var next: Step?
    /// Two at most, always in plain words beside the next step.
    var also: [Step] = []
    /// Smaller is higher in the list.
    var order = 0
    /// Someone has looked at it since it came to stand like this, on any device.
    var isSeen = true
    var asks: Asked?
    var changes: Changes?
    var checks: Checks?
    var clash: Clash?
    var main: Main?
    var request: Request?
    var limit: Limit?
    var landing: Landing?
    var `guard`: Guard? = nil
    var handover: Handover? = nil
    var race: Race? = nil
    var group: Group? = nil
    /// Per-repository status for multi-repository projects; `nil` for single-repository projects.
    var repos: [WorkRepo]? = nil
    var landingID: String? = nil
    var undoTips: [String: String]? = nil

    var singleUndo: UndoMergeRequest? {
        guard !isMultiRepo, main?.state == .inMain, let branch = main?.branch,
              let landingID, !landingID.isEmpty, let undoTips, undoTips.count == 1,
              let tip = undoTips[branch], !tip.isEmpty else { return nil }
        return UndoMergeRequest(landingID: landingID, expectedTips: undoTips)
    }
    /// Files changed by hand since the last message. The next message takes them along.
    var byHand: [String] = []
    /// Stable identifier for deduplicating and clearing notifications across devices.
    var eventID: String? = nil
    /// External hosts or items read in this session. While non-empty, actions ask first.
    var outsideRead: [String] = []
    /// Proof status emitted even when `checks` is absent on non-Git folders or clean repos.
    var proof: ProofStatus? = nil

    var reason: Reason? { Reason(rawValue: why) }

    /// The open conversation does not get notification banners. Speak only a new decision or result.
    func announcement(after previous: Work?) -> String? {
        guard let previous, !line.isEmpty else { return nil }
        if state == .needsYou && previous.state != .needsYou { return line }
        if previous.reason == .writing && (state == .ready || state == .done) { return line }
        switch reason {
        case .answered:
            return previous.reason == .answered ? nil : line
        case .question:
            if previous.reason != .question { return line }
            guard let eventID, let prior = previous.eventID else { return nil }
            return eventID != prior ? line : nil
        case .checked, .checksFailed, .testsBent, .roundsExhausted:
            return previous.reason == .checking || previous.checks?.state == .running ? line : nil
        default:
            return nil
        }
    }

    /// It tells what the worker does right now. The live connection knows that earlier.
    var isAboutTheRun: Bool { reason == .writing || reason == .approval || reason == .question || reason == .secret }

    /// The offered steps this version can carry out.
    var steps: [Step] { ([next].compactMap { $0 } + also).filter { $0.action != nil } }

    func offers(_ action: Action) -> Step? { steps.first { $0.action == action } }

    // MARK: - Steps

    enum Action: String, CaseIterable, Sendable {
        case allow, refuse, answer, stop, land, `switch`, wait, retry, check, commit, push
        case alwaysAllow = "always_allow"
        case allowSite = "allow_site"
        case showLost = "show_lost"
        case fixClash = "fix_clash"
        case showClash = "show_clash"
        case fixChecks = "fix_checks"
        case showChecks = "show_checks"
        case chooseChecks = "choose_checks"
        case showChanges = "show_changes"
        case goOn = "go_on"
        case goBack = "go_back"
        case pullRequest = "pull_request"
        case openRequest = "open_request"
        case cleanUp = "clean_up"
        case cleanSwitch = "clean_switch"
        case keepRace = "keep_race"
        case removeLoser = "remove_loser"
        case splitPlan = "split_plan"
        case startGroup = "start_group"
        case landGroup = "land_group"
        case undoMerge = "undo_merge"
        case pushAll = "push_all"
    }

    struct Step: Codable, Equatable, Hashable, Identifiable, Sendable {
        /// As the Mac calls it.
        let name: String
        var title: String
        /// One more sentence for whoever wants to know what will happen.
        var note: String?
        /// In plain words, even where it is the next step.
        var isQuiet = false
        /// Who takes over, for `switch`.
        var agentID: String?
        var modelID: String?

        var id: String { name }
        var action: Action? { Action(rawValue: name) }

        init(_ action: Action, _ title: String, note: String? = nil, isQuiet: Bool = false, agentID: String? = nil) {
            name = action.rawValue
            self.title = title
            self.note = note
            self.isQuiet = isQuiet
            self.agentID = agentID
        }

        enum CodingKeys: String, CodingKey {
            case name = "do"
            case title, note
            case isQuiet = "quiet"
            case agentID = "agent"
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            name = try c.decode(String.self, forKey: .name)
            title = try c.decode(String.self, forKey: .title)
            note = c.kindly(.note)
            isQuiet = c.kindly(.isQuiet) ?? false
            agentID = c.kindly(.agentID)
        }
    }

    // MARK: - Facts

    /// The approval or question that is open.
    struct Asked: Codable, Equatable, Hashable, Sendable {
        let kind: String
        let id: String
        /// Defaults conservatively when an older helper omits these fields.
        var atStake = true
        var fitsBanner = false
        /// Other pending sandboxed `run_command` approvals in the same project asking for the exact same command.
        var sameCount = 0

        init(
            kind: String,
            id: String,
            atStake: Bool = true,
            fitsBanner: Bool = false,
            sameCount: Int = 0
        ) {
            self.kind = kind
            self.id = id
            self.atStake = atStake
            self.fitsBanner = fitsBanner
            self.sameCount = sameCount
        }

        enum CodingKeys: String, CodingKey {
            case kind, id
            case atStake = "at_stake"
            case fitsBanner = "fits_banner"
            case sameCount = "same_count"
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            kind = try c.decode(String.self, forKey: .kind)
            id = try c.decode(String.self, forKey: .id)
            atStake = c.kindly(.atStake) ?? true
            fitsBanner = c.kindly(.fitsBanner) ?? false
            sameCount = c.kindly(.sameCount) ?? 0
        }
    }

    struct Changes: Codable, Equatable, Hashable, Sendable {
        var files = 0
        var added = 0
        var removed = 0
        /// Not committed yet.
        var openFiles = 0
        var commits = 0
        var leftOut: LeftOut?

        /// New files in the thousands, or very large ones. The Mac counts them and does not read
        /// them.
        struct LeftOut: Codable, Equatable, Hashable, Sendable {
            let files: Int
            var places: [String]?
        }

        enum CodingKeys: String, CodingKey {
            case files, added, removed, commits
            case openFiles = "open_files"
            case leftOut = "left_out"
        }
    }

    struct Checks: Codable, Equatable, Hashable, Sendable {
        enum State: String, Codable, Sendable {
            /// None are chosen for this project.
            case none
            case looking, waiting, running, passed, failed, stopped
            /// Files have changed since.
            case old
        }

        let state: State
        var name: String?
        var passed = 0
        var failed = 0
        var seconds: Double?
        /// When it ended, or when it began while it runs.
        var at: String?
        var firstFailure: String?
        /// "copy" for a clean copy of the files, "folder" for the folder itself.
        var place: String?
        var guardBlocked = 0
        var guardWarned = 0
        var fixRound = 0
        var fixRounds = 3
        var hasProof = false
        var proofStale = false

        enum CodingKeys: String, CodingKey {
            case state, name, passed, failed, seconds, at
            case firstFailure = "first_failure"
            case place = "where"
            case guardBlocked = "guard_blocked"
            case guardWarned = "guard_warned"
            case fixRound = "fix_round"
            case fixRounds = "fix_rounds"
            case hasProof = "has_proof"
            case proofStale = "proof_stale"
        }
    }

    struct Clash: Codable, Equatable, Hashable, Sendable {
        enum State: String, Codable, Sendable {
            case none
            /// Both changed the same lines, and Git cannot join them.
            case lines
            /// Both changed the same file, in different places.
            case sameFile = "same_file"
            case looking
        }

        struct Other: Codable, Equatable, Hashable, Sendable {
            /// The other session, where it is one.
            var sessionID: String?
            var title: String
            var files: [String] = []
            var kind: State = .lines
            var isMain = false

            enum CodingKeys: String, CodingKey {
                case title, files, kind
                case sessionID = "id"
                case isMain = "is_main"
            }
        }

        let state: State
        var with: [Other] = []
    }

    struct Main: Codable, Equatable, Hashable, Sendable {
        enum State: String, Codable, Sendable {
            case open
            case inMain = "in_main"
            case lost, unclear, looking
        }

        let state: State
        /// The real name of the branch the work belongs into.
        var branch = "main"
        var ahead = 0
        var behind = 0
        var lines = 0
        var missing = 0
        /// How many of its lines someone has changed there since then, on purpose.
        var changed = 0
        /// When it arrived.
        var at: String?
        /// What to ask the project for to see it in full.
        var piece: String?
        var solutions: [String] = []
    }

    /// A pull request that belongs to it.
    struct Request: Codable, Equatable, Hashable, Sendable {
        let number: Int
        let url: String
        var state = "open"
        var failed = 0
        var waitsFor: String?

        enum CodingKeys: String, CodingKey {
            case number, url, state, failed
            case waitsFor = "waits_for"
        }
    }

    /// An agent that has used up what the plan allows.
    struct Limit: Codable, Equatable, Hashable, Sendable {
        let agentID: String
        var name: String
        var until: String?
        /// It waits for that time and then goes on by itself.
        var goesOn = false

        enum CodingKeys: String, CodingKey {
            case name, until
            case agentID = "agent"
            case goesOn = "goes_on"
        }
    }

    /// The way into main, step by step.
    struct Landing: Codable, Equatable, Hashable, Sendable {
        enum Step: String, CaseIterable, Sendable {
            case commit, compare
            case takeIn = "take_in"
            case check
            case prepareMerges = "prepare_merges"
            case merge
            case applyLocal = "apply_local"
            case prove
        }

        /// Step name sent while a session waits behind another in the merge queue.
        /// Kept outside `Step` because `MainWork.swift` switches exhaustively on it.
        static let waitStep = "wait"

        let step: String
        var line: String
        /// Its place in the line of those that want into the same branch. 1 is its turn.
        var place = 1
        var at: String?
        /// Multi-repository landing ID passed to `POST /api/sessions/{id}/undo-merge`.
        var landingID: String? = nil

        var known: Step? { Step(rawValue: step) }
        var isWaiting: Bool { step == Self.waitStep || place > 1 }
    }

    /// Stop guard that halted a run from outside the model.
    struct Guard: Codable, Equatable, Hashable, Sendable {
        enum Kind: String, Codable, Sendable {
            case sameError = "same_error"
            case noProgress = "no_progress"
            case stall
            case fileEmptied = "file_emptied"
            case diskLow = "disk_low"
        }

        let kind: String
        var count: Int = 0
        var at: String? = nil
        var file: String? = nil
        /// Defaults to false so missing data never claims an undo snapshot exists.
        var saved: Bool = false
        var line: String = ""

        var knownKind: Kind? { Kind(rawValue: kind) }
    }

    /// Details of the latest agent hand-over on a session.
    struct Handover: Codable, Equatable, Hashable, Sendable {
        var fromAgent: String
        var toAgent: String
        var step: String? = nil
        var keptAttempts: Int = 0
        var clean: Bool = false
        var auto: Bool = false
        var at: String? = nil

        enum CodingKeys: String, CodingKey {
            case step, clean, auto, at
            case fromAgent = "from_agent"
            case toAgent = "to_agent"
            case keptAttempts = "kept_attempts"
        }
    }

    /// Reference to a side-by-side agent race attached to a session.
    struct Race: Codable, Equatable, Hashable, Sendable {
        let id: String
        var recommended: Bool = false
        var kept: Bool = false
    }

    /// Membership of a session inside a split plan group.
    struct Group: Codable, Equatable, Hashable, Sendable {
        let id: String
        var title: String = ""
        var part: Int = 0
        var of: Int = 0
        var waitsFor: String? = nil

        enum CodingKeys: String, CodingKey {
            case id, title, part, of
            case waitsFor = "waits_for"
        }
    }
}

// MARK: - Reading it kindly

extension KeyedDecodingContainer {
    /// Nothing where it is missing or not what it should be.
    func kindly<T: Decodable>(_ key: Key) -> T? { (try? decodeIfPresent(T.self, forKey: key)) ?? nil }

    /// The entries that can be read.
    func kindly<T: Decodable>(all key: Key) -> [T] {
        let list: [Kindly<T>]? = kindly(key)
        return list?.compactMap(\.value) ?? []
    }
}

private struct Kindly<T: Decodable>: Decodable {
    let value: T?

    init(from decoder: Decoder) throws { value = try? T(from: decoder) }
}

extension Work {
    enum CodingKeys: String, CodingKey {
        case state, why, line, next, also, order, asks, changes, checks, clash, main, request, limit, landing
        case `guard`, handover, race, group, repos
        case landingID = "landing_id"
        case undoTips = "undo_tips"
        case isSeen = "seen"
        case byHand = "by_hand"
        case eventID = "event_id"
        case outsideRead = "outside_read"
        case proof
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = try c.decode(State.self, forKey: .state)
        why = c.kindly(.why) ?? ""
        line = c.kindly(.line) ?? ""
        next = c.kindly(.next)
        also = Array(c.kindly(all: .also).prefix(2))
        order = c.kindly(.order) ?? 0
        isSeen = c.kindly(.isSeen) ?? true
        asks = c.kindly(.asks)
        changes = c.kindly(.changes)
        checks = c.kindly(.checks)
        clash = c.kindly(.clash)
        main = c.kindly(.main)
        request = c.kindly(.request)
        limit = c.kindly(.limit)
        landing = c.kindly(.landing)
        self.`guard` = c.kindly(.`guard`)
        handover = c.kindly(.handover)
        race = c.kindly(.race)
        group = c.kindly(.group)
        landingID = c.kindly(.landingID)
        undoTips = c.kindly(.undoTips)
        if c.contains(.repos), (try? c.decodeNil(forKey: .repos)) != true,
           let rawRepos: [Kindly<WorkRepo>] = c.kindly(.repos) {
            let decoded = rawRepos.compactMap(\.value)
            repos = (decoded.isEmpty && !rawRepos.isEmpty) ? nil : decoded
        } else {
            repos = nil
        }
        byHand = (c.kindly(all: .byHand) as [String]).filter { !$0.isEmpty }
        eventID = c.kindly(.eventID)
        outsideRead = (c.kindly(all: .outsideRead) as [String])
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        proof = c.kindly(.proof)
    }
}

extension Work.Changes {
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        files = c.kindly(.files) ?? 0
        added = c.kindly(.added) ?? 0
        removed = c.kindly(.removed) ?? 0
        openFiles = c.kindly(.openFiles) ?? 0
        commits = c.kindly(.commits) ?? 0
        leftOut = c.kindly(.leftOut)
    }
}

extension Work.Checks {
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = try c.decode(State.self, forKey: .state)
        name = c.kindly(.name)
        passed = c.kindly(.passed) ?? 0
        failed = c.kindly(.failed) ?? 0
        seconds = c.kindly(.seconds)
        at = c.kindly(.at)
        firstFailure = c.kindly(.firstFailure)
        place = c.kindly(.place)
        guardBlocked = c.kindly(.guardBlocked) ?? 0
        guardWarned = c.kindly(.guardWarned) ?? 0
        fixRound = c.kindly(.fixRound) ?? 0
        fixRounds = c.kindly(.fixRounds) ?? 3
        hasProof = c.kindly(.hasProof) ?? false
        proofStale = c.kindly(.proofStale) ?? false
    }
}

extension Work.Clash {
    enum CodingKeys: CodingKey { case state, with }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = try c.decode(State.self, forKey: .state)
        with = c.kindly(all: .with)
    }
}

extension Work.Clash.Other {
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        sessionID = c.kindly(.sessionID)
        title = c.kindly(.title) ?? ""
        files = c.kindly(.files) ?? []
        kind = c.kindly(.kind) ?? .lines
        isMain = c.kindly(.isMain) ?? false
    }
}

extension Work.Main {
    enum CodingKeys: CodingKey { case state, branch, ahead, behind, lines, missing, changed, at, piece, solutions }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = try c.decode(State.self, forKey: .state)
        branch = c.kindly(.branch) ?? "main"
        ahead = c.kindly(.ahead) ?? 0
        behind = c.kindly(.behind) ?? 0
        lines = c.kindly(.lines) ?? 0
        missing = c.kindly(.missing) ?? 0
        changed = c.kindly(.changed) ?? 0
        at = c.kindly(.at)
        piece = c.kindly(.piece)
        solutions = c.kindly(all: .solutions)
    }
}

extension Work.Request {
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        number = try c.decode(Int.self, forKey: .number)
        url = try c.decode(String.self, forKey: .url)
        state = c.kindly(.state) ?? "open"
        failed = c.kindly(.failed) ?? 0
        waitsFor = c.kindly(.waitsFor)
    }
}

extension Work.Limit {
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        agentID = try c.decode(String.self, forKey: .agentID)
        name = c.kindly(.name) ?? agentID
        until = c.kindly(.until)
        goesOn = c.kindly(.goesOn) ?? false
    }
}

extension Work.Landing {
    enum CodingKeys: String, CodingKey {
        case step, line, place, at
        case landingID = "landing_id"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        step = c.kindly(.step) ?? ""
        line = c.kindly(.line) ?? ""
        place = c.kindly(.place) ?? 1
        at = c.kindly(.at)
        landingID = c.kindly(.landingID)
    }
}

extension Work.Guard {
    enum CodingKeys: CodingKey { case kind, count, at, file, saved, line }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = c.kindly(.kind) ?? ""
        count = c.kindly(.count) ?? 0
        at = c.kindly(.at)
        file = c.kindly(.file)
        saved = c.kindly(.saved) ?? false
        line = c.kindly(.line) ?? ""
    }
}

extension Work.Handover {
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        fromAgent = c.kindly(.fromAgent) ?? ""
        toAgent = c.kindly(.toAgent) ?? ""
        step = c.kindly(.step)
        keptAttempts = c.kindly(.keptAttempts) ?? 0
        clean = c.kindly(.clean) ?? false
        auto = c.kindly(.auto) ?? false
        at = c.kindly(.at)
    }
}

extension Work.Race {
    enum CodingKeys: CodingKey { case id, recommended, kept }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .id)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty race ID.")
        }
        id = rawID
        recommended = c.kindly(.recommended) ?? false
        kept = c.kindly(.kept) ?? false
    }
}

extension Work.Group {
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .id)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty group ID.")
        }
        id = rawID
        title = c.kindly(.title) ?? ""
        part = c.kindly(.part) ?? 0
        of = c.kindly(.of) ?? 0
        waitsFor = c.kindly(.waitsFor)
    }
}
