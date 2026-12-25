import DeckelCore
import Foundation
import os
import Testing

@Suite("Checks: what is found, and how they run")
struct CheckTests {
    private struct Setup {
        let fixture: ShellFixture
        let coordinator: DeckelCoordinator

        init(_ script: String, name: String = "checks") throws {
            fixture = try ShellFixture(name)
            coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
            try run(ShellFixture.prelude + "\n" + script + "\ngit add -A; git commit -q -m initial")
        }

        @discardableResult
        func run(_ script: String, in folder: String = "demo-repo") throws -> String {
            try ShellFixture.run(script, in: fixture.base.appendingPathComponent(folder))
        }

        func worktree(_ folder: String = "demo-repo") async throws -> Worktree {
            try await coordinator.git.folder(at: fixture.base.appendingPathComponent(folder).path).worktree
        }

        func found(_ folder: String = "demo-repo", near: String = "") async throws -> [String] {
            await coordinator.gates.suggestedGates(for: try await worktree(folder), near: near).map(\.name)
        }

        @discardableResult
        func check(_ command: String, in folder: String = "demo-repo", below: String = ".", sandbox: String? = nil) async throws -> GateRun {
            let worktree = try await worktree(folder)
            let spec = GateRunnerService.written(command, folder: below, for: worktree, timeoutSeconds: 30)
            return try await coordinator.gates.runCheck(spec, in: worktree, conditions: .init(sandbox: sandbox))
        }
    }

    // MARK: - What is found

    @Test("Nothing to check in a plain repository")
    func nothing() async throws {
        let setup = try Setup("print hello > README.md")
        defer { setup.fixture.cleanup() }
        #expect(try await setup.found() == [])
    }

