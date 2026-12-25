import DeckelCore
import Foundation
import Testing

@Suite("One folder and one piece of work, without reading the whole repository")
struct FolderFactsTests {
    struct Setup {
        let fixture: ShellFixture
        let coordinator: DeckelCoordinator

        init(_ script: String = "") throws {
            fixture = try ShellFixture("folder-facts")
            coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
            try run(LandedScenario.start + "\n" + script)
        }

        func run(_ script: String) throws {
            try ShellFixture.run(LandedScenario.helpers + "\n" + script, in: fixture.base.appendingPathComponent("demo-repo"))
        }

        func commit(_ name: String) throws -> String {
            try ShellFixture.run("git rev-parse '\(name)'", in: fixture.base.appendingPathComponent("demo-repo")).trimmingCharacters(in: .whitespacesAndNewlines)
        }

        func path(_ folder: String) -> String { fixture.base.appendingPathComponent(folder).path }

        func facts(_ folder: String = "agent-a", target: String? = nil, range: WorkRange = WorkRange()) async throws -> FolderFacts {
            let reading = try await coordinator.git.folder(at: path(folder))
            // Enough also on a Mac that has a lot of other work.
            return try await coordinator.landed.facts(of: reading, target: target, range: range, timeLimitSeconds: 300)
        }

        func piece(_ id: String, start: String? = nil) async throws -> PieceDetail {
            let git = await coordinator.git
            let workspace = try await git.resolveWorktree(at: path("demo-repo")).workspace
            return try await coordinator.landed.piece(id, workspace: workspace, start: start) { try await git.folder(at: $0.rootPath) }
        }
    }

    @Test("Commits and open files of a copy, with what each file gained")
    func openWork() async throws {
        let setup = try Setup("""
        agent agent-a; print one > one.txt; print two >> docs/guide.md; commit 'First'
        print -l more and more > two.txt; rm scripts/deploy.sh; git mv config.json settings.json; printf '\\0\\1' > data.bin
        """)
        defer { setup.fixture.cleanup() }
        let facts = try await setup.facts()
        #expect(facts.branch == "agent-a" && facts.target == "main")
        let (main, tip) = (try setup.commit("main"), try setup.commit("agent-a"))
        #expect(facts.base == main && facts.tip == tip)
        #expect((facts.ahead, facts.behind, facts.commits, facts.openFiles) == (1, 0, 1, 4))
        #expect(facts.files.map(\.path) == ["data.bin", "docs/guide.md", "one.txt", "scripts/deploy.sh", "settings.json", "two.txt"])
        #expect(facts.files.map(\.kind) == [.added, .changed, .added, .deleted, .renamed, .added])
        #expect(facts.files.map(\.isCommitted) == [false, true, true, false, false, false])
        #expect(facts.files.map(\.added) == [nil, 1, 1, 0, 0, 3])
        #expect(facts.files[4].oldPath == "config.json")
        #expect(facts.arrival.state == .open && facts.arrival.lines == 5)
        #expect(facts.clash == [] && facts.remote == nil && facts.unpushed == 0)

        // The mark for the content stays while nothing changes, also when the same content is committed.
        #expect(try await setup.facts().tree == facts.tree)
        try setup.run("at agent-a; commit 'Second'")
        let after = try await setup.facts()
        #expect(after.tree == facts.tree && after.tip != facts.tip && after.openFiles == 0 && after.files.count == 6)
        try setup.run("at agent-a; print three > three.txt")
        #expect(try await setup.facts().tree != facts.tree)
    }

