import Foundation

/// A message that a button wrote to the agent for the person, such as "Fix them".
struct Asked: Codable, Equatable, Sendable {
    static let handOver = "hand_over"
    static let help = "help"

    /// The step behind the button, by its name in `Work.Step`.
    let step: String
    var branch: String?
    /// Round numbers for automatic fix retries.
    var round: Int?
    var ofRounds: Int?
    var auto = false
    /// Drops earlier thread and failed attempts when handing over.
    var clean = false
    /// For `help`: the agent that asks this one.
    var by: String?

    enum CodingKeys: String, CodingKey {
        case step = "do"
        case branch
        case round
        case ofRounds = "of_rounds"
        case auto
        case clean
        case by
    }

    var isHandOver: Bool { step == Self.handOver }

    var line: String {
        switch step {
        case "fix_checks":
            if let round, let ofRounds, round > 0, ofRounds > 0 {
                return Copy.Asked.fixChecksAuto(round: round, of: ofRounds)
            }
            if auto, let round, round > 0 { return Copy.Asked.fixChecksRound(round) }
            return Copy.Asked.fixChecks
        case "fix_clash": return Copy.Asked.fixClash(branch ?? "main")
        case "go_on": return Copy.Asked.goOn
        case Self.handOver:
            if clean { return Copy.Asked.handOverClean }
            return auto ? Copy.Asked.afterLimit : Copy.Asked.handOver
        case Self.help: return Copy.Asked.help(by ?? Copy.Screen.labelAnotherAgent)
        default: return Copy.Asked.something
        }
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        step = try c.decode(String.self, forKey: .step)
        branch = c.kindly(.branch)
        round = c.kindly(.round)
        ofRounds = c.kindly(.ofRounds)
        auto = c.kindly(.auto) ?? false
        clean = c.kindly(.clean) ?? false
        by = c.kindly(.by)
    }

    /// Finds those of a helper that does not mark them yet.
    init?(text: String) {
        if text.hasPrefix("These checks failed:\n") {
            self.init(step: "fix_checks")
        } else if text == RunEnding.goOn || text == "Go on with what is still open." {
            self.init(step: "go_on")
        } else if let end = text.range(of: " has changed the same lines as you. It is being merged into your branch"),
                  !text[..<end.lowerBound].contains(where: \.isWhitespace) {
            // It stands at the beginning of a sentence there.
            let branch = text[..<end.lowerBound]
            self.init(step: "fix_clash", branch: branch.prefix(1).lowercased() + branch.dropFirst())
        } else {
            return nil
        }
    }

    init(step: String, branch: String? = nil, round: Int? = nil, ofRounds: Int? = nil, auto: Bool = false, clean: Bool = false, by: String? = nil) {
        self.step = step
        self.branch = branch
        self.round = round
        self.ofRounds = ofRounds
        self.auto = auto
        self.clean = clean
        self.by = by
    }
}

extension ChatMessage {
    /// What a button asked for. `nil` for the person's own words.
    var wasAsked: Asked? {
        guard role == .user || role == .steer, imageDataURLs.isEmpty else { return nil }
        return asked ?? Asked(text: content)
    }
}
