import Foundation
import Testing
@testable import Shared

struct ProjectModelTests {
    @Test func workPieceDecodesAllFourteenFields() throws {
        let piece = try Made.decode(WorkPiece.self, [
            "id": "worktree:/Users/sam/harbor-api-wt",
            "state": "lost",
            "branch": "rate-limits",
            "folder": "/Users/sam/harbor-api-wt",
            "commits": [["commit": "abc1234", "title": "Add limiter", "author": "Sam", "at": "2026-12-25T10:00:00Z", "added": 12, "removed": 3]],
            "lost": [["path": "router.py", "line": 42, "lines": ["limit = 10"], "more_lines": 2, "is_back": false]],
            "landed_by": ["commit": "def5678", "title": "Merge rate limits", "author": "Sam", "at": "2026-12-25T11:00:00Z"],
            "clash": ["router.py", "tests/test_router.py"],
            "files": 4,
            "added": 48,
            "removed": 7,
            "open_files": 1,
            "behind": 2,
            "is_complete": false,
        ])
        #expect(piece.id == "worktree:/Users/sam/harbor-api-wt")
        #expect(piece.state == .lost)
        #expect(piece.branch == "rate-limits")
        #expect(piece.folder == "/Users/sam/harbor-api-wt")
        #expect(piece.commits.count == 1)
        #expect(piece.lost.count == 1)
        #expect(piece.landedBy?.id == "def5678")
        #expect(piece.clash == ["router.py", "tests/test_router.py"])
        #expect(piece.files == 4)
        #expect(piece.added == 48)
        #expect(piece.removed == 7)
        #expect(piece.openFiles == 1)
        #expect(piece.behind == 2)
        #expect(piece.isComplete == false)
    }

    @Test func workPiecePreservesNilVsEmptyClashAndHandlesOlderHelpers() throws {
        let older = try Made.decode(WorkPiece.self, [
            "commits": [["commit": "abc", "title": "Initial"]],
            "lost": [],
        ])
        #expect(older.id == "")
        #expect(older.state == .nothing)
        #expect(older.clash == nil)
        #expect(older.isComplete == true)
        #expect(older.commits.count == 1)

        let emptyClash = try Made.decode(WorkPiece.self, [
            "id": "p1",
            "state": "future_state",
            "clash": [],
        ])
        #expect(emptyClash.state == .nothing)
        #expect(emptyClash.clash == [])

        let nullClash = try Made.decode(WorkPiece.self, [
            "id": "p2",
            "clash": NSNull(),
        ])
        #expect(nullClash.clash == nil)

        let partialClash = try Made.decode(WorkPiece.self, [
            "id": "p3",
            "clash": ["router.py", 42],
        ])
        #expect(partialClash.clash == ["router.py"])

        let badClash = try Made.decode(WorkPiece.self, [
            "id": "p4",
            "clash": "router.py",
        ])
        #expect(badClash.clash == nil)

        let allMalformedObjects = try Made.decode(WorkPiece.self, [
            "id": "p5",
            "clash": [["path": "router.py"]],
        ])
        #expect(allMalformedObjects.clash == nil)

        let allMalformedNumbers = try Made.decode(WorkPiece.self, [
            "id": "p6",
            "clash": [42],
        ])
        #expect(allMalformedNumbers.clash == nil)
    }

    @Test func projectModelsDefaultOptionalFieldsForOlderHelpers() throws {
        let row = try Made.decode(ProjectRow.self, ["path": "/Users/sam/Developer/harbor-api"])
        #expect(row.name == "harbor-api")
        #expect(row.needsYou == 0)
        #expect(row.ready == 0)
        #expect(row.working == 0)
        #expect(row.done == 0)

        let piece = try Made.decode(ProjectPiece.self, [
            "id": "branch:feat",
            "kind": "branch",
            "title": "Rate limits",
            "note": "2 commits",
            "stage": "committed",
            "lies_around": false,
            "clash": ["piece": "branch:other", "title": "Router cleanup", "files": ["router.py"]],
        ])
        #expect(piece.mainClash.isEmpty)
        #expect(piece.clash?.files == ["router.py"])
        #expect(piece.isComplete)

        let newPiece = try Made.decode(ProjectPiece.self, [
            "id": "branch:new",
            "stage": "mystery",
            "main_clash": ["router.py", 99],
        ])
        #expect(newPiece.stage == .unclear)
        #expect(newPiece.mainClash == ["router.py"])

        let program = try Made.decode(ProjectProgram.self, [
            "pid": 4201,
            "started_at": "2026-12-25T10:00:00Z",
            "name": "vite",
            "command": "npm run dev",
            "folder": "/Users/sam/harbor-api",
            "project": "/Users/sam/harbor-api",
            "ports": [5173],
            "memory": 5_368_709_120,
            "runs_away": true,
            "note": "4 cores, 5 GB memory",
        ])
        #expect(program.id == "4201:2026-12-25T10:00:00Z")
        #expect(program.memory == 5_368_709_120)
        #expect(program.runsAway)

        let picture = try Made.decode(ProjectPicture.self, [
            "path": "/Users/sam/Developer/harbor-api",
            "name": "harbor-api",
            "has_git": true,
            "target": "main",
            "headline": "Everything is in main",
        ])
        #expect(picture.runningProblem == nil)
        #expect(picture.allowedSince.isEmpty)
        let dated = try Made.decode(ProjectPicture.self, [
            "path": "/work", "name": "work", "headline": "Ready",
            "running_problem": "Scan failed",
            "always_allowed": ["ls", "pwd"], "allowed_since": ["ls": 1234.5],
        ])
        #expect(dated.runningProblem == "Scan failed")
        #expect(dated.allowedSince["ls"] == 1234.5)
        #expect(dated.allowedSince["pwd"] == nil)
        #expect(picture.webPages.isEmpty)
        #expect(picture.pieces.isEmpty)
        #expect(picture.programs.isEmpty)
        #expect(picture.checks.isEmpty)
        #expect(picture.checksByItself)
        #expect(picture.landsBy == .merge)
        #expect(picture.isComplete)

        let stopped = try Made.decode(StoppedProgram.self, ["has_ended": false, "line": "vite didn’t stop."])
        #expect(!stopped.hasEnded)
        #expect(stopped.line == "vite didn’t stop.")
    }

