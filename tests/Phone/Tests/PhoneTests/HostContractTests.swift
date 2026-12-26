import XCTest
@testable import Phone

extension ContractTests {
    func testGitDraftAndHistory() async throws {
        let id = try await make()
        let draft = try await api.draftGitText(sessionID: id, kind: .branch)
        XCTAssertFalse(draft.title.isEmpty)
        XCTAssertNotNil(draft.source)
        let head = try await api.fetchWhyLine(path: path, file: "notes.txt", line: 1, sessionID: id)
        XCTAssertEqual(head.file, "notes.txt")
        XCTAssertEqual(head.line, 1)
        try await wait("line history") {
            let line = try await self.api.fetchWhyLine(path: self.path, file: "notes.txt", line: 1)
            guard !line.isLooking else { return false }
            XCTAssertEqual(line.author, "Test")
            XCTAssertEqual(line.commit?.count, 40)
            return true
        }
    }

    func testMissingRequestIsNotAnOldHelper() async throws {
        let id = try await make()
        let work = PullRequestWork(sessionID: id, client: api)
        await work.load()
        XCTAssertFalse(work.isUnsupported)
        XCTAssertNotNil(work.problem)
    }

    func testPullRequest() async throws {
        let list = try await api.fetchProjectRequests(path: path, view: .open)
        let row = try XCTUnwrap(list.requests.first)
        XCTAssertEqual(row.title, "Harvest")
        let opened = try await api.openPullRequestSession(path: path, number: row.number)
        let session = try XCTUnwrap(opened.session)
        XCTAssertTrue(session.title.contains(row.title))
        let detail = try await api.fetchPullRequest(sessionID: session.id)
        XCTAssertEqual(detail.request?.title, row.title)
        XCTAssertEqual(detail.request?.body, "Collect pears")
        XCTAssertEqual(detail.headSHA, row.headSHA)
        XCTAssertEqual(detail.threads.first?.body, "More pears")
        let thread = try XCTUnwrap(detail.threads.first)
        XCTAssertTrue(thread.outdated)
        XCTAssertEqual(thread.line, 1)
        XCTAssertNil(thread.currentLine)
        let check = try XCTUnwrap(detail.checks.first)
        XCTAssertEqual(check.conclusion ?? check.state, "passed")
        XCTAssertEqual(detail.checks.first?.workflowName, "Tests")
        XCTAssertEqual(detail.reviewers, ["Tim"])
        let watched = try await api.performPullRequestAction(sessionID: session.id, action: .watch, body: .init(enabled: true))
        XCTAssertTrue(watched.watchAutoFix)
    }

    func testProjectHost() async throws {
        let issue = try await api.createProjectIssue(.init(path: path, title: "Count", body: "How many", labels: ["new"]))
        XCTAssertEqual(issue.labels, ["new"])
        let list = try await api.fetchProjectIssues(path: path, query: "Count")
        XCTAssertEqual(list.issues.first?.bodyExcerpt, "How many")
        XCTAssertEqual(list.issues.first?.number, issue.number)
        let changed = try await api.updateProjectIssue(number: issue.number, .init(path: path, state: "closed"))
        XCTAssertEqual(changed.state, "closed")
        let repo = try await api.publishProject(.init(path: path, name: "orchard", visibility: .private))
        XCTAssertEqual(repo.name, "orchard")
        XCTAssertEqual(repo.visibility, "private")
    }
}
