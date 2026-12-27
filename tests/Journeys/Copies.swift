import XCTest

extension Journeys {
    func repository(_ path: URL) throws {
        try "old\n".write(to: path.appending(path: "hello.txt"), atomically: true, encoding: .utf8)
        for args in [["init", "-q", "-b", "main"], ["config", "user.email", "test@example.invalid"],
                     ["config", "user.name", "Test"], ["add", "."], ["commit", "-qm", "Begin"]] {
            try git(args, at: path)
        }
    }

    func git(_ args: [String], at path: URL) throws {
        let git = Process()
        git.executableURL = URL(fileURLWithPath: environment["PATH"]!.components(separatedBy: ":")[0] + "/git")
        git.arguments = args
        git.environment = environment
        git.currentDirectoryURL = path
        try git.run()
        git.waitUntilExit()
        guard git.terminationStatus == 0 else { throw Failure("git \(args[0])") }
    }

    func change(_ value: String) throws {
        try value.write(to: programs.appending(path: "next-edit"), atomically: true, encoding: .utf8)
    }

    func contents(_ folder: URL) throws -> String {
        try String(contentsOf: folder.appending(path: "hello.txt"), encoding: .utf8)
    }

    func test04CheckRepairAndUndo() async throws {
        try repository(project)
        try await agent()
        let (conversation, chat) = try await begin("silent edit", copy: true)
        let id = conversation.id
        try await answer("silent edit", conversation, chat)
        try await agree(id, .ready, "no_checks")
        XCTAssertEqual(try contents(project), "old\n")
        let checks = conversation.checks
        await checks.look()
        checks.startChoosing()
        checks.own = "cat hello.txt && grep -qx repaired hello.txt"
        await checks.choose()
        XCTAssertNil(checks.problem)
        let failed = try await agree(id, .needsYou, "checks_failed")
        XCTAssertEqual(failed.next?.action, .fixChecks)
        await checks.look()
        let result = try XCTUnwrap(checks.list?.chosen.first?.result)
        guard result.state == .failed else { throw Failure("Check did not run: \(result.state)") }
        XCTAssertTrue(result.output.contains("new"), "No check output: \(result)")
        try change("repaired\n")
        let fixing = await conversation.steps.run(.fixChecks, work: failed)
        XCTAssertTrue(fixing)
        let checked: Work
        do {
            checked = try await agree(id, .ready, "checked")
        } catch {
            await checks.look()
            throw Failure("\(error), last check \(String(describing: checks.list?.chosen.first?.result))")
        }
        XCTAssertEqual(checked.next?.action, .land)
        let before = confirmations
        let sent = await chat.steps.run(.land, work: checked)
        XCTAssertTrue(sent)
        XCTAssertEqual(confirmations, before + 1)
        let landed = try await agree(id, .done, "in_main")
        XCTAssertEqual(try contents(project), "repaired\n")
        let undo = try UndoMergeRequest(landingID: XCTUnwrap(landed.landingID), expectedTips: XCTUnwrap(landed.undoTips))
        _ = await conversation.main.undo(undo, sessionID: id)
        XCTAssertNil(conversation.main.problem)
        XCTAssertEqual(try contents(project), "old\n")
    }
}
