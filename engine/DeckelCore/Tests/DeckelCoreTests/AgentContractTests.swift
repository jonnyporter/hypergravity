import Foundation
import DeckelAgentKit
import DeckelCore
import Testing

@Suite("CLI and MCP contract")
struct AgentContractTests {
    private struct Setup {
        let fixture: ShellFixture
        let repo: URL
        let cli: DeckelCLIRunner
        let server: DeckelMCPServer

        init(_ name: String, _ script: String = "") throws {
            fixture = try ShellFixture(name)
            repo = fixture.base.appendingPathComponent("demo-repo")
            try ShellFixture.run(ShellFixture.committed + script, in: repo)
            cli = DeckelCLIRunner(defaultStoreURL: fixture.store)
            server = try DeckelMCPServer(baseDirectoryURL: fixture.store)
        }

        func run(_ arguments: String...) async throws -> (code: Int32, json: JSONValue) {
            let result = await cli.run(arguments: ["--json"] + arguments)
            return (result.exitCode.rawValue, try DeckelJSONCoding.makeDecoder().decode(JSONValue.self, from: Data(result.stdout.utf8)))
        }

        func call(_ tool: String, _ arguments: String) async throws -> (isError: Bool, body: JSONValue) {
            let request = #"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"\#(tool)","arguments":\#(arguments)}}"#
            let data = try #require(await server.handleRawMessage(Data(request.utf8)))
            let response = try DeckelJSONCoding.makeDecoder().decode(JSONValue.self, from: data)
            let text = try #require(response["result"]?["content"]?.arrayValue?.first?["text"]?.stringValue)
            return (response["result"]?["isError"] == .bool(true), try DeckelJSONCoding.makeDecoder().decode(JSONValue.self, from: Data(text.utf8)))
        }

        func write(_ text: String, to path: String) throws {
            try Data(text.utf8).write(to: repo.appendingPathComponent(path))
        }

        func read(_ path: String) -> String? { try? String(contentsOf: repo.appendingPathComponent(path), encoding: .utf8) }
    }

    @Test("'latest' means the last checkpoint someone asked for, not a gate snapshot or a backup")
    func latestSkipsAutomaticSnapshots() async throws {
        let setup = try Setup("latest")
        defer { setup.fixture.cleanup() }
        _ = try await setup.run("checkpoint", "create", setup.repo.path, "--label", "mine")
        try setup.write("agent\n", to: "a.txt")
        _ = try await setup.run("gates", setup.repo.path, "--command", "true")
        let result = try await setup.run("checkpoint", "restore", "latest", setup.repo.path)
        #expect(result.code == 0)
        #expect(result.json["data"]?["targetCheckpoint"]?["label"] == .string("mine"))
        #expect(setup.read("a.txt") == "a v1\n")
    }

    @Test("An older checkpoint stays reachable by id behind hundreds of newer ones")
    func oldCheckpointIsFound() async throws {
        let setup = try Setup("old")
        defer { setup.fixture.cleanup() }
        let created = try await setup.run("checkpoint", "create", setup.repo.path, "--label", "first")
        let id = try #require(created.json["data"]?["checkpoint"]?["id"]?.stringValue)
        let store = try LocalStore(baseDirectoryURL: setup.fixture.store)
        let template = try #require(try await store.listCheckpoints().first)
        for index in 1...220 {
            try await store.saveCheckpoint(Checkpoint(
                worktreeID: template.worktreeID, worktreePath: template.worktreePath, branchName: "main", refName: "refs/x/\(index)",
                commitOID: String(repeating: "0", count: 40), treeOID: String(repeating: "0", count: 40), headOID: nil, indexTreeOID: nil,
                trigger: .hook, label: "filler", createdAt: Date().addingTimeInterval(Double(index))
            ))
        }
        #expect(try await setup.run("checkpoint", "restore", id, setup.repo.path, "--dry-run").code == 0)
    }

