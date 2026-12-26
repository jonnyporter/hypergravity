import XCTest
@testable import Phone

extension ContractTests {
    func testGroup() async throws {
        _ = try await make()
        let events = EventsSocket(client: api)
        events.start()
        defer { events.stop() }
        try await wait("group socket") { events.mode == .socket }
        var draft = try await api.proposeGroup(.init(
            project: path, planSteps: [.init(title: "Read the notes"), .init(title: "Count the pears")]
        ))
        XCTAssertEqual(draft.parts.count, 2)
        draft.title = "Harvest"
        for index in draft.parts.indices {
            draft.parts[index].agentID = "claude"
            draft.parts[index].modelID = "default"
            draft.parts[index].touches = ["notes.txt"]
            draft.parts[index].after = []
        }
        let saved = try await api.createGroup(draft)
        XCTAssertEqual(saved.title, "Harvest")
        let first = try XCTUnwrap(saved.parts.first)
        let second = try XCTUnwrap(saved.parts.last)
        XCTAssertEqual(first.clashWith, [second.id])
        XCTAssertEqual(second.clashWith, [first.id])
        let changed = try await api.updateGroup(id: saved.id, .init(title: "Orchard", parts: saved.parts))
        XCTAssertEqual(changed.title, "Orchard")
        let list = try await api.fetchGroups()
        XCTAssertTrue(list.contains { $0.id == saved.id })
        let detail = try await api.fetchGroup(id: saved.id)
        XCTAssertEqual(detail.parts.first?.agentID, "claude")
        events.seed(groups: [detail])
        let started = try await api.startGroup(id: saved.id)
        XCTAssertNotEqual(started.state, "draft")
        try await wait("parts to merge") {
            try await self.api.fetchGroup(id: saved.id).state == "ready"
        }
        let landed = try await api.landGroup(id: saved.id)
        XCTAssertEqual(landed.state, "landed")
        XCTAssertEqual(landed.parts.map(\.stage), ["landed", "landed"])
        try await wait("group landing event") { events.groups.first?.state == "landed" }
        XCTAssertEqual(events.mode, .socket)
        XCTAssertEqual(events.groups.first?.title, "Orchard")
        XCTAssertEqual(events.groups.first?.line, landed.line)
    }

    func testRace() async throws {
        _ = try await make()
        _ = try await api.fetchAgents(again: true)
        let events = EventsSocket(client: api)
        var received = [String]()
        events.onRaceUpdated = { received.append($0.id) }
        events.start()
        defer { events.stop() }
        try await wait("race socket") { events.mode == .socket }
        let race = try await api.createRace(.init(
            project: path, prompt: "hello", agents: [.init(agentID: "claude"), .init(agentID: "codex")]
        ))
        XCTAssertEqual(Set(race.entries.map(\.agentID)), ["claude", "codex"])
        let detail = try await api.fetchRace(id: race.id)
        XCTAssertEqual(detail.baseCommit, race.baseCommit)
        let winner = try XCTUnwrap(detail.entries.first?.sessionID)
        let kept = try await api.keepRace(id: race.id, sessionID: winner)
        XCTAssertEqual(kept.keptSessionID, winner)
        try await wait("race event") { received.contains(race.id) }
        let loser = try XCTUnwrap(detail.entries.first { $0.sessionID != winner }?.sessionID)
        try await wait("other worker to finish") {
            let session = try await self.api.fetchSessionDetail(id: loser).session
            return session.lastRun != nil && session.activeState == .idle
        }
        events.seed(race: kept)
        let final = try await api.removeRaceLoser(id: race.id, confirm: true)
        XCTAssertTrue(final.loserRemoved)
        XCTAssertTrue(final.entries.contains { $0.sessionID != winner && $0.copyRemoved })
        try await wait("copy removal on the other device") {
            events.races[race.id]?.entries.first { $0.sessionID == loser }?.copyRemoved == true
        }
        XCTAssertFalse(try XCTUnwrap(events.races[race.id]?.keptEntry).copyRemoved)
        XCTAssertEqual(events.mode, .socket)
    }

    func testBranchAndCommit() async throws {
        let id = try await make()
        let branch = try await api.makeBranch(sessionID: id, name: "fruit")
        XCTAssertTrue(branch.contains("fruit"))
        let files = FilesCalls(api)
        let notes = FileKey(place: .session(id), path: "notes.txt")
        let opened = try await files.open(notes, asText: true)
        let result = try await files.save(notes, "Green", basedOn: opened.version, base: opened.text)
        guard case .saved = result else { return XCTFail("Save failed") }
        let changed = try await api.fetchSessionChanges(sessionID: id, ignoreSpace: true)
        XCTAssertTrue(changed.files.contains { $0.path == "notes.txt" })
        let saved = try await api.commit(sessionID: id, message: "Describe the pear", push: false)
        XCTAssertFalse(saved.commit.isEmpty)
        let clean = try await api.fetchSessionChanges(sessionID: id)
        XCTAssertTrue(clean.files.isEmpty)
    }
}
