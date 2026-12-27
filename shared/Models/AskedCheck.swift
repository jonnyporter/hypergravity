import Foundation

/// Finished work held against what the person asked for. See docs/plan/asked.md.
struct AskedPoint: Codable, Equatable, Identifiable, Sendable {
    var id: String
    /// The person's own words.
    var quote: String
    var answer: String
    var note: String
    var path: String
    var line: Int?
    /// The name of a check, or "reply" for the answer itself.
    var place: String
    var isSetAside: Bool

    enum CodingKeys: String, CodingKey {
        case id, quote, answer, note, path, line, place
        case isSetAside = "set_aside"
    }

    init(id: String, quote: String, answer: String = "unsure", note: String = "", path: String = "",
         line: Int? = nil, place: String = "", isSetAside: Bool = false) {
        self.id = id
        self.quote = quote
        self.answer = answer
        self.note = note
        self.path = path
        self.line = line
        self.place = place
        self.isSetAside = isSetAside
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        quote = try c.decode(String.self, forKey: .quote)
        answer = try c.decodeIfPresent(String.self, forKey: .answer) ?? "unsure"
        note = try c.decodeIfPresent(String.self, forKey: .note) ?? ""
        path = try c.decodeIfPresent(String.self, forKey: .path) ?? ""
        line = try c.decodeIfPresent(Int.self, forKey: .line)
        place = try c.decodeIfPresent(String.self, forKey: .place) ?? ""
        isSetAside = try c.decodeIfPresent(Bool.self, forKey: .isSetAside) ?? false
    }

    var mark: AskedMark {
        if isSetAside { return .setAside }
        switch answer {
        case "done": return .done
        case "partly": return .partly
        case "missing": return .missing
        default: return .unsure
        }
    }

    /// Where it can be seen, as words. Empty when there is no place.
    var placeLabel: String {
        if !path.isEmpty { return line.map { "\(path):\($0)" } ?? path }
        return place == "reply" ? Copy.Finished.inTheAnswer : place
    }
}

enum AskedMark: Equatable, Sendable { case done, partly, missing, unsure, setAside }

struct AskedExtra: Codable, Equatable, Sendable {
    var path: String
    var text: String
}

struct AskedVerdict: Codable, Equatable, Sendable {
    var kind: String
    var total: Int
    var missing: Int
    var unsure: Int
}

struct AskedCheck: Codable, Equatable, Sendable {
    var state: String
    var agentName: String
    var isStale: Bool
    var problem: String
    var points: [AskedPoint]
    var extra: [AskedExtra]
    var verdict: AskedVerdict?
    /// The points that "Finish what's missing" asks for.
    var open: [String]

    enum CodingKeys: String, CodingKey {
        case state, problem, points, extra, verdict, open
        case agentName = "agent_name"
        case isStale = "is_stale"
    }

    init(state: String = "done", agentName: String = "", isStale: Bool = false, problem: String = "",
         points: [AskedPoint] = [], extra: [AskedExtra] = [], verdict: AskedVerdict? = nil, open: [String] = []) {
        self.state = state
        self.agentName = agentName
        self.isStale = isStale
        self.problem = problem
        self.points = points
        self.extra = extra
        self.verdict = verdict
        self.open = open
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = try c.decodeIfPresent(String.self, forKey: .state) ?? "done"
        agentName = try c.decodeIfPresent(String.self, forKey: .agentName) ?? ""
        isStale = try c.decodeIfPresent(Bool.self, forKey: .isStale) ?? false
        problem = try c.decodeIfPresent(String.self, forKey: .problem) ?? ""
        points = try c.decodeIfPresent([AskedPoint].self, forKey: .points) ?? []
        extra = try c.decodeIfPresent([AskedExtra].self, forKey: .extra) ?? []
        verdict = try c.decodeIfPresent(AskedVerdict.self, forKey: .verdict)
        open = try c.decodeIfPresent([String].self, forKey: .open) ?? []
    }
}

/// Who would read the work, said before the tap.
struct AskedReader: Codable, Equatable, Sendable {
    var name: String
    var free: Bool
}

/// When finished work is held against the request, as the helper keeps it.
enum AskedSetting: String, CaseIterable, Sendable {
    case off, free, always

    var title: String {
        switch self {
        case .off: return Copy.Finished.settingOff
        case .free: return Copy.Finished.settingFree
        case .always: return Copy.Finished.settingAlways
        }
    }
}

/// `GET /api/sessions/{id}/asked`.
struct AskedAnswer: Codable, Equatable, Sendable {
    var asked: AskedCheck?
    var with: AskedReader?

    init(asked: AskedCheck? = nil, with: AskedReader? = nil) {
        self.asked = asked
        self.with = with
    }
}

/// What the finished work shows of it: one line, and what can be done.
struct AskedShown: Equatable {
    var line: String
    /// Something is open, so the line stands out.
    var needsALook = false
    var isRunning = false
    /// Offered as "Check it" or "Look again".
    var canCheck = false
    var checkTitle = ""
    var canFinish = false
    /// "Checks with Claude Code, Haiku", before the tap.
    var reader = ""
    var points: [AskedPoint] = []
    var extra: [AskedExtra] = []
    var isStale = false

    /// `nil` when there is nothing to say: no answer yet and nobody who could check.
    init?(_ answer: AskedAnswer?) {
        guard let answer else { return nil }
        let reader = answer.with.map { Copy.Finished.reads($0.name) } ?? ""
        guard let check = answer.asked, check.state != "cancelled" else {
            guard answer.with != nil else { return nil }
            line = Copy.Finished.notChecked
            canCheck = true
            checkTitle = Copy.Finished.check
            self.reader = reader
            return
        }
        switch check.state {
        case "running":
            line = Copy.Finished.reading(check.agentName)
            isRunning = true
            return
        case "failed":
            line = check.problem.isEmpty ? Copy.Finished.failed : check.problem
            needsALook = true
            canCheck = answer.with != nil
            checkTitle = Copy.Finished.again
            self.reader = reader
            return
        default: break
        }
        let found = check.verdict
        switch found?.kind {
        case "all_there": line = Copy.Finished.allThere
        case "settled": line = Copy.Finished.settled
        case "missing": line = Copy.Finished.missing(found?.missing ?? 0, of: found?.total ?? 0)
        case "unclear": line = Copy.Finished.unclear
        default: line = Copy.Finished.noPoints
        }
        needsALook = found?.kind == "missing"
        points = check.points
        extra = check.extra
        isStale = check.isStale
        canFinish = !check.isStale && !check.open.isEmpty
        if check.isStale {
            canCheck = answer.with != nil
            checkTitle = Copy.Finished.again
            self.reader = reader
        }
    }

    /// The one message with exactly the open points. The person sees and may change it before it goes.
    static func finishMessage(_ check: AskedCheck) -> String {
        let lines = check.points.filter { check.open.contains($0.id) }.map { point in
            "- “\(point.quote)”" + (point.note.isEmpty ? "" : " (\(point.note))")
        }
        return ([Copy.Finished.finishIntro] + lines).joined(separator: "\n")
    }
}