    @Test("A short id that fits several checkpoints is refused instead of guessed")
    func ambiguousIdentifier() async throws {
        let setup = try Setup("ambiguous")
        defer { setup.fixture.cleanup() }
        let store = try LocalStore(baseDirectoryURL: setup.fixture.store)
        for number in 1...2 {
            try setup.write("version \(number)\n", to: "a.txt")
            _ = try await setup.run("checkpoint", "create", setup.repo.path)
            let made = try #require(try await store.listCheckpoints(limit: 1).first)
            try await store.saveCheckpoint(Checkpoint(
                id: try #require(UUID(uuidString: "ABCDEF00-0000-4000-8000-00000000000\(number)")),
                worktreeID: made.worktreeID, worktreePath: made.worktreePath, branchName: made.branchName, refName: made.refName,
                commitOID: made.commitOID, treeOID: made.treeOID, headOID: made.headOID, indexTreeOID: made.indexTreeOID,
                trigger: .manual, label: "copy \(number)", createdAt: Date()
            ))
        }
        try setup.write("current work\n", to: "a.txt")
        let result = try await setup.run("checkpoint", "restore", "abcdef00", setup.repo.path)
        #expect(result.code == 1)
        #expect(setup.read("a.txt") == "current work\n")
    }

    @Test("MCP refuses wrongly typed arguments instead of ignoring them", arguments: [
        #""dry_run":"true""#, #""dry_run":1"#, #""paths":[]"#, #""paths":[" "]"#, #""paths":"a.txt""#, #""restore_ignored":"no""#, #""unknown_option":true"#,
    ])
    func restoreArgumentsAreChecked(_ extra: String) async throws {
        let setup = try Setup("types")
        defer { setup.fixture.cleanup() }
        _ = try await setup.run("checkpoint", "create", setup.repo.path)
        try setup.write("current work\n", to: "a.txt")
        let result = try await setup.call("deckel_checkpoint_restore", #"{"path":"\#(setup.repo.path)","checkpoint_id":"latest",\#(extra)}"#)
        #expect(result.isError)
        #expect(result.body["error"]?["code"] == .string("invalid_arguments"))
        #expect(setup.read("a.txt") == "current work\n")
    }

    @Test("Absurd numbers are refused without crashing")
    func hugeNumbers() async throws {
        let setup = try Setup("numbers")
        defer { setup.fixture.cleanup() }
        let path = setup.repo.path
        #expect(try await setup.call("deckel_checkpoint_list", #"{"path":"\#(path)","limit":1e30}"#).isError)
        #expect(try await setup.call("deckel_status", #"{"paths":["\#(path)"],"max_depth":1e300}"#).isError)
        #expect(try await setup.call("deckel_stop_process", #"{"pid":1e20,"confirm":true}"#).isError)
        #expect(try await setup.call("deckel_kill_deck", #"{"port":0}"#).isError)
        #expect(try await setup.call("deckel_checkpoint_list", #"{"path":"\#(path)","limit":9000000000}"#).isError)
        #expect(try await setup.run("checkpoint", "list", path, "--limit", "9000000000").code == 0)
        for arguments in [["checkpoint", "list", path, "--limit", "many"], ["gates", path, "--timeout", "soon"], ["status", path, "--max-depth", "x"]] {
            let result = await setup.cli.run(arguments: ["--json"] + arguments)
            #expect(result.exitCode == .error)
        }
    }

    @Test("A path that does not exist is an error, not an empty success", arguments: ["status", "worktrees", "conflicts", "agents", "ports"])
    func missingPath(_ command: String) async throws {
        let setup = try Setup("missing")
        defer { setup.fixture.cleanup() }
        let result = try await setup.run(command, setup.fixture.base.appendingPathComponent("nope").path)
        #expect(result.code == 1)
        #expect(result.json["error"]?["code"] == .string("invalid_path"))
    }

    @Test("An empty --file value never turns into a full restore")
    func emptyFileOption() async throws {
        let setup = try Setup("empty-file")
        defer { setup.fixture.cleanup() }
        _ = try await setup.run("checkpoint", "create", setup.repo.path)
        try setup.write("current work\n", to: "a.txt")
        for arguments in [["--file", ""], ["--paths", ","], ["--file", "typo.txt"]] {
            let result = await setup.cli.run(arguments: ["--json", "checkpoint", "restore", "latest", setup.repo.path] + arguments)
            #expect(result.exitCode == .error)
            #expect(setup.read("a.txt") == "current work\n")
        }
    }

    @Test("Mistyped checkpoint commands are refused")
    func mistypedSubcommand() async throws {
        let setup = try Setup("typo")
        defer { setup.fixture.cleanup() }
        let result = try await setup.run("checkpoint", "restroe", "latest", setup.repo.path)
        #expect(result.code == 1)
        #expect(try await setup.run("checkpoint", "list", setup.repo.path).json["data"]?["count"] == .int(0))
    }

    @Test("Protocol edge cases follow JSON-RPC 2.0")
    func protocolEdges() async throws {
        let setup = try Setup("protocol")
        defer { setup.fixture.cleanup() }
        func reply(_ text: String) async throws -> JSONValue? {
            guard let data = await setup.server.handleRawMessage(Data(text.utf8)) else { return nil }
            #expect(!data.contains(0x0A))
            return try DeckelJSONCoding.makeDecoder().decode(JSONValue.self, from: data)
        }
        #expect(try await reply("{nope")?["error"]?["code"] == .int(-32700))
        #expect(try await reply("42")?["error"]?["code"] == .int(-32600))
        #expect(try await reply("[]")?["error"]?["code"] == .int(-32600))
        #expect(try await reply(#"{"jsonrpc":"2.0","method":"nope"}"#) == nil)
        #expect(try await reply(#"{"jsonrpc":"2.0","id":1,"method":"nope"}"#)?["error"]?["code"] == .int(-32601))
        #expect(try await reply(#"{"jsonrpc":"2.0","method":"notifications/progress","params":{}}"#) == nil)
        #expect(try await reply(#"{"jsonrpc":"2.0","id":"a","method":"ping"}"#)?["id"] == .string("a"))
        #expect(try await reply(#"{"id":1}"#)?["error"]?["code"] == .int(-32600))
        #expect(try await reply(#"{"jsonrpc":"2.0","id":{"x":1},"method":"ping"}"#)?["error"]?["code"] == .int(-32600))
        #expect(try await reply(#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"nope"}}"#)?["error"]?["code"] == .int(-32602))
        let batch = try await reply(#"[{"jsonrpc":"2.0","id":1,"method":"ping"},{"jsonrpc":"2.0","method":"ping"},7]"#)
        #expect(batch?.arrayValue?.count == 2)
    }

    @Test("Deleting and pruning remove refs and copies, need confirmation, and keep pinned checkpoints and backups")
    func deleteAndPrune() async throws {
        let setup = try Setup("prune", "print -r -- '.env' > .gitignore; print -r -- 'KEY=1' > .env")
        defer { setup.fixture.cleanup() }
        let path = setup.repo.path
        func refs() throws -> Int { try ShellFixture.run("git for-each-ref refs/oovra refs/deckel", in: setup.repo).split(separator: "\n").count }
        func vaults() throws -> Int {
            try FileManager.default.contentsOfDirectory(atPath: setup.fixture.store.appendingPathComponent("Vault").path).count
        }
        var ids: [String] = []
        for number in 1...4 {
            try setup.write("\(number)\n", to: "a.txt")
            let created = try await setup.run("checkpoint", "create", path, "--label", "n\(number)")
            ids.append(try #require(created.json["data"]?["checkpoint"]?["id"]?.stringValue))
        }
        _ = try await setup.run("checkpoint", "create", path, "--label", "pinned", "--pin")
        #expect(try refs() == 10)

        #expect(try await setup.run("checkpoint", "delete", ids[0], path).json["error"]?["code"] == .string("confirmation_required"))
        #expect(try await setup.run("checkpoint", "delete", "latest", path, "--confirm").code == 1)
        #expect(try await setup.run("checkpoint", "delete", ids[0], path, "--confirm").code == 0)
        #expect(try refs() == 8 && vaults() == 4)

        let preview = try await setup.run("checkpoint", "prune", path, "--keep", "1")
        #expect(preview.json["data"]?["count"] == .int(2) && preview.json["data"]?["deleted"] == .bool(false))
        #expect(try refs() == 8)
        #expect(try await setup.run("checkpoint", "prune", path).code == 1)
        #expect(try await setup.run("checkpoint", "prune", path, "--keep", "1", "--confirm").code == 0)
        #expect(try refs() == 4 && vaults() == 2)
        let left = try await setup.run("checkpoint", "list", path).json["data"]?["checkpoints"]?.arrayValue?.compactMap { $0["label"]?.stringValue }
        #expect(left == ["pinned", "n4"])
    }

    @Test("install-cli never replaces a program that is not Deckel's")
    func installerKeepsForeignFiles() throws {
        let fixture = try ShellFixture("install")
        defer { fixture.cleanup() }
        let folder = fixture.base.appendingPathComponent("bin")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let binary = fixture.base.appendingPathComponent("deckel-cli")
        try Data("#!/bin/sh\n".utf8).write(to: binary)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: binary.path)
        let link = folder.appendingPathComponent("deckel")

        try Data("mine".utf8).write(to: link)
        #expect(throws: DeckelAgentError.self) {
            _ = try DeckelCLIInstaller.installCLI(preferredDirectory: folder.path, currentExecutable: binary.path)
        }
        #expect(try String(contentsOf: link, encoding: .utf8) == "mine")

        try FileManager.default.removeItem(at: link)
        for _ in 1...2 {
            #expect(try DeckelCLIInstaller.installCLI(preferredDirectory: folder.path, currentExecutable: binary.path).symlinkPath == link.path)
        }
    }

    @Test("Hiding safety backups does not hide everything behind them")
    func listFilterComesBeforeLimit() async throws {
        let setup = try Setup("limit")
        defer { setup.fixture.cleanup() }
        let path = setup.repo.path
        _ = try await setup.run("checkpoint", "create", path, "--label", "mine")
        try setup.write("agent\n", to: "a.txt")
        _ = try await setup.run("checkpoint", "restore", "latest", path)
        let list = try await setup.run("checkpoint", "list", path, "--no-safety", "--limit", "1")
        #expect(list.json["data"]?["count"] == .int(1))
    }

    @Test("kill waits for a slow exit and does not report success while the process is still there", arguments: [
        ("trap 'sleep 1.2; exit 0' TERM; for i in $(seq 600); do sleep 0.1; done", 0),
        ("trap '' TERM; for i in $(seq 600); do sleep 0.1; done", 2),
    ])
    func killExitCode(script: String, expected: Int32) async throws {
        let setup = try Setup("kill")
        defer { setup.fixture.cleanup() }
        // Without settings, stopping a process scans the default folder, which holds real repositories.
        try await DeckelCoordinator(baseDirectoryURL: setup.fixture.store).saveSettings(DeckelSettings(watchedRoots: [setup.fixture.base.path]))
        let child = Process()
        child.executableURL = URL(fileURLWithPath: "/bin/sh")
        child.arguments = ["-c", script]
        try child.run()
        defer { kill(child.processIdentifier, SIGKILL) }
        try await Task.sleep(for: .milliseconds(500))
        let result = try await setup.run("kill", "\(child.processIdentifier)", "--confirm")
        #expect(result.code == expected)
        #expect(result.json["data"]?["processExited"] == .bool(expected == 0))
    }

    @Test("A very long label is shortened instead of losing the checkpoint")
    func veryLongLabel() async throws {
        let setup = try Setup("label")
        defer { setup.fixture.cleanup() }
        let label = String(repeating: "é", count: 2_000_000)
        let result = try await setup.call("deckel_checkpoint_create", #"{"path":"\#(setup.repo.path)","label":"\#(label)"}"#)
        #expect(!result.isError)
        let list = try await setup.run("checkpoint", "list", setup.repo.path)
        #expect(list.json["data"]?["checkpoints"]?.arrayValue?.first?["label"]?.stringValue?.count == 500)
    }
}