    @Test("Main changed the same lines, or only the same file")
    func clashes() async throws {
        let setup = try Setup("""
        agent agent-a; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'New tax'
        agent agent-b; \(LandedScenario.changeExpiry)
        main; sub 's/TAX = 0.06/TAX = 0.05/' src/cart.py; sub 's/weakPassword\\n/weakPassword, unknownUser\\n/' src/auth.swift; commit 'Other tax'
        """)
        defer { setup.fixture.cleanup() }
        let first = try await setup.facts()
        #expect(first.clash == ["src/cart.py"] && first.alsoChanged == ["src/cart.py"] && first.arrival.state == .open)
        let second = try await setup.facts("agent-b")
        #expect(second.clash == [] && second.alsoChanged == ["src/auth.swift"] && second.arrival.state == .open)
        // In a shared folder only the own files can clash.
        #expect(try await setup.facts(range: WorkRange(paths: ["docs/guide.md"])).clash == [])

        let git = await setup.coordinator.git
        let folder = try await git.folder(at: setup.path("agent-a")).worktree
        let detail = try #require(try await git.clashDetail(of: folder, with: .commit("main")))
        #expect(detail.places.map(\.path) == ["src/cart.py"] && detail.places.first?.first == ["TAX = 0.07"] && detail.places.first?.second == ["TAX = 0.05"])
        let other = try await git.folder(at: setup.path("agent-b")).worktree
        #expect(try await git.clashDetail(of: folder, with: .folder(other))?.isEmpty == true)
        await #expect(throws: DeckelError.self) { try await git.clashDetail(of: folder, with: .commit("--all")) }
    }

    @Test("In the middle of a merge only the own changes count, with the files that Git could not join")
    func mergeUnderWay() async throws {
        let setup = try Setup("""
        agent agent-a; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; print one > one.txt; commit 'New tax'
        agent agent-b; sub 's/TAX = 0.06/TAX = 0.08/' src/cart.py; commit 'A third tax'
        main; sub 's/TAX = 0.06/TAX = 0.05/' src/cart.py; print two > two.txt; sub 's/Usage/How/' docs/guide.md; commit 'Other tax'
        at agent-a; git merge -q --no-ff --no-commit main >/dev/null || true
        """)
        defer { setup.fixture.cleanup() }
        let facts = try await setup.facts()
        let (main, tip) = (try setup.commit("main"), try setup.commit("agent-a"))
        #expect(facts.clash == ["src/cart.py"] && facts.files.map(\.path) == ["one.txt", "src/cart.py"])
        #expect(facts.base == main && facts.tip == tip)
        #expect((facts.ahead, facts.behind, facts.commits, facts.openFiles) == (1, 0, 1, 1))
        #expect(facts.arrival.state == .open)

        // For others it is still what it was before the merge.
        let git = await setup.coordinator.git
        let folders = try await [git.folder(at: setup.path("agent-a")).worktree, git.folder(at: setup.path("agent-b")).worktree]
        let workspace = Workspace(id: folders[0].commonDir, name: "", watchedRootPath: "", commonGitDir: folders[0].commonDir, worktrees: folders)
        #expect(await git.computeConflictRadar(workspaces: [workspace]).map(\.paths) == [["src/cart.py"]])
        let detail = try #require(try await git.clashDetail(of: folders[0], with: .commit("main")))
        #expect(detail.places.first?.first == ["TAX = 0.07"] && detail.places.first?.second == ["TAX = 0.05"])

        // Without the marks and told to Git, nothing is in the way. The commit then changes nothing of this.
        try setup.run("at agent-a; print 'TAX = 0.065' > src/cart.py; git add src/cart.py")
        let settled = try await setup.facts()
        #expect(settled.clash == [] && settled.files.map(\.path) == ["one.txt", "src/cart.py"] && settled.openFiles == 1)
        try setup.run("at agent-a; commit 'Take in main'")
        let after = try await setup.facts()
        #expect(after.tree == settled.tree && after.base == main && after.files.map(\.path) == settled.files.map(\.path) && after.openFiles == 0)
        #expect((after.ahead, after.behind, after.commits) == (2, 0, 1))
    }

    @Test("Every line arrives with a merge, and what is changed there later is no loss")
    func arrival() async throws {
        let setup = try Setup("""
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'; \(LandedScenario.addRefund); commit 'Add refund'
        main; print -r -- more >> docs/guide.md; commit 'Docs'; merge agent-a
        """)
        defer { setup.fixture.cleanup() }
        let facts = try await setup.facts()
        #expect(facts.arrival.state == .arrived && facts.arrival.missing == 0 && facts.arrival.lines == 10)
        #expect(facts.arrival.arrivedWith?.oid == (try setup.commit("main")))
        #expect(facts.files.map(\.path) == ["src/cart.py", "src/refund.py"] && facts.commits == 2 && facts.clash == [])

        try setup.run("sub 's/refunded/returned/' src/refund.py; commit 'Better word'")
        let later = try await setup.facts().arrival
        #expect(later.state == .arrived && later.lines == 10 && later.changed == 1)
    }

