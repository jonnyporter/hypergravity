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

extension LandingHistoryTests {
    @Test("Keeping a dedent over a change of quotes does not lose the line")
    func keepIndentation() async throws {
        let talk = try Talk("""
        print -l 'count = total' 'before' 'if ready:' '    record("the message")' 'finish()' > hello.txt; commit Start
        copy first
        print -l 'count=total' 'before' 'if ready:' "    record('the message')" 'finish()' > hello.txt; commit Quotes
        (cd ../first; print -l 'count = total' 'before' 'prepare()' 'record("the message")' 'finish()' > hello.txt; commit Dedent
         git merge -q --no-edit main || { git checkout --ours hello.txt; sed -i '' 's/ = /=/' hello.txt; commit Keep; })
        git merge -q --ff-only first
        """)
        let start = try talk.run("git rev-parse HEAD^1^")
        let facts = await talk.ask("facts", ["path": talk.path("first"), "target": "main", "from": start]).ok
        #expect(facts.landed.state.words == "arrived")
        #expect(facts.landed.missing.whole == 0)
        #expect(facts.added.whole == 2)
    }
}

extension LandingHistoryTests {
    @Test("Reverting the name chosen from main does not lose a rejected name")
    func rejectedName() async throws {
        let talk = try Talk("""
        copy first
        git mv numbers.txt theirs; commit Rename
        (cd ../first; git mv numbers.txt mine; print eight >> mine; commit Mine
         git merge -q --no-edit main || { mv mine theirs; commit Keep; })
        git merge -q --ff-only first
        git revert --no-edit HEAD^2
        """)
        let start = try talk.run("git rev-parse HEAD~2^")
        let facts = await talk.ask("facts", ["path": talk.path("first"), "target": "main", "from": start]).ok
        #expect(facts.files.items.map(\.path.words) == ["theirs"])
        #expect(facts.landed.missing.whole == 0)
    }
}

extension LandingHistoryTests {
    @Test("A later permission change cannot be the source of an earlier replacement")
    func futureCopy() async throws {
        let talk = try Talk("""
        copy first
        (cd ../first; print original >> numbers.txt; commit Original)
        git merge -q --ff-only first
        sed -i '' 's/original/replacement/' numbers.txt; commit Replace
        copy later
        (cd ../later; chmod +x numbers.txt; commit Executable)
        """)
        let start = try talk.run("git rev-parse first^")
        let facts = await talk.ask("facts", ["path": talk.path("first"), "target": "main", "from": start]).ok
        #expect(facts.landed.state.words == "arrived")
        #expect(facts.landed.changed.whole == 1)
        #expect(facts.landed.missing.whole == 0)
    }
}

extension LandingHistoryTests {
    @Test("Moving additions while taking in main keeps the separate deletion")
    func movedAdditions() async throws {
        let talk = try Talk("""
        print -l prefix '    return route(total)' 'return total(cache)' '    return page(route)' '        user.index(page)' suffix > numbers.txt; commit Start
        copy first; copy other
        print -l prefix '    return route(total)' '        price' '    return total(cache)' '    return page(route)' article suffix > numbers.txt; commit Main
        (cd ../first
         print -l prefix '        cache.price(token)' '    return route(total)' else: 'return total(cache)' '    return cache(limit)' '        user.index(page)' suffix > numbers.txt
         commit Mine
         git merge -q --no-edit main || {
           print -l prefix '    return route(total)' '        price' '    return total(cache)' article '        cache.price(token)' else: '    return cache(limit)' suffix > numbers.txt
           commit Combine
         })
        git merge -q --ff-only first
        (cd ../other; print more >> hello.txt; commit Other)
        git merge -q --no-ff --no-commit other
        git checkout other -- numbers.txt; commit Merge
        """)
        let start = try talk.run("git rev-parse other^")
        let facts = await talk.ask("facts", ["path": talk.path("first"), "target": "main", "from": start]).ok
        #expect(facts.added.whole == 3)
        #expect(facts.removed.whole == 1)
    }
}

extension LandingHistoryTests {
    @Test("A fast-forward keeps the revert on main when both sides removed the same line")
    func parallelRemoval() async throws {
        let talk = try Talk("""
        copy first
        (cd ../first; print 'cache.clear(contents)' >> numbers.txt; commit Mine)
        git merge -q --no-ff --no-edit first
        copy second
        git revert -m 1 --no-edit HEAD
        (cd ../second; sed -i '' '$d' numbers.txt; print second > other; commit Other; git merge -q --no-edit main)
        git merge -q --ff-only second
        """)
        let start = try talk.run("git rev-list --max-parents=0 HEAD")
        let detail = await talk.ask("piece", ["path": talk.path(), "piece": "worktree:\(talk.path("first"))", "target": "main", "from": start]).ok
        #expect(detail.lost.items.flatMap { $0.lines.items.map(\.words) } == ["cache.clear(contents)"])
    }
}

extension LandingHistoryTests {
    @Test("A revert that a merge brought in is found for files without lines, names and permissions as well")
    func revertBehindMerge() async throws {
        let talk = try Talk("""
        seq 1 40 > old; print run > tool; commit Base
        copy first
        (cd ../first; printf 'a\\0b' > picture; git mv old new; chmod +x tool; commit Mine)
        git merge -q --squash first; commit Landed
        copy second
        git revert --no-edit HEAD
        (cd ../second; print second > other; commit Other; git merge -q --no-edit main)
        git merge -q --ff-only second
        """)
        let start = try talk.run("git rev-parse first^")
        let detail = await talk.ask("piece", ["path": talk.path(), "piece": "worktree:\(talk.path("first"))", "target": "main", "from": start]).ok
        #expect(Set(detail.lost.items.map(\.path.words)) == ["picture", "new", "tool"])
    }
}

