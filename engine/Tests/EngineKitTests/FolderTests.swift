import Foundation
import Testing
@testable import EngineKit

@Suite("What the engine says about folders", .serialized)
struct FolderTests {
    @Test("The facts of a copy, with the names from the plan")
    func facts() async throws {
        let talk = try Talk("copy work; cd ../work; print new > 'a \"file\" ü.txt'; commit 'Add a file'; print more >> hello.txt")
        let objects = try talk.run("git count-objects")
        let answer = await talk.ask("facts", ["path": talk.path("work")])
        let facts = answer.ok
        #expect(answer.error.isNull && facts.is_repo.isTrue && facts.is_own_folder.isTrue)
        #expect(facts.root.words == realPath(talk.path("work")) && facts.branch.words == "work" && facts.target.words == "main")
        #expect(facts.project.words == realPath(talk.path()))
        let (tip, main) = (try talk.run("git rev-parse work"), try talk.run("git rev-parse main"))
        #expect(facts.tip.words == tip && facts.target_tip.words == main && facts.base.words == main)
        #expect(facts.files.items.map(\.path.words) == ["a \"file\" ü.txt", "hello.txt"])
        #expect(facts.files.items.map(\.kind.words) == ["added", "changed"] && facts.files.items.map(\.committed.isTrue) == [true, false])
        #expect(facts.added.whole == 2 && facts.removed.whole == 0 && facts.open_files.whole == 1 && facts.commits.whole == 1)
        #expect(facts.ahead.whole == 1 && facts.behind.whole == 0 && facts.unpushed.whole == 0 && facts.remote.isNull && facts.left_out.isNull)
        #expect(facts.clash.items.isEmpty && facts.landed.state.words == "open" && facts.landed.lines.whole == 2)
        // Nothing was written into the repository.
        #expect(try talk.run("git count-objects") == objects)
    }

    @Test("What a command changed, and not what was changed before or after it")
    func touched() async throws {
        let talk = try Talk("mkdir -p a/b; for n in 1 2 3; do print $n > a/b/$n.txt; done; print x > x.txt; commit 'More'; print theirs >> hello.txt; rm a/b/1.txt")
        func now() -> Double { Date().timeIntervalSince1970 }
        let before = await talk.ask("touched", ["path": talk.path()]).ok
        #expect(before.gone.items.map(\.words) == ["a/b/1.txt"] && before.files.items.isEmpty && before.committed.items.isEmpty)
        try await Task.sleep(for: .milliseconds(20))

        let start = now()
        try talk.run("print mine >> x.txt; rm -r a; mkdir new; print new > new/n.txt; touch -t 202001010000 new/n.txt; print 8 >> numbers.txt; git commit -qm 'Eight' numbers.txt")
        let end = now()
        try await Task.sleep(for: .milliseconds(20))
        try talk.run("print later > later.txt")
        let question: [String: Any] = ["path": talk.path(), "since": start, "until": end, "from": before.tip.words ?? ""]
        let answer = await talk.ask("touched", question).ok
        #expect(answer.files.items.map(\.words) == ["a/b/1.txt", "a/b/2.txt", "a/b/3.txt", "new/n.txt", "x.txt"])
        #expect(answer.gone.items.map(\.words) == ["a/b/1.txt", "a/b/2.txt", "a/b/3.txt"] && answer.committed.items.map(\.words) == ["numbers.txt"])
        #expect(try answer.tip.words == talk.run("git rev-parse HEAD") && answer.root.words == realPath(talk.path()))

        // Commits of others that come in with a merge or a switch are not changes that were made here.
        try talk.run("git stash -q -u; git switch -qc other; print o > o.txt; commit 'Theirs'; git switch -q main; print m > m.txt; commit 'Mine'")
        let tip = try talk.run("git rev-parse HEAD")
        try talk.run("git merge -q --no-edit other")
        #expect(await talk.ask("touched", ["path": talk.path(), "since": start, "from": tip]).ok.committed.items.isEmpty)
        #expect(await talk.ask("touched", ["path": talk.path("store"), "since": start]).ok.is_repo.isFalse)
    }

