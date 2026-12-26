import Foundation
import Testing
@testable import Shared

private final class MultiRepoStubURLProtocol: URLProtocol {
    private static let lock = NSLock()
    private static var counts: [String: Int] = [:]

    static func reset(sessionID: String) {
        _ = lock.withLock { counts.removeValue(forKey: sessionID) }
    }

    static func count(sessionID: String) -> Int {
        lock.withLock { counts[sessionID] ?? 0 }
    }

    override class func canInit(with request: URLRequest) -> Bool {
        request.url?.host == "127.0.0.1" && request.url?.port == 18765
    }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        if let path = request.url?.path {
            _ = Self.lock.withLock {
                for part in path.split(separator: "/") where part.hasPrefix("no-do-") {
                    Self.counts[String(part), default: 0] += 1
                }
            }
        }
        let response = HTTPURLResponse(
            url: request.url!,
            statusCode: 500,
            httpVersion: "HTTP/1.1",
            headerFields: ["Content-Type": "application/json"]
        )!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data("{}".utf8))
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}

struct MultiRepoTests {
    // MARK: - Decoding and older-helper omission

    @Test func decodesContractWorkWithReposAndRoundTrips() throws {
        let apiRepo: [String: Any] = [
            "id": "api", "name": "api", "rel_path": "api", "kind": "git",
            "read_only": false, "remote": "github.com/org/api",
            "changes": ["files": 1, "added": 42, "removed": 5, "open_files": 0, "commits": 1],
            "checks": ["state": "passed", "passed": 18, "failed": 0],
            "clash": ["state": "none", "with": [Any]()],
            "main": ["state": "open", "branch": "main", "lines": 42, "missing": 0],
        ]
        let appRepo: [String: Any] = [
            "id": "app", "name": "app", "rel_path": "app", "kind": "git",
            "read_only": false, "remote": "github.com/org/app",
            "changes": ["files": 1, "added": 22, "removed": 6, "open_files": 0, "commits": 1],
            "checks": ["state": "passed", "passed": 10, "failed": 0],
            "clash": ["state": "lines", "with": [["title": "main", "files": ["RetryClient.swift"], "kind": "lines", "is_main": true]]],
            "main": ["state": "open", "branch": "main", "lines": 22, "missing": 0],
        ]
        let work = try Made.work("needs_you", "clash", "Clash in app, api wasn’t merged", [
            "next": [
                "do": "fix_clash",
                "title": "Resolve clash",
                "note": "Both repositories are waiting until app is resolved",
                "quiet": false,
            ],
            "also": [["do": "show_clash", "title": "Show both"]],
            "main": ["state": "open", "branch": "main", "ahead": 2, "behind": 1, "lines": 64, "missing": 0],
            "repos": [apiRepo, appRepo],
        ])
        #expect(work.isMultiRepo)
        let repos = try #require(work.repos)
        #expect(repos.map(\.id) == ["api", "app"])
        #expect(repos[0].isWritableGit)
        #expect(repos[0].hasRemote)
        #expect(repos[0].checks?.passed == 18)
        #expect(repos[1].clash?.state == .lines)
        #expect(try JSONDecoder().decode(Work.self, from: JSONEncoder().encode(work)) == work)
    }

    @Test func olderHelperAndSingleRepoOmitReposKindly() throws {
        let omitted = try Made.work("ready", "checked", "34 checks passed")
        #expect(omitted.repos == nil)
        #expect(!omitted.isMultiRepo)
        let encoded = try #require(try JSONSerialization.jsonObject(with: JSONEncoder().encode(omitted)) as? [String: Any])
        #expect(encoded["repos"] == nil)

        let nullRepos = try Made.work("ready", "checked", "Ok", ["repos": NSNull()])
        #expect(nullRepos.repos == nil)

        let emptyRepos = try Made.work("ready", "checked", "Ok", ["repos": [Any]()])
        #expect(emptyRepos.repos == [])
        #expect(!emptyRepos.isMultiRepo)

        let singleRepo = try Made.work("ready", "checked", "Ok", [
            "repos": [["id": "api", "name": "api", "rel_path": "api", "kind": "git"]],
        ])
        #expect(singleRepo.repos?.count == 1)
        #expect(!singleRepo.isMultiRepo)

        let mixedEntries: [Any] = [
            ["name": "missing-id"],
            ["id": "api", "kind": "future_kind", "read_only": "nope"],
            42,
            ["id": "app", "rel_path": "apps/app", "kind": "submodule", "parent_repo_id": "root"],
        ]
        let mixedCorrupt = try Made.work("ready", "checked", "Ok", ["repos": mixedEntries])
        #expect(mixedCorrupt.repos?.map(\.id) == ["api", "app"])
        #expect(mixedCorrupt.repos?[0].knownKind == nil)
        #expect(mixedCorrupt.repos?[0].isGit == false)
        #expect(mixedCorrupt.repos?[0].isWritableGit == false)
        #expect(mixedCorrupt.repos?[0].readOnly == false)
        #expect(mixedCorrupt.repos?[1].isSubmodule == true)
        #expect(mixedCorrupt.repos?[1].parentRepoID == "root")

        let corruptEntries: [Any] = [["name": "missing-id"], 5]
        let allCorrupt = try Made.work("ready", "checked", "Ok", ["repos": corruptEntries])
        #expect(allCorrupt.repos == nil)

        let landing = try Made.decode(Work.Landing.self, [
            "step": "prepare_merges", "line": "Preparing merges", "place": 1, "landing_id": "ml-42",
        ])
        #expect(landing.known == .prepareMerges)
        #expect(landing.landingID == "ml-42")
        let applyLanding = try Made.decode(Work.Landing.self, ["step": "apply_local", "line": "Merging"])
        #expect(applyLanding.known == .applyLocal)
        #expect(applyLanding.landingID == nil)
    }