    @Test("Once in main it stays there, unless a merge drops it or a commit takes it back")
    func proven() async throws {
        let setup = try Setup("""
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'; \(LandedScenario.addRefund); commit 'Add refund'
        main; merge agent-a; git branch before
        """)
        defer { setup.fixture.cleanup() }
        let piece = "worktree:\(setup.path("agent-a"))"
        // Whoever changes it on top of that has seen it, also with a message that says nothing.
        let another = "sub 's/def discount.*?\\n\\n/def lower(price):\\n    return price - 1\\n\\n/s' src/cart.py; print y > y.txt"
        for (change, changed) in [("rm src/refund.py", 6), ("print -r -- 'x = 1' > src/refund.py", 6), (another, 4)] {
            for message in ["wip", "Prepare the release of next week"] {
                try setup.run("git reset -q --hard before; \(change); commit '\(message)'")
                let arrival = try await setup.facts().arrival
                #expect(arrival.state == .arrived && arrival.missing == 0 && arrival.changed == changed, "\(change), \(message): \(arrival)")
            }
        }
        // A file that is written back as it was before the work is an old copy, and nobody says so.
        try setup.run("git reset -q --hard before; git show before~1:src/cart.py > src/cart.py; rm src/refund.py; print y > y.txt; commit 'Prepare the release of next week'")
        let old = try await setup.facts().arrival
        #expect(old.state == .lost && old.missing == 4 && old.changed == 6, "\(old)")
        try setup.run("git reset -q --hard before; git revert --no-edit -m 1 HEAD >/dev/null")
        let reverted = try await setup.facts().arrival
        #expect(reverted.state == .lost && reverted.missing == 10 && reverted.changed == 0, "\(reverted)")
        #expect(reverted.lostIn?.subject.hasPrefix("Revert") == true)
        let gone = try await setup.piece(piece).arrival.findings.filter(\.isGone)
        #expect(gone.map(\.path) == ["src/cart.py", "src/refund.py"] && gone.reduce(0) { $0 + $1.count } == 10, "\(gone)")
        let picture = try await setup.coordinator.picture(of: setup.path("agent-a"))
        let whole = try #require(picture.pieces.first { $0.id == piece })
        #expect(whole.stage == .lost && whole.lostLines == 10 && whole.lostFiles == 2)
        // Taken back, and then wanted after all.
        try setup.run("git revert --no-edit HEAD >/dev/null")
        #expect(try await setup.facts().arrival.state == .arrived)
        #expect(try await setup.coordinator.picture(of: setup.path("agent-a")).pieces.first { $0.id == piece }?.stage == .landed)
    }

    @Test("Two losses next to each other are both named, each with its commit")
    func neighbours() async throws {
        let setup = try Setup("""
        print -rl -- one two three four five > near.txt; commit 'Before'
        agent agent-a; print -rl -- one 'dropped by the merge' two three four 'taken back' five 'changed later' > near.txt; commit 'Three lines'
        main; tick; git merge -q --no-ff --no-commit agent-a; print -rl -- one two three four 'taken back' five 'changed later' > near.txt; git commit -qam 'Merge agent-a'
        sub 's/changed later/changed by somebody who knew it/' near.txt; commit 'Better words'
        """)
        defer { setup.fixture.cleanup() }
        let merged = try await setup.facts().arrival
        #expect(merged.state == .lost && merged.missing == 1 && merged.changed == 1, "\(merged)")
        // The revert cannot take back what was changed since, so that goes by hand.
        try setup.run("print -rl -- one two three four five 'changed by somebody who knew it' > near.txt; commit 'Revert \"Merge agent-a\"'")
        let both = try await setup.facts().arrival
        #expect(both.state == .lost && both.missing == 2 && both.changed == 1, "\(both)")
        let gone = both.findings.filter(\.isGone)
        #expect(gone.map { $0.lines.filter(\.isMissing).map(\.text) } == [["dropped by the merge"], ["taken back"]], "\(gone)")
        #expect(gone.map { $0.laterCommit?.subject } == ["Merge agent-a", "Revert \"Merge agent-a\""])
    }

