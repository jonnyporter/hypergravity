import XCTest

extension Journeys {
    func test09Night() async throws {
        try repository(project)
        try await agent()
        let client = try XCTUnwrap(mac.client)
        for prompt in ["one", "ask", "three", "four"] {
            _ = try await client.addNightTask(.init(project: project.path, prompt: prompt, preferredAgent: "codex"))
        }
        let plan = try await client.fetchNightPlan()
        XCTAssertEqual(plan.items.count, 4)
        _ = try await client.startNight(planHash: plan.planHash)
        // A shift can run one job at a time. Check that each job makes
        // progress before starting the separate wait for the saved report.
        for count in 1...4 {
            try await until("Night Shift answers or asks about job \(count)") {
                let sessions = try await client.fetchSessions()
                return sessions.filter { $0.work?.why == "answered" || $0.work?.why == "question" }.count >= count
            }
        }
        try await until("morning report") {
            guard let report = try? await client.fetchNightReport(shiftID: nil) else { return false }
            return report.endedAt != nil
        }
        let morning = try await client.fetchNightReport(shiftID: nil)
        let remote = try await phone.apiClient!.fetchNightReport(shiftID: morning.shiftID)
        let report = try await hyg("night", "report", morning.shiftID, "--json")
        XCTAssertEqual(try JSONDecoder().decode(NightReport.self, from: report), morning)
        XCTAssertEqual(morning, remote)
        XCTAssertEqual(morning.ready.count, 3)
        XCTAssertEqual(morning.needsYou.count, 1)
        XCTAssertTrue(morning.notDone.isEmpty)
        let item = try XCTUnwrap(morning.needsYou.first)
        XCTAssertFalse(item.question.isEmpty)
        let stuck = try XCTUnwrap(item.sessionID)
        let listed = try await rows()
        XCTAssertEqual(listed.count, 4)
        XCTAssertTrue(listed.contains { $0.id == stuck })
        _ = try await phone.apiClient!.markNightReportSeen()
        let read = try await client.fetchNightReport(shiftID: nil)
        XCTAssertFalse(read.isUnread)
        let resume = try XCTUnwrap(mac.conversation(stuck))
        mac.hold(resume)
        await phone.refreshSessions()
        let row = try XCTUnwrap(phone.sessions.first { $0.id == stuck })
        let chat = try XCTUnwrap(ChatModel(session: row, appState: phone, tipJar: tips))
        chats.append(chat)
        chat.open()
        try await until("morning conversation opens") { chat.socket.hasHistory && resume.socket.hasHistory }
        let question = try XCTUnwrap(chat.socket.pendingQuestions.first)
        XCTAssertEqual(resume.socket.pendingQuestions.first?.id, question.id)
        try await agree(stuck, .needsYou, "question", count: 4)
        let sent = await chat.socket.answerQuestion(questionID: question.id, answer: "Red")
        XCTAssertTrue(sent)
        try await until("morning question gone") {
            chat.socket.pendingQuestions.isEmpty && resume.socket.pendingQuestions.isEmpty
        }
        try await answer("ask", resume, chat)
        let after = try await agree(stuck, .ready, "answered", count: 4)
        XCTAssertNil(after.asks)
    }

    func test13Limit() async throws {
        try await agent("claude")
        try await agent()
        let limit = programs.appending(path: "limit.txt")
        let until = Int(Date().timeIntervalSince1970) + 7200
        try "You've hit your usage limit|\(until)".write(to: limit, atomically: true, encoding: .utf8)
        let (conversation, chat) = try await begin("help", agent: "claude")
        let work = try await agree(conversation.id, .needsYou, "limit")
        try FileManager.default.removeItem(at: limit)
        let changed = await conversation.steps.run(.switch, work: work)
        XCTAssertTrue(changed)
        try await agree(conversation.id, .ready, "answered")
        let detail = try await chat.client.fetchSessionDetail(id: conversation.id)
        XCTAssertEqual(detail.session.agentID, "codex")
        XCTAssertEqual(detail.messages.last?.role, .assistant)
    }

    func test18ThreeRepositories() async throws {
        try await agent()
        for name in ["api", "web", "docs"] {
            let path = project.appending(path: name)
            try FileManager.default.createDirectory(at: path, withIntermediateDirectories: true)
            try repository(path)
        }
        let client = try XCTUnwrap(mac.client)
        let snapshot = try await client.fetchProjectRepos(path: project.path)
        let choices = snapshot.discoveredRepos.map { ProjectRepoChoice(id: $0.id, relPath: $0.relPath) }
        XCTAssertEqual(choices.count, 3)
        _ = try await client.updateProjectRepos(choices, path: project.path)
        let (conversation, chat) = try await begin("two repositories", copy: true)
        try await answer("two repositories", conversation, chat)
        let work = try await agree(conversation.id, .ready, "no_checks")
        let repos = try XCTUnwrap(work.repos)
        XCTAssertEqual(repos.count, 3)
        XCTAssertEqual(Set(repos.filter { ($0.changes?.files ?? 0) > 0 }.map(\.relPath)), ["api", "web"])
    }

}
