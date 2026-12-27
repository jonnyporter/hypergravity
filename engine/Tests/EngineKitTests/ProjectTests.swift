import Foundation
import Testing
@testable import EngineKit

@Suite("The picture of a project", .serialized)
struct ProjectTests {
    @Test("Every piece on its way to main, the lost ones first")
    func picture() async throws {
        let talk = try Talk("""
        copy codex/limits; copy hyg/0cac89; copy done; copy gone; copy other
        (cd ../codex/limits; sed -i '' 's/^two$/TWO/' numbers.txt; commit 'feat: rate limits'; print more >> hello.txt)
        (cd ../hyg/0cac89; sed -i '' 's/^two$/zwei/' numbers.txt; print n > new.txt)
        (cd ../done; print d > done.txt; commit 'Done'; tick; git -C ../repo merge -q --no-ff --no-edit done)
        (cd ../gone; print -l keep this line please > gone.txt; commit 'Gone')
        print direct > direct.txt; commit 'fix: straight to main'
        git merge -q --no-ff --no-commit gone; print -l keep line please > gone.txt; commit "Merge branch 'gone'"
        print later >> hello.txt; git stash -q
        """)
        let objects = try talk.run("git count-objects; git for-each-ref; git status --porcelain")
        let answer = await talk.ask("project", ["path": talk.path("codex/limits")])
        let picture = answer.ok, pieces = picture.pieces.items
        #expect(answer.error.isNull && picture.root.words == realPath(talk.path("codex/limits")) && picture.target.words == "main")
        #expect(pieces.map(\.stage.words) == ["lost", "committed", "working", "working", "landed", "landed", "landed"])
        #expect(pieces.map(\.title.words) == ["Gone", "Rate limits", nil, nil, "Straight to main", "Done", "Start"], "\(pieces.map(\.title.words))")
        #expect(pieces.map(\.kind.words) == ["folder", "folder", "folder", "stash", "direct", "folder", "direct"])
        let (gone, limits, open, stash) = (pieces[0], pieces[1], pieces[2], pieces[3])
        #expect(gone.lost_lines.whole == 1 && gone.lost_files.whole == 1 && gone.folder.words == realPath(talk.path("gone")))
        #expect(limits.commits.whole == 1 && limits.open_files.whole == 1 && limits.agent.words == "codex" && limits.branch.words == "codex/limits")
        #expect(limits.clash.piece.words == open.id.words && open.clash.piece.words == limits.id.words && open.clash.files.items.map(\.words) == ["numbers.txt"])
        #expect(open.open_files.whole == 2 && open.branch.words == "hyg/0cac89" && open.commits.whole == 0)
        #expect(stash.branch.words == "main" && stash.folder.isNull)
        #expect(picture.last_merge.title.words == "Merge branch 'gone'" && picture.is_complete.isTrue && picture.more_landed.whole == 0)
        #expect(picture.landed_this_week.whole == 3)
        // It only reads.
        #expect(try talk.run("git count-objects; git for-each-ref; git status --porcelain") == objects)

        // Each of them in full.
        let lost = await talk.ask("piece", ["path": talk.path(), "piece": gone.id.words!]).ok
        #expect(lost.state.words == "lost" && lost.lost.items.count == 1 && lost.landed_by.title.words == "Merge branch 'gone'")
        let place = lost.lost[0]
        #expect(place.path.words == "gone.txt" && place.lines.items.map(\.words) == ["this"] && place.line.whole == 2 && place.is_back.isFalse)
        #expect(place.lost_in.title.words == "Merge branch 'gone'")
        let work = await talk.ask("piece", ["path": talk.path(), "piece": limits.id.words!]).ok
        #expect(work.commits.items.map(\.title.words) == ["feat: rate limits"] && work.commits[0].added.whole == 1 && work.open_files.whole == 1)
        #expect(work.clash.items.isEmpty && work.files.whole == 2 && work.added.whole == 2 && work.removed.whole == 1 && work.behind.whole == 5)
        for piece in pieces {
            let full = await talk.ask("piece", ["path": talk.path(), "piece": piece.id.words!])
            #expect(full.error.isNull && full.ok.id.words == piece.id.words, "\(full)")
        }
    }

