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