    @Test func decodesRepoChangesProjectRepoAndChecksKindly() throws {
        let apiChanges: [String: Any] = [
            "id": "api", "name": "api", "rel_path": "api", "kind": "git",
            "branch": "work", "target": "main", "remote": "github.com/org/api",
            "read_only": false, "is_git_repo": true,
            "files": [["path": "billing.py", "status": "M", "diff": ""]],
            "default_message": "Rename retry_after in api",
        ]
        let webChanges: [String: Any] = [
            "id": "web", "name": "web", "rel_path": "web", "kind": "git",
            "branch": "work", "target": "main", "read_only": false, "is_git_repo": true,
            "files": [Any](),
        ]
        let vendorChanges: [String: Any] = [
            "id": "vendor", "name": "vendor", "rel_path": "vendor", "kind": "git",
            "read_only": true, "is_git_repo": true,
            "files": [["path": "lib.c", "status": "M", "diff": ""]],
        ]
        let notesChanges: [String: Any] = [
            "id": "notes", "name": "notes", "rel_path": "notes", "kind": "plain",
            "read_only": false, "is_git_repo": false,
            "files": [["path": "todo.md", "status": "M", "diff": ""]],
        ]
        let missingChanges: [String: Any] = ["name": "missing-id"]
        let changes = try Made.decode(MultiRepoChangesResponse.self, [
            "is_git_repo": true,
            "branch": "work",
            "files": [["path": "api/billing.py", "status": "M", "diff": ""]],
            "repos": [apiChanges, webChanges, vendorChanges, notesChanges, missingChanges],
        ])
        #expect(changes.isMultiRepo)
        let repos = try #require(changes.repos)
        #expect(repos.map(\.id) == ["api", "web", "vendor", "notes"])
        #expect(repos[0].needsCommitBox)
        #expect(repos[0].hasRemote)
        #expect(!repos[1].needsCommitBox)
        #expect(!repos[1].hasRemote)
        #expect(!repos[2].needsCommitBox)
        #expect(!repos[3].needsCommitBox)
        #expect(repos[3].isPlain)
        #expect(changes.base.files.map(\.path) == ["api/billing.py"])

        let oldChanges = try Made.decode(MultiRepoChangesResponse.self, [
            "is_git_repo": true, "branch": "main", "files": [["path": "a.py", "status": "M"]],
        ])
        #expect(oldChanges.repos == nil)
        #expect(!oldChanges.isMultiRepo)

        let project = try Made.decode(ProjectReposSnapshot.self, [
            "path": "/work/harbor",
            "repos": [
                ["id": "api", "rel_path": "api", "kind": "git", "target": "main", "remote": "github.com/org/api"],
                ["id": "ui", "rel_path": "web/ui", "kind": "submodule", "parent_repo_id": "web", "read_only": false],
                ["rel_path": "bad"],
            ],
            "discovered_repos": [
                ["id": "notes", "rel_path": "notes", "kind": "plain"],
            ],
        ])
        #expect(project.hasMultiRepoSupport)
        #expect(project.isMultiRepo)
        #expect(project.repos.map(\.id) == ["api", "ui"])
        #expect(project.repos[0].name == "api")
        #expect(project.repos[1].name == "ui")
        #expect(project.repos[1].isSubmodule)
        #expect(project.repos[1].parentRepoID == "web")
        #expect(project.discoveredRepos.map(\.id) == ["notes"])

        let oldProject = try Made.decode(ProjectReposSnapshot.self, ["path": "/work/single"])
        #expect(!oldProject.hasMultiRepoSupport)
        #expect(!oldProject.isMultiRepo)
        #expect(oldProject.repos.isEmpty)

        let update = UpdateProjectReposRequest(repos: [
            ProjectRepoChoice(id: "api", relPath: "api", included: true, readOnly: false, target: "main"),
        ])
        let updateJSON = try JSONSerialization.jsonObject(with: JSONEncoder().encode(update)) as? [String: Any]
        let sentRepos = updateJSON?["repos"] as? [[String: Any]]
        #expect(sentRepos?.first?["rel_path"] as? String == "api")
        #expect(sentRepos?.first?["read_only"] as? Bool == false)
        #expect(sentRepos?.first?["included"] as? Bool == true)

        let apiChecks: [String: Any] = [
            "id": "api", "rel_path": "api",
            "checks": [["id": "pytest", "name": "pytest", "is_chosen": true]],
            "by_itself": true, "has_changes": true,
        ]
        let webChecks: [String: Any] = [
            "id": "web", "rel_path": "web", "checks": [Any](), "has_changes": false,
        ]
        let checks = try Made.decode(MultiRepoChecksResponse.self, [
            "checks": [Any](),
            "by_itself": true,
            "repos": [apiChecks, webChecks],
        ])
        #expect(checks.isMultiRepo)
        #expect(checks.repos?[0].chosen.map(\.id) == ["pytest"])
        #expect(checks.repos?[0].hasChanges == true)
        #expect(checks.repos?[1].hasChanges == false)

        let oldChecks = try Made.decode(MultiRepoChecksResponse.self, ["checks": [Any](), "by_itself": false])
        #expect(oldChecks.repos == nil)
    }

