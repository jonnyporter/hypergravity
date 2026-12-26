import CryptoKit
import Foundation
import Testing
@testable import EngineKit

@Suite("Parts and single-part undo", .serialized)
struct PartsTests {
    private static func sha256Hex(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    @Test("Single hunk undo leaves other hunks intact and ignores space toggle")
    func singleHunkUndo() async throws {
        let talk = try Talk("""
        printf 'line %d\\n' {1..25} > notes.txt
        printf 'alpha  beta\\n' > space.txt
        commit 'Add notes and space'
        awk 'NR==2{$0="line 2 edited"} NR==20{$0="line 20 edited"} {print}' notes.txt > notes.tmp && mv notes.tmp notes.txt
        printf 'alpha beta\\n' > space.txt
        """)
        let answer = await talk.ask("parts", ["path": talk.path()])
        #expect(answer.error.isNull && answer.ok.is_repo.isTrue)
        let files = answer.ok.files.items
        #expect(files.map(\.path.words) == ["notes.txt", "space.txt"])

        let notes = files[0], space = files[1]
        #expect(notes.status.words == "M")
        #expect(notes.parts.items.count == 2)
        let hash = try #require(notes.content_hash.words)
        let firstPart = notes.parts[0], secondPart = notes.parts[1]
        #expect(firstPart.id.words?.count == 64 && secondPart.id.words?.count == 64)
        #expect(firstPart.old_start.whole == 1 && firstPart.new_start.whole == 1)
        #expect(secondPart.old_start.whole == 17 && secondPart.new_start.whole == 17)

        // Passing ignore_space must still return the same canonical hunks and IDs.
        let canonical = await talk.ask("parts", ["path": talk.path(), "ignore_space": true]).ok.files.items
        #expect(canonical.map(\.path.words) == ["notes.txt", "space.txt"])
        #expect(canonical[0].parts.items.map(\.id.words) == [firstPart.id.words, secondPart.id.words])
        #expect(canonical[1].parts.items.map(\.id.words) == space.parts.items.map(\.id.words))
        #expect(space.parts.items.count == 1)

        let undone = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "notes.txt",
            "part_id": firstPart.id.words!,
            "expected_hash": hash,
        ])
        #expect(undone.error.isNull)
        #expect(undone.ok.path.words == "notes.txt")
        #expect(undone.ok.part_id.words == firstPart.id.words)
        #expect(undone.ok.content_hash.words != hash)
        #expect(undone.ok.parts.items.map(\.id.words) == [secondPart.id.words])

