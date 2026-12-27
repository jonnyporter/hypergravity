import Testing

extension ProjectTests {
    @Test("A directory move can need a choice even when the index has no unmerged files")
    func directoryMove() async throws {
        let talk = try Talk("""
        mkdir lib; git mv numbers.txt lib/; commit Library
        copy first
        git mv lib/numbers.txt numbers.txt; commit Back
        (cd ../first; git mv hello.txt lib/; commit Hello)
        """)
        let path = talk.path("first")
        let names = ["hello.txt", "lib/hello.txt"]
        let facts = await talk.ask("facts", ["path": path, "target": "main"]).ok
        #expect(facts.clash.items.map(\.words) == names)
        let detail = await talk.ask("clash", ["path": path, "other": "main"]).ok
        #expect(detail.whole_files.items.map(\.words) == names)
    }
}