    @Test("Without a merge only the start tells what the work was")
    func arrivalWithoutMerge() async throws {
        let setup = try Setup("agent agent-a; \(LandedScenario.addRefund); commit 'Add refund'; main; git merge -q --ff-only agent-a")
        defer { setup.fixture.cleanup() }
        #expect(try await setup.facts().arrival.state == .nothing)
        let facts = try await setup.facts(range: WorkRange(start: try setup.commit("main~1")))
        #expect(facts.arrival.state == .arrived && facts.arrival.lines == 6 && facts.commits == 1)

        // What the branch had taken in from main before that is the work of others, and so is what happens to it later.
        for (name, way) in [("rebased", "git rebase -q main"), ("joined", "git merge -q --no-edit main")] {
            let start = try setup.commit("main")
            try setup.run("""
            agent \(name); print -r -- '\(name) one' > \(name).txt; commit 'One'; main; print -r -- 'not by \(name)' >> docs/guide.md; commit 'Of others'
            at \(name); \(way); print -r -- '\(name) two' >> \(name).txt; commit 'Two'; main; git merge -q --ff-only \(name)
            """)
            let own = try await setup.facts(name, range: WorkRange(start: start))
            #expect(own.arrival.state == .arrived && own.arrival.lines == 2 && own.commits == 2 && own.files.map(\.path) == ["\(name).txt"], "\(own)")
            // Put there once more, without anything of others in between: all of it since the start.
            try setup.run("at \(name); print -r -- '\(name) three' >> \(name).txt; commit 'Three'; main; git merge -q --ff-only \(name)")
            #expect(try await setup.facts(name, range: WorkRange(start: start)).arrival.lines == 3)
            try setup.run("git checkout -q \(start) -- docs/guide.md; commit 'Revert \"Of others\"'")
            let later = try await setup.facts(name, range: WorkRange(start: start)).arrival
            #expect(later.state == .arrived && later.changed == 0, "\(later)")
        }

        try setup.run("agent agent-b; \(LandedScenario.addDiscount); commit 'Add discount'; main; squash agent-b 'Discount (#7)'")
        let squashed = try await setup.facts("agent-b")
        #expect(squashed.arrival.state == .arrived && squashed.ahead == 1 && squashed.behind == 1)

        // Then the files of main are as if nothing had ever been there, and only its history knows better.
        try setup.run("git revert --no-edit HEAD >/dev/null")
        let back = try await setup.facts("agent-b")
        #expect(back.arrival.state == .lost && back.arrival.missing == 4 && back.alsoChanged == [], "\(back.arrival)")
        #expect(back.arrival.lostIn?.subject.hasPrefix("Revert") == true)
        let piece = "worktree:\(setup.path("agent-b"))"
        #expect(try await setup.coordinator.picture(of: setup.path("agent-b")).pieces.first { $0.id == piece }?.stage == .lost)
        try setup.run("git revert --no-edit HEAD >/dev/null")
        #expect(try await setup.facts("agent-b").arrival.state == .arrived)
        // When others do that with something of their own in the same file, it says nothing about this work.
        try setup.run("agent agent-c; print -r -- more >> docs/guide.md; commit 'More'; main; print -r -- x > docs/guide.md; commit 'x'; git revert --no-edit HEAD >/dev/null")
        #expect(try await setup.facts("agent-c").arrival.state == .open)
    }

    @Test("Lines that a merge dropped are lost, and the commit is named")
    func losses() async throws {
        let setup = try Setup("""
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'
        main; print -r -- more >> docs/guide.md; commit 'Docs'
        tick; git merge -q -s ours -m "Merge branch 'agent-a'" agent-a
        """)
        defer { setup.fixture.cleanup() }
        let facts = try await setup.facts()
        #expect(facts.arrival.state == .lost && facts.arrival.missing == 4 && facts.arrival.lines == 4)
        #expect(facts.arrival.lostIn?.oid == (try setup.commit("main")))
        #expect(facts.arrival.findings.first?.path == "src/cart.py")

        // The branch can be gone. The merge still knows it.
        let side = try setup.commit("agent-a")
        try setup.run("git worktree remove --force ../agent-a; git branch -q -D agent-a")
        let piece = try await setup.piece("range:\(try setup.commit("main~2"))..\(side)")
        #expect(piece.arrival.state == .lost && piece.commits.map(\.commit.subject) == ["Add discount"])
    }

