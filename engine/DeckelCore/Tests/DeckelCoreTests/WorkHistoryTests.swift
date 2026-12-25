import DeckelCore
import Foundation
import Testing

@Suite("Commits behind the landed report, branch details and clashes")
struct WorkHistoryTests {
    private struct Setup {
        let fixture: ShellFixture
        let coordinator: DeckelCoordinator
        let workspace: Workspace
        let report: LandedReport
        let history: WorkHistory
        var repository: URL { fixture.base.appendingPathComponent("demo-repo") }

        init(_ script: String, target: String? = "main") async throws {
            fixture = try ShellFixture("work-history")
            try ShellFixture.run(LandedScenario.helpers + "\n" + LandedScenario.start + "\n" + script, in: fixture.base.appendingPathComponent("demo-repo"))
            coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
            workspace = try await coordinator.git.resolveWorktree(at: fixture.base.appendingPathComponent("demo-repo").path).workspace
            report = try await coordinator.landed.check(workspace: workspace, options: LandedOptions(target: target))
            history = try await coordinator.history.history(workspace: workspace, report: report)
        }

        func source(_ name: String) throws -> LandedSource { try #require(report.sources.first { $0.name == name }) }
        func origin(_ name: String) throws -> WorkOrigin { try #require(history.origins[try source(name).id]) }
        func objects() throws -> String { try ShellFixture.run("find .git -type f | sort; git for-each-ref; git status --porcelain", in: repository) }
    }

    @Test("An open branch names its commits and has no landing")
    func openBranch() async throws {
        let setup = try await Setup("""
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'; \(LandedScenario.addRefund); commit 'Add refund'
        main; print -r -- more >> docs/guide.md; commit 'Docs'
        """)
        defer { setup.fixture.cleanup() }
        let origin = try setup.origin("agent-a")
        #expect(origin.commitCount == 2 && origin.first?.subject == "Add discount" && origin.last?.subject == "Add refund" && origin.landedBy == nil)
        #expect(setup.history.directCommits.map(\.subject) == ["Docs", "Start the project"])
        #expect(setup.history.lastMerge == nil)
    }

    @Test("A merged branch names its merge, also when the branch is deleted or moved on")
    func mergedBranch() async throws {
        let setup = try await Setup("""
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'
        agent agent-b; \(LandedScenario.addRefund); commit 'Add refund'
        main; merge agent-a; merge agent-b; git worktree remove --force ../agent-b; git branch -q -D agent-b
        """)
        defer { setup.fixture.cleanup() }
        for (name, subject) in [("agent-a", "Add discount"), ("agent-b", "Add refund")] {
            let origin = try setup.origin(name)
            #expect(origin.commitCount == 1 && origin.first?.subject == subject)
            #expect(origin.landedBy?.subject == "Merge branch '\(name)'")
        }
        #expect(setup.history.lastMerge?.subject == "Merge branch 'agent-b'")
        #expect(setup.history.directCommits.map(\.subject) == ["Start the project"])
    }

    @Test("A squashed branch is matched with its squash commit, and that commit is not listed twice")
    func squashedBranch() async throws {
        let setup = try await Setup("""
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'; \(LandedScenario.addRefund); commit 'Add refund'
        main; print -r -- more >> docs/guide.md; commit 'Docs'; squash agent-a 'Discounts and refunds (#4)'
        """)
        defer { setup.fixture.cleanup() }
        let origin = try setup.origin("agent-a")
        #expect(try setup.source("agent-a").counts.outstanding == 0)
        #expect(origin.commitCount == 2 && origin.landedBy?.subject == "Discounts and refunds (#4)")
        #expect(setup.history.directCommits.map(\.subject) == ["Docs", "Start the project"])
    }

    @Test("A branch without commits of its own has no origin")
    func emptyBranch() async throws {
        let setup = try await Setup("git branch idle; print -r -- more >> docs/guide.md; commit 'Docs'")
        defer { setup.fixture.cleanup() }
        #expect(setup.history.origins[try setup.source("idle").id] == nil)
    }

    @Test("Branch detail lists commits with their line counts and tries the merge without touching the repository")
    func branchDetail() async throws {
        let setup = try await Setup("""
        agent agent-a; \(LandedScenario.addRefund); commit 'Add refund'; \(LandedScenario.changeExpiry); commit 'Longer sessions'
        agent agent-b; \(LandedScenario.addDiscount); commit 'Add discount'
        main; sub 's/3600/1800/' src/auth.swift; commit 'Shorter sessions'; print -r -- more >> docs/guide.md; commit 'Docs'
        """)
        defer { setup.fixture.cleanup() }
        let before = try setup.objects()
        let target = setup.report.targetCommit.oid
        let clashing = try await setup.coordinator.history.branchDetail(workspace: setup.workspace, tip: try #require(try setup.source("agent-a").tipOID), target: target)
        #expect(clashing.commits.map(\.commit.subject) == ["Longer sessions", "Add refund"])
        #expect(clashing.commits.map(\.additions) == [1, 6] && clashing.commits.map(\.deletions) == [1, 0])
        #expect(clashing.additions == 7 && clashing.deletions == 1 && clashing.targetAhead == 2)
        #expect(clashing.merge == .conflict(paths: ["src/auth.swift"]))
        let clean = try await setup.coordinator.history.branchDetail(workspace: setup.workspace, tip: try #require(try setup.source("agent-b").tipOID), target: target)
        #expect(clean.merge == .clean && clean.commits.count == 1)
        #expect(try setup.objects() == before)
    }

    @Test("A clash shows the lines of both sides with their line numbers, also with Windows line endings")
    func clash() async throws {
        let setup = try await Setup("""
        for i in {1..12}; do printf "line $i\\r\\n"; done > win.txt; commit 'Windows'
        agent agent-a; perl -0pi -e 's/line 6\\r\\n/first a\\r\\nfirst b\\r\\n/; s/line 1\\r\\n/top\\r\\nline 1\\r\\n/' win.txt; commit 'First'
        agent agent-b; perl -0pi -e 's/line 6\\r\\n/second\\r\\n/' win.txt; print -r -- loose > new.txt
        main
        """)
        defer { setup.fixture.cleanup() }
        let conflict = try #require(await setup.coordinator.git.computeConflictRadar(workspaces: [setup.workspace]).first)
        #expect(conflict.severity == .mergeConflict && conflict.paths == ["win.txt"])
        let before = try setup.objects()
        let detail = try #require(await setup.coordinator.git.clashDetail(workspace: setup.workspace, conflict: conflict))
        #expect(detail.wholeFiles.isEmpty)
        let place = try #require(detail.places.first)
        #expect(detail.places.count == 1 && place.path == "win.txt")
        #expect(place.before == ["line 3", "line 4", "line 5"] && place.after == ["line 7", "line 8", "line 9"])
        #expect(place.first == ["first a", "first b"] && place.second == ["second"])
        #expect(place.base == ["line 6"] && place.firstStart == 4 && place.secondStart == 3)
        #expect(try setup.objects() == before)
    }

    @Test("Lines next to a clash are only shown when both sides have them")
    func clashNeighbors() async throws {
        let setup = try await Setup("""
        for i in {1..9}; do print "line $i"; done > list.txt; commit 'List'
        agent agent-a; perl -0pi -e 's/line 5\n/first\n/; s/line 3\n/line 3\nonly in the first\n/' list.txt; commit 'First'
        agent agent-b; perl -0pi -e 's/line 5\n/second\n/' list.txt; commit 'Second'
        main
        """)
        defer { setup.fixture.cleanup() }
        let conflict = try #require(await setup.coordinator.git.computeConflictRadar(workspaces: [setup.workspace]).first)
        let place = try #require(await setup.coordinator.git.clashDetail(workspace: setup.workspace, conflict: conflict)?.places.first)
        #expect(place.before == ["line 4"] && place.after == ["line 6", "line 7", "line 8"])
        #expect(place.firstStart == 5 && place.secondStart == 4)
    }

    @Test("The diff of a whole branch starts where it left main")
    func branchDiff() async throws {
        let setup = try await Setup("""
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'; print -r -- new > new.txt; commit 'Add a file'
        main; print -r -- later > later.txt; commit 'Something else'
        """)
        defer { setup.fixture.cleanup() }
        let before = try setup.objects()
        let files = try await setup.coordinator.history.branchDiff(
            workspace: setup.workspace, tip: try #require(try setup.source("agent-a").tipOID), target: setup.report.targetCommit.oid
        )
        #expect(Set(files.map(\.path)) == ["src/cart.py", "new.txt"])
        #expect(files.allSatisfy { !$0.hunks.isEmpty && $0.deletions == 0 })
        #expect(try setup.objects() == before)
    }

    @Test("A file that one side deleted clashes as a whole")
    func deletedFileClash() async throws {
        let setup = try await Setup("""
        agent agent-a; git rm -q src/cart.py; commit 'Remove the cart'
        agent agent-b; \(LandedScenario.addDiscount); commit 'Add discount'
        main
        """)
        defer { setup.fixture.cleanup() }
        let conflict = try #require(await setup.coordinator.git.computeConflictRadar(workspaces: [setup.workspace]).first)
        let detail = try #require(await setup.coordinator.git.clashDetail(workspace: setup.workspace, conflict: conflict))
        #expect(detail.places.isEmpty && detail.wholeFiles == ["src/cart.py"])
    }
}
