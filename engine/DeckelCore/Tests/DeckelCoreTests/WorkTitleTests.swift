import DeckelCore
import Testing

@Suite("Titles of work")
struct WorkTitleTests {
    struct TextCase: Sendable {
        let input: String
        let expected: String
        init(_ input: String, _ expected: String) { (self.input, self.expected) = (input, expected) }
    }

    struct SubjectCase: Sendable {
        let subject: String
        let expected: String?
        init(_ subject: String, _ expected: String?) { (self.subject, self.expected) = (subject, expected) }
    }

    struct MadeUpCase: Sendable {
        let branch: String
        let expected: Bool
        init(_ branch: String, _ expected: Bool) { (self.branch, self.expected) = (branch, expected) }
    }

    struct AgentCase: Sendable {
        let branch: String
        let expected: AgentKind?
        init(_ branch: String, _ expected: AgentKind?) { (self.branch, self.expected) = (branch, expected) }
    }

    @Test("Commit subjects strip prefixes, PR numbers and empty noise", arguments: [
        SubjectCase("feat(api): add rate limits (#12)", "Add rate limits"),
        SubjectCase("fix!: handle empty queue.", "Handle empty queue"),
        SubjectCase("fixup! refactor(core): split parser (#48)", "Split parser"),
        SubjectCase("squash! chore: clean cache...", "Clean cache"),
        SubjectCase("amend! docs: describe webhooks", "Describe webhooks"),
        SubjectCase("fix: iOS build", "iOS build"),
        SubjectCase("feat: API keys", "API keys"),
        SubjectCase("wip", nil),
        SubjectCase("WIP", nil),
        SubjectCase("feat: wip", nil),
        SubjectCase("Merge branch 'codex/webhook-retry'", nil),
        SubjectCase("Merge pull request #12 from harbor/retry", nil),
        SubjectCase("", nil),
        SubjectCase("   ", nil),
        SubjectCase("12345", nil),
    ])
    func commitSubjects(_ item: SubjectCase) {
        #expect(WorkTitle.from(subject: item.subject) == item.expected)
    }

    @Test("Branch names drop known prefixes and fall back when rest is empty", arguments: [
        TextCase("codex/webhook-retry", "Webhook retry"),
        TextCase("feature/login", "Login"),
        TextCase("hyg/rate-limits", "Rate limits"),
        TextCase("main", "Main"),
        TextCase("claude/brave-hopper-x7a2k9", "Brave hopper x7a2k9"),
        TextCase("feature/---", "feature/---"),
        TextCase("codex/___", "codex/___"),
        TextCase("release/v2_api", "Release v2 api"),
    ])
    func branchTitles(_ item: TextCase) {
        #expect(WorkTitle.from(branch: item.input) == item.expected)
    }

    @Test("Made-up branch detection spares real names", arguments: [
        MadeUpCase("claude/brave-hopper-x7a2k9", true),
        MadeUpCase("worktree-3", true),
        MadeUpCase("codex/worktree-12", true),
        MadeUpCase("patch-7", true),
        MadeUpCase("4f2c91ab", true),
        MadeUpCase("hyg/0cac89", true),
        MadeUpCase("", true),
        MadeUpCase("health-check", false),
        MadeUpCase("postgres-18", false),
        MadeUpCase("rate-limits-v2", false),
        MadeUpCase("sha256-check", false),
        MadeUpCase("codex/webhook-retry", false),
        MadeUpCase("feature/login", false),
        MadeUpCase("main", false),
    ])
    func madeUpBranches(_ item: MadeUpCase) {
        #expect(WorkTitle.isMadeUp(item.branch) == item.expected)
    }

    @Test("Title picks commit subject for single commits and made-up branches")
    func titleSelection() {
        #expect(WorkTitle.of(branch: "codex/webhook-retry", commits: 1, firstSubject: "feat: add backoff") == "Add backoff")
        #expect(WorkTitle.of(branch: "codex/webhook-retry", commits: 3, firstSubject: "feat: add backoff") == "Webhook retry")
        #expect(WorkTitle.of(branch: "claude/brave-hopper-x7a2k9", commits: 3, firstSubject: "feat: add backoff") == "Add backoff")
        #expect(WorkTitle.of(branch: "codex/webhook-retry", commits: 1, firstSubject: "wip") == "Webhook retry")
    }

    @Test("Agent detection reads branch prefixes", arguments: [
        AgentCase("codex/webhook-retry", .codex),
        AgentCase("claude/brave-hopper-x7a2k9", .claudeCode),
        AgentCase("cursor-retry", .cursor),
        AgentCase("aider/cleanup", .aider),
        AgentCase("antigravity/tests", .antigravity),
        AgentCase("CLAUDE/upper", .claudeCode),
        AgentCase("codex", nil),
        AgentCase("feature/login", nil),
        AgentCase("main", nil),
    ])
    func branchAgents(_ item: AgentCase) {
        #expect(WorkTitle.agent(ofBranch: item.branch) == item.expected)
    }

    @Test("Stashes and saved states have a title only when somebody gave them one")
    func namedByPeople() {
        #expect(WorkTitle.from(stash: "WIP on codex/webhook-retry: deadbeef Fix queue") == (nil, "codex/webhook-retry"))
        #expect(WorkTitle.from(stash: "On main: pause work") == ("Pause work", "main"))
        #expect(WorkTitle.from(stash: "On feature/login: API keys") == ("API keys", "feature/login"))
        #expect(WorkTitle.from(stash: "Unrecognized") == (nil, nil) && WorkTitle.from(stash: "") == (nil, nil))
        #expect(WorkTitle.from(checkpoint: "Deckel checkpoint: before refactor") == "Before refactor")
        #expect(WorkTitle.from(checkpoint: "manual save") == "Manual save" && WorkTitle.from(checkpoint: "Deckel checkpoint: ") == nil)
    }

    @Test("Capitalized leaves mixed-case and path-like first words alone", arguments: [
        TextCase("webhook retry", "Webhook retry"),
        TextCase("iOS build", "iOS build"),
        TextCase("npm.lock update", "npm.lock update"),
        TextCase("src/main fix", "src/main fix"),
        TextCase("my_var rename", "my_var rename"),
        TextCase("API keys", "API keys"),
        TextCase("fix src/main", "Fix src/main"),
        TextCase("", ""),
    ])
    func capitalized(_ item: TextCase) {
        #expect(WorkTitle.capitalized(item.input) == item.expected)
    }
}