    @Test("What was made right on main has to come out of the merges of others again", arguments: [true, false])
    func madeOnMain(_ isDropped: Bool) async throws {
        let setup = try Setup("""
        git branch start; git branch older; \(LandedScenario.addDiscount); commit 'Add discount'
        git checkout -q older; print -r -- 'of others' > docs/others.md; commit 'Docs'; git checkout -q main
        git merge -q --no-ff --no-commit older; \(isDropped ? "git show older:src/cart.py > src/cart.py;" : "") git add -A; git commit -q -m 'Merge older'
        """)
        defer { setup.fixture.cleanup() }
        let start = try setup.commit("start")
        let facts = try await setup.facts("demo-repo", range: WorkRange(start: start))
        #expect(facts.arrival.state == (isDropped ? .lost : .arrived) && facts.arrival.lostIn?.subject == (isDropped ? "Merge older" : nil), "\(facts.arrival)")
        // What came with the merge is not the work of this folder.
        #expect(facts.files.map(\.path) == ["src/cart.py"] && facts.commits == 1 && facts.base == start)
    }

    /// Each of these changes only spelling, blank lines, a bracket or permissions.
    static let spelling = """
    main; mkdir -p x; print -r -- 'return x' > x/indent.py; print -rl -- a b > x/blank; print -rl -- a b > x/bracket; print -r -- 'x = (1)' > x/comma
    print -r -- 'x()' > x/semicolon; print -r -- "'hello'" > x/quote; print -rl -- a '' b > x/shorter; print -r -- x > x/plain; commit 'Before'
    agent agent-a; print -r -- '    return x' > x/indent.py; print -rl -- a '' b > x/blank; print -rl -- a '}' b > x/bracket; print -r -- 'x = (1,)' > x/comma
    print -r -- 'x();' > x/semicolon; print -r -- '"hello"' > x/quote; print -rl -- a b > x/shorter; chmod 755 x/plain
    print -r -- execute > x/run; chmod 755 x/run; print -r -- glob > 'x/:(glob)*'; commit 'Only the spelling'; main
    """

    @Test("What a merge left out counts to the letter")
    func exact() async throws {
        let setup = try Setup("""
        \(Self.spelling); git merge -q -s ours --no-commit agent-a; print -r -- execute > x/run; print -r -- glob > 'x/:(glob)*'
        git add x; git commit -q -m 'Merge agent-a'
        """)
        defer { setup.fixture.cleanup() }
        let arrival = try await setup.facts().arrival
        let names = ["blank", "bracket", "comma", "indent.py", "plain", "quote", "run", "semicolon", "shorter"]
        #expect(arrival.state == .lost && arrival.missing == names.count, "\(arrival)")
        #expect(arrival.findings.map(\.path).sorted() == names.map { "x/\($0)" })
        #expect(arrival.lostIn?.subject == "Merge agent-a")
        // A change somewhere else in such a file does not hide it, and a later commit can put things right.
        try setup.run("print -r -- c >> x/blank; commit 'More'")
        #expect(try await setup.facts().arrival.missing == names.count)
        try setup.run("git checkout -q agent-a -- x; commit 'As it should be'")
        let repaired = try await setup.facts().arrival
        #expect(repaired.state == .arrived && repaired.missing == 0, "\(repaired)")
    }

    @Test("What a formatter does in a merge or after it is no loss", arguments: ["--no-commit", "--no-ff"])
    func formatted(_ way: String) async throws {
        let setup = try Setup("""
        \(Self.spelling); git merge -q --no-ff \(way) -m 'Merge agent-a' agent-a
        print -r -- '  return x;' > x/indent.py; print -rl -- a '' '' b > x/blank; print -rl -- a '  }' b > x/bracket; print -r -- 'x = (1, )' > x/comma
        print -r -- 'x() ;' > x/semicolon; print -r -- '`hello`' > x/quote; git add x; git commit -q -m 'Merge agent-a'
        """)
        defer { setup.fixture.cleanup() }
        let arrival = try await setup.facts().arrival
        // Other spacing is the same line. A semicolon and other quotes are a change, although no loss.
        #expect(arrival.state == .arrived && arrival.missing == 0 && arrival.changed == 2, "\(arrival)")
    }

