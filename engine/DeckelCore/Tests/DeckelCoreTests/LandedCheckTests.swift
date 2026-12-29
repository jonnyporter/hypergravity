import CryptoKit
import DeckelAgentKit
import DeckelCore
import Foundation
@testable import LandedWork
import Testing

@Suite("Landed check: safety, limits and interfaces")
struct LandedCheckTests {
    private struct Setup {
        let fixture: ShellFixture
        let coordinator: DeckelCoordinator
        var repository: URL { fixture.base.appendingPathComponent("demo-repo") }

        init(_ script: String = "") throws {
            fixture = try ShellFixture("landed-check")
            coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
            try run(LandedScenario.start + "\n" + script)
        }

        func run(_ script: String) throws { try ShellFixture.run(LandedScenario.helpers + "\n" + script, in: repository) }

        func check(_ options: LandedOptions = LandedOptions(target: "main")) async throws -> LandedReport {
            try await coordinator.landed.check(workspace: try await coordinator.git.resolveWorktree(at: repository.path).workspace, options: options)
        }

        func command(_ arguments: String...) async throws -> (code: Int32, text: String, json: [String: Any]) {
            let result = await DeckelCLIRunner().run(arguments: ["--store", fixture.store.path] + arguments)
            let json = (try? JSONSerialization.jsonObject(with: Data(result.stdout.utf8))) as? [String: Any]
            return (result.exitCode.rawValue, result.stdout + result.stderr, json ?? [:])
        }
    }

