import DeckelModel
import Foundation

/// Turns commit subjects and branch names into something that reads like a title. What has no name of its own gets nil,
/// and whoever shows it finds the words.
public enum WorkTitle {
    private static let agentPrefixes: [(prefix: String, agent: AgentKind)] = [
        ("codex", .codex), ("claude", .claudeCode), ("cursor", .cursor), ("aider", .aider), ("antigravity", .antigravity),
    ]
    private static let kinds = ["feature", "feat", "fix", "bugfix", "hotfix", "chore", "task", "wip", "user", "hyg"]

    /// One commit says best what the work is. For more of them the branch does, unless its name was made up by a tool.
    public static func of(branch: String, commits: Int, firstSubject: String?) -> String {
        let subject = firstSubject.flatMap(from(subject:))
        if let subject, commits == 1 || isMadeUp(branch) { return subject }
        return from(branch: branch)
    }

    /// "claude/brave-hopper-x7a2k9", "worktree-3" and "4f2c91ab" do not describe any work.
    public static func isMadeUp(_ branch: String) -> Bool {
        let name = branch.split(separator: "/").last.map { $0.lowercased() } ?? ""
        let parts = name.split(whereSeparator: { $0 == "-" || $0 == "_" })
        guard let last = parts.last else { return true }
        if parts.first == "worktree" || parts.first == "patch" { return true }
        return last.count >= 5 && last.contains(where: \.isNumber) && last.contains(where: \.isLetter) && last.allSatisfy(\.isASCII)
            && last.count(where: \.isNumber) + last.count { "abcdef".contains($0) } >= last.count / 2
    }

    /// "feat(api): add rate limits (#12)" becomes "Add rate limits". Nil when the subject says nothing.
    public static func from(subject: String) -> String? {
        var text = subject.trimmingCharacters(in: .whitespacesAndNewlines)
        for prefix in ["fixup! ", "squash! ", "amend! "] where text.hasPrefix(prefix) { text.removeFirst(prefix.count) }
        text = text.replacing(/^[a-z]{2,12}(\([^)]*\))?!?:\s+/.ignoresCase(), with: "", maxReplacements: 1)
        text = text.replacing(/\s*\(#\d+\)$/, with: "")
        while text.hasSuffix(".") { text.removeLast() }
        let plain = text.lowercased()
        let empty = ["", "wip", "work in progress", "fix", "fixes", "update", "updates", "changes", "save", "tmp", "temp", "test", "commit", "initial commit"]
        guard !empty.contains(plain), !plain.hasPrefix("merge "), text.contains(where: \.isLetter) else { return nil }
        return capitalized(text)
    }

    /// "codex/webhook-retry" becomes "Webhook retry".
    public static func from(branch: String) -> String {
        var parts = branch.split(separator: "/").map(String.init)
        if parts.count > 1, agent(ofBranch: branch) != nil || kinds.contains(parts[0].lowercased()) { parts.removeFirst() }
        let words = parts.joined(separator: " ").split { $0 == "-" || $0 == "_" || $0 == " " }.joined(separator: " ")
        return words.isEmpty ? branch : capitalized(words)
    }

    public static func agent(ofBranch branch: String) -> AgentKind? {
        let start = branch.lowercased().split(whereSeparator: { $0 == "/" || $0 == "-" }).first.map(String.init) ?? ""
        return branch.contains("/") || branch.contains("-") ? agentPrefixes.first { $0.prefix == start }?.agent : nil
    }

    /// Git writes "WIP on main: 1234567 Subject" when nobody named a stash, and "On main: name" otherwise.
    public static func from(stash subject: String) -> (title: String?, branch: String?) {
        if let match = subject.firstMatch(of: /^WIP on (.+?): [0-9a-f]+\s/) { return (nil, String(match.1)) }
        if let match = subject.firstMatch(of: /^On (.+?): (.+)$/) { return (capitalized(String(match.2)), String(match.1)) }
        return (nil, nil)
    }

    public static func from(checkpoint subject: String) -> String? {
        let text = subject.hasPrefix("Deckel checkpoint: ") ? String(subject.dropFirst("Deckel checkpoint: ".count)) : subject
        return text.isEmpty ? nil : capitalized(text)
    }

    /// Only the first letter, and not in words such as "iOS" or "npm.lock".
    public static func capitalized(_ text: String) -> String {
        guard let first = text.first, first.isLowercase else { return text }
        let word = text.prefix { !$0.isWhitespace }
        guard !word.dropFirst().contains(where: { $0.isUppercase || $0 == "." || $0 == "/" || $0 == "_" }) else { return text }
        return first.uppercased() + text.dropFirst()
    }
}