    @Test("A deleted line that is back, and what is not there")
    func odd() async throws {
        let talk = try Talk("""
        copy a; (cd ../a; sed -i '' '/^four$/d' numbers.txt; commit 'Without four')
        git merge -q --no-ff --no-commit a; print -l one two three four five six seven > numbers.txt; print x > x.txt; commit "Merge branch 'a'"
        """)
        let piece = await talk.ask("project", ["path": talk.path()]).ok.pieces[0]
        let place = await talk.ask("piece", ["path": talk.path(), "piece": piece.id.words ?? ""]).ok.lost[0]
        #expect(piece.stage.words == "lost" && place.is_back.isTrue && place.lines.items.map(\.words) == ["four"] && place.line.whole == 4)
        #expect(await talk.ask("piece", ["path": talk.path(), "piece": "branch:nowhere"]).error.isNull == false)
        #expect(await talk.ask("piece", ["path": talk.path()]).error.words == "This question needs a piece of work.")
        #expect(await talk.ask("project", ["path": talk.path("store")]).error.isNull == false)
    }

    @Test("Saved states: make, list, look and go back, also with one file, and back again")
    func savedStates() async throws {
        let talk = try Talk("print first >> hello.txt")
        let state = await talk.ask("save", ["path": talk.path(), "label": "Before the rewrite"]).ok
        #expect(state.title.words == "Before the rewrite" && state.kind.words == "by_hand" && state.files.whole == 1 && state.branch.words == "main")
        #expect(await talk.ask("facts", ["path": talk.path()]).ok.tree.words == state.tree.words)
        try talk.run("print second >> hello.txt; rm numbers.txt; print new > new.txt; commit 'Another one'")
        let question: [String: Any] = ["path": talk.path(), "state": state.id.words!]
        let look = await talk.ask("look_back", question).ok
        #expect(look.changes.items.map(\.path.words) == ["hello.txt", "new.txt", "numbers.txt"])
        #expect(look.changes.items.map(\.kind.words) == ["changed", "removed", "created"] && look.branch_moved.isTrue)
        let one = await talk.ask("go_back", question.merging(["files": ["hello.txt"]]) { $1 }).ok
        #expect(one.files.items.map(\.words) == ["hello.txt"] && one.before.kind.words == "before")
        #expect(try talk.run("cat hello.txt; ls") == "hello\nfirst\nhello.txt\nnew.txt")
        #expect(await talk.ask("go_back", question).ok.moved_aside.items.map(\.words) == ["new.txt"])
        #expect(try talk.run("ls") == "hello.txt\nnumbers.txt")
        // Going back can be undone in the same way.
        _ = await talk.ask("go_back", ["path": talk.path(), "state": one.before.id.words!])
        #expect(try talk.run("cat hello.txt; ls") == "hello\nfirst\nsecond\nhello.txt\nnew.txt")
        let states = await talk.ask("saved", ["path": talk.path()]).ok.states.items
        #expect(states.count == 4 && states.last?.id.words == state.id.words)
        #expect(await talk.ask("look_back", ["path": talk.path(), "state": "nothing"]).why.words == "no_state")
    }
}

extension ProjectTests {
    @Test("A copy still names the lines lost after a fast-forward without a supplied start")
    func fastForwardLoss() async throws {
        let talk = try Talk("""
        copy piece
        (cd ../piece; print important > new.txt; commit Work)
        git merge -q --ff-only piece
        git revert --no-edit HEAD
        """)
        let detail = await talk.ask("piece", ["path": talk.path(), "piece": "worktree:\(talk.path("piece"))", "target": "main"]).ok
        #expect(detail.state.words == "lost")
        #expect(detail.lost.items.flatMap { $0.lines.items }.map(\.words) == ["important"])
    }
}