    @Test func reportOmitsUnrecognizedText() throws {
        let report = try Made.decode(SupportReport.self, [
            "helper": [2], "python": [3], "macos": [26], "utc": 10,
            "memory": [], "errors": [["kind": "http", "utc": 8, "detail": "private"]],
            "programs": [], "project": "private",
        ])
        let text = try String(decoding: report.preview(), as: UTF8.self)
        #expect(!text.contains("private"))
        #expect(text.contains("http"))
    }

    @Test func reportKeepsOnlyCheckCodes() throws {
        let report = try Made.decode(SupportReport.self, [
            "helper": [2], "python": [3], "macos": [26], "utc": 10,
            "memory": [], "errors": [], "programs": [],
            "checks": [["part": "agents", "result": "sign_in", "text": "private"]],
        ])
        let text = String(decoding: try report.preview(), as: UTF8.self)
        #expect(text.contains("sign_in"))
        #expect(!text.contains("private"))
    }

    @Test func projectSavedViewRoundTrip() throws {
        let snapshot = try Made.decode(ProjectMergeSnapshot.self, [
            "path": "/a", "saved_views": [["scope": "review", "query": "fix"]],
        ])
        let saved = try #require(snapshot.savedViews?.first)
        #expect(saved.request == .review)
        let data = try JSONEncoder().encode(saved.change(removing: true))
        #expect(try JSONDecoder().decode([String: SavedView].self, from: data) == ["forget_view": saved])
        let old = try Made.decode(ProjectMergeSnapshot.self, ["path": "/b"])
        #expect(old.savedViews == nil)
    }

    @Test func projectChangeEncodesOnlyTheChangedField() throws {
        let data = try JSONEncoder().encode(ProjectChange(landsBy: .pullRequest))
        let object = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        #expect(object?.count == 1)
        #expect(object?["lands_by"] as? String == "pull_request")

        let revoke = try JSONEncoder().encode(ProjectChange(noLongerAllowed: ["npm test"]))
        let revokeObject = try JSONSerialization.jsonObject(with: revoke) as? [String: Any]
        #expect(revokeObject?.count == 1)
        #expect(revokeObject?["no_longer_allowed"] as? [String] == ["npm test"])
    }

    @Test func checkpointModelsDecodeContractPayloads() throws {
        let checkpoint = try Made.decode(ProjectCheckpoint.self, [
            "id": "8F2A",
            "title": "Before refactor",
            "kind": "by_hand",
            "at": "2026-12-25T13:15:00Z",
            "branch": "main",
            "tree": "a1b2c3",
            "files": 4,
        ])
        #expect(checkpoint.kind == .byHand)
        #expect(checkpoint.files == 4)

        let preview = try Made.decode(ProjectCheckpointPreview.self, [
            "changes": [["path": "router.py", "kind": "changed"], ["path": "draft.txt", "kind": "removed"]],
            "branch_moved": true,
        ])
        #expect(preview.branchMoved)
        #expect(preview.changes.map(\.kind) == [.changed, .removed])

        let restore = try Made.decode(ProjectCheckpointRestore.self, [
            "files": ["router.py"],
            "moved_aside": ["draft.txt"],
            "moved_to": "/tmp/Quarantine/1",
            "before": ["id": "9C1D", "title": "Before restore", "kind": "before", "files": 1],
        ])
        #expect(restore.movedAside == ["draft.txt"])
        #expect(restore.before?.id == "9C1D")
        #expect(restore.before?.kind == .before)
    }

    @Test func projectURLRoundTripsSpecialCharactersAndRejectsInvalidInput() {
        let paths = [
            "/Users/sam/Developer/harbor-api",
            "/Users/sam/My Projects/c++ & notes #1?v=2",
            "/Users/sam/Projekte/übersicht",
        ]
        for path in paths {
            let url = ProjectURL.url(for: path)
            #expect(url != nil)
            #expect(url.flatMap(ProjectURL.path(from:)) == path)
        }
        #expect(ProjectURL.path(from: URL(string: "HYPERGRAVITY://PROJECT?path=%2FUsers%2Fsam%2Fapp")!) == "/Users/sam/app")
        #expect(ProjectURL.url(for: "relative/path") == nil)
        #expect(ProjectURL.url(for: "") == nil)
        #expect(ProjectURL.url(for: "/Users/sam/\nrepo") == nil)

        let rejected = [
            "https://example.com/project?path=/Users/sam/app",
            "hypergravity://pair?path=/Users/sam/app",
            "hypergravity://project/extra?path=/Users/sam/app",
            "hypergravity://project?path=/Users/sam/a&path=/Users/sam/b",
            "hypergravity://project?path=relative",
            "hypergravity://project?path=/Users/sam/app#frag",
            "hypergravity://user@project?path=/Users/sam/app",
            "hypergravity://project",
        ]
        for raw in rejected {
            #expect(ProjectURL.path(from: URL(string: raw)!) == nil)
        }
    }

    @Test func onlyAnExplicitMissingFolderIsMarked() throws {
        let json = #"[{"path":"/old"},{"path":"/moved","missing":true}]"#
        let rows = try JSONDecoder().decode([ProjectRow].self, from: Data(json.utf8))
        #expect(!rows[0].missing)
        #expect(rows[1].missing)
    }

    @Test func projectEntryRouteOpensSingleProjectDirectlyAndListOtherwise() {
        let one = [ProjectRow(path: "/Users/sam/harbor-api")]
        let two = [ProjectRow(path: "/Users/sam/harbor-api"), ProjectRow(path: "/Users/sam/fieldnotes")]
        #expect(ProjectEntryRoute([]) == .projects)
        #expect(ProjectEntryRoute(one) == .project("/Users/sam/harbor-api"))
        #expect(ProjectEntryRoute(two) == .projects)
    }