        let lines = try talk.run("cat notes.txt").split(separator: "\n").map(String.init)
        #expect(lines[1] == "line 2")
        #expect(lines[19] == "line 20 edited")
    }

    @Test("Line shift above preserves part_id for uncommitted and committed inserts")
    func lineShiftAbovePreservesPartID() async throws {
        let talk = try Talk("""
        printf 'line %d\\n' {1..25} > notes.txt
        commit 'Add notes'
        awk 'NR==20{$0="line 20 edited"} {print}' notes.txt > notes.tmp && mv notes.tmp notes.txt
        """)
        let initial = await talk.ask("parts", ["path": talk.path(), "file": "notes.txt"]).ok.files[0].parts[0]
        let expectedID = try #require(initial.id.words)
        #expect(initial.old_start.whole == 17 && initial.new_start.whole == 17)

        // Uncommitted lines inserted above shift new_start while keeping part_id intact.
        try talk.run("""
        { printf 'top 1\\ntop 2\\ntop 3\\ntop 4\\n'; cat notes.txt; } > notes.tmp && mv notes.tmp notes.txt
        """)
        let uncommitted = await talk.ask("parts", ["path": talk.path(), "file": "notes.txt"]).ok.files[0].parts.items
        #expect(uncommitted.count == 2)
        #expect(uncommitted[1].old_start.whole == 17 && uncommitted[1].new_start.whole == 21)
        #expect(uncommitted[1].id.words == expectedID)

        // Committing the shifted header leaves only the edited hunk, with both offsets shifted by 4.
        try talk.run("""
        { printf 'top 1\\ntop 2\\ntop 3\\ntop 4\\n'; printf 'line %d\\n' {1..25}; } > notes.txt
        commit 'Insert header lines'
        awk 'NR==24{$0="line 20 edited"} {print}' notes.txt > notes.tmp && mv notes.tmp notes.txt
        """)
        let committed = await talk.ask("parts", ["path": talk.path(), "file": "notes.txt"]).ok.files[0].parts.items
        #expect(committed.count == 1)
        #expect(committed[0].old_start.whole == 21 && committed[0].new_start.whole == 21)
        #expect(committed[0].id.words == expectedID)
    }

    @Test("Stale hash, missing hash, unknown part, secret/git paths, and path normalization")
    func staleHashRejected() async throws {
        let talk = try Talk("""
        printf 'line %d\\n' {1..10} > notes.txt
        mkdir -p sub
        printf 'sub line\\n' > sub/item.txt
        printf '.env\\n' > .gitignore
        commit 'Add notes and gitignore'
        awk 'NR==5{$0="line 5 edited"} {print}' notes.txt > notes.tmp && mv notes.tmp notes.txt
        printf 'sub edited\\n' > sub/item.txt
        printf 'SECRET=value\\n' > .env
        """)
        let file = await talk.ask("parts", ["path": talk.path(), "file": "notes.txt"]).ok.files[0]
        let partID = try #require(file.parts[0].id.words)
        let staleHash = try #require(file.content_hash.words)

        try talk.run("printf 'extra line\\n' >> notes.txt")
        let afterEdit = try talk.run("cat notes.txt")

        let stale = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "notes.txt",
            "part_id": partID,
            "expected_hash": staleHash,
        ])
        #expect(!stale.error.isNull)
        #expect(try talk.run("cat notes.txt") == afterEdit)

        let missingHash = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "notes.txt",
            "part_id": partID,
        ])
        #expect(!missingHash.error.isNull)
        #expect(try talk.run("cat notes.txt") == afterEdit)

        let currentHash = try #require(await talk.ask("parts", ["path": talk.path(), "file": "notes.txt"]).ok.files[0].content_hash.words)
        let unknownPart = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "notes.txt",
            "part_id": "0000000000000000000000000000000000000000000000000000000000000000",
            "expected_hash": currentHash,
        ])
        #expect(!unknownPart.error.isNull)

        let outside = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "../outside.txt",
            "part_id": partID,
            "expected_hash": currentHash,
        ])
        #expect(outside.why.words == "outside")

        // Ignored secrets and .git files must never act as a hash oracle.
        let envData = try Data(contentsOf: talk.base.appendingPathComponent("repo/.env"))
        let envReal = Self.sha256Hex(envData)
        let envGuessWrong = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": ".env",
            "part_id": partID,
            "expected_hash": "wrong",
        ])
        let envGuessRight = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": ".env",
            "part_id": partID,
            "expected_hash": envReal,
        ])
        #expect(envGuessWrong.error.words == "This part is not in the file any more.")
        #expect(envGuessRight.error.words == envGuessWrong.error.words)

        for gitPath in [".git/config", ".GIT/config", "sub/.git/config"] {
            let reply = await talk.ask("undo_part", [
                "path": talk.path(),
                "file": gitPath,
                "part_id": partID,
                "expected_hash": "wrong",
            ])
            #expect(reply.why.words == "outside")
        }

        // Empty file is missing input, not outside the project.
        let emptyFile = await talk.ask("parts", ["path": talk.path(), "file": ""])
        #expect(!emptyFile.error.isNull && emptyFile.why.isNull)

        // Internal ./, duplicate slashes, and trailing slashes normalize to the tracked path.
        for variant in ["sub/./item.txt", "sub//item.txt", "sub/item.txt/"] {
            let found = await talk.ask("parts", ["path": talk.path(), "file": variant])
            #expect(found.error.isNull && found.ok.files.items.map(\.path.words) == ["sub/item.txt"])
        }
    }

    @Test("Concurrent undo_part calls serialize so only one wins and no update is lost")
    func concurrentUndoPartSerialized() async throws {
        let talk = try Talk("""
        printf 'line %d\\n' {1..25} > notes.txt
        commit 'Add notes'
        awk 'NR==2{$0="line 2 edited"} NR==20{$0="line 20 edited"} {print}' notes.txt > notes.tmp && mv notes.tmp notes.txt
        """)
        let notes = await talk.ask("parts", ["path": talk.path(), "file": "notes.txt"]).ok.files[0]
        let hash = try #require(notes.content_hash.words)
        let firstID = try #require(notes.parts[0].id.words)
        let secondID = try #require(notes.parts[1].id.words)

        let id1 = talk.newNumber()
        let id2 = talk.newNumber()
        await talk.send([
            "id": id1,
            "do": "undo_part",
            "path": talk.path(),
            "file": "notes.txt",
            "part_id": firstID,
            "expected_hash": hash,
        ])
        await talk.send([
            "id": id2,
            "do": "undo_part",
            "path": talk.path(),
            "file": "notes.txt",
            "part_id": secondID,
            "expected_hash": hash,
        ])
        await talk.engine.settle()

        let reply1 = try #require(talk.said(to: id1).last { $0.event.isNull })
        let reply2 = try #require(talk.said(to: id2).last { $0.event.isNull })
        let replies = [reply1, reply2]
        let winners = replies.filter { $0.error.isNull }
        let losers = replies.filter { !$0.error.isNull }
        #expect(winners.count == 1 && losers.count == 1)
        #expect(losers[0].error.words == "This section changed on disk. Reload changes before discarding it.")

        let winner = winners[0].ok
        let diskData = try Data(contentsOf: talk.base.appendingPathComponent("repo/notes.txt"))
        #expect(winner.content_hash.words == Self.sha256Hex(diskData))
        #expect(winner.parts.items.count == 1)

        let lines = String(decoding: diskData, as: UTF8.self).split(separator: "\n").map(String.init)
        let firstUndone = lines[1] == "line 2" && lines[19] == "line 20 edited"
        let secondUndone = lines[1] == "line 2 edited" && lines[19] == "line 20"
        #expect(firstUndone || secondUndone)
    }

    @Test("Two edits separated by five unchanged lines stay one server hunk")
    func splitStopHunkStaysOneServerHunk() async throws {
        let talk = try Talk("""
        printf 'line %d\\n' {1..15} > code.txt
        commit 'Add code'
        awk 'NR==2{$0="line 2 edited"} NR==8{$0="line 8 edited"} {print}' code.txt > code.tmp && mv code.tmp code.txt
        """)
        let file = await talk.ask("parts", ["path": talk.path(), "file": "code.txt"]).ok.files[0]
        #expect(file.parts.items.count == 1)
        let part = file.parts[0]
        #expect(part.old_start.whole == 1 && part.old_count.whole == 11)

        let undone = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "code.txt",
            "part_id": part.id.words!,
            "expected_hash": file.content_hash.words!,
        ])
        #expect(undone.error.isNull && undone.ok.parts.items.isEmpty)
        let lines = try talk.run("cat code.txt").split(separator: "\n").map(String.init)
        #expect(lines[1] == "line 2" && lines[7] == "line 8")
    }

    @Test("Duplicate hunks, untracked files, deleted files, and non-git folders")
    func extraCases() async throws {
        let talk = try Talk("""
        printf 'dup\\n' > dup.txt
        printf 'pad %d\\n' {1..14} >> dup.txt
        printf 'dup\\n' >> dup.txt
        printf 'end\\n' >> dup.txt
        commit 'Add dup'
        awk 'NR==1{$0="DUP"} NR==16{$0="DUP"} {print}' dup.txt > dup.tmp && mv dup.tmp dup.txt
        printf 'first line\\nsecond line' > fresh.txt
        rm hello.txt
        mkdir -p ../plain
        """)
        let dupFile = await talk.ask("parts", ["path": talk.path(), "file": "dup.txt"]).ok.files[0]
        #expect(dupFile.parts.items.count == 2)
        let dupA = try #require(dupFile.parts[0].id.words), dupB = try #require(dupFile.parts[1].id.words)
        #expect(dupA != dupB)
        let undoDup = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "dup.txt",
            "part_id": dupB,
            "expected_hash": dupFile.content_hash.words!,
        ])
        #expect(undoDup.error.isNull && undoDup.ok.parts.items.map(\.id.words) == [dupA])
        let dupLines = try talk.run("cat dup.txt").split(separator: "\n").map(String.init)
        #expect(dupLines[0] == "DUP" && dupLines[15] == "dup")

        let fresh = await talk.ask("parts", ["path": talk.path(), "file": "fresh.txt"]).ok.files[0]
        #expect(fresh.status.words == "?" && fresh.parts.items.count == 1)
        let undoFresh = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "fresh.txt",
            "part_id": fresh.parts[0].id.words!,
            "expected_hash": fresh.content_hash.words!,
        ])
        #expect(undoFresh.error.isNull && undoFresh.ok.content_hash.isNull && undoFresh.ok.parts.items.isEmpty)
        #expect(try talk.run("test ! -e fresh.txt && echo gone") == "gone")

        let deleted = await talk.ask("parts", ["path": talk.path(), "file": "hello.txt"]).ok.files[0]
        #expect(deleted.status.words == "D" && deleted.content_hash.isNull && deleted.parts.items.count == 1)
        let wrongDeleted = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "hello.txt",
            "part_id": deleted.parts[0].id.words!,
            "expected_hash": "abc",
        ])
        #expect(!wrongDeleted.error.isNull)
        let missingDeletedHash = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "hello.txt",
            "part_id": deleted.parts[0].id.words!,
        ])
        #expect(!missingDeletedHash.error.isNull)
        let undoDeleted = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "hello.txt",
            "part_id": deleted.parts[0].id.words!,
            "expected_hash": NSNull(),
        ])
        #expect(undoDeleted.error.isNull && undoDeleted.ok.parts.items.isEmpty)
        #expect(try talk.run("cat hello.txt") == "hello")

        let nonGit = await talk.ask("parts", ["path": talk.path("plain")])
        #expect(nonGit.error.isNull && nonGit.ok.is_repo.isFalse && nonGit.ok.files.items.isEmpty)
    }

    @Test("Undoing the first of two identical hunks shifts the second hunk to occurrence 0")
    func undoFirstDuplicateHunkRenumbersSecond() async throws {
        let talk = try Talk("""
        printf 'dup\\n' > dup.txt
        printf 'pad %d\\n' {1..14} >> dup.txt
        printf 'dup\\n' >> dup.txt
        printf 'end\\n' >> dup.txt
        commit 'Add dup'
        awk 'NR==1{$0="DUP"} NR==16{$0="DUP"} {print}' dup.txt > dup.tmp && mv dup.tmp dup.txt
        """)
        let dupFile = await talk.ask("parts", ["path": talk.path(), "file": "dup.txt"]).ok.files[0]
        #expect(dupFile.parts.items.count == 2)
        let dupA = try #require(dupFile.parts[0].id.words)
        let dupB = try #require(dupFile.parts[1].id.words)
        #expect(dupA != dupB)

        let undoFirst = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "dup.txt",
            "part_id": dupA,
            "expected_hash": dupFile.content_hash.words!,
        ])
        #expect(undoFirst.error.isNull)
        // Per checked.md section 5, part_id hashes occurrence_index, so the remaining duplicate becomes occurrence 0.
        #expect(undoFirst.ok.parts.items.map(\.id.words) == [dupA])
        let lines = try talk.run("cat dup.txt").split(separator: "\n").map(String.init)
        #expect(lines[0] == "dup" && lines[15] == "DUP")
    }

    @Test("git rm --cached is omitted and staged git rm restores disk and index cleanly")
    func gitRmCachedAndStagedRm() async throws {
        let talk = try Talk("""
        printf 'item %d\\n' {1..5} > orig.txt
        commit 'Add orig'
        git rm --cached -q hello.txt
        git mv orig.txt moved.txt
        printf 'new orig content\\n' > orig.txt
        """)
        let listed = await talk.ask("parts", ["path": talk.path()]).ok.files.items
        #expect(!listed.contains { $0.path.words == "hello.txt" })
        #expect(listed.contains { $0.path.words == "orig.txt" && $0.status.words == "?" })
        #expect(try talk.run("cat hello.txt") == "hello")

        let undoCachedRm = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "hello.txt",
            "part_id": "0000000000000000000000000000000000000000000000000000000000000000",
            "expected_hash": Self.sha256Hex(Data("hello\n".utf8)),
        ])
        #expect(!undoCachedRm.error.isNull)
        #expect(try talk.run("cat hello.txt") == "hello")

        try talk.run("git add hello.txt && git rm -q hello.txt")
        let stagedDelete = await talk.ask("parts", ["path": talk.path(), "file": "hello.txt"]).ok.files[0]
        #expect(stagedDelete.status.words == "D" && stagedDelete.content_hash.isNull && stagedDelete.parts.items.count == 1)
        let undone = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "hello.txt",
            "part_id": stagedDelete.parts[0].id.words!,
            "expected_hash": NSNull(),
        ])
        #expect(undone.error.isNull && undone.ok.parts.items.isEmpty)
        #expect(try talk.run("cat hello.txt") == "hello")
        #expect(try talk.run("git show :hello.txt") == "hello")
        #expect(!(await talk.ask("parts", ["path": talk.path()]).ok.files.items.contains { $0.path.words == "hello.txt" }))
    }

    @Test("Staged and renamed hunks keep disk and index consistent, and conflicting staged edits refuse")
    func stagedAndRenamed() async throws {
        let talk = try Talk("""
        printf 'item %d\\n' {1..20} > orig.txt
        printf 'line %d\\n' {1..25} > multi.txt
        commit 'Add orig and multi'
        awk 'NR==2{$0="TWO"} {print}' numbers.txt > numbers.tmp && mv numbers.tmp numbers.txt
        git add numbers.txt
        awk 'NR==2{$0="line 2 staged"} NR==20{$0="line 20 staged"} {print}' multi.txt > multi.tmp && mv multi.tmp multi.txt
        git add multi.txt
        printf 'brand new\\n' > added.txt
        git add added.txt
        git mv orig.txt moved.txt
        awk 'NR==18{$0="item 18 edited"} {print}' moved.txt > moved.tmp && mv moved.tmp moved.txt
        """)
        let staged = await talk.ask("parts", ["path": talk.path(), "file": "numbers.txt"]).ok.files[0]
        #expect(staged.status.words == "M" && staged.parts.items.count == 1)
        let undoStaged = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "numbers.txt",
            "part_id": staged.parts[0].id.words!,
            "expected_hash": staged.content_hash.words!,
        ])
        #expect(undoStaged.error.isNull && undoStaged.ok.parts.items.isEmpty)
        #expect(try talk.run("sed -n '2p' numbers.txt") == "two")
        #expect(try talk.run("git show :numbers.txt | sed -n '2p'") == "two")

        let multi = await talk.ask("parts", ["path": talk.path(), "file": "multi.txt"]).ok.files[0]
        #expect(multi.parts.items.count == 2)
        let undoMulti = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "multi.txt",
            "part_id": multi.parts[0].id.words!,
            "expected_hash": multi.content_hash.words!,
        ])
        #expect(undoMulti.error.isNull && undoMulti.ok.parts.items.count == 1)
        #expect(try talk.run("sed -n '2p' multi.txt") == "line 2")
        #expect(try talk.run("git show :multi.txt | sed -n '2p'") == "line 2")
        #expect(try talk.run("sed -n '20p' multi.txt") == "line 20 staged")
        #expect(try talk.run("git show :multi.txt | sed -n '20p'") == "line 20 staged")

        let added = await talk.ask("parts", ["path": talk.path(), "file": "added.txt"]).ok.files[0]
        #expect(added.status.words == "A" && added.parts.items.count == 1)
        let undoAdded = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "added.txt",
            "part_id": added.parts[0].id.words!,
            "expected_hash": added.content_hash.words!,
        ])
        #expect(undoAdded.error.isNull && undoAdded.ok.content_hash.isNull && undoAdded.ok.parts.items.isEmpty)
        #expect(try talk.run("test ! -e added.txt && git ls-files added.txt") == "")

        let renamed = await talk.ask("parts", ["path": talk.path(), "file": "moved.txt"]).ok.files[0]
        #expect(renamed.status.words == "R" && renamed.old_path.words == "orig.txt" && renamed.parts.items.count == 1)
        let undoRenamed = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "moved.txt",
            "part_id": renamed.parts[0].id.words!,
            "expected_hash": renamed.content_hash.words!,
        ])
        #expect(undoRenamed.error.isNull && undoRenamed.ok.parts.items.isEmpty)
        #expect(try talk.run("test ! -e orig.txt && sed -n '18p' moved.txt") == "item 18")
        #expect(try talk.run("git diff --cached --name-status | grep moved.txt | cut -f1") == "R100")

        // Different staged and unstaged edits on the same hunk are refused without changing disk or index.
        try talk.run("""
        awk 'NR==2{$0="TWO"} {print}' numbers.txt > numbers.tmp && mv numbers.tmp numbers.txt
        git add numbers.txt
        awk 'NR==2{$0="TWO_FINAL"} {print}' numbers.txt > numbers.tmp && mv numbers.tmp numbers.txt
        """)
        let diverged = await talk.ask("parts", ["path": talk.path(), "file": "numbers.txt"]).ok.files[0]
        let refused = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "numbers.txt",
            "part_id": diverged.parts[0].id.words!,
            "expected_hash": diverged.content_hash.words!,
        ])
        #expect(!refused.error.isNull)
        #expect(try talk.run("sed -n '2p' numbers.txt") == "TWO_FINAL")
        #expect(try talk.run("git show :numbers.txt | sed -n '2p'") == "TWO")
    }

    @Test("Typechange collapses to one entry, tags symlink hash, and refuses partial undo")
    func typechangeSingleEntryAndRejectsPartialUndo() async throws {
        let talk = try Talk("""
        printf 'hello\\n' > foo
        printf 'before\\n' > same.txt
        commit 'Add foo and same'
        rm foo
        ln -s target foo
        """)
        let files = await talk.ask("parts", ["path": talk.path()]).ok.files.items
        let fooEntries = files.filter { $0.path.words == "foo" }
        #expect(fooEntries.count == 1)
        let foo = fooEntries[0]
        #expect(foo.status.words == "T")
        #expect(foo.parts.items.count == 2)
        let symlinkHash = try #require(foo.content_hash.words)
        let targetRawHash = Self.sha256Hex(Data("target".utf8))
        #expect(symlinkHash == "symlink:\(targetRawHash)")
        #expect(symlinkHash != targetRawHash)

        for part in foo.parts.items {
            let reply = await talk.ask("undo_part", [
                "path": talk.path(),
                "file": "foo",
                "part_id": part.id.words!,
                "expected_hash": symlinkHash,
            ])
            #expect(reply.error.words == "This file changed type. Restore the file as a whole instead of taking back one part.")
        }
        #expect(try talk.run("readlink foo") == "target")

        // The untagged regular-file hash of "target" must not match a symlink pointing to "target".
        let fooDeletePart = try #require(foo.parts.items.first)
        let untaggedGuess = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "foo",
            "part_id": fooDeletePart.id.words!,
            "expected_hash": targetRawHash,
        ])
        #expect(untaggedGuess.error.words == "This section changed on disk. Reload changes before discarding it.")
        #expect(try talk.run("readlink foo") == "target")

        // A modified regular file holding "target" keeps the raw SHA-256 hash.
        try talk.run("printf 'target' > same.txt")
        let reg = await talk.ask("parts", ["path": talk.path(), "file": "same.txt"]).ok.files[0]
        #expect(reg.content_hash.words == targetRawHash)
    }

    @Test("Deleted file replaced by directory or FIFO rejects expected_hash null")
    func hashRejectsDirectoryAndFIFO() async throws {
        let talk = try Talk("""
        rm hello.txt
        """)
        let deleted = await talk.ask("parts", ["path": talk.path(), "file": "hello.txt"]).ok.files[0]
        #expect(deleted.content_hash.isNull)
        let partID = try #require(deleted.parts[0].id.words)

        try talk.run("mkdir hello.txt")
        let dirHash = await talk.ask("parts", ["path": talk.path(), "file": "hello.txt"]).ok.files[0].content_hash.words
        #expect(dirHash == "dir")
        let dirReply = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "hello.txt",
            "part_id": partID,
            "expected_hash": NSNull(),
        ])
        #expect(dirReply.error.words == "This section changed on disk. Reload changes before discarding it.")

        try talk.run("rmdir hello.txt && mkfifo hello.txt")
        let fifoHash = await talk.ask("parts", ["path": talk.path(), "file": "hello.txt"]).ok.files[0].content_hash.words
        #expect(fifoHash?.hasPrefix("special:") == true)
        let fifoReply = await talk.ask("undo_part", [
            "path": talk.path(),
            "file": "hello.txt",
            "part_id": partID,
            "expected_hash": NSNull(),
        ])
        #expect(fifoReply.error.words == "This section changed on disk. Reload changes before discarding it.")
    }
}
