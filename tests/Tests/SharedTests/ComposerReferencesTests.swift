import Testing
@testable import Shared

@Test func referenceAtEndOfDraft() throws {
    let query = try #require(ReferenceQuery("see 文\n@doc"))
    let file = ComposerReference(kind: "File", title: "Docs/page.md", text: "@Docs/page.md")
    #expect(query.matching([file]) == [file])
    #expect(query.inserting(file) == "see 文\n@Docs/page.md ")
    #expect(ReferenceQuery("name@example.org") == nil)
    #expect(ReferenceQuery("a /b") == nil)
    #expect(ReferenceQuery("check #12 ") == nil)
    #expect(ReferenceQuery("check #12")?.search == "12")
    #expect(ReferenceQuery("use $")?.marker == "$")
    #expect(ReferenceQuery("/d")?.marker == "/")
}