    @Test func projectPathEncodesOnceThroughURLComponentsAndRejectsSeparators() throws {
        func encoded(_ path: String) -> String? {
            var parts = URLComponents()
            parts.path = path
            return parts.percentEncodedPath
        }
        #expect(encoded(try ProjectPath.checkpointPreview(id: "a b")) == "/api/project/checkpoints/a%20b/preview")
        #expect(encoded(try ProjectPath.checkpointRestore(id: "a%b")) == "/api/project/checkpoints/a%25b/restore")
        #expect(encoded(try ProjectPath.cleanUpSession(id: "a?b#c")) == "/api/sessions/a%3Fb%23c/clean-up")
        #expect(encoded(try ProjectPath.checkpointPreview(id: "übersicht")) == "/api/project/checkpoints/%C3%BCbersicht/preview")

        for invalid in ["", ".", "..", "a/b", "a\\b"] {
            #expect(throws: APIError.self) {
                _ = try ProjectPath.segment(invalid)
            }
        }
    }

    @Test func copyProjectDraftsFormatCountsAndStayPlain() {
        #expect(Copy.Project.mergeReady(2) == "Merge 2 ready")
        #expect(Copy.Project.restoreSelected(1) == "Restore 1 file")
        #expect(Copy.Project.restoreSelected(3) == "Restore 3 files")
        #expect(Copy.Project.movedAside(1, "Quarantine") == "Moved 1 new file to Quarantine.")
        #expect(Copy.Project.movedAside(2, "Quarantine") == "Moved 2 new files to Quarantine.")
        #expect(Copy.Project.startGitTitle("harbor-api") == "Start Git in harbor-api?")
        #expect(Copy.Project.moreInMain(12, "main") == "12 older in main")
        #expect(Copy.Project.clashesWith("Router cleanup", "router.py") == "Clashes with Router cleanup: router.py")
        #expect(Copy.Project.landsByMerge("main") == "Merge into main")

        let all = [
            Copy.Project.name, Copy.Project.openProject, Copy.Project.newSession,
            Copy.Project.mergeReady(2), Copy.Project.merging,
            Copy.Project.startGit, Copy.Project.startingGit,
            Copy.Project.startGitTitle("harbor-api"), Copy.Project.startGitNote,
            Copy.Project.toCleanUp, Copy.Project.running, Copy.Project.checkpoints, Copy.Project.preferences,
            Copy.Project.filterPlaceholder, Copy.Project.moreInMain(4, "main"),
            Copy.Project.clashesWith("Rate limits", "router.py"),
            Copy.Project.removeCopy, Copy.Project.removing, Copy.Project.openInBrowser,
            Copy.Project.forceStop, Copy.Project.stopping, Copy.Project.openSession,
            Copy.Project.saveCheckpoint, Copy.Project.saving, Copy.Project.checkpointLabel, Copy.Project.noCheckpoints,
            Copy.Project.restoreTitle, Copy.Project.restoreButton,
            Copy.Project.restoreSelected(1), Copy.Project.restoreSelected(3),
            Copy.Project.branchMovedNote, Copy.Project.restoredNote,
            Copy.Project.movedAside(1, "Quarantine"), Copy.Project.movedAside(2, "Quarantine"),
            Copy.Project.landsByMerge("main"), Copy.Project.landsByPR,
            Copy.Project.alwaysAllowed, Copy.Project.removeAllowed, Copy.Project.updateMac,
        ]
        for text in all {
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("!"))
        }
    }
}

@MainActor
struct ProjectWorkTests {
    private static let root = "/Users/sam/Developer/harbor-api"

    @Test func anUnavailableCallTellsWhichAppToUpdate() {
        for (code, message) in [(404, "Not Found"), (404, ""), (405, "Method Not Allowed")] {
            let failure = APIError.serverError(statusCode: code, message: message)
            #expect(failure.statusCode == code)
            #expect(failure.isOlderHelperRoute)
            #expect(failure.localizedDescription == Copy.Transport.updateMac)
            #expect(failure.localizedDescription.contains("Update Hypergravity on your computer"))
        }
        for (code, message) in [(404, "Checkpoint not found."), (405, "This folder is read only."), (500, "Not Found")] {
            #expect(APIError.serverError(statusCode: code, message: message).localizedDescription == message)
        }
    }

    @Test func missingRouteIsDistinctFromMissingFolderOrCheckpoint() async {
        #expect(APIError.serverError(statusCode: 404, message: "Not Found").isMissingRoute)
        #expect(APIError.serverError(statusCode: 404, message: "").isMissingRoute)
        #expect(!APIError.serverError(statusCode: 404, message: "This folder wasn’t found.").isMissingRoute)
        #expect(!APIError.serverError(statusCode: 404, message: "Checkpoint not found.").isMissingRoute)
        #expect(!APIError.serverError(statusCode: 500, message: "Not Found").isMissingRoute)

        let oldHelper = FakeProjectHelper()
        await oldHelper.setProjectsError(APIError.serverError(statusCode: 404, message: "Not Found"))
        let listResult = try? await oldHelper.fetchProjectList()
        #expect(listResult == ProjectListResult(projects: [], isSupported: false))

        let currentHelper = FakeProjectHelper()
        await currentHelper.setPicture(ProjectPicture(path: Self.root, name: "harbor-api"))
        let currentList = try? await currentHelper.fetchProjectList()
        #expect(currentList == ProjectListResult(projects: [ProjectRow(path: Self.root, name: "harbor-api")], isSupported: true))

        let work = ProjectWork(path: Self.root, client: oldHelper)
        await oldHelper.setProjectError(APIError.serverError(statusCode: 404, message: "Not Found"))
        await work.load()
        #expect(!work.capabilities.projects)
        #expect(!work.isFolderMissing)
        #expect(work.problem == nil)

        let missingFolder = FakeProjectHelper()
        await missingFolder.setProjectError(APIError.serverError(statusCode: 404, message: "This folder wasn’t found."))
        let missingWork = ProjectWork(path: Self.root, client: missingFolder)
        await missingWork.load()
        #expect(missingWork.capabilities.projects)
        #expect(missingWork.isFolderMissing)
        #expect(missingWork.problem == "This folder wasn’t found.")
    }

    @Test func stepOneHelperDisablesCheckpointsAndInitGitWithoutFailingCorePage() async {
        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(path: Self.root, hasGit: true, target: "main", headline: "Everything is in main"))
        await helper.setCheckpointsError(APIError.serverError(statusCode: 404, message: "Not Found"))
        let work = ProjectWork(path: Self.root, client: helper)