    @Test("A folder without Git, one that is gone, and lines that nobody understands")
    func trouble() async throws {
        let talk = try Talk()
        #expect(await talk.ask("facts", ["path": talk.path("store")]).ok.is_repo.isFalse)
        let gone = await talk.ask("facts", ["path": talk.path("nowhere")])
        #expect(gone.error.words == "The folder is not there any more." && gone.why.words == "no_folder")
        let empty = await talk.ask("facts")
        #expect(empty.error.words == "This question needs a folder." && empty.why.isNull)
        #expect(await talk.ask("dance").error.words?.contains("dance") == true)
        await talk.engine.take("{\"id\": 900, ")
        await talk.engine.take("{\"id\": 901}")
        await talk.engine.take("   ")
        await talk.engine.settle()
        #expect(talk.said().suffix(2).allSatisfy { !$0.error.isNull } && talk.said().last?.id.whole == 901)
        #expect(await talk.ask("facts", ["path": talk.path()]).ok.is_repo.isTrue)
    }

    @Test("Which folders change the same lines, and both sides of each place")
    func clashes() async throws {
        let talk = try Talk("""
        print -l a b c d e f g > letters.txt; commit 'Letters'; copy a; copy b; copy c; copy d
        (cd ../a; sed -i '' 's/^two$/TWO/' numbers.txt; sed -i '' 's/^a$/A/' letters.txt; commit 'Two')
        (cd ../b; sed -i '' 's/^two$/zwei/' numbers.txt; sed -i '' 's/^g$/G/' letters.txt)
        (cd ../c; sed -i '' 's/^seven$/SEVEN/' numbers.txt)
        """)
        let paths = ["a", "b", "c", "d", "gone", "store"].map(talk.path)
        let found = await talk.ask("clashes", ["paths": paths]).ok.clashes.items
        #expect(found.count == 3)
        let sameLines: Set<String?> = [talk.path("a"), talk.path("b")]
        for clash in found {
            let isLines = sameLines == [clash.a.words, clash.b.words]
            #expect(clash.kind.words == (isLines ? "lines" : "same_file") && clash.files.items.map(\.words) == ["numbers.txt"])
            #expect(clash.same_files.items.map(\.words) == (isLines ? ["letters.txt"] : []))
        }
        // Only what is put next to a folder that has changed is tried again.
        let again = await talk.ask("clashes", ["paths": paths, "changed": [talk.path("c")]]).ok.clashes.items
        #expect(again.count == 2 && again.allSatisfy { [$0.a.words, $0.b.words].contains(talk.path("c")) })

        let places = await talk.ask("clash", ["path": talk.path("a"), "other": talk.path("b")]).ok.places
        #expect(places.items.count == 1 && places[0].path.words == "numbers.txt")
        #expect(places[0].base.items.map(\.words) == ["two"] && places[0].first.items.map(\.words) == ["TWO"] && places[0].second.items.map(\.words) == ["zwei"])
        let none = await talk.ask("clash", ["path": talk.path("a"), "other": "main"])
        #expect(none.error.isNull && none.ok.places.items.isEmpty && !none.ok.places.isNull)
        #expect(!(await talk.ask("clash", ["path": talk.path("a"), "other": "--all"]).error.isNull))
    }

