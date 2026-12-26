import XCTest
@testable import Phone

private struct Credentials: WidgetConnectionReading {
    let credentials: WidgetConnectionCredentials
    func load() -> WidgetConnectionCredentials? { credentials }
}

extension ContractTests {
    func testBatchApprovalAndStaleAnswer() async throws {
        let pending = try await api.fetchPending()
        let merge = try XCTUnwrap(pending.externalRequests.first)
        XCTAssertEqual(merge.kind, .bringIn)
        XCTAssertEqual(merge.message, "Add peaches")
        let denied = try await api.resolveExternal(merge, with: .reject)
        XCTAssertEqual(denied.started, false)
        let primary = try XCTUnwrap(pending.approvals.first { $0.id == "pear" })
        let others = try XCTUnwrap(pending.sameInProject[primary.id])
        XCTAssertEqual(Set(others.map(\.title)), ["Peach", "Plum"])
        let second = try XCTUnwrap(others.first { $0.title == "Plum" })
        let detail = try await api.fetchSessionDetail(id: primary.sessionID)
        let shown = try XCTUnwrap(detail.session.work)
        XCTAssertEqual(shown.asks?.sameCount, 2)
        let answer = try await api.carryOut(.allow, sessionID: primary.sessionID, shown: shown, alsoAsks: [second.id])
        XCTAssertNil(try XCTUnwrap(answer).asks)
        do {
            _ = try await api.carryOut(.allow, sessionID: primary.sessionID, shown: shown)
            XCTFail("Accepted an old approval")
        } catch let APIError.refused(message, current) {
            XCTAssertFalse(message.isEmpty)
            XCTAssertNil(current.asks)
        }
        let remaining = try await api.fetchPending()
        XCTAssertEqual(remaining.approvals.map(\.id), ["peach"])
        XCTAssertTrue(remaining.sameInProject.isEmpty)
        XCTAssertTrue(remaining.externalRequests.isEmpty)
    }

    func testWidgetAndDecision() async throws {
        let id = try await make()
        let widget = WidgetClient(credentialsStore: Credentials(credentials: helper.widgetCredentials))
        let socket = SessionSocket(sessionID: id, apiClient: api)
        socket.start()
        defer { socket.disconnect() }
        try await wait("history") { socket.hasHistory }
        let sent = await socket.sendMessage(content: "write", images: [])
        XCTAssertTrue(sent)
        try await wait("request") { !socket.pendingApprovals.isEmpty }
        let glance = try await widget.fetchGlance()
        XCTAssertEqual(glance.top?.sessionID, id)
        XCTAssertEqual(glance.top?.title, "Orchard")
        try await widget.pinSession(id: id, pinned: true)
        let before = try await api.fetchSessionDetail(id: id)
        XCTAssertTrue(before.session.pinned)
        let updated = try await api.carryOut(.allow, sessionID: id, shown: before.session.work)
        XCTAssertNotNil(updated)
        try await wait("written") { socket.lastRun != nil && socket.agentState == .idle }
        let turn = try XCTUnwrap(socket.messages.first { $0.role == .user })
        let preview = try await api.lookBack(sessionID: id, messageID: turn.id)
        XCTAssertTrue(preview.files.contains { $0.path == "hello.txt" })
        let restored = try await api.goBack(sessionID: id, messageID: turn.id)
        XCTAssertEqual(restored.files, preview.files)
        XCTAssertFalse(FileManager.default.fileExists(atPath: helper.project.appendingPathComponent("hello.txt").path))
    }

    private func editNotes() async throws -> (String, ChangedFileItem) {
        let id = try await make()
        let files = FilesCalls(api)
        let key = FileKey(place: .session(id), path: "notes.txt")
        let opened = try await files.open(key, asText: true)
        let result = try await files.save(key, "Pears\n", basedOn: opened.version, base: opened.text)
        guard case .saved = result else { throw URLError(.badServerResponse) }
        let changes = try await api.fetchSessionChanges(sessionID: id)
        return (id, try XCTUnwrap(changes.files.first { $0.path == key.path }))
    }

    func testParts() async throws {
        let (id, file) = try await editNotes()
        let hash = try XCTUnwrap(file.contentHash)
        let mark = try await api.setFileFine(sessionID: id, path: file.path, contentHash: hash, fine: true)
        XCTAssertTrue(mark.isFine)
        XCTAssertEqual(mark.contentHash, hash)
        let part = try XCTUnwrap(file.parts.first)
        let target = try XCTUnwrap(PartActionTarget(file: file, part: part))
        let excluded = try await api.setPartIncluded(sessionID: id, target, included: false)
        XCTAssertEqual(excluded.excludedParts[file.path], [part.id])
        _ = try await api.setPartIncluded(sessionID: id, target, included: true)
        let undo = try await api.undoPart(sessionID: id, target)
        XCTAssertTrue(undo.files.isEmpty)
        let notes = try String(contentsOf: helper.project.appendingPathComponent(file.path), encoding: .utf8)
        XCTAssertEqual(notes, "Read me\n")
    }