    @Test("Scripts of a package, with the program its lockfile belongs to", arguments: [
        ("package-lock.json", ["npm test", "npm run typecheck", "npm run lint", "npm run build"]),
        ("pnpm-lock.yaml", ["pnpm test", "pnpm run typecheck", "pnpm run lint", "pnpm run build"]),
        ("yarn.lock", ["yarn test", "yarn run typecheck", "yarn run lint", "yarn run build"]),
        ("bun.lock", ["bun run test", "bun run typecheck", "bun run lint", "bun run build"]),
    ])
    func packageScripts(lock: String, expected: [String]) async throws {
        let setup = try Setup(#"""
        print -r -- '{"scripts":{"dev":"vite","build":"vite build","lint":"eslint .","test":"vitest","typecheck":"tsc"}}' > package.json; touch \#(lock)
        mkdir -p packages/web; print -r -- '{"scripts":{"test":"echo \"Error: no test specified\" && exit 1","build":"tsc"}}' > packages/web/package.json
        """#)
        defer { setup.fixture.cleanup() }
        let program = expected[0].split(separator: " ")[0]
        #expect(try await setup.found() == expected + ["\(program) run build (packages/web)"])
        #expect(try await setup.found(near: "packages/web").first == "\(program) run build (packages/web)")
    }

    @Test("Types without a script of their own, only when the compiler is installed")
    func typesWithoutScript() async throws {
        let setup = try Setup("print node_modules > .gitignore; print '{}' > package.json; print '{}' > tsconfig.json")
        defer { setup.fixture.cleanup() }
        #expect(try await setup.found() == [])
        // Installed in the main folder is enough for a folder that was made for one piece of work.
        try setup.run("git worktree add -q ../copy; mkdir -p node_modules/.bin; touch node_modules/.bin/tsc")
        #expect(try await setup.found() == ["tsc --noEmit"])
        #expect(try await setup.found("copy") == ["tsc --noEmit"])
    }

    @Test("Python with and without an environment", arguments: [
        ("touch pyproject.toml; mkdir tests; touch tests/test_a.py", ["python3 -m unittest discover -s tests"]),
        ("print '[tool.pytest.ini_options]' > pyproject.toml; mkdir tests", ["python3 -m pytest"]),
        ("print 'pytest' > pyproject.toml; mkdir tests; touch uv.lock", ["uv run pytest"]),
        ("touch pyproject.toml; mkdir tests; mkdir -p .venv/bin; touch .venv/bin/python .venv/bin/pytest", [".venv/bin/python -m pytest"]),
        ("print '[tool.ruff]\\n[tool.mypy]' > pyproject.toml; touch test_a.py; mkdir -p .venv/bin; touch .venv/bin/{python,ruff,mypy}", [
            ".venv/bin/python -m unittest", ".venv/bin/python -m mypy .", ".venv/bin/python -m ruff check",
        ]),
        ("touch requirements.txt manage.py", ["python3 manage.py test"]),
        ("touch pyproject.toml", []),
    ])
    func python(script: String, expected: [String]) async throws {
        let setup = try Setup("print .venv > .gitignore; " + script)
        defer { setup.fixture.cleanup() }
        #expect(await setup.coordinator.gates.suggestedGates(for: try await setup.worktree()).map(\.commandSummary) == expected)
    }

    @Test("Other languages, and folders further down but not in installed packages")
    func others() async throws {
        let setup = try Setup("""
        mkdir -p crates/core/src server ios/App.xcodeproj/xcshareddata/xcschemes ios/Kit tools node_modules/x a/b/c/d/e
        print node_modules > .gitignore
        print '[workspace]' > Cargo.toml; print '[package]' > crates/core/Cargo.toml; print 'module x' > server/go.mod
        print 'SDKROOT = iphoneos;' > ios/App.xcodeproj/project.pbxproj; touch ios/App.xcodeproj/xcshareddata/xcschemes/{App,Beta}.xcscheme
        print '.testTarget(name: "KitTests")' > ios/Kit/Package.swift
        print -l 'VERSION := 1' 'all lint: x' '\\techo' 'test:: x' '\\ttest: y' > tools/Makefile
        print '{"scripts":{"test":"x"}}' > node_modules/x/package.json; cp node_modules/x/package.json a/b/c/d/e/
        """)
        defer { setup.fixture.cleanup() }
        #expect(try await setup.found() == [
            "cargo test --workspace", "xcodebuild App (ios)", "go test ./... (server)", "make test (tools)", "make lint (tools)", "swift test (ios/Kit)",
        ])
    }

    @Test("What a person wrote comes first, and the same check is always the same")
    func own() async throws {
        let setup = try Setup(#"print '{"scripts":{"test":"x","lint":"x"}}' > package.json"#)
        defer { setup.fixture.cleanup() }
        let gates = await setup.coordinator.gates, worktree = try await setup.worktree()
        let first = await gates.suggestedGates(for: worktree)
        #expect(await gates.suggestedGates(for: worktree) == first)
        #expect(GateRunnerService.written(" npm test ", for: worktree).id == GateRunnerService.written("npm test", for: worktree).id)
        #expect(GateRunnerService.written("cd web\nnpm test", for: worktree).name == "cd web")
        for command in ["./scripts/smoke.sh", "npm test"] { try await gates.saveGateSpec(GateRunnerService.written(command, for: worktree)) }
        #expect(Set(try await setup.found().prefix(2)) == ["./scripts/smoke.sh", "npm test"])
        #expect(try await setup.found().dropFirst(2) == ["npm run lint"])
        #expect(await gates.savedGateIDs(for: worktree).count == 2)
    }

    // MARK: - The copy

    @Test("Ignored folders are there, and nothing that a check does reaches the original")
    func ignoredFolders() async throws {
        let setup = try Setup("print -l node_modules/ target '*.env' > .gitignore; print -r -- '#!/bin/sh\necho tool' > tool.sh; chmod +x tool.sh")
        defer { setup.fixture.cleanup() }
        try setup.run("""
        mkdir -p node_modules/tool web/node_modules/deep target; print installed > node_modules/tool/index.js; print deep > web/node_modules/deep/x
        print built > target/app; print secret > local.env; print open >> a.txt; print new > new.txt; ln -s a.txt link; rm b.txt
        """)
        let state = "git status --porcelain; git rev-parse HEAD; git count-objects; find . -path ./.git -prune -o -type f -exec stat -f '%N %m %z' {} + | sort"
        let before = try setup.run(state)
        let run = try await setup.check("""
        cat node_modules/tool/index.js web/node_modules/deep/x target/app local.env link new.txt && ./tool.sh && test ! -e b.txt && git status --porcelain | sort
        git log --format=%s -1; git branch --show-current; pwd
        for file in node_modules/tool/index.js target/app a.txt src/code.swift; do echo hacked > $file; done; rm -rf web .git; echo done
        """)
        #expect(run.status == .passed && run.ranInFolder == nil)
        #expect(run.logExcerpt == """
        installed
        deep
        built
        secret
        a v1
        open
        new
        tool
         D b.txt
         M a.txt
        ?? link
        ?? new.txt
        initial
        main
        .
        done

        """)
        #expect(try setup.run(state) == before)
        #expect(await setup.coordinator.gates.evaluateStaleness(runs: [run], worktree: try await setup.worktree()).first?.status == .passed)
        let facts = try await setup.coordinator.landed.facts(of: setup.coordinator.git.folder(at: setup.fixture.base.appendingPathComponent("demo-repo").path))
        #expect(facts.tree == run.pinnedTreeOID)
        try setup.run("print more >> a.txt")
        #expect(await setup.coordinator.gates.evaluateStaleness(runs: [run], worktree: try await setup.worktree()).first?.status == .stale)
    }

    @Test("A folder without packages gets those of the main folder")
    func packagesOfTheMainFolder() async throws {
        let setup = try Setup("print -l node_modules .env .venv .build > .gitignore; mkdir -p web; print '{}' > web/package.json")
        defer { setup.fixture.cleanup() }
        try setup.run("""
        mkdir -p web/node_modules/tool .venv/bin .venv/lib/python3.13/site-packages .build/checkouts/kit .build/debug; print installed > web/node_modules/tool/index.js
        print "$PWD/server" > .venv/lib/python3.13/site-packages/_editable.pth; print "$PWD-two" >> .venv/lib/python3.13/site-packages/_editable.pth
        print "#!$PWD/.venv/bin/python" > .venv/bin/tool; chmod +x .venv/bin/tool; print secret > .env
        print kit > .build/checkouts/kit/x; print built > .build/debug/x
        git worktree add -q ../copy
        """)
        let run = try await setup.check("""
        cat web/node_modules/tool/index.js .build/checkouts/kit/x; test ! -e .env && test ! -e .build/debug || exit 1
        grep -c "^$PWD/server\\$" .venv/lib/python3.13/site-packages/_editable.pth; grep -c "demo-repo-two" .venv/lib/python3.13/site-packages/_editable.pth
        grep -c "^#!$PWD/.venv/bin/python\\$" .venv/bin/tool; test -x .venv/bin/tool && git status --porcelain && git branch --show-current
        """, in: "copy")
        #expect(run.logExcerpt == "installed\nkit\n1\n1\n1\ncopy\n")
        #expect(run.status == .passed)
        #expect(try setup.run("ls ../copy") == "a.txt\nb.txt\nsrc\nweb\n")
    }

    @Test("A saved state is checked as it was, and other copies of the repository stay out")
    func savedState() async throws {
        let setup = try Setup("print -l .worktrees > .gitignore")
        defer { setup.fixture.cleanup() }
        try setup.run("print two > a.txt; print here > then.txt; mkdir swap; print x > swap/x; git worktree add -q .worktrees/other; print y > .worktrees/keep")
        let worktree = try await setup.worktree()
        let checkpoint = try await setup.coordinator.checkpoints.capture(worktree: worktree, trigger: .manual, label: "then")
        try setup.run("print three > a.txt; rm then.txt; rm -r swap; print file > swap; print later > later.txt; rm -r src")
        let spec = GateRunnerService.written("cat a.txt then.txt swap/x src/code.swift; ls; ls -A .worktrees", for: worktree)
        let run = try await setup.coordinator.gates.runGate(spec: spec, worktree: worktree, pinnedCheckpoint: checkpoint)
        #expect(run.logExcerpt == "two\nhere\nx\ncode v1\na.txt\nb.txt\nsrc\nswap\nthen.txt\nkeep\n")
        #expect(run.pinnedTreeOID == checkpoint.treeOID)
        #expect(await setup.coordinator.gates.evaluateStaleness(runs: [run], worktree: worktree).first?.status == .stale)
    }

    @Test("Thousands of new files are there too, and in no mark")
    func heaps() async throws {
        let setup = try Setup("")
        defer { setup.fixture.cleanup() }
        try setup.run("mkdir out; for i in {1..700}; do print $i > out/$i.txt; done; print open > open.txt")
        let run = try await setup.check("ls out | wc -l; cat open.txt")
        #expect(run.logExcerpt.split(whereSeparator: \.isWhitespace) == ["700", "open"])
        #expect(await setup.coordinator.gates.evaluateStaleness(runs: [run], worktree: try await setup.worktree()).first?.status == .passed)
    }

    @Test("Files that cannot be read, sockets and a repository without a commit do not stop a check")
    func odd() async throws {
        let fixture = try ShellFixture("odd")
        defer { fixture.cleanup() }
        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
        let repo = fixture.base.appendingPathComponent("demo-repo")
        try ShellFixture.run(ShellFixture.prelude + """

        print -l tmp > .gitignore; mkdir -p tmp/run tmp/closed; print x > tmp/run/x; print y > tmp/closed/y; mkfifo tmp/run/pipe; chmod 000 tmp/closed
        """, in: repo)
        let worktree = try await coordinator.git.folder(at: repo.path).worktree
        let run = try await coordinator.gates.runCheck(GateRunnerService.written("cat a.txt tmp/run/x", for: worktree), in: worktree)
        #expect(run.logExcerpt == "a v1\nx\n")
        #expect(run.status == .passed)
    }

    // MARK: - Running

    @Test("What the tests said, and in a folder further down")
    func results() async throws {
        let setup = try Setup("mkdir -p web; print 'x' > web/x")
        defer { setup.fixture.cleanup() }
        let failed = try await setup.check("cat x; echo 'FAILED test_a.py::test_b - assert 4 == 3'; echo \"$PWD/x.py:3\"; echo '1 failed, 34 passed in 0.1s'; exit 1", below: "web")
        #expect(failed.status == .failed && failed.exitCode == 1)
        #expect(failed.results?.passed == 34 && failed.results?.failed == 1 && failed.results?.firstFailure == "test_a.py::test_b\nassert 4 == 3")
        #expect(failed.logExcerpt.contains("\nweb/x.py:3\n"))
        let passed = try await setup.check("echo '35 passed in 0.1s'")
        #expect(passed.status == .passed && passed.results?.passed == 35 && passed.results?.firstFailure == nil)
        // The exit code of the tests got lost on the way.
        #expect(try await setup.check("echo '1 failed, 34 passed in 0.1s'; echo").status == .failed)
        let gone = try await setup.check("true", below: "gone")
        #expect(gone.status == .blocked && gone.obstacle == .noFolder)
        let worktree = try await setup.worktree(), gates = await setup.coordinator.gates
        let missing = try await gates.runCheck(
            GateSpec(workspacePath: worktree.commonDir, name: "none", executable: "no-such-program", arguments: []), in: worktree
        )
        #expect(missing.status == .blocked && missing.obstacle == .noProgram)
        #expect(try await gates.listGateRuns(worktreeID: worktree.id).count == 5)
        // The newest result of each, and only for exactly this content.
        try await setup.check("echo '35 passed in 0.1s'")
        #expect(try await gates.results(in: worktree, for: failed.pinnedTreeOID).count == 5)
        #expect(try await gates.results(in: worktree, for: failed.pinnedTreeOID).first?.results?.passed == 35)
        try setup.run("print more > a.txt")
        #expect(try await gates.results(in: worktree, for: setup.check("true").pinnedTreeOID).count == 1)
    }

    @Test("With rules, a check writes into its copy and nowhere else")
    func sandbox() async throws {
        let setup = try Setup("")
        defer { setup.fixture.cleanup() }
        let outside = setup.fixture.base.appendingPathComponent("outside").path
        let rules = """
        (version 1) (allow default) (deny file-write*)
        (allow file-write* (subpath (param "FOLDER")) (subpath (param "SCRATCH")) (literal "/dev/null"))
        """
        let run = try await setup.check("echo x > here && echo y > \"$TMPDIR/there\" && echo fine; echo z > \(outside)", sandbox: rules)
        #expect(run.status == .failed && run.logExcerpt.hasPrefix("fine\n"))
        #expect(!FileManager.default.fileExists(atPath: outside))
    }

    @Test("Swift and Xcode are called so that they work inside of rules, and leave nothing in the library", arguments: [true, false])
    func ownPrograms(isInSandbox: Bool) async throws {
        let setup = try Setup("")
        defer { setup.fixture.cleanup() }
        let run = try await setup.check("""
        swift --version 2> /dev/null | grep -c 'Apple Swift'; xcodebuild -version | head -1 | cut -d' ' -f1
        test -f "$TMPDIR../bin/swift" && echo ours
        for tool in "$TMPDIR"../bin/*; do sed 's/^real=.*/real=echo/' "$tool" > $(basename $tool).sh; done
        test -f swift.sh && sh swift.sh test --filter X; sh xcodebuild.sh -scheme 'My App' build; sh xcodebuild.sh -derivedDataPath here test
        sh xcodebuild.sh -list
        """, sandbox: isInSandbox ? "(version 1)(allow default)" : nil)
        let lines = run.logExcerpt.split(separator: "\n").map(String.init)
        #expect(lines.prefix(2) == ["1", "Xcode"] && lines.last == "-list")
        #expect(lines.contains("ours") == isInSandbox && lines.contains("test --disable-sandbox --filter X") == isInSandbox)
        let builds = lines.filter { $0.contains("erivedDataPath") }
        try #require(builds.count == 2)
        #expect(builds.allSatisfy { $0.contains("-disable-sandbox") == isInSandbox })
        #expect(builds[0].hasPrefix("-scheme My App build -derivedDataPath /") && builds[1].hasPrefix("-derivedDataPath here test"))
        #expect(!builds[1].contains("DerivedData"))
    }

    @Test("Two at a time, one when the Mac is busy, and the others wait", arguments: [false, true])
    func room(isBusy: Bool) async throws {
        let setup = try Setup("")
        defer { setup.fixture.cleanup() }
        let gates = await GateRunnerService(
            checkpointService: setup.coordinator.checkpoints, store: setup.coordinator.store, room: setup.fixture.base.appendingPathComponent("room"), isBusy: { isBusy }
        )
        let worktree = try await setup.worktree(), marks = setup.fixture.base.appendingPathComponent("marks").path
        try FileManager.default.createDirectory(atPath: marks, withIntermediateDirectories: true)
        let waited = OSAllocatedUnfairLock(initialState: 0)
        let most = try await withThrowingTaskGroup(of: Int.self) { group in
            for number in 1...4 {
                group.addTask {
                    let spec = GateRunnerService.written("touch \(marks)/\(number); ls \(marks) | wc -l; sleep 0.5; rm \(marks)/\(number)", for: worktree)
                    let run = try await gates.runCheck(spec, in: worktree, conditions: .init(onWait: { waited.withLock { $0 += 1 } }))
                    return Int(run.logExcerpt.trimmingCharacters(in: .whitespacesAndNewlines)) ?? 99
                }
            }
            return try await group.max()
        }
        #expect(most == (isBusy ? 1 : 2))
        #expect(waited.withLock { $0 } == (isBusy ? 3 : 2))
    }

    @Test("Stopping one that waits and one that runs", .timeLimit(.minutes(1)))
    func stopping() async throws {
        let setup = try Setup("")
        defer { setup.fixture.cleanup() }
        let gates = await GateRunnerService(checkpointService: setup.coordinator.checkpoints, store: setup.coordinator.store, isBusy: { true })
        let worktree = try await setup.worktree()
        let hasStarted = OSAllocatedUnfairLock(initialState: false), waits = OSAllocatedUnfairLock(initialState: 0)
        let first = Task {
            try await gates.runCheck(GateRunnerService.written("echo started; sleep 30", for: worktree), in: worktree) { _ in hasStarted.withLock { $0 = true } }
        }
        while !hasStarted.withLock({ $0 }) { try await Task.sleep(for: .milliseconds(20)) }
        let conditions = GateRunnerService.Conditions(onWait: { waits.withLock { $0 += 1 } }), third = UUID()
        let others = [UUID(), third].map { id in
            Task { try await gates.runCheck(GateRunnerService.written("echo other", for: worktree), in: worktree, conditions: conditions, runID: id) }
        }
        while waits.withLock({ $0 }) < 2 { try await Task.sleep(for: .milliseconds(20)) }
        others[0].cancel()
        await gates.cancel(runID: third)
        for task in others {
            let run = try await task.value
            #expect(run.status == .cancelled && run.logExcerpt.isEmpty && run.finishedAt != nil)
        }
        first.cancel()
        let run = try await first.value
        #expect(run.status == .cancelled && run.logExcerpt == "started\n")
        #expect(try await gates.runCheck(GateRunnerService.written("echo third", for: worktree), in: worktree).status == .passed)
    }
}
