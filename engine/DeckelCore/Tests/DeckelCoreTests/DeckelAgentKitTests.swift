import Darwin
import Foundation
import DeckelAgentKit
import DeckelCore
import Testing

@Suite("DeckelCLI JSON Schemas, Checkpoints & Native MCP Server")
struct DeckelAgentKitTests {
    @Test("MCP JSON-RPC 2.0 handshake, tools/list, and tools/call for status, conflicts, checkpoints, gates, and kill deck")
    func mcpHandshakeAndToolRoundTrip() async throws {
        let fixture = try await TempGitFixture(name: "mcp-full")
        defer { fixture.cleanup() }

        let baseLines = (1...20).map { "line \($0): base" }.joined(separator: "\n") + "\n"
        try fixture.writeFile("app.swift", content: baseLines)
        try await fixture.commitAll("Initial commit")

        let wtB = try await fixture.addLinkedWorktree(folderName: "agent-b", branchName: "feat/agent-b")
        // Create overlapping edit on line 1 vs line 20
        var linesA = (1...20).map { "line \($0): base" }
        linesA[0] = "line 1: main edit"
        try fixture.writeFile("app.swift", content: linesA.joined(separator: "\n") + "\n", in: fixture.mainRepoURL)

        var linesB = (1...20).map { "line \($0): base" }
        linesB[19] = "line 20: agent-b edit"
        try fixture.writeFile("app.swift", content: linesB.joined(separator: "\n") + "\n", in: wtB)

        // Add an untracked file in main repo before checkpointing
        try fixture.writeFile("scratch.txt", content: "untracked before edit\n")

        // Without settings, stopping a process scans the default folder, which holds real repositories.
        try await DeckelCoordinator(baseDirectoryURL: fixture.storeDirURL).saveSettings(DeckelSettings(watchedRoots: [fixture.baseURL.path]))
        let server = try DeckelMCPServer(baseDirectoryURL: fixture.storeDirURL)

        // 1. initialize (2025-03-26)
        let initReq = """
        {"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"test-client","version":"1.0"}}}
        """
        let initRespData = try #require(await server.handleRawMessage(Data(initReq.utf8)))
        let initResp = try DeckelJSONCoding.makeDecoder().decode(JSONValue.self, from: initRespData)
        #expect(initResp["jsonrpc"] == .string("2.0"))
        #expect(initResp["id"] == .int(1))
        #expect(initResp["result"]?["protocolVersion"] == .string("2025-03-26"))
        #expect(initResp["result"]?["serverInfo"]?["name"] == .string("deckel"))

        // 2. notifications/initialized must return nil (no reply to notification)
        let notifReq = """
        {"jsonrpc":"2.0","method":"notifications/initialized"}
        """
        let notifResp = await server.handleRawMessage(Data(notifReq.utf8))
        #expect(notifResp == nil)

        // 3. ping
        let pingReq = """
        {"jsonrpc":"2.0","id":"ping-1","method":"ping"}
        """
        let pingRespData = try #require(await server.handleRawMessage(Data(pingReq.utf8)))
        let pingResp = try DeckelJSONCoding.makeDecoder().decode(JSONValue.self, from: pingRespData)
        #expect(pingResp["id"] == .string("ping-1"))
        #expect(pingResp["result"] == .object([:]))

        // 4. tools/list must expose all 9 required tools
        let listReq = """
        {"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}
        """
        let listRespData = try #require(await server.handleRawMessage(Data(listReq.utf8)))
        let listResp = try DeckelJSONCoding.makeDecoder().decode(JSONValue.self, from: listRespData)
        let toolsArray = try #require(listResp["result"]?["tools"]?.arrayValue)
        let toolNames = Set(toolsArray.compactMap { $0["name"]?.stringValue })
        let expectedTools: Set<String> = [
            "deckel_status",
            "deckel_conflicts",
            "deckel_landed",
            "deckel_checkpoint_create",
            "deckel_checkpoint_list",
            "deckel_checkpoint_restore",
            "deckel_run_gates",
            "deckel_kill_deck",
            "deckel_stop_process",
        ]
        #expect(toolNames == expectedTools)

        // 5. tools/call -> deckel_status
        let statusResp = try await callTool(
            server: server,
            id: 3,
            name: "deckel_status",
            arguments: .object(["paths": .array([.string(fixture.baseURL.path)])])
        )
        #expect(statusResp.isError == false)
        let statusPayload = try DeckelJSONCoding.makeDecoder().decode(StatusPayload.self, from: Data(statusResp.text.utf8))
        #expect(statusPayload.summary.repoCount == 1)
        #expect(statusPayload.summary.worktreeCount == 2)
        #expect(statusPayload.summary.conflictCount == 1)

        // 6. tools/call -> deckel_conflicts
        let conflictsResp = try await callTool(
            server: server,
            id: 4,
            name: "deckel_conflicts",
            arguments: .object(["paths": .array([.string(fixture.baseURL.path)])])
        )
        #expect(conflictsResp.isError == false)
        let conflictsPayload = try DeckelJSONCoding.makeDecoder().decode(ConflictsPayload.self, from: Data(conflictsResp.text.utf8))
        #expect(conflictsPayload.count == 1)
        #expect(conflictsPayload.conflicts.first?.paths == ["app.swift"])

        // 7. tools/call -> deckel_checkpoint_create (including untracked file)
        let cpCreateResp = try await callTool(
            server: server,
            id: 5,
            name: "deckel_checkpoint_create",
            arguments: .object([
                "path": .string(fixture.mainRepoURL.path),
                "label": .string("Before risky MCP refactor"),
            ])
        )
        #expect(cpCreateResp.isError == false)
        let cpCreatePayload = try DeckelJSONCoding.makeDecoder().decode(CheckpointCreatePayload.self, from: Data(cpCreateResp.text.utf8))
        let cpID = cpCreatePayload.checkpoint.id
        #expect(cpCreatePayload.checkpoint.deckelRef == "refs/deckel/checkpoints/\(cpID)")
        // Verify refs/deckel/checkpoints/<id> resolves in git
        let verifyDeckelRef = try await fixture.runGit(["rev-parse", "--verify", cpCreatePayload.checkpoint.deckelRef])
        #expect(verifyDeckelRef.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines) == cpCreatePayload.checkpoint.commitOID)

        // 8. tools/call -> deckel_checkpoint_list
        let cpListResp = try await callTool(
            server: server,
            id: 6,
            name: "deckel_checkpoint_list",
            arguments: .object(["path": .string(fixture.mainRepoURL.path)])
        )
        #expect(cpListResp.isError == false)
        let cpListPayload = try DeckelJSONCoding.makeDecoder().decode(CheckpointListPayload.self, from: Data(cpListResp.text.utf8))
        #expect(cpListPayload.count == 1)
        #expect(cpListPayload.checkpoints.first?.id == cpID)

        // Mutate repo & create extra untracked file, then preview & restore via MCP
        try fixture.writeFile("app.swift", content: "BROKEN REWRITE\n")
        try fixture.writeFile("rogue.txt", content: "rogue agent artifact\n")

        // 9. tools/call -> deckel_checkpoint_restore (dry_run: true)
        let dryRestoreResp = try await callTool(
            server: server,
            id: 7,
            name: "deckel_checkpoint_restore",
            arguments: .object([
                "path": .string(fixture.mainRepoURL.path),
                "checkpoint_id": .string(cpCreatePayload.checkpoint.deckelRef),
                "dry_run": .bool(true),
            ])
        )
        #expect(dryRestoreResp.isError == false)
        let dryPayload = try DeckelJSONCoding.makeDecoder().decode(CheckpointRestorePayload.self, from: Data(dryRestoreResp.text.utf8))
        #expect(dryPayload.dryRun == true)
        #expect(dryPayload.changes?.contains(where: { $0.path == "app.swift" && $0.kind == "modify" }) == true)
        #expect(dryPayload.changes?.contains(where: { $0.path == "rogue.txt" && $0.kind == "quarantine" }) == true)
        // Dry-run must not modify disk
        #expect(try fixture.readFile("app.swift") == "BROKEN REWRITE\n")

        // 10. tools/call -> deckel_checkpoint_restore (real restore)
        let realRestoreResp = try await callTool(
            server: server,
            id: 8,
            name: "deckel_checkpoint_restore",
            arguments: .object([
                "path": .string(fixture.mainRepoURL.path),
                "checkpoint_id": .string(cpID),
                "dry_run": .bool(false),
            ])
        )
        #expect(realRestoreResp.isError == false)
        let realPayload = try DeckelJSONCoding.makeDecoder().decode(CheckpointRestorePayload.self, from: Data(realRestoreResp.text.utf8))
        #expect(realPayload.dryRun == false)
        #expect(realPayload.verified == true)
        #expect(realPayload.safetyCheckpoint?.trigger == "preRestore")
        #expect(try fixture.readFile("app.swift").hasPrefix("line 1: main edit\n"))
        #expect(try fixture.readFile("scratch.txt") == "untracked before edit\n")
        #expect(!FileManager.default.fileExists(atPath: fixture.mainRepoURL.appendingPathComponent("rogue.txt").path))

        // 11. tools/call -> deckel_run_gates
        let gateResp = try await callTool(
            server: server,
            id: 9,
            name: "deckel_run_gates",
            arguments: .object([
                "path": .string(fixture.mainRepoURL.path),
                "command": .string("test -f scratch.txt && echo GATE_PASS_MCP"),
            ])
        )
        #expect(gateResp.isError == false)
        let gatePayload = try DeckelJSONCoding.makeDecoder().decode(GatesPayload.self, from: Data(gateResp.text.utf8))
        #expect(gatePayload.allPassed == true)
        #expect(gatePayload.runs.first?.logExcerpt.contains("GATE_PASS_MCP") == true)

        // 12. tools/call -> deckel_kill_deck
        let deckResp = try await callTool(
            server: server,
            id: 10,
            name: "deckel_kill_deck",
            arguments: .object([
                "paths": .array([.string(fixture.baseURL.path)]),
                "filter": .string("all"),
            ])
        )
        #expect(deckResp.isError == false)
        let deckPayload = try DeckelJSONCoding.makeDecoder().decode(KillDeckPayload.self, from: Data(deckResp.text.utf8))
        #expect(deckPayload.scannedRoots == [fixture.baseURL.path])

        // 13. tools/call -> deckel_stop_process without confirm: true must fail cleanly
        let unconfirmedStop = try await callTool(
            server: server,
            id: 11,
            name: "deckel_stop_process",
            arguments: .object([
                "pid": .int(Int64(Darwin.getpid())),
                "confirm": .bool(false),
            ])
        )
        #expect(unconfirmedStop.isError == true)
        #expect(unconfirmedStop.text.contains("confirmation_required"))

        // 14. tools/call -> deckel_stop_process with confirm: true on a live dummy child stops & verifies exit
        let dummy = Process()
        dummy.executableURL = URL(fileURLWithPath: "/bin/sleep")
        dummy.arguments = ["20"]
        try dummy.run()
        defer {
            if dummy.isRunning {
                _ = Darwin.kill(dummy.processIdentifier, SIGKILL)
                dummy.waitUntilExit()
            }
        }
        let stopChildResp = try await callTool(
            server: server,
            id: 12,
            name: "deckel_stop_process",
            arguments: .object([
                "pid": .int(Int64(dummy.processIdentifier)),
                "confirm": .bool(true),
                "verify": .bool(true),
            ])
        )
        #expect(stopChildResp.isError == false)
        let stopChildPayload = try DeckelJSONCoding.makeDecoder().decode(KillProcessPayload.self, from: Data(stopChildResp.text.utf8))
        #expect(stopChildPayload.signaled == true)
        #expect(stopChildPayload.signal == "SIGTERM")
        #expect(stopChildPayload.processExited == true)

        // 15. JSON-RPC error cases: parse error & unknown method
        let badJSONRespData = try #require(await server.handleRawMessage(Data("{broken".utf8)))
        let badJSON = try DeckelJSONCoding.makeDecoder().decode(JSONValue.self, from: badJSONRespData)
        #expect(badJSON["error"]?["code"] == .int(-32700))

        let unknownMethodData = try #require(await server.handleRawMessage(Data("{\"jsonrpc\":\"2.0\",\"id\":99,\"method\":\"does/not/exist\"}".utf8)))
        let unknownMethod = try DeckelJSONCoding.makeDecoder().decode(JSONValue.self, from: unknownMethodData)
        #expect(unknownMethod["error"]?["code"] == .int(-32601))
    }

