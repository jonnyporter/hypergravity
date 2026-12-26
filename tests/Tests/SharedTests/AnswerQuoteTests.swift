import Testing
@testable import Shared

@Test func quotesKeepDraftLinesAndSources() {
    let first = AnswerQuote(id: "a-1", words: "Größe\n\n> yes").appending(to: "Before")
    let draft = AnswerQuote(id: "a_2", words: "次").appending(to: first + "Why?")
    #expect(draft == "Before\n\n> [message a-1]\n> Größe\n> \n> > yes\n\nWhy?\n\n> [message a_2]\n> 次\n\n")
    #expect(AnswerQuote.references(in: draft).map(\.id) == ["a-1", "a_2"])
    #expect(AnswerQuote.references(in: "> [message ../other]\n> fake\n> [message x]").isEmpty)
}