        await work.load()
        #expect(work.picture?.target == "main")
        #expect(work.capabilities.projects)
        #expect(!work.capabilities.checkpoints)
        #expect(work.checkpoints.isEmpty)
        #expect(work.problem == nil)

        await helper.setPicture(ProjectPicture(path: Self.root, hasGit: false, headline: "No Git in this folder"))
        await helper.setInitGitError(APIError.serverError(statusCode: 404, message: "Not Found"))
        await work.load()
        #expect(work.mainButton(sessions: []) == .startGit)
        await work.startGit()
        #expect(!work.capabilities.initGit)
        #expect(work.problem == nil)
        #expect(work.mainButton(sessions: []) == nil)
    }

    @Test func cachedPictureSurvivesOfflineRefresh() async {
        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(path: Self.root, hasGit: true, target: "main", headline: "Everything is in main"))
        let work = ProjectWork(path: Self.root, client: helper)
        await work.load()
        #expect(work.connectionError == nil)

        await helper.setProjectError(APIError.networkError("offline"))
        await work.refresh()
        #expect(work.picture?.headline == "Everything is in main")
        #expect(work.connectionError != nil)
    }

    @Test func strictReadySelectionAndMainButtonPriority() async throws {
        let readyLand = try Made.session("s1", work: try Made.work("ready", "checked", "34 passed", [
            "next": ["do": "land", "title": "Merge into main"],
        ]), with: ["workspace_path": Self.root + "/"])
        let readyCopy = try Made.session("s2", work: try Made.work("ready", "checked", "10 passed", [
            "next": ["do": "land", "title": "Merge into main"],
        ]), with: ["workspace_path": "/tmp/copy-s2", "copy_of": Self.root])
        let readyAlsoLand = try Made.session("s3", work: try Made.work("ready", "unchecked", "1 file changed", [
            "next": ["do": "check", "title": "Run checks"],
            "also": [["do": "land", "title": "Merge into main"]],
        ]), with: ["workspace_path": Self.root])
        let needsYouLand = try Made.session("s4", work: try Made.work("needs_you", "clash", "Clash", [
            "next": ["do": "land", "title": "Merge into main"],
        ]), with: ["workspace_path": Self.root])
        let doneLand = try Made.session("s5", work: try Made.work("done", "in_main", "In main", [
            "next": ["do": "land", "title": "Merge into main"],
        ]), with: ["workspace_path": Self.root])
        let otherProject = try Made.session("s6", work: try Made.work("ready", "checked", "Passed", [
            "next": ["do": "land", "title": "Merge into main"],
        ]), with: ["workspace_path": "/Users/sam/Developer/fieldnotes"])
        let noWork = try Made.session("s7", work: nil, with: ["workspace_path": Self.root])

        let all = [readyLand, readyCopy, readyAlsoLand, needsYouLand, doneLand, otherProject, noWork]
        #expect(ProjectWork.readySessions(in: all, project: Self.root).map(\.id) == ["s1", "s2"])

        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(path: Self.root, hasGit: true, target: "main", headline: "2 ready"))
        let work = ProjectWork(path: Self.root, client: helper)
        await work.load()
        #expect(work.mainButton(sessions: all) == .merge(sessionIDs: ["s1", "s2"], branch: "main"))

        let queued = try JSONDecoder().decode(ProjectPicture.self, from: Data(
            #"{"path":"\#(Self.root)","has_git":true,"merge_queue":{"items":[],"eligible":[]}}"#.utf8
        ))
        await helper.setPicture(queued)
        await work.load()
        #expect(work.mainButton(sessions: all) == nil)

        await helper.setPicture(ProjectPicture(
            path: Self.root,
            hasGit: true,
            target: "main",
            headline: "1 with missing lines",
            pieces: [ProjectPiece(id: "branch:lost", title: "Billing", stage: .lost)]
        ))
        await work.load()
        #expect(work.mainButton(sessions: all) == .showMissingLines(pieceID: "branch:lost"))
    }

    @Test func asyncLandingTracksQueuedIDsUntilClearedAndReportsFailures() async throws {
        let s1 = try Made.session("s1", work: try Made.work("ready", "checked", "34 passed", [
            "next": ["do": "land", "title": "Merge into main"],
        ]), with: ["title": "Rate limits", "workspace_path": Self.root])
        let s2 = try Made.session("s2", work: try Made.work("ready", "checked", "12 passed", [
            "next": ["do": "land", "title": "Merge into main"],
        ]), with: ["title": "Billing webhook", "workspace_path": Self.root])
        let s3 = try Made.session("s3", work: try Made.work("ready", "checked", "4 passed", [
            "next": ["do": "land", "title": "Merge into main"],
        ]), with: ["title": "Stale session", "workspace_path": Self.root])

        let landingWork = try Made.work("working", "landing", "Merging", ["landing": ["step": "merge", "line": "Merging into main", "place": 1]])
        let clashWork = try Made.work("needs_you", "clash", "Main changed router.py")
        let doneWork = try Made.work("done", "in_main", "Merged into main")
        let refusedWork = try Made.work("needs_you", "checks_failed", "1 check failed")

        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(path: Self.root, hasGit: true, target: "main"))
        await helper.setCarryOutResult(sessionID: "s1", .success(landingWork))
        await helper.setCarryOutResult(sessionID: "s2", .success(landingWork))
        await helper.setCarryOutResult(sessionID: "s3", .failure(APIError.refused("Changed", refusedWork)))

        let work = ProjectWork(path: Self.root, client: helper)
        await work.load()
        await work.mergeReady(sessions: [s1, s2, s3])

        let sent = await helper.carryOutCalls
        #expect(sent.map(\.sessionID) == ["s1", "s2", "s3"])
        #expect(sent.map(\.why) == ["checked", "checked", "checked"])
        #expect(work.isMerging)
        #expect(work.landingSessionIDs == ["s1", "s2"])
        #expect(work.landingFailures == [.init(sessionID: "s3", title: "Stale session", line: "1 check failed")])

        let s1Done = try Made.session("s1", work: doneWork, with: ["title": "Rate limits", "workspace_path": Self.root])
        let s2StillLanding = try Made.session("s2", work: landingWork, with: ["title": "Billing webhook", "workspace_path": Self.root])
        #expect(work.observeSessions([s1Done, s2StillLanding]))
        #expect(work.isMerging)
        #expect(work.landingSessionIDs == ["s2"])

        let s2Clash = try Made.session("s2", work: clashWork, with: ["title": "Billing webhook", "workspace_path": Self.root])
        #expect(work.observeSessions([s1Done, s2Clash]))
        #expect(!work.isMerging)
        #expect(work.landingFailures.map(\.sessionID) == ["s3", "s2"])
        #expect(work.landingProblem == "Stale session: 1 check failed\nBilling webhook: Main changed router.py")

        // A session that disappears while landing must also clear so merging cannot stall.
        await helper.setCarryOutResult(sessionID: "s1", .success(landingWork))
        await work.mergeReady(sessions: [s1])
        #expect(work.isMerging)
        #expect(work.observeSessions([]))
        #expect(!work.isMerging)
    }

    @Test func checkpointSelectionDisablesEmptyRestoreAndScopesUndo() async {
        let target = ProjectCheckpoint(id: "cp-1", title: "Before refactor", kind: .byHand, files: 3)
        let before = ProjectCheckpoint(id: "cp-before", title: "Before restore", kind: .before, files: 2)
        let preview = ProjectCheckpointPreview(
            changes: [
                .init(path: "a.py", kind: .changed),
                .init(path: "b.py", kind: .changed),
            ],
            branchMoved: true
        )
        let restore = ProjectCheckpointRestore(
            files: ["a.py"],
            movedAside: ["draft.txt"],
            movedTo: "/tmp/Quarantine",
            before: before
        )

        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(path: Self.root, hasGit: true, target: "main"))
        await helper.setCheckpoints([target])
        await helper.setPreview(preview)
        await helper.setRestoreResult(restore)

        let work = ProjectWork(path: Self.root, client: helper)
        await work.load()
        await work.openCheckpoint(target)
        #expect(work.canRestoreCheckpoint)
        #expect(work.selectedCheckpointFiles == ["a.py", "b.py"])

        work.toggleCheckpointFile("a.py")
        work.toggleCheckpointFile("b.py")
        #expect(!work.canRestoreCheckpoint)
        await work.restoreSelectedCheckpoint()
        let callsWhenEmpty = await helper.restoreCalls
        #expect(callsWhenEmpty.isEmpty)

        work.toggleCheckpointFile("a.py")
        #expect(work.canRestoreCheckpoint)
        await work.restoreSelectedCheckpoint()
        #expect(work.checkpoints.first?.id == "cp-before")
        #expect(work.canUndoRestore)

        await work.undoLastRestore()
        let calls = await helper.restoreCalls
        #expect(calls.count == 2)
        #expect(calls[0] == .init(id: "cp-1", files: ["a.py"], isUndo: false))
        #expect(calls[1] == .init(id: "cp-before", files: ["a.py", "draft.txt"], isUndo: true))
        #expect(work.checkpointPhase == .undone)
    }

    @Test func checkpointRestoreSupportsFullRestoreAndKeepsCapabilitiesOnReal404() async {
        let target = ProjectCheckpoint(id: "cp-1", title: "Saved", kind: .byHand, files: 1)
        let preview = ProjectCheckpointPreview(changes: [.init(path: "a.py", kind: .changed)])
        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(path: Self.root, hasGit: true, target: "main"))
        await helper.setCheckpoints([target])
        await helper.setPreview(preview)
        await helper.setRestoreResult(ProjectCheckpointRestore(files: [], movedAside: ["new.txt"], before: ProjectCheckpoint(id: "cp-2", title: "Before", kind: .before)))

        let work = ProjectWork(path: Self.root, client: helper)
        await work.load()
        await work.openCheckpoint(target)
        await work.restoreSelectedCheckpoint()
        let firstCalls = await helper.restoreCalls
        #expect(firstCalls == [.init(id: "cp-1", files: nil, isUndo: false)])
        #expect(work.canUndoRestore)

        await work.undoLastRestore()
        let allCalls = await helper.restoreCalls
        #expect(allCalls.last == .init(id: "cp-2", files: ["new.txt"], isUndo: true))

        await helper.setPreviewError(APIError.serverError(statusCode: 404, message: "Checkpoint not found."))
        await work.openCheckpoint(target)
        #expect(work.capabilities.checkpoints)
        #expect(work.checkpointPhase == .failed("Checkpoint not found."))
    }

    @Test func projectActionsReuseHelperCallsAndRevertOnFailure() async {
        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(
            path: Self.root,
            hasGit: true,
            target: "main",
            checksByItself: true,
            landsBy: .merge,
            alwaysAllowed: ["npm test"]
        ))
        let work = ProjectWork(path: Self.root, client: helper)
        await work.load()

        await helper.setChecksByItselfError(APIError.serverError(statusCode: 500, message: "Failed"))
        await work.setChecksByItself(false)
        #expect(work.picture?.checksByItself == true)
        #expect(work.problem == "Failed")

        await helper.setChangeError(APIError.serverError(statusCode: 409, message: "Refused"))
        await work.setLandsBy(.pullRequest)
        #expect(work.picture?.landsBy == .merge)
        await work.removeAllowedCommand("npm test")
        #expect(work.picture?.alwaysAllowed == ["npm test"])

        let program = ProjectProgram(pid: 99, startedAt: "t1", name: "vite", ports: [5173])
        await helper.setStopResult(StoppedProgram(hasEnded: false, line: "vite didn’t stop."))
        await work.stopProgram(program, force: false)
        #expect(work.forceStopProgramIDs.contains(program.id))
        await helper.setStopResult(StoppedProgram(hasEnded: true, line: "vite stopped."))
        await work.stopProgram(program, force: true)
        #expect(!work.forceStopProgramIDs.contains(program.id))

        await work.loadPiece(id: "branch:main")
        let pieceCalls = await helper.pieceCalls
        #expect(pieceCalls == ["branch:main"])
        #expect(work.selectedPiece?.id == "branch:main")

        await work.removeCopy(sessionID: "s1")
        let cleanUpCalls = await helper.cleanUpCalls
        #expect(cleanUpCalls == ["s1"])
    }

    @Test func staleObserveSessionsWhileCarryOutIsSuspendedKeepsTracking() async throws {
        let s1 = try Made.session("s1", work: try Made.work("ready", "checked", "34 passed", [
            "next": ["do": "land", "title": "Merge into main"],
        ]), with: ["title": "Rate limits", "workspace_path": Self.root])
        let landingWork = try Made.work("working", "landing", "Merging", ["landing": ["step": "merge", "line": "Merging into main", "place": 1]])
        let clashWork = try Made.work("needs_you", "clash", "Main changed router.py")

        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(path: Self.root, hasGit: true, target: "main"))
        await helper.suspendNextCarryOut()

        let work = ProjectWork(path: Self.root, client: helper)
        await work.load()
        let mergeTask = Task { await work.mergeReady(sessions: [s1]) }
        await helper.waitUntilCarryOutStarted()

        // A stale pre-POST snapshot arriving while carryOut is suspended must not drop s1.
        #expect(!work.observeSessions([s1]))
        #expect(work.isMerging)
        #expect(work.landingSessionIDs == ["s1"])

        await helper.resumeCarryOut(with: .success(landingWork))
        await mergeTask.value
        #expect(work.isMerging)
        #expect(work.landingSessionIDs == ["s1"])

        let s1Clash = try Made.session("s1", work: clashWork, with: ["title": "Rate limits", "workspace_path": Self.root])
        #expect(work.observeSessions([s1Clash]))
        #expect(!work.isMerging)
        #expect(work.landingFailures == [.init(sessionID: "s1", title: "Rate limits", line: "Main changed router.py")])
    }

    @Test func checkpointGenerationGuardsPreventStalePreviewAndRestoreClobber() async {
        let cp1 = ProjectCheckpoint(id: "cp-1", title: "One", kind: .byHand, files: 1)
        let cp2 = ProjectCheckpoint(id: "cp-2", title: "Two", kind: .byHand, files: 1)
        let stalePreview = ProjectCheckpointPreview(changes: [.init(path: "old.py", kind: .changed)])
        let freshPreview = ProjectCheckpointPreview(changes: [.init(path: "new.py", kind: .changed)])
        let before = ProjectCheckpoint(id: "cp-before", title: "Before", kind: .before, files: 1)

        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(path: Self.root, hasGit: true, target: "main"))
        await helper.setCheckpoints([cp1, cp2])
        await helper.suspendNextPreview()

        let work = ProjectWork(path: Self.root, client: helper)
        await work.load()

        let firstOpen = Task { await work.openCheckpoint(cp1) }
        await helper.waitUntilPreviewStarted()

        work.closeCheckpoint()
        await helper.setPreview(freshPreview)
        await work.openCheckpoint(cp1)
        #expect(work.checkpointPhase == .ready(freshPreview))

        await helper.resumePreview(with: .success(stalePreview))
        await firstOpen.value
        #expect(work.checkpointPhase == .ready(freshPreview))

        await helper.suspendNextRestore()
        let restoreTask = Task { await work.restoreSelectedCheckpoint() }
        await helper.waitUntilRestoreStarted()

        await work.openCheckpoint(cp2)
        #expect(work.activeCheckpoint?.id == "cp-1")
        #expect(work.checkpointPhase == .restoring)

        work.closeCheckpoint()
        await helper.resumeRestore(with: .success(ProjectCheckpointRestore(files: ["new.py"], before: before)))
        await restoreTask.value
        #expect(work.activeCheckpoint == nil)
        #expect(work.checkpointPhase == .idle)
        #expect(work.lastRestore == nil)
        #expect(work.checkpoints.first?.id == "cp-before")
    }

    @Test func toggleCheckpointFileIgnoresPathsOutsidePreview() async {
        let cp1 = ProjectCheckpoint(id: "cp-1", title: "One", kind: .byHand, files: 1)
        let preview = ProjectCheckpointPreview(changes: [.init(path: "a.py", kind: .changed)])
        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(path: Self.root, hasGit: true, target: "main"))
        await helper.setPreview(preview)

        let work = ProjectWork(path: Self.root, client: helper)
        await work.load()
        await work.openCheckpoint(cp1)
        work.toggleCheckpointFile("other.py")
        work.toggleCheckpointFile("a.py")
        #expect(work.selectedCheckpointFiles.isEmpty)
        #expect(!work.canRestoreCheckpoint)
        await work.restoreSelectedCheckpoint()
        let calls = await helper.restoreCalls
        #expect(calls.isEmpty)
    }

    @Test func staleRefreshCancellationAndConcurrentCommandRemovalStayConsistent() async {
        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(
            path: Self.root,
            hasGit: true,
            target: "main",
            checksByItself: true,
            landsBy: .merge,
            alwaysAllowed: ["cmdA", "cmdB"]
        ))
        let work = ProjectWork(path: Self.root, client: helper)
        await work.load()

        // Stale refresh must not overwrite a completed mutation.
        await helper.suspendNextProjectFetch()
        let staleRefresh = Task { await work.refresh() }
        await helper.waitUntilProjectFetchStarted()
        await work.setLandsBy(.pullRequest)
        await helper.resumeProjectFetch(with: .success(ProjectPicture(path: Self.root, hasGit: true, target: "main", landsBy: .merge)))
        await staleRefresh.value
        #expect(work.picture?.landsBy == .pullRequest)

        // Cancellation reverts optimistic state without recording an error.
        await helper.setChecksByItselfError(CancellationError())
        await work.setChecksByItself(false)
        #expect(work.picture?.checksByItself == true)
        #expect(work.problem == nil)

        await helper.setChangeError(CancellationError())
        await work.setLandsBy(.merge)
        #expect(work.picture?.landsBy == .pullRequest)
        #expect(work.problem == nil)

        await helper.setChangeError(nil)
        await helper.suspendNextChange(for: "cmdA")
        let removeA = Task { await work.removeAllowedCommand("cmdA") }
        await helper.waitUntilChangeStarted(for: "cmdA")

        await work.removeAllowedCommand("cmdB")
        #expect(work.picture?.alwaysAllowed == [])

        await helper.resumeChange(for: "cmdA", with: .failure(APIError.serverError(statusCode: 409, message: "Refused")))
        await removeA.value
        #expect(work.picture?.alwaysAllowed == ["cmdA"])
    }

    @Test func canonicalPicturePathMatchesSessionsThroughSymlink() async throws {
        let symlink = "/var/tmp/harbor-api"
        let canonical = "/private/var/tmp/harbor-api"
        let ready = try Made.session("s1", work: try Made.work("ready", "checked", "10 passed", [
            "next": ["do": "land", "title": "Merge into main"],
        ]), with: ["workspace_path": canonical])

        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(path: canonical, hasGit: true, target: "main", headline: "1 ready"))
        let work = ProjectWork(path: symlink, client: helper)
        await work.load()

        #expect(work.mainButton(sessions: [ready]) == .merge(sessionIDs: ["s1"], branch: "main"))
        await work.mergeReady(sessions: [ready])
        let calls = await helper.carryOutCalls
        #expect(calls.map(\.sessionID) == ["s1"])
    }

    @Test func pollIfLookingStopsAfterNonTransientServerError() async {
        let helper = FakeProjectHelper()
        await helper.setPicture(ProjectPicture(path: Self.root, hasGit: true, target: "main", isLooking: true))
        let work = ProjectWork(path: Self.root, client: helper)
        await work.load()

        await helper.setProjectError(APIError.serverError(statusCode: 403, message: "Forbidden"))
        await work.pollIfLooking()
        let count = await helper.projectFetchCount
        #expect(count == 2)
        #expect(work.problem == "Forbidden")
    }
}

