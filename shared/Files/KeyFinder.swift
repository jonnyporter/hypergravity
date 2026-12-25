import Foundation

/// A key in a text that is not sent yet.
struct FoundKey: Equatable, Sendable {
    /// The name it has in the text, or the one most people give it.
    let name: String
    let value: String
    /// What the name takes the place of, in UTF-16.
    let range: NSRange
    /// The name stands in the text itself.
    var isNamed = false
}

/// Looks for keys in a message, before it goes to an agent and stays in a conversation.
enum KeyFinder {
    private struct Kind: @unchecked Sendable {
        let name: String
        let pattern: NSRegularExpression
        init(_ name: String, _ pattern: String) { (self.name, self.pattern) = (name, try! NSRegularExpression(pattern: pattern)) }
    }

    /// Keys that say themselves what they are.
    private static let kinds = [
        Kind("PRIVATE_KEY", #"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z0-9 ]*PRIVATE KEY-----"#),
        Kind("STRIPE_SECRET_KEY", #"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"#),
        Kind("STRIPE_WEBHOOK_SECRET", #"\bwhsec_[A-Za-z0-9+/=]{16,}"#),
        Kind("GITHUB_TOKEN", #"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"#),
        Kind("GITLAB_TOKEN", #"\bglpat-[A-Za-z0-9_-]{18,}"#),
        Kind("AWS_ACCESS_KEY_ID", #"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"#),
        Kind("ANTHROPIC_API_KEY", #"\bsk-ant-[A-Za-z0-9_-]{20,}"#),
        Kind("OPENAI_API_KEY", #"\bsk-(?!ant-)(?=[A-Za-z0-9_-]*[0-9])(?=[A-Za-z0-9_-]*[A-Z])[A-Za-z0-9_-]{24,}"#),
        Kind("GOOGLE_API_KEY", #"\bAIza[0-9A-Za-z_-]{35}"#),
        Kind("SLACK_TOKEN", #"\bxox[abeoprs]-[A-Za-z0-9-]{12,}"#),
        Kind("NPM_TOKEN", #"\bnpm_[A-Za-z0-9]{36}"#),
        Kind("SENDGRID_API_KEY", #"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"#),
        // An address with a name and a password in it. One of this Mac is no secret.
        Kind("DATABASE_URL", #"\b[a-z][a-z0-9+]*://[^\s:/@]+:[^\s/@]+@(?!localhost|127\.0\.0\.1)[^\s"'`<>]+"#),
    ]

    /// "STRIPE_KEY=...", also with quotes and with a colon.
    private static let named = Kind("", #"\b([A-Za-z][A-Za-z0-9_]*)[ \t]*([=:])[ \t]*(["']?)([^\s"'`,;]{8,})\3"#)
    /// "the api key is ...", "token ...": a word that says so, and at most a few letters between.
    private static let told = Kind("", #"(?i)\b(api[ _-]?key|key|token|secret|password|passwort|kennwort)\b[^\n\w]{0,3}(?:(?:is|ist|for \w+|it)[^\n\w]{1,3})?["'`]?([A-Za-z0-9_+/=.-]{16,})"#)
    private static let secretName = Kind("", "(?i)KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL|_PASS$|_PWD$|^PASS$")

    static func keys(in text: String) -> [FoundKey] {
        guard text.utf16.count >= 12 else { return [] }
        let letters = text as NSString, all = NSRange(location: 0, length: letters.length)
        var found: [FoundKey] = []
        func add(_ key: FoundKey) {
            if !found.contains(where: { NSIntersectionRange($0.range, key.range).length > 0 }) { found.append(key) }
        }
        for match in named.pattern.matches(in: text, range: all) {
            let name = letters.substring(with: match.range(at: 1)), value = letters.substring(with: match.range(at: 4))
            let says = secretName.pattern.firstMatch(in: name, range: NSRange(location: 0, length: (name as NSString).length)) != nil
            // "it: sk_live_..." has a colon too, and "it" is no name.
            let isName = says || name.contains("_") || letters.substring(with: match.range(at: 2)) == "="
            guard says && isRandom(value) || isName && kinds.contains(where: { whole($0.pattern, value) }) else { continue }
            add(FoundKey(name: name.uppercased(), value: value, range: match.range, isNamed: true))
        }
        for kind in kinds {
            for match in kind.pattern.matches(in: text, range: all) { add(FoundKey(name: kind.name, value: letters.substring(with: match.range), range: match.range)) }
        }
        for match in told.pattern.matches(in: text, range: all) {
            var range = match.range(at: 2)
            // The point that ends the sentence is no part of it.
            while range.length > 0, letters.character(at: NSMaxRange(range) - 1) == 46 { range.length -= 1 }
            let value = letters.substring(with: range), word = letters.substring(with: match.range(at: 1)).lowercased()
            guard value.count >= 20, isRandom(value) else { continue }
            add(FoundKey(name: word.contains("key") ? "API_KEY" : word == "token" ? "API_TOKEN" : word == "secret" ? "SECRET" : "PASSWORD", value: value, range: range))
        }
        return found.sorted { $0.range.location < $1.range.location }
    }

    /// The text with the name in the place of the value.
    static func hiding(_ key: FoundKey, in text: String) -> String {
        let letters = text as NSString
        guard NSMaxRange(key.range) <= letters.length else { return text }
        return letters.replacingCharacters(in: key.range, with: key.name)
    }

    private static func whole(_ pattern: NSRegularExpression, _ text: String) -> Bool {
        let all = NSRange(location: 0, length: (text as NSString).length)
        return pattern.firstMatch(in: text, range: all)?.range == all
    }

    /// Letters and digits in no order that a person would type: no path, no word, no name in code.
    static func isRandom(_ text: String) -> Bool {
        guard text.count >= 12, text.contains(where: \.isNumber), text.contains(where: \.isLetter) else { return false }
        if text.contains("/") && text.contains(".") || text.contains("$") || text.contains("(") || text.hasPrefix("process.") { return false }
        // Words with dashes and dots, such as "claude-3-opus-latest" or "2026-12-25".
        let parts = text.split { "-_./".contains($0) }
        if parts.count > 1, parts.allSatisfy({ $0.allSatisfy(\.isNumber) || $0.allSatisfy(\.isLetter) || $0.count < 5 }) { return false }
        var counts: [Character: Double] = [:]
        for letter in text { counts[letter, default: 0] += 1 }
        let length = Double(text.count)
        let bits = -counts.values.reduce(0) { $0 + $1 / length * log2($1 / length) }
        return bits > min(3, log2(length) - 0.9)
    }
}