    @Test func decodesMutationPayloadsAndPartialResults() throws {
        let commitReq = MultiRepoCommitRequest(repoCommits: [RepoCommitItem(repoID: "api", message: "Update api")])
        let commitJSON = try JSONSerialization.jsonObject(with: JSONEncoder().encode(commitReq)) as? [String: Any]
        let commitItems = commitJSON?["repo_commits"] as? [[String: Any]]
        #expect(commitItems?.first?["repo_id"] as? String == "api")
        #expect(commitItems?.first?["message"] as? String == "Update api")

        let commitPayload: [String: Any] = [
            "commits": ["api": "abc123", "bad": 9] as [String: Any],
            "failed": ["app": "billing.env may contain secrets"],
        ]
        let commitRes = try Made.decode(MultiRepoCommitResponse.self, commitPayload)
        #expect(commitRes.commits == ["api": "abc123"])
        #expect(commitRes.failed == ["app": "billing.env may contain secrets"])
        #expect(commitRes.isPartial)
        #expect(!commitRes.allSucceeded)

        let pushReq = PushAllRequest(repos: [.init(repoID: "api", expectedTip: "sha-1")])
        let pushJSON = try JSONSerialization.jsonObject(with: JSONEncoder().encode(pushReq)) as? [String: Any]
        let pushItems = pushJSON?["repos"] as? [[String: Any]]
        #expect(pushItems?.first?["repo_id"] as? String == "api")
        #expect(pushItems?.first?["expected_tip"] as? String == "sha-1")

        let pushRes = try Made.decode(PushAllResponse.self, [
            "pushed": ["api": "main"],
            "refused": ["app": "Protected branch"],
        ])
        #expect(pushRes.pushed == ["api": "main"])
        #expect(pushRes.refused == ["app": "Protected branch"])
        #expect(pushRes.isPartial)

        let prReq = MultiRepoPullRequestsRequest(items: [
            .init(repoID: "api", title: "Rename retry_after", body: "Links follow", draft: false, expectedTip: "sha-1"),
        ])
        let prReqJSON = try JSONSerialization.jsonObject(with: JSONEncoder().encode(prReq)) as? [String: Any]
        let prItems = prReqJSON?["items"] as? [[String: Any]]
        #expect(prItems?.first?["expected_tip"] as? String == "sha-1")

        let openedPayload: [String: Any] = [
            "api": ["number": 42, "url": "https://github.com/org/api/pull/42", "state": "open", "title": "Rename retry_after"],
            "app": ["number": 19, "url": "https://github.com/org/app/pull/19", "state": "open", "title": "Use wait_s in RetryClient"],
            "corrupt": ["number": "nope"],
        ]
        let prRes = try Made.decode(MultiRepoPullRequestsResponse.self, [
            "opened": openedPayload,
            "failed": [String: String](),
        ])
        #expect(prRes.opened["api"]?.number == 42)
        #expect(prRes.opened["app"]?.number == 19)
        #expect(prRes.opened["corrupt"] == nil)
        #expect(prRes.allSucceeded)

        let undoReq = UndoMergeRequest(landingID: "ml-1", expectedTips: ["api": "m1"], onlySafe: true)
        let undoJSON = try JSONSerialization.jsonObject(with: JSONEncoder().encode(undoReq)) as? [String: Any]
        #expect(undoJSON?["landing_id"] as? String == "ml-1")
        #expect(undoJSON?["only_safe"] as? Bool == true)

        let revertedItems: [Any] = ["api", 7]
        let undoRes = try Made.decode(UndoMergeResponse.self, [
            "reverted": revertedItems,
            "skipped": ["app": "main moved"],
            "phase": "rolled_back",
            "work": ["state": "ready", "why": "checked", "line": "Ready"],
        ])
        #expect(undoRes.reverted == ["api"])
        #expect(undoRes.skipped == ["app": "main moved"])
        #expect(undoRes.phase == "rolled_back")
        #expect(undoRes.work?.state == .ready)

        let landReq = MultiRepoLandRequest(
            why: "not_landed",
            repoMessages: ["api": "Ship api"],
            expectedTips: ["api": RepoExpectedTip(tip: "t1", tree: "tr1", targetTip: "b1")]
        )
        let landJSON = try JSONSerialization.jsonObject(with: JSONEncoder().encode(landReq)) as? [String: Any]
        #expect(landJSON?["why"] as? String == "not_landed")
        #expect((landJSON?["repo_messages"] as? [String: String])?["api"] == "Ship api")
        let tips = landJSON?["expected_tips"] as? [String: [String: String]]
        #expect(tips?["api"]?["target_tip"] == "b1")

        let malformedCommitPayload: [String: Any] = [
            "commits": ["api": "abc123", "drop": 9] as [String: Any],
            "failed": ["app": ["reason": "secret"], "ign": NSNull()] as [String: Any],
        ]
        let malformedCommit = try Made.decode(MultiRepoCommitResponse.self, malformedCommitPayload)
        #expect(malformedCommit.commits == ["api": "abc123"])
        #expect(malformedCommit.failed == ["app": "failed"])
        #expect(malformedCommit.isPartial)
        #expect(!malformedCommit.allSucceeded)
        let drafts = RepoCommitMessages()
        #expect(drafts.partialCommitBanner(for: malformedCommit, in: [RepoChanges(id: "api"), RepoChanges(id: "app")])
            == "Committed api. Stopped at app: failed.")

        let malformedPushPayload: [String: Any] = [
            "pushed": ["api": "main", "drop": 1] as [String: Any],
            "refused": ["app": 403, "ign": NSNull()] as [String: Any],
        ]
        let malformedPush = try Made.decode(PushAllResponse.self, malformedPushPayload)
        #expect(malformedPush.pushed == ["api": "main"])
        #expect(malformedPush.refused == ["app": "refused"])
        #expect(malformedPush.isPartial)
        #expect(!malformedPush.allSucceeded)

        let malformedPRPayload: [String: Any] = [
            "opened": [String: Any](),
            "failed": ["app": ["detail": "auth"], "ign": NSNull()] as [String: Any],
        ]
        let malformedPR = try Made.decode(MultiRepoPullRequestsResponse.self, malformedPRPayload)
        #expect(malformedPR.failed == ["app": "failed"])
        #expect(!malformedPR.allSucceeded)