    @Test("CLI --json schemas, flag placement, exit codes (0, 1, 2), schema self-discovery, and checkpoint round-trip")
    func cliJSONSchemasAndExitCodes() async throws {
        let fixture = try await TempGitFixture(name: "cli-json")
        defer { fixture.cleanup() }

        try fixture.writeFile("main.swift", content: "let version = 1\n")
        try await fixture.commitAll("Initial")

        // Without settings, stopping a process scans the default folder, which holds real repositories.
        try await DeckelCoordinator(baseDirectoryURL: fixture.storeDirURL).saveSettings(DeckelSettings(watchedRoots: [fixture.baseURL.path]))
        let runner = DeckelCLIRunner(defaultStoreURL: fixture.storeDirURL, currentExecutablePath: "/bin/sh")
        let decoder = DeckelJSONCoding.makeDecoder()

        // 1. deckel schema
        let schemaRes = await runner.run(arguments: ["schema"])
        #expect(schemaRes.exitCode == .success)
        let schema = try decoder.decode(DeckelSchemaPayload.self, from: Data(schemaRes.stdout.utf8))
        #expect(schema.tool == "deckel")
        #expect(schema.exitCodes["2"] != nil)
        #expect(schema.mcp.tools.count == 9)
        let cliNames = Set(schema.commands.map(\.name))
        for required in ["status", "worktrees", "conflicts", "checkpoint create", "checkpoint list", "checkpoint restore", "gates", "agents", "ports", "kill", "schema", "install-cli", "mcp"] {
            #expect(cliNames.contains(required))
        }

        // 2. deckel --json status (flag BEFORE subcommand)
        let statusRes = await runner.run(arguments: ["--json", "status", fixture.baseURL.path])
        #expect(statusRes.exitCode == .success)
        let statusEnv = try decoder.decode(CLIEnvelope<StatusPayload>.self, from: Data(statusRes.stdout.utf8))
        #expect(statusEnv.ok == true)
        #expect(statusEnv.command == "status")
        #expect(statusEnv.data.summary.repoCount == 1)

        // 3. deckel worktrees --json (flag AFTER subcommand)
        let wtRes = await runner.run(arguments: ["worktrees", fixture.baseURL.path, "--json"])
        #expect(wtRes.exitCode == .success)
        let wtEnv = try decoder.decode(CLIEnvelope<WorktreesPayload>.self, from: Data(wtRes.stdout.utf8))
        #expect(wtEnv.data.count == 1)

        // 4. deckel conflicts --json when clean -> exit 0
        let cleanConflictsRes = await runner.run(arguments: ["conflicts", fixture.baseURL.path, "--json"])
        #expect(cleanConflictsRes.exitCode == .success)
        let cleanConflictsEnv = try decoder.decode(CLIEnvelope<ConflictsPayload>.self, from: Data(cleanConflictsRes.stdout.utf8))
        #expect(cleanConflictsEnv.data.count == 0)

        // Create second linked worktree with conflicting edit -> conflicts exits 2!
        let wtB = try await fixture.addLinkedWorktree(folderName: "wt-b", branchName: "branch-b")
        try fixture.writeFile("main.swift", content: "let version = 2 // main\n", in: fixture.mainRepoURL)
        try fixture.writeFile("main.swift", content: "let version = 3 // branch-b\n", in: wtB)

        let conflictRes = await runner.run(arguments: ["--json", "conflicts", fixture.baseURL.path])
        #expect(conflictRes.exitCode == .findingsDetected)
        let conflictEnv = try decoder.decode(CLIEnvelope<ConflictsPayload>.self, from: Data(conflictRes.stdout.utf8))
        #expect(conflictEnv.ok == false)
        #expect(conflictEnv.exitCode == 2)
        #expect(conflictEnv.data.mergeConflictCount == 1)

        // 5. checkpoint create -> list -> restore (--dry-run + real) round-trip
        try fixture.writeFile("untracked-note.md", content: "saved in checkpoint\n")
        let cpCreateRes = await runner.run(arguments: [
            "checkpoint", "create", fixture.mainRepoURL.path,
            "--label", "CLI roundtrip",
            "--json",
        ])
        #expect(cpCreateRes.exitCode == .success)
        let cpCreateEnv = try decoder.decode(CLIEnvelope<CheckpointCreatePayload>.self, from: Data(cpCreateRes.stdout.utf8))
        let createdID = cpCreateEnv.data.checkpoint.id

        let cpListRes = await runner.run(arguments: ["checkpoint", "list", fixture.mainRepoURL.path, "--json"])
        #expect(cpListRes.exitCode == .success)
        let cpListEnv = try decoder.decode(CLIEnvelope<CheckpointListPayload>.self, from: Data(cpListRes.stdout.utf8))
        #expect(cpListEnv.data.checkpoints.contains(where: { $0.id == createdID }))

        try fixture.writeFile("main.swift", content: "let version = 999 // corrupted\n")
        let dryRes = await runner.run(arguments: [
            "checkpoint", "restore", String(createdID.prefix(8)), fixture.mainRepoURL.path,
            "--dry-run", "--json",
        ])
        #expect(dryRes.exitCode == .success)
        let dryEnv = try decoder.decode(CLIEnvelope<CheckpointRestorePayload>.self, from: Data(dryRes.stdout.utf8))
        #expect(dryEnv.data.dryRun == true)
        #expect(dryEnv.data.changes?.contains(where: { $0.path == "main.swift" }) == true)

        let restoreRes = await runner.run(arguments: [
            "checkpoint", "restore", "latest", fixture.mainRepoURL.path, "--json",
        ])
        #expect(restoreRes.exitCode == .success)
        let restoreEnv = try decoder.decode(CLIEnvelope<CheckpointRestorePayload>.self, from: Data(restoreRes.stdout.utf8))
        #expect(restoreEnv.data.verified == true)
        #expect(try fixture.readFile("main.swift") == "let version = 2 // main\n")

        // 6. gates: passing gate -> exit 0, failing gate -> exit 2
        let passGateRes = await runner.run(arguments: [
            "gates", fixture.mainRepoURL.path, "--command", "echo PASS_OK", "--json",
        ])
        #expect(passGateRes.exitCode == .success)
        let passGateEnv = try decoder.decode(CLIEnvelope<GatesPayload>.self, from: Data(passGateRes.stdout.utf8))
        #expect(passGateEnv.data.allPassed == true)

        let failGateRes = await runner.run(arguments: [
            "gates", fixture.mainRepoURL.path, "--command", "exit 7", "--json",
        ])
        #expect(failGateRes.exitCode == .findingsDetected)
        let failGateEnv = try decoder.decode(CLIEnvelope<GatesPayload>.self, from: Data(failGateRes.stdout.utf8))
        #expect(failGateEnv.exitCode == 2)
        #expect(failGateEnv.data.allPassed == false)

        // 7. agents & ports --json
        let agentsRes = await runner.run(arguments: ["--json", "agents", fixture.baseURL.path])
        #expect(agentsRes.exitCode == .success)
        _ = try decoder.decode(CLIEnvelope<AgentsPayload>.self, from: Data(agentsRes.stdout.utf8))

        let portsRes = await runner.run(arguments: ["--json", "ports", fixture.baseURL.path])
        #expect(portsRes.exitCode == .success)
        _ = try decoder.decode(CLIEnvelope<PortsPayload>.self, from: Data(portsRes.stdout.utf8))

        // 8. kill safety guards: missing --confirm -> exit 1; --dry-run -> exit 0; protected self -> exit 1
        let selfPID = String(Darwin.getpid())
        let noConfirmRes = await runner.run(arguments: ["--json", "kill", selfPID])
        #expect(noConfirmRes.exitCode == .error)
        let noConfirmErr = try decoder.decode(CLIErrorEnvelope.self, from: Data(noConfirmRes.stdout.utf8))
        #expect(noConfirmErr.error.code == "confirmation_required")

        let killDryRes = await runner.run(arguments: ["--json", "kill", selfPID, "--dry-run"])
        #expect(killDryRes.exitCode == .success)
        let killDryEnv = try decoder.decode(CLIEnvelope<KillProcessPayload>.self, from: Data(killDryRes.stdout.utf8))
        #expect(killDryEnv.data.process.isProtected == true)

        let protectedRes = await runner.run(arguments: ["--json", "kill", selfPID, "--confirm"])
        #expect(protectedRes.exitCode == .error)
        let protectedErr = try decoder.decode(CLIErrorEnvelope.self, from: Data(protectedRes.stdout.utf8))
        #expect(protectedErr.error.code == "protected_process")

        // 9. install-cli into temporary directory
        let tempBinDir = fixture.baseURL.appendingPathComponent("bin", isDirectory: true)
        let installRes = await runner.run(arguments: ["--json", "install-cli", "--dir", tempBinDir.path])
        #expect(installRes.exitCode == .success)
        let installEnv = try decoder.decode(CLIEnvelope<InstallCLIPayload>.self, from: Data(installRes.stdout.utf8))
        #expect(installEnv.data.installed == true)
        #expect(installEnv.data.symlinkPath == tempBinDir.appendingPathComponent("deckel").path)
        #expect(FileManager.default.fileExists(atPath: installEnv.data.symlinkPath))
    }

    private func callTool(
        server: DeckelMCPServer,
        id: Int64,
        name: String,
        arguments: JSONValue
    ) async throws -> (text: String, isError: Bool) {
        let req: JSONValue = .object([
            "jsonrpc": .string("2.0"),
            "id": .int(id),
            "method": .string("tools/call"),
            "params": .object([
                "name": .string(name),
                "arguments": arguments,
            ]),
        ])
        let data = try DeckelJSONCoding.encodeCompactData(req)
        let respData = try #require(await server.handleRawMessage(data))
        let resp = try DeckelJSONCoding.makeDecoder().decode(JSONValue.self, from: respData)
        #expect(resp["id"] == .int(id))
        let result = try #require(resp["result"])
        let isError = result["isError"]?.boolValue ?? false
        let text = try #require(result["content"]?.arrayValue?.first?["text"]?.stringValue)
        return (text, isError)
    }
}