    func testReviewAndChecks() async throws {
        let (id, _) = try await editNotes()
        let review = try await api.startReview(sessionID: id, agentID: "claude")
        XCTAssertEqual(review.state, .running)
        let cancelled = try await api.cancelReview(sessionID: id)
        XCTAssertEqual(cancelled.state, .cancelled)
        let checks = try await api.chooseChecks(sessionID: id, [])
        XCTAssertNotNil(checks)
        let stopped = try await api.stopChecks(sessionID: id)
        XCTAssertNotNil(stopped)
        let landing: WorkAnswer = try await api.send(method: "DELETE", path: "/api/sessions/\(id)/land", timeout: 30)
        XCTAssertNotNil(landing.work)
    }

    private func committedCopy() async throws -> SessionSummary {
        let copy = try await api.createSession(.init(
            title: "Fruit", workspacePath: path, agentID: "claude", ownCopy: true, modelID: "default",
            reasoningEffort: .medium, agentMode: .agent, contextLength: 8192, autoApprove: false
        ))
        XCTAssertTrue(copy.isInCopy)
        let files = FilesCalls(api)
        let key = FileKey(place: .session(copy.id), path: "notes.txt")
        let opened = try await files.open(key, asText: true)
        _ = try await files.save(key, "Pears\n", basedOn: opened.version, base: opened.text)
        let commit = try await api.commit(sessionID: copy.id, message: "Count pears", push: false)
        XCTAssertFalse(commit.commit.isEmpty)
        return copy
    }

    func testExternalMerge() async throws {
        let copy = try await committedCopy()
        try await wait("merge offered") {
            try await self.api.fetchSessionDetail(id: copy.id).session.work?.next?.action == .land
        }
        try await wait("external request") {
            try await !self.api.fetchPending().externalRequests.isEmpty
        }
        let pending = try await api.fetchPending()
        let request = try XCTUnwrap(pending.externalRequests.first)
        XCTAssertEqual(request.sessionID, copy.id)
        XCTAssertEqual(request.message, "Count pears")
        let result = try await api.resolveExternal(request, with: .approve)
        XCTAssertEqual(result.started, true)
        try await wait("merged") {
            try await self.api.fetchSessionDetail(id: copy.id).session.work?.next?.action == .cleanUp
        }
        let remaining = try await api.fetchPending()
        XCTAssertTrue(remaining.externalRequests.isEmpty)
    }

    func testLanding() async throws {
        let copy = try await committedCopy()
        try await wait("merge offered") {
            try await self.api.fetchSessionDetail(id: copy.id).session.work?.next?.action == .land
        }
        let original = helper.project.appendingPathComponent("notes.txt")
        let before = try Data(contentsOf: original)
        let asked = expectation(description: "Show this session before merging")
        SurePrompt.presenter = { question in
            let answer = try await confirmForTest(question)
            XCTAssertEqual(answer?.tasks?.first?.id, copy.id)
            XCTAssertEqual(answer?.tasks?.first?.branch, "main")
            XCTAssertNotNil(answer?.code)
            asked.fulfill()
            throw CancellationError()
        }
        do {
            _ = try await api.landRepos(sessionID: copy.id, .init())
            XCTFail("Merged after Cancel")
        } catch is CancellationError {}
        await fulfillment(of: [asked], timeout: 2)
        XCTAssertEqual(try Data(contentsOf: original), before)
        SurePrompt.presenter = confirmForTest
        let landing = try await api.landRepos(sessionID: copy.id, .init())
        XCTAssertNotNil(landing?.landing)
        try await wait("merged") {
            try await self.api.fetchSessionDetail(id: copy.id).session.work?.next?.action == .cleanUp
        }
        let cleaned = try await api.cleanUpSession(id: copy.id)
        XCTAssertEqual(cleaned?.state, .done)
        XCTAssertFalse(FileManager.default.fileExists(atPath: copy.workspacePath))
    }

    func testGitCopy() async throws {
        let copy = try await committedCopy()
        try await api.push(sessionID: copy.id)
        let pr = try await api.openPullRequest(sessionID: copy.id, title: "Harvest", body: "Fruit", isDraft: true)
        XCTAssertEqual(pr.number, 3)
        try await wait("branch on the project page") {
            let picture = try await self.api.fetchProject(path: self.path)
            return !picture.isLooking && !picture.pieces.isEmpty
        }
        let picture = try await api.fetchProject(path: path)
        let row = try XCTUnwrap(picture.pieces.first)
        let detail = try await api.fetchPiece(row.id, project: path)
        XCTAssertEqual(detail.id, row.id)
        XCTAssertTrue(detail.commits.contains { $0.title == "Count pears" })
        let clash = try await api.fetchClash(sessionID: copy.id, with: nil)
        XCTAssertTrue(clash.places.isEmpty)
        let branch = try await api.bringBack(sessionID: copy.id)
        XCTAssertEqual(branch, "main")
        let notes = try String(contentsOf: helper.project.appendingPathComponent("notes.txt"), encoding: .utf8)
        XCTAssertEqual(notes, "Pears\n")
    }
}