        let malformedUndoPayload: [String: Any] = [
            "reverted": [Any](),
            "skipped": ["app": ["why": "moved"], "ign": NSNull()] as [String: Any],
        ]
        let malformedUndo = try Made.decode(UndoMergeResponse.self, malformedUndoPayload)
        #expect(malformedUndo.skipped == ["app": "skipped"])
    }

    // MARK: - Routing

    @MainActor
    @Test func workStepsRoutesUndoMergeAndPushAllToConfirmSheets() async {
        let undoStep = Work.Step(.undoMerge, Copy.Multi.undoMerge)
        let pushStep = Work.Step(.pushAll, Copy.Multi.pushAll)
        let landStep = Work.Step(.land, "Merge into main")

        #expect(Work.Action.undoMerge.rawValue == "undo_merge")
        #expect(Work.Action.pushAll.rawValue == "push_all")
        #expect(!Work.Action.undoMerge.startsWriting)
        #expect(!Work.Action.pushAll.startsWriting)
        #expect(Work.Action.undoMerge.decision == nil)
        #expect(Work.Action.pushAll.decision == nil)

        #expect(WorkSteps.place(of: undoStep, in: nil) == .work(.main))
        #expect(WorkSteps.place(of: pushStep, in: nil) == .work(.changes))
        #expect(WorkSteps.confirmSheet(of: undoStep, in: nil) == .undoMerge)
        #expect(WorkSteps.confirmSheet(of: pushStep, in: nil) == .pushAll)
        #expect(WorkSteps.confirmSheet(of: landStep, in: nil) == nil)

        let work = Work(state: .done, why: "in_main", line: "Merged", next: undoStep, also: [pushStep])
        #expect(work.steps(on: .main).map(\.action) == [.undoMerge, .pushAll])
        #expect(work.steps(on: .changes).map(\.action) == [.pushAll])

        let sessionID = "no-do-\(UUID().uuidString)"
        MultiRepoStubURLProtocol.reset(sessionID: sessionID)
        defer { MultiRepoStubURLProtocol.reset(sessionID: sessionID) }
        let sessionConfig = URLSessionConfiguration.ephemeral
        sessionConfig.protocolClasses = [MultiRepoStubURLProtocol.self]
        let client = APIClient(
            config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:18765", token: "t"),
            urlSessionConfiguration: sessionConfig
        )
        let socket = SessionSocket(sessionID: sessionID, apiClient: client)
        let steps = WorkSteps(socket: socket, git: GitWork(sessionID: sessionID, client: client), client: client)
        let ranUndo = await steps.run(.undoMerge, work: work)
        let ranPushAll = await steps.run(.pushAll, work: work)
        #expect(!ranUndo)
        #expect(!ranPushAll)
        #expect(MultiRepoStubURLProtocol.count(sessionID: sessionID) == 0)
        #expect(socket.lastError == nil)
        #expect(socket.refusal == nil)
    }

    // MARK: - Weakest-wins sorting and topological commit order

    @Test func weakestWinsSortingAndAggregationIgnorePlainAndReadOnly() {
        let inMain = WorkRepo(id: "inmain", checks: .init(state: .passed), main: .init(state: .inMain))
        let refused = WorkRepo(id: "refused", main: .init(state: .inMain), pushState: "refused")
        let unclear = WorkRepo(id: "unclear", main: .init(state: .unclear))
        let looking = WorkRepo(id: "looking", main: .init(state: .looking))
        let open = WorkRepo(id: "open", clash: .init(state: .none), main: .init(state: .open))
        let lost = WorkRepo(id: "lost", main: .init(state: .lost, missing: 2))
        let plain = WorkRepo(id: "notes", kind: "plain", changes: .init(files: 1), main: .init(state: .lost, missing: 9))
        let readOnly = WorkRepo(id: "vendor", readOnly: true, changes: .init(files: 4), main: .init(state: .lost, missing: 5))

        let input = [plain, inMain, unclear, readOnly, refused, open, looking, lost]
        #expect(MultiRepo.sortedByWeakest(input).map(\.id) == [
            "lost", "open", "looking", "unclear", "refused", "inmain", "notes", "vendor",
        ])
        #expect(MultiRepo.weakestMainState(in: [plain, readOnly, inMain, unclear]) == .unclear)
        #expect(MultiRepo.weakestMainState(in: [plain, readOnly]) == nil)

        let passed = WorkRepo(id: "a", checks: .init(state: .passed, passed: 10))
        let passedMore = WorkRepo(id: "p", checks: .init(state: .passed, passed: 18))
        let blocked = WorkRepo(id: "b", checks: .init(state: .passed, passed: 10, guardBlocked: 1))
        let blockedMore = WorkRepo(id: "b2", checks: .init(state: .passed, passed: 8, guardBlocked: 2))
        let failed = WorkRepo(id: "c", checks: .init(state: .failed, failed: 2))
        let failedMore = WorkRepo(id: "d", checks: .init(state: .failed, failed: 3))
        #expect(MultiRepo.weakestChecks(in: [passed, passedMore])?.passed == 28)
        #expect(MultiRepo.weakestChecks(in: [passed, blocked, blockedMore])?.guardBlocked == 3)
        #expect(MultiRepo.weakestChecks(in: [passed, failed, failedMore])?.state == .failed)
        #expect(MultiRepo.weakestChecks(in: [passed, failed, failedMore])?.failed == 5)

        let lostSmall = WorkRepo(id: "api", main: .init(state: .lost, branch: "main", missing: 2))
        let lostLarge = WorkRepo(id: "app", main: .init(state: .lost, branch: "main", missing: 5))
        #expect(MultiRepo.weakestRepo(in: [lostSmall, lostLarge])?.id == "app")

        let superRepo = RepoChanges(id: "web", relPath: "web")
        let subRepo = RepoChanges(id: "ui", relPath: "web/ui", kind: "submodule", parentRepoID: "web")
        let leafRepo = RepoChanges(id: "icons", relPath: "web/ui/icons", kind: "submodule", parentRepoID: "ui")
        #expect(MultiRepo.commitOrder([superRepo, subRepo, leafRepo]).map(\.id) == ["icons", "ui", "web"])

        let cycleA = RepoChanges(id: "a", parentRepoID: "b")
        let cycleB = RepoChanges(id: "b", parentRepoID: "a")
        let cyclic = MultiRepo.commitOrder([cycleA, cycleB])
        #expect(Set(cyclic.map(\.id)) == ["a", "b"])
        #expect(cyclic.count == 2)
    }

    // MARK: - 200-repo folding

    @Test func foldsTwoHundredRepositories() {
        let allProjectRepos = (0..<200).map { ProjectRepo(id: "r\($0)", relPath: "pkg/r\($0)") }
        let discovery = MultiRepo.foldDiscovery(allProjectRepos)
        #expect(discovery.visible.count == 20)
        #expect(discovery.hiddenCount == 180)
        #expect(discovery.totalCount == 200)
        #expect(Copy.Multi.showAll(discovery.totalCount) == "Show all 200")
        #expect(MultiRepo.foldDiscovery(allProjectRepos, showAll: true).hiddenCount == 0)

        let dirty = (0..<4).map {
            RepoChanges(id: "d\($0)", relPath: "d\($0)", files: [ChangedFileItem(path: "a.swift", status: "M")])
        }
        let clean = (0..<196).map { RepoChanges(id: "c\($0)", relPath: "c\($0)", files: []) }
        let folded = MultiRepo.foldChanges(dirty + clean)
        #expect(folded.expanded.count == 4)
        #expect(folded.collapsed.isEmpty)
        #expect(folded.hiddenUnchanged.count == 196)
        #expect(folded.hasHiddenUnchanged)
        #expect(Copy.Multi.unchangedShowAll(folded.hiddenUnchanged.count) == "196 unchanged, show all")

        let expanded = MultiRepo.foldChanges(dirty + clean, showAllClean: true)
        #expect(expanded.collapsed.count == 196)
        #expect(expanded.hiddenUnchanged.isEmpty)

        let small = MultiRepo.foldChanges([dirty[0], clean[0], clean[1]])
        #expect(small.expanded.count == 1)
        #expect(small.collapsed.count == 2)
        #expect(small.hiddenUnchanged.isEmpty)

        let workDirty = (0..<4).map { WorkRepo(id: "d\($0)", changes: .init(files: 1), main: .init(state: .open)) }
        let workClean = (0..<196).map { WorkRepo(id: "c\($0)", main: .init(state: .inMain)) }
        let foldedWork = MultiRepo.foldWorkRepos(workDirty + workClean)
        #expect(foldedWork.visible.count == 4)
        #expect(foldedWork.hiddenCount == 196)

        let committedAhead = RepoChanges(id: "a1", relPath: "a1", main: .init(state: .open, ahead: 2))
        let unclearProof = RepoChanges(id: "a2", relPath: "a2", main: .init(state: .unclear))
        let lookingProof = RepoChanges(id: "a3", relPath: "a3", main: .init(state: .looking))
        let stoppedChecks = RepoChanges(id: "a4", relPath: "a4", checks: .init(state: .stopped))
        let twoMoreAhead = [
            RepoChanges(id: "a5", relPath: "a5", main: .init(state: .open, ahead: 1)),
            RepoChanges(id: "a6", relPath: "a6", main: .init(state: .open, ahead: 3)),
        ]
        let untouched = (0..<194).map { RepoChanges(id: "u\($0)", relPath: "u\($0)", main: .init(state: .open, ahead: 0)) }
        let foldedAttention = MultiRepo.foldChanges([committedAhead, unclearProof, lookingProof, stoppedChecks] + twoMoreAhead + untouched)
        #expect(foldedAttention.expanded.count == 6)
        #expect(foldedAttention.hiddenUnchanged.count == 194)
    }

    // MARK: - Duplicate-basename disambiguation

    @Test func disambiguatesDuplicateBasenames() {
        let names = MultiRepo.displayNames(for: [
            (id: "r1", name: "api", relPath: "services/api"),
            (id: "r2", name: "web", relPath: "./apps/web/"),
            (id: "r3", name: "web", relPath: "marketing/web"),
            (id: "r4", name: "core", relPath: "eu/packages/core"),
            (id: "r5", name: "core", relPath: "us/packages/core"),
            (id: "r6", name: "Docs", relPath: "team/Docs"),
            (id: "r7", name: "docs", relPath: "site/docs"),
            (id: "r8", name: "app", relPath: "app"),
            (id: "r9", name: "app", relPath: "mobile/app"),
        ])
        #expect(names["r1"] == "api")
        #expect(names["r2"] == "apps/web")
        #expect(names["r3"] == "marketing/web")
        #expect(names["r4"] == "eu/packages/core")
        #expect(names["r5"] == "us/packages/core")
        #expect(names["r6"] == "team/Docs")
        #expect(names["r7"] == "site/docs")
        #expect(names["r8"] == "app")
        #expect(names["r9"] == "mobile/app")
    }

    // MARK: - Commit-message map

    @Test func commitMessagesPrefillValidateOrderAndKeepFailedDrafts() {
        let superRepo = RepoChanges(
            id: "web", relPath: "web",
            files: [ChangedFileItem(path: "index.ts", status: "M")],
            defaultMessage: "Update web"
        )
        let subRepo = RepoChanges(
            id: "ui", relPath: "web/ui", kind: "submodule",
            files: [ChangedFileItem(path: "Button.swift", status: "M")],
            parentRepoID: "web"
        )
        let clean = RepoChanges(id: "api", relPath: "api", files: [])
        let plain = RepoChanges(
            id: "notes", relPath: "notes", kind: "plain", isGitRepo: false,
            files: [ChangedFileItem(path: "todo.md", status: "M")]
        )
        let readOnly = RepoChanges(
            id: "vendor", relPath: "vendor", readOnly: true,
            files: [ChangedFileItem(path: "lib.c", status: "M")]
        )
        let all = [superRepo, subRepo, clean, plain, readOnly]

        var drafts = RepoCommitMessages(["web": "Custom web message"])
        drafts.prefill(for: all, sessionTitle: "Fix retry response...")
        #expect(drafts["web"] == "Custom web message")
        #expect(drafts["ui"] == "Fix retry response")
        #expect(drafts["api"] == "")
        #expect(drafts["notes"] == "")
        #expect(drafts["vendor"] == "")
        #expect(drafts.canCommitAll(for: all))

        let ordered = drafts.payload(for: all)
        #expect(ordered.map(\.repoID) == ["ui", "web"])
        #expect(drafts.landMessages(for: all) == ["ui": "Fix retry response", "web": "Custom web message"])

        drafts["ui"] = "   "
        #expect(!drafts.canCommitAll(for: all))
        #expect(drafts.missingMessages(for: all).map(\.id) == ["ui"])

        drafts["ui"] = "Update button"
        let partial = MultiRepoCommitResponse(
            commits: ["ui": "sha-ui"],
            failed: ["web": "billing.env may contain secrets"]
        )
        let banner = drafts.partialCommitBanner(for: partial, in: all)
        #expect(banner == "Committed ui. Stopped at web: billing.env may contain secrets.")
        drafts.apply(partial)
        #expect(drafts["ui"] == "")
        #expect(drafts["web"] == "Custom web message")
    }

    // MARK: - Undo merge eligibility

    @Test func undoMergeEligibilityChecksStatePushedAndPartial() {
        let single = Work(state: .done, why: "in_main", line: "Merged", main: .init(state: .inMain))
        #expect(!single.undoMergeEligibility.isAllowed)

        let working = Work(
            state: .working, why: "landing", line: "Merging",
            repos: [WorkRepo(id: "api", main: .init(state: .inMain)), WorkRepo(id: "app", main: .init(state: .open))]
        )
        #expect(working.undoMergeEligibility == .blocked(reason: Copy.Multi.undoWhileWorking))

        let verifying = Work(
            state: .done, why: "in_main", line: "Verifying",
            repos: [WorkRepo(id: "api", main: .init(state: .inMain)), WorkRepo(id: "app", main: .init(state: .looking))]
        )
        #expect(verifying.undoMergeEligibility == .blocked(reason: Copy.Multi.undoWhileVerifying))

        let unmerged = Work(
            state: .ready, why: "checked", line: "Ready",
            repos: [WorkRepo(id: "api", main: .init(state: .open)), WorkRepo(id: "app", main: .init(state: .open))]
        )
        #expect(unmerged.undoMergeEligibility == .blocked(reason: Copy.Multi.undoNothingMerged))

        // Post-merge `behind` is normally >= 1 relative to the pre-merge branch tip, so it must not block undo.
        let fullAllowed = Work(
            state: .done, why: "in_main", line: "Merged",
            repos: [
                WorkRepo(id: "api", main: .init(state: .inMain, behind: 1)),
                WorkRepo(id: "app", main: .init(state: .inMain, behind: 1)),
                WorkRepo(id: "vendor", readOnly: true, main: .init(state: .inMain), pushState: "pushed"),
            ]
        )
        #expect(fullAllowed.undoMergeEligibility == .allowed(onlySafe: false))

        let fullPushed = Work(
            state: .done, why: "in_main", line: "Merged",
            repos: [
                WorkRepo(id: "r1", name: "web", relPath: "apps/web", main: .init(state: .inMain), pushState: "pushed"),
                WorkRepo(id: "r2", name: "web", relPath: "marketing/web", main: .init(state: .inMain)),
            ]
        )
        #expect(fullPushed.undoMergeEligibility == .blocked(reason: Copy.Multi.undoBlockedPushed(repo: "apps/web")))

        let partialSafe = Work(
            state: .needsYou, why: "not_landed", line: "api merged, app didn’t",
            repos: [
                WorkRepo(id: "api", main: .init(state: .inMain)),
                WorkRepo(id: "app", main: .init(state: .open)),
                WorkRepo(id: "notes", kind: "plain"),
            ]
        )
        #expect(partialSafe.undoMergeEligibility == .allowed(onlySafe: true))

        let partialMixedPush = Work(
            state: .needsYou, why: "not_landed", line: "Partial",
            repos: [
                WorkRepo(id: "api", main: .init(state: .inMain), pushState: "pushed"),
                WorkRepo(id: "app", main: .init(state: .inMain)),
                WorkRepo(id: "web", main: .init(state: .open)),
            ]
        )
        #expect(partialMixedPush.undoMergeEligibility == .allowed(onlySafe: true))

        let partialAllPushed = Work(
            state: .needsYou, why: "not_landed", line: "Pushed api",
            repos: [
                WorkRepo(id: "api", main: .init(state: .inMain), pushState: "pushed"),
                WorkRepo(id: "app", main: .init(state: .open)),
            ]
        )
        #expect(partialAllPushed.undoMergeEligibility == .blocked(reason: Copy.Multi.undoBlockedPushed(repo: "api")))
    }

    // MARK: - Facts, MainWords, and Voice

    @Test func workFactsAndMainWordsHandleSingleAndMultiRepo() {
        let single = Work(
            state: .ready, why: "checked", line: "12 passed",
            changes: .init(files: 1, added: 5, removed: 1),
            checks: .init(state: .passed, passed: 12),
            clash: .init(state: .none),
            main: .init(state: .open, branch: "main"),
            repos: [WorkRepo(id: "api", main: .init(state: .open, branch: "main"))]
        )
        #expect(WorkFact.all(single).last?.words == .text("not in main"))
        let singleSteps = MainWords(single).steps.map(\.step)
        #expect(singleSteps.contains(.merge))
        #expect(!singleSteps.contains(.prepareMerges))
        #expect(!singleSteps.contains(.applyLocal))

        let multiOpen = Work(
            state: .ready, why: "checked", line: "28 passed",
            repos: [
                WorkRepo(id: "api", changes: .init(files: 1, added: 40, removed: 5, openFiles: 1), checks: .init(state: .passed, passed: 18), clash: .init(state: .none), main: .init(state: .open, branch: "main")),
                WorkRepo(id: "app", changes: .init(files: 1, added: 24, removed: 6, commits: 2), checks: .init(state: .passed, passed: 10), clash: .init(state: .none), main: .init(state: .open, branch: "main")),
                WorkRepo(id: "web", main: .init(state: .open, branch: "main")),
                WorkRepo(id: "notes", kind: "plain", changes: .init(files: 1)),
            ]
        )
        let facts = WorkFact.all(multiOpen)
        #expect(facts.first?.words == .lines(added: 64, removed: 11))
        #expect(facts.contains { $0.id == "checks" && $0.words == .text("28 passed") })
        #expect(facts.last?.words == .text("3 not in main"))
        let multiOpenWords = MainWords(multiOpen)
        #expect(multiOpenWords.notes.first == Copy.Main.openNote(commits: 2, files: 1, "main"))
        let multiSteps = multiOpenWords.steps.map(\.step)
        #expect(multiSteps.contains(.commit))
        #expect(multiSteps.contains(.check))
        #expect(multiSteps.contains(.prepareMerges))
        #expect(multiSteps.contains(.applyLocal))
        #expect(!multiSteps.contains(.merge))

        let landingWithOpenFile = Work(
            state: .working, why: "landing", line: "Comparing",
            landing: .init(step: "compare", line: "Comparing"),
            repos: [
                WorkRepo(id: "api", changes: .init(files: 1, openFiles: 1), checks: .init(state: .passed, passed: 10), main: .init(state: .open, branch: "main")),
                WorkRepo(id: "app", checks: .init(state: .passed, passed: 5), main: .init(state: .open, branch: "main")),
            ]
        )
        let landingWords = MainWords(landingWithOpenFile)
        #expect(landingWords.steps.first(where: { $0.step == .commit })?.mark == .working)
        #expect(landingWords.steps.contains { $0.step == .check })

        let multiInMainNoTopMain = Work(
            state: .done, why: "in_main", line: "Merged",
            repos: [
                WorkRepo(id: "alpha", checks: .init(state: .passed, passed: 2), main: .init(state: .inMain, branch: "main", lines: 0)),
                WorkRepo(id: "api", checks: .init(state: .passed, passed: 18), main: .init(state: .inMain, branch: "main", lines: 40)),
                WorkRepo(id: "app", checks: .init(state: .passed, passed: 8), main: .init(state: .inMain, branch: "main", lines: 24)),
            ]
        )
        let noTopWords = MainWords(multiInMainNoTopMain)
        #expect(noTopWords.title == "All 64 lines in main across 3 repositories")
        #expect(noTopWords.facts.contains { $0.title == Copy.Main.checked && $0.value == Copy.Main.checkedValue(28) })

        let multiInMain = Work(
            state: .done, why: "in_main", line: "All 64 lines in main",
            main: .init(state: .inMain, branch: "main", lines: 64),
            repos: [
                WorkRepo(id: "api", main: .init(state: .inMain, branch: "main", lines: 40)),
                WorkRepo(id: "app", main: .init(state: .inMain, branch: "main", lines: 24)),
                WorkRepo(id: "web", main: .init(state: .inMain, branch: "main", lines: 0)),
            ]
        )
        #expect(MainWords(multiInMain).title == "All 64 lines in main across 3 repositories")

        let multiLost = Work(
            state: .needsYou, why: "lost", line: "5 lines missing from main in app",
            main: .init(state: .lost, branch: "main", missing: 7),
            repos: [
                WorkRepo(id: "api", main: .init(state: .lost, branch: "main", missing: 2)),
                WorkRepo(id: "app", main: .init(state: .lost, branch: "main", missing: 5)),
            ]
        )
        #expect(MainWords(multiLost).title == "5 lines missing from main in app")
        #expect(MainWords(multiLost).notes == [Copy.Main.lostNote(5)])

        let partialNotLanded = Work(
            state: .needsYou, why: "not_landed", line: "api merged, app didn’t",
            main: .init(state: .open, branch: "main"),
            repos: [
                WorkRepo(id: "api", main: .init(state: .inMain, branch: "main")),
                WorkRepo(id: "app", main: .init(state: .open, branch: "main")),
            ]
        )
        let partialWords = MainWords(partialNotLanded)
        #expect(partialWords.title == "api merged, app didn’t")
        #expect(partialWords.notes.isEmpty)
        #expect(partialWords.steps.isEmpty)

        let multiUnclear = Work(
            state: .done, why: "in_main", line: "Merged",
            main: .init(state: .unclear, branch: "main", missing: 1),
            repos: [
                WorkRepo(id: "api", main: .init(state: .inMain, branch: "main")),
                WorkRepo(id: "app", main: .init(state: .unclear, branch: "main", missing: 1)),
            ]
        )
        #expect(MainWords(multiUnclear).title == "Merged, couldn’t verify all lines in app")

        let pushRefused = Work(
            state: .needsYou, why: "not_landed", line: "Pushed api, app push refused",
            main: .init(state: .inMain, branch: "main", lines: 64),
            repos: [
                WorkRepo(id: "api", main: .init(state: .inMain), pushState: "pushed"),
                WorkRepo(id: "app", main: .init(state: .inMain), pushState: "refused", pushError: "protected"),
            ]
        )
        #expect(MainWords(pushRefused).title == "Pushed api, app push refused")
    }

    @Test func copyMultiFollowsVoiceRules() {
        let lines = [
            Copy.Multi.repositories(1),
            Copy.Multi.repositories(3),
            Copy.Multi.inCopy("harbor, Codex", count: 3),
            Copy.Multi.plainHeader("harbor, Codex", count: 3),
            Copy.Multi.changesSummary(changed: 2, unchanged: 1),
            Copy.Multi.changesSummary(changed: 0, unchanged: 3),
            Copy.Multi.readyToMerge(ready: 2, total: 3),
            Copy.Multi.commitMessageFor("api"),
            Copy.Multi.cleanRow("web", branch: "main"),
            Copy.Multi.noRemote,
            Copy.Multi.plainRow("notes", files: 1),
            Copy.Multi.readOnlyRow("vendor"),
            Copy.Multi.readOnlyNote,
            Copy.Multi.commitAll,
            Copy.Multi.commit,
            Copy.Multi.committing,
            Copy.Multi.merging,
            Copy.Multi.pushing,
            Copy.Multi.pushAll,
            Copy.Multi.openPullRequest,
            Copy.Multi.openPullRequests,
            Copy.Multi.commitPartial(committed: ["api"], failedName: "app", detail: "billing.env may contain secrets"),
            Copy.Multi.pushPartial(pushed: ["api"], refusedName: "app", detail: "protected branch"),
            Copy.Multi.pushRefusedNote(["api"]),
            Copy.Multi.retryRepo("app"),
            Copy.Multi.notInCount("main", count: 3),
            Copy.Multi.allInMain(64, branch: "main", repos: 3),
            Copy.Multi.unclearIn("app"),
            Copy.Multi.lostIn(3, branch: "main", repo: "app"),
            Copy.Multi.prepareMerges,
            Copy.Multi.confirmMergeTitle(3),
            Copy.Multi.confirmMergeNote,
            Copy.Multi.confirmMergeTargetsNote,
            Copy.Multi.confirmMergeButton(3),
            Copy.Multi.confirmPushTitle(2),
            Copy.Multi.confirmPushNote,
            Copy.Multi.confirmPushTargetsNote,
            Copy.Multi.confirmPushButton(2),
            Copy.Multi.openAsDraft,
            Copy.Multi.undoMerge,
            Copy.Multi.undoChanges,
            Copy.Multi.revertMerged,
            Copy.Multi.retryRemaining,
            Copy.Multi.undoMergeTitle,
            Copy.Multi.undoMergeSafeTitle,
            Copy.Multi.undoMergeNote,
            Copy.Multi.undoMergeSafeNote,
            Copy.Multi.confirmUndoTargetsNote,
            Copy.Multi.undoBlockedPushed(repo: "api", remote: "origin"),
            Copy.Multi.undoNothingMerged,
            Copy.Multi.undoWhileWorking,
            Copy.Multi.undoWhileVerifying,
            Copy.Multi.undoNotMultiRepo,
            Copy.Multi.undoRefusedMoved(repo: "api"),
            Copy.Multi.missingLandingID,
            Copy.Multi.missingExpectedTip,
            Copy.Multi.missingMessage,
            Copy.Multi.missingPRTitle,
            Copy.Multi.relatedPullRequests,
            Copy.Multi.repositoriesHeading,
            Copy.Multi.saveRepositories,
            Copy.Multi.discoveryNote(2),
            Copy.Multi.readOnlySwitch,
            Copy.Multi.changeOnMac,
            Copy.Multi.submoduleLabel,
            Copy.Multi.plainFolderLabel,
            Copy.Multi.localOnlyLabel,
            Copy.Multi.includedLabel,
            Copy.Multi.notIncludedLabel,
            Copy.Multi.showDetails,
            Copy.Multi.hideDetails,
            Copy.Multi.cachedOffline,
            Copy.Multi.checkingRepos,
            Copy.Multi.clashSameLines,
            Copy.Multi.showMissingLines,
            Copy.Multi.hideMissingLines,
            Copy.Multi.unchangedShowAll(196),
            Copy.Multi.showAll(200),
            Copy.Multi.showFewer,
        ]
        let banned = ["worktree", "reflog", "cherry-pick", "staging area", "hunk", "rebase", "conflict"]
        for line in lines {
            #expect(!line.contains("\u{2014}"))
            #expect(!line.contains("--"))
            #expect(!line.contains("!"))
            #expect(!line.contains("\u{00B7}"))
            #expect(!line.contains("|"))
            #expect(!line.contains("/"))
            let lower = line.lowercased()
            for word in banned {
                #expect(!lower.contains(word), "Banned word \(word) in \(line)")
            }
            #expect(lower.range(of: #"\b(repo|head|land)\b"#, options: .regularExpression) == nil, "Banned term in \(line)")
        }
    }
}


