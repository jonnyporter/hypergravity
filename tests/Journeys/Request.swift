import XCTest

extension Journeys {
    func test19PullRequest() async throws {
        try repository(project)
        let origin = folder.appending(path: "origin.git")
        try git(["init", "-q", "--bare", "-b", "main", origin.path], at: project)
        try git(["remote", "add", "origin", origin.path], at: project)
        try git(["push", "-q", "origin", "main"], at: project)
        try await agent()
        let (conversation, chat) = try await begin("silent edit", copy: true)
        try await answer("silent edit", conversation, chat)
        let id = conversation.id
        try await agree(id, .ready, "no_checks")
        let box = conversation.git
        await box.look()
        box.message = "Change the greeting"
        let saved = await box.commit(thenPush: false)
        XCTAssertTrue(saved, box.problem ?? "")
        let request = await box.openPullRequest(title: "A greeting", body: "First version", isDraft: false)
        XCTAssertEqual(request?.number, 214, box.problem ?? "")
        let failed = try await agree(id, .needsYou, "checks_failed")
        XCTAssertEqual(failed.request?.number, 214)
        try change("repaired\n")
        chat.draft = "fix the tests"
        chat.send()
        try await answer("fix the tests", conversation, chat)
        try await agree(id, .ready, "no_checks")
        await box.look()
        box.message = "Repair the greeting"
        let pushed = await box.commit(thenPush: true)
        XCTAssertTrue(pushed, box.problem ?? "")
        try await agree(id, .ready, "request_open")
        try Data().write(to: folder.appending(path: "merged"))
        try await agree(id, .done, "in_main")
    }
}