    @Test("Several questions side by side, and one that is taken back")
    func sideBySide() async throws {
        let talk = try Talk("for n in 1 2 3 4; do copy w$n; print $n > ../w$n/n.txt; done")
        let ids = (1...4).map { _ in talk.newNumber() }
        for (index, id) in ids.enumerated() { await talk.send(["id": id, "do": "facts", "path": talk.path("w\(index + 1)")]) }
        let cancelled = talk.newNumber()
        await talk.send(["id": cancelled, "do": "facts", "path": talk.path()])
        await talk.send(["id": cancelled, "do": "cancel"])
        await talk.engine.settle()
        for (index, id) in ids.enumerated() { #expect(talk.said(to: id).map(\.ok.branch.words) == ["w\(index + 1)"]) }
        #expect(talk.said(to: cancelled).map(\.error.words) == ["Stopped."])
    }

    @Test("Says when files or branches change, and only for the folders it was asked about")
    func watch() async throws {
        let talk = try Talk("copy work; copy other")
        let system = SystemTells(realPath(talk.base.path))
        let paths = [talk.path(), talk.path("work"), talk.path("gone")]
        #expect(await talk.ask("watch", ["paths": paths]).ok.paths.items.map(\.words) == [talk.path(), talk.path("work")])
        var before = talk.said().count
        func news() -> Set<String> { Set(talk.said().dropFirst(before).filter { $0.event.words == "changed" }.compactMap(\.path.words)) }
        // Only what the system tells can be passed on, and a busy one is minutes behind.
        func told(_ files: String...) async throws {
            guard await talk.waits(seconds: 240, until: { files.allSatisfy(system.hasTold) }) else { try Test.cancel("The system has not told of \(files) for four minutes") }
        }
        try talk.run("print first > first.txt")
        try talk.run("print first > first.txt", in: "work")
        try await told(talk.path() + "/first.txt", talk.path("work") + "/first.txt")
        _ = await talk.waits(seconds: 20) { news() == [talk.path(), talk.path("work")] }
        #expect(news() == [talk.path(), talk.path("work")])
        try await Task.sleep(for: .seconds(1.5))
        before = talk.said().count

        try talk.run("print x > x.txt", in: "other")
        try talk.run("print x > x.txt", in: "work")
        try await told(talk.path("other") + "/x.txt", talk.path("work") + "/x.txt")
        _ = await talk.waits(seconds: 20) { !news().isEmpty }
        #expect(news() == [talk.path("work")])
        try talk.run("git commit -q --allow-empty -m 'Main moves on'")
        try await told(talk.path() + "/.git/refs/heads/main")
        _ = await talk.waits(seconds: 20) { news() == [talk.path(), talk.path("work")] }
        #expect(news() == [talk.path(), talk.path("work")])
    }

    @Test("Retiring the last folder watcher lets the engine close its database")
    func releaseAfterWatching() async throws {
        var owner: Talk? = try Talk()
        weak var retired = owner?.engine
        if let talk = owner {
            let watched = await talk.ask("watch", ["paths": [talk.path()]])
            #expect(watched.ok.paths.items.count == 1)
            let removed = await talk.ask("watch", ["paths": [String]()])
            #expect(removed.error.isNull)
            await talk.engine.close()
        }
        owner = nil
        #expect(retired == nil)
    }

    @Test("A change in the last moment before the list of folders is a new one is told, too")
    func changeBeforeANewList() async throws {
        let talk = try Talk("copy work")
        _ = await talk.ask("watch", ["paths": [talk.path()]])
        try await Task.sleep(for: .seconds(1.5))
        let before = talk.said().count
        try talk.run("git commit -q --allow-empty -m 'Main moves on'")
        _ = await talk.ask("watch", ["paths": [talk.path(), talk.path("work")]])
        #expect(await talk.waits(seconds: 150) { talk.said().dropFirst(before).contains { $0.event.words == "changed" && $0.path.words == talk.path() } })
    }

    @Test("A repository with 20,000 files is read in under a second")
    func size() async throws {
        let talk = try Talk("""
        for d in {1..200}; do mkdir -p src/d$d; for f in {1..100}; do print "file $d $f" > src/d$d/f$f.txt; done; done; commit 'Many files'
        copy work; cd ../work; print more >> src/d7/f7.txt; commit 'One'; print loose > loose.txt
        cd ../repo; print main >> src/d9/f9.txt; commit 'Main moves on'
        """)
        _ = await talk.ask("facts", ["path": talk.path("work")])
        let start = Date()
        let facts = await talk.ask("facts", ["path": talk.path("work")]).ok
        let seconds = Date().timeIntervalSince(start)
        print("MEASURED facts with 20,000 files: \(seconds.formatted(.number.precision(.fractionLength(2)))) s")
        #expect(facts.files.items.count == 2 && facts.behind.whole == 1 && facts.landed.state.words == "open")
        #expect(seconds < 1)
    }
}
