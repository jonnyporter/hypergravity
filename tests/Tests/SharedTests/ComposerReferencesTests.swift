import Testing
@testable import Shared

@Test func referenceAtEndOfDraft() throws {
    let query = try #require(ReferenceQuery("see 文\n@doc"))
    let file = ComposerReference(kind: "File", title: "Docs/page.md", text: "@Docs/page.md")
    #expect(query.matching([file]) == [file])
    #expect(query.inserting(file, into: "see 文\n@doc") == "see 文\n@Docs/page.md ")
    #expect(ReferenceQuery("name@example.org") == nil)
    #expect(ReferenceQuery("a /b") == nil)
    #expect(ReferenceQuery("check #12 ") == nil)
    #expect(ReferenceQuery("check #12")?.search == "12")
    #expect(ReferenceQuery("use $")?.marker == "$")
    #expect(ReferenceQuery("/d")?.marker == "/")
}

@Test func referencesAndQuotesKeepPastedFiles() throws {
    var draft = PastedDraft("See\n@doc")
    draft.files = [.init(text: "> [message hidden]\n> a sample")]
    let query = try #require(ReferenceQuery(draft.message))
    let item = ComposerReference(kind: "Document", title: "Guide", text: "@Guide.md")
    let selected = query.inserting(item, into: draft.message)
    let quoted = AnswerQuote(id: "source", words: "hello").appending(to: selected)
    #expect(PastedDraft(quoted).prompt == "See\n@Guide.md \n\n> [message source]\n> hello\n\n")
    #expect(PastedDraft(quoted).files.map(\.block) == draft.files.map(\.block))
    #expect(AnswerQuote.references(in: quoted).map(\.id) == ["source"])
    draft.prompt = "/stop"
    #expect(ReferenceQuery(draft.message) == nil)
    #expect(query.inserting(item, into: draft.message) == draft.message)
}

@Test func sideQuestionPreservesCaseAndLines() {
    #expect(SideQuestion.command("/side")?.text == "")
    #expect(SideQuestion.command("/side What about\nX?")?.text == "What about\nX?")
    #expect(SideQuestion.command("/sideways") == nil)
    #expect(SideQuestion.command("ask /side") == nil)
}

@Test func snippetPreservesExactText() throws {
    let item = ComposerReference(kind: "Snippet", title: "Review", text: "a\nb", isSnippet: true)
    let query = try #require(ReferenceQuery("/rev"))
    #expect(query.matching([item]) == [item])
    #expect(query.inserting(item, into: "/rev") == "a\nb")
    #expect(query.inserting(item, into: "other") == "other")
}

@Test func nextMessage() throws {
    var answer = ChatMessage(id: "a", sessionID: "s", role: .assistant, content: "Ready")
    let plan = [PlanStep(title: "Check the build")]
    #expect(NextPrompt.make(message: answer, work: nil, plan: [], busy: false) == nil)
    #expect(NextPrompt.make(message: answer, work: nil, plan: plan, busy: false)?.hasSuffix("Check the build") == true)
    let failed = try Made.work("needs_you", "checks_failed", "Failed", [
        "checks": ["state": "failed", "name": "ShippingTests"]])
    #expect(NextPrompt.make(message: answer, work: failed, plan: plan, busy: false)?.hasSuffix("ShippingTests") == true)
    let ready = try Made.work("ready", "checked", "Passed", ["next": ["do": "commit", "title": "Commit"]])
    // What the filled button says is not said a second time in gray.
    #expect(NextPrompt.make(message: answer, work: ready, plan: [], busy: false) == nil)
    let fixable = try Made.work("needs_you", "checks_failed", "Failed", [
        "checks": ["state": "failed", "name": "ShippingTests"],
        "next": ["do": "fix_checks", "title": "Fix the failed check"]])
    #expect(NextPrompt.make(message: answer, work: fixable, plan: [], busy: false) == nil)
    let question = ChatMessage(id: "b", sessionID: "s", role: .assistant, content: "Which timezone?")
    #expect(NextPrompt.make(message: question, work: nil, plan: [], busy: false)?.hasSuffix("Which timezone?") == true)
    answer.promptSuggestion = "Run tests"
    #expect(NextPrompt.make(message: answer, work: nil, plan: plan, busy: false) == "Run tests")
    #expect(NextPrompt.make(message: answer, work: nil, plan: plan, busy: true) == nil)
}

@Test func effortFollowsTheSelectedModelForOneMessage() throws {
    let luna = TurnWorker(agentID: "codex", modelID: "luna", name: "Codex", modelName: "Luna", efforts: ["low", "high"])
    let one = TurnWorker(agentID: "codex", modelID: "one", name: "Codex", modelName: "One")
    let draft = "Review @codex:lu:h"
    let query = try #require(ReferenceQuery(draft))
    let rows = ComposerReference.agents([luna, one], query: query)
    #expect(rows.count == 1)
    let row = try #require(rows.first)
    let selected = try #require(row.worker)
    #expect(selected.token == "@codex:luna:high")
    #expect(selected.refreshed(from: [luna]) == selected)
    #expect(selected.refreshed(from: [one]) == nil)
    #expect(query.inserting(row, into: draft) == "Review ")
    #expect(one.effort == nil)
}
