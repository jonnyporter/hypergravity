import Foundation

/// One provenance entry matching `server/hypergravity_server/origins/__init__.py` (`Origin`)
/// and `work_why.py` (`LineOrigin`).
struct LineOrigin: Codable, Equatable, Hashable, Sendable {
    enum Kind: String, Codable, Sendable {
        case step, hand, git
    }

    enum Confidence: String, Codable, Sendable {
        case exact, inferred, around
    }

    /// Kindly-decoded check snapshot matching `work_why.py` (`checks: Any`) and
    /// `work.CheckResult.state` (including `"blocked"` or dicts without `state`).
    struct Checks: Codable, Equatable, Hashable, Sendable {
        var state: String?
        var name: String?
        var passed: Int
        var failed: Int
        var seconds: Double?
        var at: String?
        var firstFailure: String?
        var place: String?

        enum CodingKeys: String, CodingKey {
            case state, name, passed, failed, seconds, at
            case firstFailure = "first_failure"
            case place = "where"
        }

        init(
            state: String? = nil,
            name: String? = nil,
            passed: Int = 0,
            failed: Int = 0,
            seconds: Double? = nil,
            at: String? = nil,
            firstFailure: String? = nil,
            place: String? = nil
        ) {
            self.state = state
            self.name = name
            self.passed = passed
            self.failed = failed
            self.seconds = seconds
            self.at = at
            self.firstFailure = firstFailure
            self.place = place
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            state = c.kindly(.state)
            name = c.kindly(.name)
            passed = c.kindly(.passed) ?? 0
            failed = c.kindly(.failed) ?? 0
            seconds = c.kindly(.seconds)
            at = c.kindly(.at)
            firstFailure = c.kindly(.firstFailure)
            place = c.kindly(.place)
        }
    }

    let kind: String
    let confidence: String
    let isHeldBack: Bool
    let commit: String?
    let author: String?
    let pullRequest: Int?
    let date: String?
    let session: String?
    let step: String?
    let message: String?
    let worker: String?
    let checks: Checks?

    var knownKind: Kind? { Kind(rawValue: kind) }
    var knownConfidence: Confidence? { Confidence(rawValue: confidence) }
    var shortCommit: String? { commit.map { String($0.prefix(7)) } }
    var canOpenMessage: Bool { !isHeldBack && !(session ?? "").isEmpty && !(step ?? "").isEmpty }

    enum CodingKeys: String, CodingKey {
        case kind, confidence, commit, author, date, session, step, message, worker, checks
        case isHeldBack = "is_held_back"
        case pullRequest = "pull_request"
    }

    init(
        kind: String,
        confidence: String = Confidence.exact.rawValue,
        isHeldBack: Bool = false,
        commit: String? = nil,
        author: String? = nil,
        pullRequest: Int? = nil,
        date: String? = nil,
        session: String? = nil,
        step: String? = nil,
        message: String? = nil,
        worker: String? = nil,
        checks: Checks? = nil
    ) {
        self.kind = kind
        self.confidence = confidence
        self.isHeldBack = isHeldBack
        self.commit = commit
        self.author = author
        self.pullRequest = pullRequest
        self.date = date
        self.session = session
        // Held-back requests never keep prompt text or the step carrying it.
        self.step = isHeldBack ? nil : step
        self.message = isHeldBack ? nil : message
        self.worker = worker
        self.checks = checks
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedKind = try c.decode(String.self, forKey: .kind)
        let decodedConfidence = c.kindly(.confidence) ?? Confidence.exact.rawValue
        let heldBack = decodeHeldBack(from: c, forKey: .isHeldBack)
        self.init(
            kind: decodedKind,
            confidence: decodedConfidence,
            isHeldBack: heldBack,
            commit: c.kindly(.commit),
            author: c.kindly(.author),
            pullRequest: c.kindly(.pullRequest),
            date: c.kindly(.date),
            session: c.kindly(.session),
            step: heldBack ? nil : c.kindly(.step),
            message: heldBack ? nil : c.kindly(.message),
            worker: c.kindly(.worker),
            checks: c.kindly(.checks)
        )
    }
}