    /// Every file below a folder with its content, permissions and time of change, including everything in `.git`.
    /// Only the times of existing objects are left out: Git renews them when it hashes an unsaved file whose content it
    /// already has. Their content is compared like that of all others.
    private static func fingerprint(_ root: URL) throws -> [String: String] {
        var result: [String: String] = [:]
        for case let url as URL in FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil)! {
            // Deckel's own database is next to the repositories in these tests.
            if url.path.hasSuffix("/store") || url.path.contains("/store/") { continue }
            var info = stat()
            guard lstat(url.path, &info) == 0 else { continue }
            let isFile = info.st_mode & S_IFMT == S_IFREG
            var text = "\(info.st_mode) \(info.st_size) \(info.st_ino)"
            if !(isFile && url.path.contains("/.git/objects/")) { text += " \(info.st_mtimespec.tv_sec).\(info.st_mtimespec.tv_nsec)" }
            if isFile { text += " \(SHA256.hash(data: try Data(contentsOf: url)))" }
            result[url.path] = text
        }
        return result
    }

    /// A repository with every kind of source: branches, merges, a stash, unsaved files, a detached worktree, a submodule,
    /// dropped commits and a checkpoint.
    private static let everything = """
    mkdir ../lib; (cd ../lib; git init -q -b main .; print one > lib.txt; git add -A; git commit -q -m one)
    git -c protocol.file.allow=always submodule --quiet add ../lib vendor/lib; commit 'Add lib'
    agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'
    agent agent-b; \(LandedScenario.addRateLimit); commit 'Add rate limit'
    agent agent-c; \(LandedScenario.addRefund); git add -A; print -r -- loose > notes.txt; rm src/api.js; chmod 755 scripts/deploy.sh; print -r -- '$x' > 'odd "name" ü.txt'
    agent agent-d; \(LandedScenario.changeExpiry); git stash -q; print -r -- 'an idea that was dropped' > idea.txt; commit 'Dropped'; git reset -q --hard HEAD~1
    git worktree add -q --detach ../loose main; at loose; print -r -- more >> docs/guide.md; commit 'Loose commit'
    main; merge agent-a; tick; git merge -q -s ours -m "Merge branch 'agent-b'" agent-b; print -r -- edit >> src/cart.py; git add src/cart.py; print -r -- edit2 >> src/cart.py
    """

    @Test("Nothing in the repository changes: files, index, refs, logs, config or objects")
    func readOnly() async throws {
        let setup = try Setup(Self.everything)
        defer { setup.fixture.cleanup() }
        let worktree = try await setup.coordinator.git.resolveWorktree(at: setup.fixture.base.appendingPathComponent("agent-c").path).worktree
        _ = try await setup.coordinator.checkpoints.capture(worktree: worktree, trigger: .manual, label: "One")

        let before = try Self.fingerprint(setup.fixture.base)
        let status = try ShellFixture.run("git status --porcelain=v2 -z; git for-each-ref; git config --local --list; git count-objects -v", in: setup.repository)
        let report = try await setup.check()
        _ = try await setup.coordinator.landed.targets(in: try await setup.coordinator.git.resolveWorktree(at: setup.repository.path).workspace)
        _ = try await setup.command("landed", setup.repository.path, "--into", "agent-a", "--all")
        let after = try Self.fingerprint(setup.fixture.base)

        #expect(before.count > 100)
        #expect(Set(before.keys) == Set(after.keys), "Files appeared or vanished: \(Set(before.keys).symmetricDifference(after.keys))")
        let changed = before.filter { after[$0.key] != $0.value }.keys.sorted()
        #expect(changed.isEmpty, "Changed: \(changed.map { "\($0): \(before[$0]!) -> \(after[$0] ?? "gone")" })")
        #expect(try ShellFixture.run("git status --porcelain=v2 -z; git for-each-ref; git config --local --list; git count-objects -v", in: setup.repository) == status)
        // The check did look at all of it.
        #expect(Set(report.sources.map(\.kind)).isSuperset(of: [.worktree, .stash, .droppedCommits]))
        #expect(report.counts.missing > 0 && report.counts.uncommitted > 0 && report.counts.neverMerged > 0)
    }

    @Test("Works on a repository that cannot be written to")
    func writeProtected() async throws {
        let setup = try Setup("agent agent-a; \(LandedScenario.addDiscount); print -r -- loose > notes.txt")
        defer { setup.fixture.cleanup() }
        try ShellFixture.run("chmod -R a-w demo-repo agent-a", in: setup.fixture.base)
        let report = try await setup.check()
        #expect(report.counts.uncommitted == 2)
        #expect(report.isComplete)
    }

    @Test("A run that hits its time limit never says that everything landed", arguments: [0.001, 0.05, 0.15, 0.3, 0.6])
    func timeLimit(_ seconds: Double) async throws {
        let setup = try Setup(Self.everything)
        defer { setup.fixture.cleanup() }
        let started = Date()
        do {
            let report = try await setup.check(LandedOptions(target: "main", timeLimitSeconds: seconds))
            #expect(!report.everythingLanded)
            if !report.isComplete { #expect(report.notes.contains { $0.contains("time limit") }) } else { #expect(report.counts.outstanding > 0) }
        } catch DeckelError.commandTimedOut {}
        // Alone it ends within a fraction of a second. The other tests run at the same time, so this only catches a hang.
        #expect(Date().timeIntervalSince(started) < seconds + 40)
    }

    @Test("A target that moves during the check is reported")
    func movingTarget() async throws {
        let setup = try Setup("agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'")
        defer { setup.fixture.cleanup() }
        async let pending = setup.check()
        for number in 0..<12 { try setup.run("print -r -- \(number) >> docs/guide.md; commit 'Docs \(number)'") }
        let report = try await pending
        let now = try ShellFixture.run("git rev-parse main", in: setup.repository).trimmingCharacters(in: .whitespacesAndNewlines)
        // Either the check was done before the first move or it says that main moved.
        if report.targetCommit.oid != now, report.checkedAt.addingTimeInterval(report.durationSeconds) > Date().addingTimeInterval(-0.05) {
            #expect(report.notes.contains { $0.contains("moved to") } && !report.isComplete)
        }
        #expect(report.counts.neverMerged == 1)
    }

    @Test("Missing history is a partial result, not a yes")
    func shallow() async throws {
        let setup = try Setup("""
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'; main; merge agent-a; print -r -- more >> docs/guide.md; commit 'Docs'
        cd ..; mv demo-repo full; git clone -q --depth 1 file://$PWD/full demo-repo; cd demo-repo; git fetch -q --depth 1 origin agent-a:agent-a
        """)
        defer { setup.fixture.cleanup() }
        let report = try await setup.check()
        #expect(!report.isComplete && !report.everythingLanded)
        #expect(report.counts.outstanding == 0, "Without a common commit nothing can be called lost: \(report.findings.map(\.path))")
        #expect(report.notes.contains { $0.contains("shallow") })
        #expect(try await setup.command("landed", setup.repository.path).code == 3)
    }

    @Test("A damaged branch does not hide the others or read as landed")
    func missingObject() async throws {
        let setup = try Setup("""
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'; blob=$(git rev-parse HEAD:src/cart.py)
        agent agent-b; \(LandedScenario.addRefund); commit 'Add refund'; main; merge agent-b
        chmod u+w .git/objects/${blob[1,2]}/${blob[3,-1]}; rm .git/objects/${blob[1,2]}/${blob[3,-1]}
        """)
        defer { setup.fixture.cleanup() }
        let report = try await setup.check()
        #expect(!report.isComplete && !report.everythingLanded)
        #expect(report.sources.first { $0.name == "agent-a" }?.isComplete == false)
        #expect(report.sources.first { $0.name == "agent-b" }?.counts.landed == 1)
    }

    @Test("Target and source names are checked")
    func names() async throws {
        let setup = try Setup("""
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'; agent agent-b; \(LandedScenario.addRefund); commit 'Add refund'
        main; git tag v1 agent-a
        """)
        defer { setup.fixture.cleanup() }
        for bad in ["nope", "--all", "", "main:src/cart.py"] {
            await #expect(throws: DeckelError.self) { try await setup.check(LandedOptions(target: bad)) }
        }
        await #expect(throws: DeckelError.self) { try await setup.check(LandedOptions(target: "main", sources: ["nope"])) }
        let one = try await setup.check(LandedOptions(sources: ["agent-b"]))
        #expect(one.target == "main" && one.sources.map(\.name) == ["agent-b"] && one.findings.map(\.path) == ["src/refund.py"])
        #expect(try await setup.check(LandedOptions(target: "v1")).findings.map(\.path) == ["src/refund.py"])
    }

    @Test("Says when the remote branch is ahead of the local one")
    func remoteAhead() async throws {
        let setup = try Setup("""
        git clone -q . ../server; git remote add origin ../server; git fetch -q; git branch -q -u origin/main main
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'
        cd $B/server; git pull -q ../agent-a agent-a; main; git fetch -q
        """)
        defer { setup.fixture.cleanup() }
        let local = try await setup.check()
        #expect(local.counts.neverMerged == 1 && local.notes.contains { $0.contains("origin/main has 1 commit") })
        #expect(try await setup.check(LandedOptions(target: "origin/main")).everythingLanded)
    }

    @Test("Handles SHA-256 repositories, a missing worktree folder and a merge in progress")
    func unusualRepositories() async throws {
        let fixture = try ShellFixture("landed-odd")
        defer { fixture.cleanup() }
        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
        let repository = fixture.base.appendingPathComponent("demo-repo")
        let start = LandedScenario.start.replacingOccurrences(of: "git init -q", with: "git init -q --object-format=sha256")
        try ShellFixture.run(LandedScenario.helpers + "\n" + start + """

        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'; main; squash agent-a 'Discount'
        agent agent-b; \(LandedScenario.addRefund); commit 'Add refund'; rm -rf ../agent-b
        agent agent-c; sub 's/TAX = 0.06/TAX = 0.07/' src/cart.py; commit 'Seven'; main; sub 's/TAX = 0.06/TAX = 0.08/' src/cart.py; commit 'Eight'
        at agent-c; git merge -q main >/dev/null || true
        """, in: repository)
        let report = try await coordinator.landed.check(workspace: try await coordinator.git.resolveWorktree(at: repository.path).workspace)
        #expect(report.sources.first { $0.name == "agent-a" }?.status == .landed)
        #expect(report.findings.contains { $0.path == "src/refund.py" && $0.status == .neverMerged })
        #expect(report.findings.contains { $0.path == "src/cart.py" && $0.sourceName == "agent-c" && $0.status == .uncommitted })
    }

    @Test("A finding names the file, the hunk, the lines, the merge and the last place")
    func findingDetails() async throws {
        let setup = try Setup("""
        agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'
        main; tick; git merge -q -s ours -m "Merge branch 'agent-a'" agent-a
        """)
        defer { setup.fixture.cleanup() }
        let finding = try #require(try await setup.check().findings.first)
        #expect(finding.status == .missing && finding.path == "src/cart.py" && finding.sourceName == "agent-a")
        #expect(finding.lines.filter(\.isMissing).map(\.text) == ["def discount(items, percent):", "    amount = total(items) * percent / 100", "    return round(amount, 2)", ""])
        #expect(finding.header.hasPrefix("@@ "))
        #expect(finding.laterCommit?.subject == "Merge branch 'agent-a'")
        #expect(finding.lastSeenCommit?.subject == "Add discount" && finding.lastSeen.contains("on agent-a"))
    }

    @Test("Command line: text, JSON and exit codes")
    func commandLine() async throws {
        let setup = try Setup("agent agent-a; \(LandedScenario.addDiscount); commit $'Add discount \\e[31mred'")
        defer { setup.fixture.cleanup() }
        let path = setup.repository.path
        let text = try await setup.command("landed", path, "--into", "main")
        #expect(text.code == 2)
        #expect(text.text.contains("Never merged") && text.text.contains("src/cart.py  from agent-a") && text.text.contains("+ def discount"))
        #expect(!text.text.unicodeScalars.contains("\u{1B}"), "Text from the repository must not control the terminal")

        let json = try await setup.command("--json", "landed", path)
        let data = try #require(json.json["data"] as? [String: Any])
        #expect(json.code == 2 && json.json["exitCode"] as? Int == 2 && json.json["ok"] as? Bool == false)
        #expect(data["everythingLanded"] as? Bool == false && data["isComplete"] as? Bool == true && data["target"] as? String == "main")
        let change = try #require((data["changes"] as? [[String: Any]])?.first)
        #expect(change["status"] as? String == "neverMerged" && change["source"] as? String == "agent-a")
        #expect((change["missingLines"] as? [String])?.first == "def discount(items, percent):")

        try setup.run("main; merge agent-a")
        #expect(try await setup.command("landed", path).code == 0)
        for bad in [["--into", "nope"], ["--timeout", "0"], ["--limit", "0"], ["--nonsense"], ["extra"]] {
            let result = await DeckelCLIRunner().run(arguments: ["--store", setup.fixture.store.path, "landed", path] + bad)
            #expect(result.exitCode == .error, "\(bad)")
        }
    }

    @Test("MCP: the tool answers like the command and is marked as read only")
    func mcp() async throws {
        let setup = try Setup("agent agent-a; \(LandedScenario.addDiscount); commit 'Add discount'")
        defer { setup.fixture.cleanup() }
        let tool = try #require(DeckelToolCatalog.mcpTools().first { $0.name == "deckel_landed" })
        #expect(tool.annotations.readOnlyHint && !tool.annotations.destructiveHint)
        let server = DeckelMCPServer(service: DeckelAgentService(coordinator: setup.coordinator))
        func call(_ arguments: String) async throws -> (isError: Bool, text: String) {
            let request = #"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"deckel_landed","arguments":\#(arguments)}}"#
            let response = try #require(await server.handleRawMessage(Data(request.utf8)))
            let result = try #require((JSONSerialization.jsonObject(with: response) as? [String: Any])?["result"] as? [String: Any])
            return (result["isError"] as? Bool ?? false, ((result["content"] as? [[String: Any]])?.first?["text"] as? String) ?? "")
        }
        let good = try await call(#"{"path":"\#(setup.repository.path)","into":"main"}"#)
        #expect(!good.isError && good.text.contains("neverMerged") && good.text.contains("def discount"))
        for bad in [#"{}"#, #"{"path":"\#(setup.repository.path)","into":"nope"}"#, #"{"path":"\#(setup.repository.path)","timeout_seconds":0}"#] {
            #expect(try await call(bad).isError, "\(bad)")
        }
    }

    @Test("GitReader cat-file batch parser handles short and malformed output safely")
    func parseBatchOutputSafety() {
        // Valid blob, missing object, then another valid blob.
        let good = Data("aaa blob 5\nhello\nbbb missing\nccc blob 3\nbye\n".utf8)
        let parsed = GitReader.parseBatchOutput(good, names: ["a", "b", "c"])
        #expect(parsed == ["a": Data("hello".utf8), "c": Data("bye".utf8)])

        // Truncated body shorter than declared size stops safely without crashing.
        let shortBody = Data("aaa blob 100\nhello\n".utf8)
        #expect(GitReader.parseBatchOutput(shortBody, names: ["a"]).isEmpty)

        // Missing trailing newline after body (distance == size) stops safely without crashing.
        let noTrailingLF = Data("aaa blob 5\nhello".utf8)
        #expect(GitReader.parseBatchOutput(noTrailingLF, names: ["a"]).isEmpty)

        // Negative size stops safely without crashing.
        let negativeSize = Data("aaa blob -3\n".utf8)
        #expect(GitReader.parseBatchOutput(negativeSize, names: ["a"]).isEmpty)

        // Truncated header without newline stops safely.
        let shortHeader = Data("aaa blob 5".utf8)
        #expect(GitReader.parseBatchOutput(shortHeader, names: ["a"]).isEmpty)
    }
}
