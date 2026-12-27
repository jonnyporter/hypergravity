import Testing

extension LandingHistoryTests {
    @Test("A squashed line survives formatting and new neighbours on both sides")
    func newNeighbours() async throws {
        let talk = try Talk("""
        copy first
        (cd ../first; sed -i '' '3a\\
            cache = token(currentUser)
        ' numbers.txt; print -l alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima >> hello.txt; commit Mine)
        git merge -q --squash first; commit All
        sed -i '' 's/ = /=/' numbers.txt; commit Format
        sed -i '' '4i\\
        prepare()
        4a\\
        finish()
        ' numbers.txt; commit More
        """)
        let facts = await talk.ask("facts", ["path": talk.path("first"), "target": "main"]).ok
        #expect(facts.landed.state.words == "arrived")
        #expect(facts.landed.missing.whole == 0)
    }
}
