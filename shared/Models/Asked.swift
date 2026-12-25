import Foundation

/// A message that a button wrote to the agent for the person, such as "Fix them".
struct Asked: Codable, Equatable, Sendable {
    /// The step behind the button, by its name in `Work.Step`.
    let step: String
    var branch: String?

    enum CodingKeys: String, CodingKey {
        case step = "do"
        case branch
    }

    var line: String {
        switch step {
        case "fix_checks": return Copy.Asked.fixChecks
        case "fix_clash": return Copy.Asked.fixClash(branch ?? "main")
        case "go_on": return Copy.Asked.goOn
        default: return Copy.Asked.something
        }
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

    init(step: String, branch: String? = nil) {
        self.step = step
        self.branch = branch
    }
}

extension ChatMessage {
    /// What a button asked for. `nil` for the person's own words.
    var wasAsked: Asked? {
        guard role == .user || role == .steer, imageDataURLs.isEmpty else { return nil }
        return asked ?? Asked(text: content)
    }
}