/// Response from `GET /api/project/why-line`, mirroring `work_why.WhyLine`.
struct WhyLine: Codable, Equatable, Sendable {
    let file: String
    let line: Int
    let kind: String?
    let confidence: String?
    let isHeldBack: Bool
    let commit: String?
    let author: String?
    let pullRequest: Int?
    let date: String?
    let session: String?
    let step: String?
    let messageID: String?
    let message: String?
    let worker: String?
    let checks: LineOrigin.Checks?
    let note: String
    let isLooking: Bool
    let origins: [LineOrigin]

    var knownKind: LineOrigin.Kind? { kind.flatMap(LineOrigin.Kind.init(rawValue:)) }
    var knownConfidence: LineOrigin.Confidence? { confidence.flatMap(LineOrigin.Confidence.init(rawValue:)) }
    var primary: LineOrigin? { origins.first }
    var shortCommit: String? { commit.map { String($0.prefix(7)) } }
    var isEmpty: Bool { !isLooking && origins.isEmpty && kind == nil && commit == nil }
    var canOpenMessage: Bool { !isHeldBack && !(session ?? "").isEmpty && !(messageID ?? "").isEmpty }

    var displayNote: String {
        if !note.isEmpty { return note }
        if isLooking { return Copy.WhyLine.checking }
        return Copy.WhyLine.missing
    }

    enum CodingKeys: String, CodingKey {
        case file, line, kind, confidence, commit, author, date, session, step, message, worker, checks, note, origins
        case isHeldBack = "is_held_back"
        case pullRequest = "pull_request"
        case messageID = "message_id"
        case isLooking = "is_looking"
    }

    init(
        file: String,
        line: Int,
        kind: String? = nil,
        confidence: String? = nil,
        isHeldBack: Bool = false,
        commit: String? = nil,
        author: String? = nil,
        pullRequest: Int? = nil,
        date: String? = nil,
        session: String? = nil,
        step: String? = nil,
        messageID: String? = nil,
        message: String? = nil,
        worker: String? = nil,
        checks: LineOrigin.Checks? = nil,
        note: String = "",
        isLooking: Bool = false,
        origins: [LineOrigin] = []
    ) {
        self.file = file
        self.line = line
        self.kind = kind
        self.confidence = confidence
        // Fail closed when either the summary or the newest origin marks the request held back.
        let heldBack = isHeldBack || (origins.first?.isHeldBack == true)
        self.isHeldBack = heldBack
        self.commit = commit
        self.author = author
        self.pullRequest = pullRequest
        self.date = date
        self.session = session
        self.step = heldBack ? nil : step
        self.messageID = heldBack ? nil : messageID
        self.message = heldBack ? nil : message
        self.worker = worker
        self.checks = checks
        self.note = note
        self.isLooking = isLooking
        self.origins = origins
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedFile = c.kindly(.file) ?? ""
        let decodedLine = c.kindly(.line) ?? 0
        let decodedOrigins: [LineOrigin] = c.kindly(all: .origins)
        let heldBack = decodeHeldBack(from: c, forKey: .isHeldBack) || (decodedOrigins.first?.isHeldBack == true)
        self.init(
            file: decodedFile,
            line: decodedLine,
            kind: c.kindly(.kind),
            confidence: c.kindly(.confidence),
            isHeldBack: heldBack,
            commit: c.kindly(.commit),
            author: c.kindly(.author),
            pullRequest: c.kindly(.pullRequest),
            date: c.kindly(.date),
            session: c.kindly(.session),
            step: heldBack ? nil : c.kindly(.step),
            messageID: heldBack ? nil : c.kindly(.messageID),
            message: heldBack ? nil : c.kindly(.message),
            worker: c.kindly(.worker),
            checks: c.kindly(.checks),
            note: c.kindly(.note) ?? "",
            isLooking: c.kindly(.isLooking) ?? false,
            origins: decodedOrigins
        )
    }
}

/// Only absent or `null` means not held back; corrupt non-boolean values fail closed as `true`.
fileprivate func decodeHeldBack<K: CodingKey>(from container: KeyedDecodingContainer<K>, forKey key: K) -> Bool {
    guard container.contains(key) else { return false }
    if (try? container.decodeNil(forKey: key)) == true { return false }
    if let flag = try? container.decode(Bool.self, forKey: key) { return flag }
    return true
}

/// Line provenance lookup route. `WorkCalls.swift` conforms `APIClient`.
protocol WhyLineHelper: AnyObject, Sendable {
    func fetchWhyLine(path: String, file: String, line: Int, sessionID: String?) async throws -> WhyLine
}