    @Test("In a folder that several share, only the named files count")
    func shared() async throws {
        let setup = try Setup("""
        git init -q --bare ../server; git remote add origin ../server; git push -q origin main
        \(LandedScenario.addDiscount); print -r -- 'by a person' >> docs/guide.md
        """)
        defer { setup.fixture.cleanup() }
        let start = try setup.commit("main")
        let own = WorkRange(start: start, paths: ["src/cart.py"])
        var facts = try await setup.facts("demo-repo", range: own)
        #expect(facts.files.map(\.path) == ["src/cart.py"] && facts.openFiles == 1 && facts.arrival.state == .open)
        #expect(facts.remote == "origin" && facts.unpushed == 0)

        try setup.run("git add docs; tick; git commit -q -m 'By a person'")
        facts = try await setup.facts("demo-repo", range: own)
        #expect(facts.files.map(\.path) == ["src/cart.py"] && facts.commits == 0 && facts.unpushed == 0)

        try setup.run("commit 'Add discount'")
        facts = try await setup.facts("demo-repo", range: own)
        #expect(facts.openFiles == 0 && facts.commits == 1 && facts.unpushed == 1)
        #expect(facts.arrival.state == .arrived && facts.arrival.lines == 4)
        try setup.run("git push -q origin main")
        #expect(try await setup.facts("demo-repo", range: own).unpushed == 0)
    }

    @Test("Before the first commit, on no branch, and with a target that is gone")
    func corners() async throws {
        let setup = try Setup("git worktree add -q --detach ../loose; at loose; \(LandedScenario.addRefund)")
        defer { setup.fixture.cleanup() }
        let loose = try await setup.facts("loose", target: "gone")
        #expect(loose.branch == nil && loose.target == "main" && loose.files.map(\.path) == ["src/refund.py"])

        try ShellFixture.run("mkdir empty; cd empty; git init -q -b trunk .; print a > a.txt", in: setup.fixture.base)
        let empty = try await setup.facts("empty")
        #expect(empty.tip == nil && empty.target == nil && empty.files.map(\.path) == ["a.txt"] && empty.arrival.state == .open)
        // One branch with a name that nobody would guess is still the one everything ends up in.
        try ShellFixture.run("git add a.txt; git -c user.name=T -c user.email=t@example.invalid commit -qm one; print b > b.txt", in: setup.fixture.base.appendingPathComponent("empty"))
        let first = try await setup.facts("empty")
        #expect(first.tip != nil && first.files.map(\.path) == ["b.txt"] && first.openFiles == 1)
        // Work that began before the first commit starts with nothing.
        let whole = try await setup.facts("empty", range: WorkRange(start: "", paths: ["a.txt"]))
        #expect(whole.files.map(\.path) == ["a.txt"] && whole.commits == 1 && whole.arrival.state == .arrived)

        await #expect(throws: DeckelError.notAGitRepository(setup.path("store"))) { try await setup.facts("store") }
        await #expect(throws: DeckelError.self) { try await setup.facts(range: WorkRange(tip: "--all")) }
        #expect(try await setup.coordinator.git.folder(at: setup.path("loose/src")).worktree.rootPath == setup.path("loose"))
    }

    @Test("What a build left behind is counted and not read, and clashes with nobody")
    func heaps() async throws {
        let setup = try Setup("""
        heap() { mkdir -p $1; for d in {1..30}; do mkdir $1/$d; for f in {1..100}; do print "$RANDOM $2" > $1/$d/$f.o; done; done; }
        agent agent-a; heap tests/.build a; \(LandedScenario.addRefund); print -r -- more >> docs/guide.md; print odd > tests/new.txt
        agent agent-b; heap tests/.build b; heap exports b; print other > tests/new.txt
        """)
        defer { setup.fixture.cleanup() }
        let facts = try await setup.facts()
        // The other tests keep the Mac busy, so what counts is the best of several times.
        var seconds = Double.infinity
        for _ in 0..<60 where seconds >= 0.5 {
            let started = Date()
            _ = try await setup.facts()
            seconds = min(seconds, Date().timeIntervalSince(started))
        }
        print("MEASURED facts with 3,000 new files of a build: \(seconds.formatted(.number.precision(.fractionLength(2)))) s")
        #expect(seconds < 0.5)
        #expect(facts.files.map(\.path) == ["docs/guide.md", "src/refund.py", "tests/new.txt"] && facts.openFiles == 3)
        #expect(facts.heaps.folders == ["tests/.build": 3000] && facts.heaps.files.isEmpty)
        // Another build is no other content.
        try setup.run("at agent-a; print again > tests/.build/1/1.o")
        #expect(try await setup.facts().tree == facts.tree)
        // A folder with a name that says nothing is found by its size.
        #expect(try await setup.facts("agent-b").heaps.folders == ["exports": 3000, "tests/.build": 3000])

        let git = await setup.coordinator.git
        let workspace = try await git.resolveWorktree(at: setup.path("demo-repo")).workspace
        #expect(await git.computeConflictRadar(workspaces: [workspace]).map(\.paths) == [["tests/new.txt"]])
    }