private actor FakeProjectHelper: ProjectHelper {
    struct CarryOutCall: Equatable, Sendable {
        let step: Work.Action
        let sessionID: String
        let why: String?
    }

    struct RestoreCall: Equatable, Sendable {
        let id: String
        let files: [String]?
        let isUndo: Bool
    }

    private var picture: ProjectPicture?
    private var projectsError: Error?
    private var projectError: Error?
    private var initGitError: Error?
    private var checkpoints: [ProjectCheckpoint] = []
    private var checkpointsError: Error?
    private var preview = ProjectCheckpointPreview()
    private var previewError: Error?
    private var restoreResult = ProjectCheckpointRestore()
    private var checksByItselfError: Error?
    private var changeError: Error?
    private var stopResult = StoppedProgram(hasEnded: true, line: "Stopped.")
    private var carryOutResults: [String: Result<Work?, Error>] = [:]

    private(set) var carryOutCalls: [CarryOutCall] = []
    private(set) var restoreCalls: [RestoreCall] = []
    private(set) var pieceCalls: [String] = []
    private(set) var cleanUpCalls: [String] = []
    private(set) var projectFetchCount = 0

    private var shouldSuspendCarryOut = false
    private var carryOutStartedWaiter: CheckedContinuation<Void, Never>?
    private var carryOutContinuation: CheckedContinuation<Work?, Error>?
    private var carryOutDidStart = false

    private var shouldSuspendPreview = false
    private var previewStartedWaiter: CheckedContinuation<Void, Never>?
    private var previewContinuation: CheckedContinuation<ProjectCheckpointPreview, Error>?
    private var previewDidStart = false

    private var shouldSuspendRestore = false
    private var restoreStartedWaiter: CheckedContinuation<Void, Never>?
    private var restoreContinuation: CheckedContinuation<ProjectCheckpointRestore, Error>?
    private var restoreDidStart = false

    private var shouldSuspendProjectFetch = false
    private var projectFetchStartedWaiter: CheckedContinuation<Void, Never>?
    private var projectFetchContinuation: CheckedContinuation<ProjectPicture, Error>?
    private var projectFetchDidStart = false

    private var suspendedChangeCommands: Set<String> = []
    private var changeStartedWaiters: [String: CheckedContinuation<Void, Never>] = [:]
    private var changeContinuations: [String: CheckedContinuation<ProjectPicture, Error>] = [:]
    private var changeStartedCommands: Set<String> = []

    func setPicture(_ value: ProjectPicture) { picture = value }
    func setProjectsError(_ error: Error?) { projectsError = error }
    func setProjectError(_ error: Error?) { projectError = error }
    func setInitGitError(_ error: Error?) { initGitError = error }
    func setCheckpoints(_ value: [ProjectCheckpoint]) { checkpoints = value }
    func setCheckpointsError(_ error: Error?) { checkpointsError = error }
    func setPreview(_ value: ProjectCheckpointPreview) { preview = value }
    func setPreviewError(_ error: Error?) { previewError = error }
    func setRestoreResult(_ value: ProjectCheckpointRestore) { restoreResult = value }
    func setChecksByItselfError(_ error: Error?) { checksByItselfError = error }
    func setChangeError(_ error: Error?) { changeError = error }
    func setStopResult(_ value: StoppedProgram) { stopResult = value }
    func setCarryOutResult(sessionID: String, _ result: Result<Work?, Error>) { carryOutResults[sessionID] = result }

    func suspendNextCarryOut() { shouldSuspendCarryOut = true; carryOutDidStart = false }
    func waitUntilCarryOutStarted() async {
        if carryOutDidStart { return }
        await withCheckedContinuation { carryOutStartedWaiter = $0 }
    }
    func resumeCarryOut(with result: Result<Work?, Error>) {
        carryOutContinuation?.resume(with: result)
        carryOutContinuation = nil
    }

    func suspendNextPreview() { shouldSuspendPreview = true; previewDidStart = false }
    func waitUntilPreviewStarted() async {
        if previewDidStart { return }
        await withCheckedContinuation { previewStartedWaiter = $0 }
    }
    func resumePreview(with result: Result<ProjectCheckpointPreview, Error>) {
        previewContinuation?.resume(with: result)
        previewContinuation = nil
    }

    func suspendNextRestore() { shouldSuspendRestore = true; restoreDidStart = false }
    func waitUntilRestoreStarted() async {
        if restoreDidStart { return }
        await withCheckedContinuation { restoreStartedWaiter = $0 }
    }
    func resumeRestore(with result: Result<ProjectCheckpointRestore, Error>) {
        restoreContinuation?.resume(with: result)
        restoreContinuation = nil
    }

    func suspendNextProjectFetch() { shouldSuspendProjectFetch = true; projectFetchDidStart = false }
    func waitUntilProjectFetchStarted() async {
        if projectFetchDidStart { return }
        await withCheckedContinuation { projectFetchStartedWaiter = $0 }
    }
    func resumeProjectFetch(with result: Result<ProjectPicture, Error>) {
        projectFetchContinuation?.resume(with: result)
        projectFetchContinuation = nil
    }

    func suspendNextChange(for command: String) {
        suspendedChangeCommands.insert(command)
        changeStartedCommands.remove(command)
    }
    func waitUntilChangeStarted(for command: String) async {
        if changeStartedCommands.contains(command) { return }
        await withCheckedContinuation { changeStartedWaiters[command] = $0 }
    }
    func resumeChange(for command: String, with result: Result<ProjectPicture, Error>) {
        changeContinuations.removeValue(forKey: command)?.resume(with: result)
    }

    func fetchProjects() async throws -> [ProjectRow] {
        if let projectsError { throw projectsError }
        return picture.map { [ProjectRow(path: $0.path, name: $0.name)] } ?? []
    }

    func fetchProject(path: String) async throws -> ProjectPicture {
        projectFetchCount += 1
        if shouldSuspendProjectFetch {
            shouldSuspendProjectFetch = false
            return try await withCheckedThrowingContinuation { continuation in
                projectFetchContinuation = continuation
                projectFetchDidStart = true
                projectFetchStartedWaiter?.resume()
                projectFetchStartedWaiter = nil
            }
        }
        if let projectError { throw projectError }
        return picture ?? ProjectPicture(path: path, hasGit: true)
    }

    func changeProject(_ change: ProjectChange, path: String) async throws -> ProjectPicture {
        if let command = change.noLongerAllowed?.first, suspendedChangeCommands.remove(command) != nil {
            return try await withCheckedThrowingContinuation { continuation in
                changeContinuations[command] = continuation
                changeStartedCommands.insert(command)
                changeStartedWaiters.removeValue(forKey: command)?.resume()
            }
        }
        if let changeError { throw changeError }
        var updated = picture ?? ProjectPicture(path: path, hasGit: true)
        if let byItself = change.checksByItself { updated.checksByItself = byItself }
        if let landsBy = change.landsBy { updated.landsBy = landsBy }
        if let removed = change.noLongerAllowed {
            updated.alwaysAllowed.removeAll { removed.contains($0) }
        }
        picture = updated
        return updated
    }

    func fetchPiece(_ id: String, project path: String) async throws -> WorkPiece {
        pieceCalls.append(id)
        return WorkPiece(id: id, state: .open)
    }

    func setChecksByItself(_ isOn: Bool, project path: String) async throws {
        if let checksByItselfError { throw checksByItselfError }
        picture?.checksByItself = isOn
    }

    func initProjectGit(path: String) async throws -> ProjectPicture {
        if let initGitError { throw initGitError }
        var updated = picture ?? ProjectPicture(path: path, hasGit: true)
        updated.hasGit = true
        picture = updated
        return updated
    }

    func fetchRunning() async throws -> [ProjectProgram] {
        picture?.programs ?? []
    }

    func stopProgram(pid: Int, startedAt: String, force: Bool) async throws -> StoppedProgram {
        stopResult
    }

    func fetchCheckpoints(path: String) async throws -> [ProjectCheckpoint] {
        if let checkpointsError { throw checkpointsError }
        return checkpoints
    }

    func saveCheckpoint(label: String?, path: String) async throws -> ProjectCheckpoint {
        let saved = ProjectCheckpoint(id: "cp-new", title: label ?? "Checkpoint", kind: .byHand)
        checkpoints.insert(saved, at: 0)
        return saved
    }

    func previewCheckpoint(id: String, files: [String]?, path: String) async throws -> ProjectCheckpointPreview {
        if shouldSuspendPreview {
            shouldSuspendPreview = false
            return try await withCheckedThrowingContinuation { continuation in
                previewContinuation = continuation
                previewDidStart = true
                previewStartedWaiter?.resume()
                previewStartedWaiter = nil
            }
        }
        if let previewError { throw previewError }
        return preview
    }

    func restoreCheckpoint(id: String, files: [String]?, isUndo: Bool, path: String) async throws -> ProjectCheckpointRestore {
        restoreCalls.append(RestoreCall(id: id, files: files, isUndo: isUndo))
        if shouldSuspendRestore {
            shouldSuspendRestore = false
            return try await withCheckedThrowingContinuation { continuation in
                restoreContinuation = continuation
                restoreDidStart = true
                restoreStartedWaiter?.resume()
                restoreStartedWaiter = nil
            }
        }
        return restoreResult
    }

    func carryOut(_ step: Work.Action, sessionID: String, shown work: Work?, message: String?) async throws -> Work? {
        carryOutCalls.append(CarryOutCall(step: step, sessionID: sessionID, why: work?.why))
        if shouldSuspendCarryOut {
            shouldSuspendCarryOut = false
            return try await withCheckedThrowingContinuation { continuation in
                carryOutContinuation = continuation
                carryOutDidStart = true
                carryOutStartedWaiter?.resume()
                carryOutStartedWaiter = nil
            }
        }
        if let result = carryOutResults[sessionID] {
            return try result.get()
        }
        return nil
    }

    func cleanUpSession(id: String) async throws -> Work? {
        cleanUpCalls.append(id)
        return nil
    }
}

struct ClonePlanTests {
    @Test func previewShowsAddressFolderAndSizeWhenKnown() {
        let clone = CloneProject(address: "git@example.org:owner/repo", path: "/work/repo", size: 2048)
        #expect(clone.question.facts.first == clone.address)
        #expect(clone.question.facts.count == 3)
        #expect(clone.question.facts[1].contains("repo"))
        #expect(CloneProject(address: clone.address, path: clone.path, size: nil).question.facts.count == 2)
    }
}