extension LandingHistoryTests {
    @Test("Keeping main's text under the copy's new name still drops the copy's line")
    func keptNameOnly() async throws {
        let talk = try Talk("""
        for i in {1..40}; do print "original line $i"; done > old; commit Base
        copy first
        (cd ../first; git mv old new
         awk 'NR==4{print "kept edit"} NR==18{print "another omission"} NR==22{print "# total missing result"} NR!=6' new > tmp
         mv tmp new; commit Mine)
        sed -i '' '22,23c\\
        page = cache(contents)
        25a\\
        return result(value, limit)
        ' old; commit Other
        git merge --no-ff --no-commit first || true
        git show HEAD:old | awk 'NR==4{print "kept edit"} NR!=6' > new; commit Merge
        """)
        let start = try talk.run("git rev-parse first^")
        let detail = await talk.ask("piece", ["path": talk.path(), "piece": "worktree:\(talk.path("first"))", "target": "main", "from": start]).ok
        #expect(detail.lost.items.flatMap { $0.lines.items.map(\.words) }.contains("# total missing result"))
    }
}

extension LandingHistoryTests {
    @Test("An empty file that a merge left out is named, although the target has other empty files")
    func leftOutEmptyFiles() async throws {
        let talk = try Talk("""
        seq 1 40 > old; : > was; commit Base
        copy first
        (cd ../first; : > empty; git mv was is; print mine > mine; commit Mine)
        : > other; commit Other
        git merge -q --no-ff --no-commit first; git rm -q -f empty is; : > was; commit Merge
        """)
        let start = try talk.run("git rev-parse first^")
        let detail = await talk.ask("piece", ["path": talk.path(), "piece": "worktree:\(talk.path("first"))", "target": "main", "from": start]).ok
        #expect(detail.state.words == "lost")
        #expect(Set(detail.lost.items.map(\.path.words)) == ["empty", "is", "was"])
    }

    @Test("Lines that were taken back under a name that the file had only for a while are named")
    func revertUnderAnotherName() async throws {
        let talk = try Talk("""
        for i in {1..40}; do print "original line $i"; done > old; commit Base
        copy first; copy second
        (cd ../first; sed -i '' '20s/$/ and what the copy wrote/' old; commit Mine)
        (cd ../second; git mv old middle; commit Rename)
        git merge -q --squash first; commit Landed
        (cd ../second; git merge -q --no-edit main)
        git merge -q --ff-only second
        git revert --no-edit HEAD^2
        git mv middle new; commit Again
        """)
        let start = try talk.run("git rev-parse first^")
        let detail = await talk.ask("piece", ["path": talk.path(), "piece": "worktree:\(talk.path("first"))", "target": "main", "from": start]).ok
        #expect(detail.lost.items.flatMap { $0.lines.items.map(\.words) } == ["original line 20 and what the copy wrote"])
    }
}

extension LandingHistoryTests {
    @Test("Lines that a merge gave up for a file without text are not said to be there", arguments: [true, false])
    func givenUpForAFileWithoutText(isTheirs: Bool) async throws {
        let talk = try Talk("""
        print base > old; commit Base
        copy first; copy second
        (cd ../first; print 'what the first copy wrote' > same; commit Mine)
        (cd ../second; head -c 400 /dev/zero > same; commit Theirs)
        git merge -q --no-ff --no-edit first
        git merge -q --no-ff --no-commit second || true
        head -c \(isTheirs ? 400 : 500) /dev/zero > same; commit Merge
        """)
        let start = try talk.run("git rev-parse first^")
        let detail = await talk.ask("piece", ["path": talk.path(), "piece": "worktree:\(talk.path("first"))", "target": "main", "from": start]).ok
        #expect(detail.state.words == (isTheirs ? "lost" : "unclear"))
        #expect(detail.lost.items.map(\.path.words) == (isTheirs ? ["same"] : []))
    }
}

extension LandingHistoryTests {
    @Test("Lines that were taken back are there again when a merge brought them under another name of the file")
    func backUnderAnotherName() async throws {
        let talk = try Talk("""
        seq 1 30 > code; commit Base
        copy first
        (cd ../first; sed -i '' '4s/.*/mine/' code; commit Mine)
        git merge -q --no-ff --no-edit first
        copy second
        (cd ../second; git mv code other; sed -i '' '20s/.*/theirs/' other; commit Theirs)
        git revert --no-edit -m 1 HEAD
        git merge -q --no-ff --no-commit second
        git checkout -q second -- other; git commit -q -m 'Merge second'
        """)
        let start = try talk.run("git rev-parse first^")
        let detail = await talk.ask("piece", ["path": talk.path(), "piece": "worktree:\(talk.path("first"))", "target": "main", "from": start]).ok
        #expect(detail.state.words == "arrived")
        #expect(detail.lost.items.map(\.path.words) == [])
    }

    @Test("A line is not lost when the target takes back the same words that somebody else wrote elsewhere")
    func sameWordsTwice() async throws {
        let talk = try Talk("""
        seq 1 30 > code; commit Base
        copy first; copy second
        (cd ../first; sed -i '' '4s/.*/import os/' code; commit Mine)
        (cd ../second; sed -i '' '20s/.*/import os/' code; commit Theirs)
        git merge -q --no-ff --no-edit second
        (cd ../first; git merge -q --no-edit main)
        git merge -q --no-ff --no-edit first
        git revert --no-edit -m 1 HEAD~1
        """)
        let start = try talk.run("git rev-parse first^1^")
        let detail = await talk.ask("piece", ["path": talk.path(), "piece": "worktree:\(talk.path("first"))", "target": "main", "from": start]).ok
        #expect(detail.state.words == "arrived")
        #expect(detail.lost.items.map(\.path.words) == [])
    }
}