    @Test("Which files are left out when there are too many")
    func heapRules() throws {
        let some = (1...400).map { "src/new/\($0).swift" }
        #expect(FileHeaps(among: some, below: "/nowhere").isEmpty)
        let installed = FileHeaps(among: some + (1...200).map { "app/node_modules/x/\($0).js" }, below: "/nowhere")
        #expect(installed.folders == ["app/node_modules": 200] && installed.count == 200)
        #expect(installed.contains("app/node_modules/y.js") && !installed.contains("app/node_modules2/y.js") && !installed.contains("app/a.js"))
        // Nothing stands out by its name, so the folder that holds the most goes, as deep down as it is still the whole heap.
        let data = FileHeaps(among: some + (1...900).map { "data/import/2026/\($0).csv" } + ["data/readme.md"], below: "/nowhere")
        #expect(data.folders == ["data/import/2026": 900] && data.files.isEmpty)
        let loose = FileHeaps(among: (1...900).map { "\($0).txt" }, below: "/nowhere")
        #expect(loose.folders.isEmpty && loose.files.count == 400)

        // One very large file is as slow as thousands of small ones.
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("heaps-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        try Data("small".utf8).write(to: folder.appendingPathComponent("small.txt"))
        FileManager.default.createFile(atPath: folder.appendingPathComponent("film.mov").path, contents: nil)
        let film = try FileHandle(forWritingTo: folder.appendingPathComponent("film.mov"))
        try film.truncate(atOffset: 200_000_000)
        try film.close()
        #expect(FileHeaps(among: ["small.txt", "film.mov"], below: folder.path).files == ["film.mov"])
    }

    @Test("Every kind of place can be asked for by itself")
    func pieces() async throws {
        let setup = try Setup("""
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'; \(LandedScenario.addRefund)
        main; \(LandedScenario.changeExpiry); git stash -q
        agent agent-b; \(LandedScenario.addRateLimit); commit 'Add rate limit'; git reset -q --hard HEAD~1; main
        """)
        defer { setup.fixture.cleanup() }
        let folder = try await setup.piece("worktree:\(setup.path("agent-a"))")
        #expect(folder.facts?.openFiles == 1 && folder.commits.map(\.commit.subject) == ["Add discount"] && folder.arrival.state == .open)
        let branch = try await setup.piece("branch:agent-a")
        #expect(branch.facts?.openFiles == 0 && branch.facts?.files.map(\.path) == ["src/cart.py"])

        let workspace = try await setup.coordinator.git.resolveWorktree(at: setup.path("demo-repo")).workspace
        let report = try await setup.coordinator.landed.check(workspace: workspace, options: LandedOptions(target: "main"))
        for kind in [LandedSourceKind.stash, .droppedCommits] {
            let source = try #require(report.sources.first { $0.kind == kind })
            let piece = try await setup.piece(source.id)
            #expect(piece.source.id == source.id && !piece.arrival.findings.isEmpty)
        }
        let commit = try await setup.piece("commit:\(try setup.commit("main"))")
        #expect(commit.commits.count == 1 && commit.arrival.state == .arrived && commit.facts?.base == nil)
        try setup.run("print -r -- more >> docs/guide.md; commit 'Docs'")
        let later = try await setup.piece("commit:\(try setup.commit("main"))")
        #expect(later.commits.map(\.commit.subject) == ["Docs"] && later.arrival.lines == 1)
        for unknown in ["branch:nobody", "stash:9", "worktree:/nowhere", "word", "range:a", "branch:--all"] {
            await #expect(throws: DeckelError.self) { try await setup.piece(unknown) }
        }
    }
}
