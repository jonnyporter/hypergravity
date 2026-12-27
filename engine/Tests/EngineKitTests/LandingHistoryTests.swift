import Testing

@Suite(.serialized)
struct LandingHistoryTests {
    @Test("A later fast-forward does not give a copy the files it took from main")
    func laterForward() async throws {
        let talk = try Talk("""
        copy first; copy second
        print other > other.txt; commit Other
        (cd ../first; print mine > mine.txt; commit Mine; git merge -q --no-edit main)
        git merge -q --no-ff --no-edit first
        (cd ../second; print second > second.txt; commit Second; git merge -q --no-edit main)
        git merge -q --ff-only second
        """)
        let start = try talk.run("git rev-list --max-parents=0 HEAD")
        let facts = await talk.ask("facts", ["path": talk.path("first"), "target": "main", "from": start]).ok
        #expect(facts.files.items.map(\.path.words) == ["mine.txt"])
    }

    @Test("Taking in edits to a shared file preserves the count of a new file")
    func heldCount() async throws {
        let talk = try Talk("""
        copy first
        print other >> numbers.txt; commit Other
        (cd ../first; print mine > mine.txt; sed -i '' '1s/one/first/' numbers.txt; commit Mine; git merge -q --no-edit main)
        git merge -q --no-ff --no-edit first
        git revert -m 1 --no-edit HEAD
        """)
        let start = try talk.run("git rev-list --max-parents=0 HEAD")
        let facts = await talk.ask("facts", ["path": talk.path("first"), "target": "main", "from": start]).ok
        #expect(facts.landed.lines.whole == 2)
        #expect(facts.files.items.first { $0.path.words == "mine.txt" }?.added.whole == 1)
    }

    @Test("An open permission change is separate from a known revert")
    func openMode() async throws {
        let talk = try Talk("""
        copy first
        (cd ../first; print mine > mine.txt; commit Mine)
        git merge -q --squash first; commit All
        git revert --no-edit HEAD
        print other > mine.txt; chmod +x mine.txt; commit Other
        """)
        let start = try talk.run("git rev-list --max-parents=0 HEAD")
        let detail = await talk.ask("piece", ["path": talk.path(), "piece": "worktree:\(talk.path("first"))", "target": "main", "from": start]).ok
        #expect(detail.lost.items.map(\.kind.words) == ["newFile"])
    }
}

extension LandingHistoryTests {
    @Test("A revert counts a moved line only in the range that contained the move")
    func heldMove() async throws {
        let talk = try Talk("""
        print -l hello anchor > hello.txt; commit Anchor
        copy first
        print other >> hello.txt; commit Other
        (cd ../first; sed -i '' '1s/hello/mine/' hello.txt; print -l one three two four five six seven > numbers.txt; commit Mine; git merge -q --no-edit main)
        git merge -q --no-ff --no-edit first
        git revert -m 1 --no-edit HEAD
        """)
        let start = try talk.run("git rev-list --max-parents=0 HEAD")
        let detail = await talk.ask("piece", ["path": talk.path(), "piece": "worktree:\(talk.path("first"))", "target": "main", "from": start]).ok
        #expect(detail.lost.items.filter { $0.path.words == "numbers.txt" }.flatMap { $0.lines.items }.count == 1)
    }
}

extension LandingHistoryTests {
    @Test("Keeping a file deleted on main counts the lines written before the merge")
    func keepAfterDeletion() async throws {
        let talk = try Talk("""
        copy first
        git rm -q hello.txt; commit Delete
        (cd ../first; print -l first second third > hello.txt; commit Mine; git merge -q --no-edit main || commit Keep)
        git merge -q --no-ff --no-edit first
        git revert -m 1 --no-edit HEAD
        """)
        let start = try talk.run("git rev-list --max-parents=0 HEAD")
        let facts = await talk.ask("facts", ["path": talk.path("first"), "target": "main", "from": start]).ok
        #expect(facts.landed.lines.whole == 3)
        #expect(facts.landed.missing.whole == 3)
        #expect(facts.files.items.first?.added.whole == 3)
    }
}