@Test func repositoryApprovalKeepsTheReviewedTips() throws {
    let data = Data(#"{"id":"api","tip":"source","tree":"tree","target_tip":"target","landing_state":"merged"}"#.utf8)
    let work = try JSONDecoder().decode(WorkRepo.self, from: data)
    let files = try JSONDecoder().decode(RepoChanges.self, from: data)
    #expect(work.tip == "source" && files.tip == work.tip)
    #expect(work.tree == "tree" && files.tree == work.tree)
    #expect(work.targetTip == "target" && files.targetTip == work.targetTip)
    #expect(work.landingState == "merged" && files.landingState == work.landingState)
    let old = try JSONDecoder().decode(RepoChanges.self, from: Data(#"{"id":"api"}"#.utf8))
    #expect(old.tip == nil && old.targetTip == nil && old.landingState == nil)
}

extension MultiRepoTests {
    @Test func sessionRepoSelectionTravelsOnlyWithItsProject() throws {
        var selection = SessionRepositories()
        let available = ["api", "web"]
        selection.toggle("web", in: "/app", available: available)
        selection.toggle("api", in: "/app", available: available)
        let draft = QueuedStart.Draft(folder: "/app", text: "test", repositories: selection)
        #expect(draft.repositories.ids(in: "/other") == nil)
        let request = CreateSessionRequest(
            title: nil, workspacePath: draft.folder, modelID: "local", reasoningEffort: .medium,
            agentMode: .agent, contextLength: 0, autoApprove: false, repos: draft.repositories.ids(in: draft.folder)
        )
        let encoded = try JSONEncoder().encode(request)
        let json = try #require(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
        #expect(json["repos"] as? [String] == ["api"])
        #expect(try JSONDecoder().decode(CreateSessionRequest.self, from: encoded).repos == ["api"])
        let program = try JSONDecoder().decode(ProjectProgram.self, from: Data(#"{"pid":42,"repo_id":"api"}"#.utf8))
        #expect(program.repoID == "api")
        #expect(try JSONDecoder().decode(ProjectProgram.self, from: Data(#"{"pid":42}"#.utf8)).repoID == nil)
    }
}
