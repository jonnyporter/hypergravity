@testable import EngineKit
import Foundation
import os
import Testing

@Suite("Saved states keep secrets out and scope undo")
struct SavedStatesTests {
    private final class Harness: Sendable {
        let root: URL
        let repo: URL
        let store: URL
        let engine: Engine
        private let buffer = OSAllocatedUnfairLock(initialState: Data())
        private let nextID = OSAllocatedUnfairLock(initialState: 0)

        init() throws {
            let fm = FileManager.default
            root = fm.temporaryDirectory.appendingPathComponent("saved-states-\(UUID().uuidString)", isDirectory: true)
            repo = root.appendingPathComponent("repo", isDirectory: true)
            store = root.appendingPathComponent("store", isDirectory: true)
            try fm.createDirectory(at: repo, withIntermediateDirectories: true)
            try fm.createDirectory(at: store, withIntermediateDirectories: true)

            try Self.git(["init", "-q", "-b", "main", "."], in: repo)
            try Self.git(["config", "user.name", "Test"], in: repo)
            try Self.git(["config", "user.email", "test@example.invalid"], in: repo)

            let buffer = self.buffer
            engine = try Engine(store: store) { data in
                buffer.withLock { $0.append(data) }
            }
        }

        func finish() async {
            await engine.close()
            try? FileManager.default.removeItem(at: root)
        }

        func write(_ relative: String, _ content: String) throws {
            let url = repo.appendingPathComponent(relative)
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data(content.utf8).write(to: url)
        }

        func read(_ relative: String) throws -> String {
            try String(contentsOf: repo.appendingPathComponent(relative), encoding: .utf8)
        }

        func exists(_ relative: String) -> Bool {
            FileManager.default.fileExists(atPath: repo.appendingPathComponent(relative).path)
        }

        func ask(_ payload: [String: Any]) async throws -> [String: Any] {
            let id = nextID.withLock { value in
                value += 1
                return value
            }
            var question = payload
            question["id"] = id
            let line = String(decoding: try JSONSerialization.data(withJSONObject: question), as: UTF8.self)
            await engine.take(line)
            await engine.settle()
            let lines = buffer.withLock { data -> [Data] in
                defer { data.removeAll() }
                return data.split(separator: 0x0A).map { Data($0) }
            }
            for raw in lines {
                guard let object = try JSONSerialization.jsonObject(with: raw) as? [String: Any],
                      object["id"] as? Int == id,
                      object["event"] == nil else { continue }
                if let error = object["error"] as? String {
                    throw NSError(domain: "SavedStatesTests", code: 1, userInfo: [NSLocalizedDescriptionKey: error])
                }
                guard let ok = object["ok"] as? [String: Any] else {
                    throw NSError(domain: "SavedStatesTests", code: 2, userInfo: [NSLocalizedDescriptionKey: "Missing ok object"])
                }
                return ok
            }
            throw NSError(domain: "SavedStatesTests", code: 3, userInfo: [NSLocalizedDescriptionKey: "Missing reply for \(id)"])
        }

        @discardableResult
        static func git(
            _ arguments: [String],
            in directory: URL,
            stdin: Data? = nil,
            extraEnvironment: [String: String] = [:]
        ) throws -> Data {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/git")
            process.arguments = arguments
            process.currentDirectoryURL = directory
            var env = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("GIT_") }
            env["GIT_CONFIG_GLOBAL"] = "/dev/null"
            env.merge(extraEnvironment) { $1 }
            process.environment = env
            let out = Pipe()
            let err = Pipe()
            process.standardOutput = out
            process.standardError = err
            if let stdin {
                let input = Pipe()
                process.standardInput = input
                try process.run()
                input.fileHandleForWriting.write(stdin)
                try input.fileHandleForWriting.close()
            } else {
                try process.run()
            }
            let stdoutData = out.fileHandleForReading.readDataToEndOfFile()
            let stderrData = err.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            guard process.terminationStatus == 0 else {
                let message = String(decoding: stderrData, as: UTF8.self)
                throw NSError(domain: "SavedStatesTests.git", code: Int(process.terminationStatus), userInfo: [NSLocalizedDescriptionKey: message])
            }
            return stdoutData
        }

        func assertNoSecretInStore(_ markers: [String]) throws {
            let fm = FileManager.default
            guard let walker = fm.enumerator(at: store, includingPropertiesForKeys: [.isRegularFileKey]) else { return }
            for case let url as URL in walker {
                guard (try? url.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true,
                      let data = try? Data(contentsOf: url) else { continue }
                for marker in markers {
                    #expect(data.range(of: Data(marker.utf8)) == nil, "Found marker in \(url.path)")
                }
            }
        }

        func assertVaultEmpty() {
            let vault = store.appendingPathComponent("Vault", isDirectory: true)
            let items = (try? FileManager.default.subpathsOfDirectory(atPath: vault.path)) ?? []
            #expect(items.isEmpty, "Vault is not empty: \(items)")
        }

        func assertQuarantineEmpty() {
            let quarantine = store.appendingPathComponent("Quarantine", isDirectory: true)
            let items = (try? FileManager.default.subpathsOfDirectory(atPath: quarantine.path)) ?? []
            #expect(items.isEmpty, "Quarantine is not empty: \(items)")
        }

        func assertNoSecretInCheckpointRefs(_ markers: [String], excludingHead: Bool = false) throws {
            let rawRefs = String(
                decoding: try Self.git(["for-each-ref", "--format=%(refname)", "refs/deckel/checkpoints", "refs/oovra/cp"], in: repo),
                as: UTF8.self
            )
            let refs = rawRefs.split(separator: "\n").map(String.init)
            #expect(refs.contains { $0.hasPrefix("refs/deckel/checkpoints/") })
            #expect(refs.contains { $0.hasPrefix("refs/oovra/cp/") })

            var revListArgs = ["rev-list", "--objects"] + refs
            if excludingHead { revListArgs.append("^HEAD") }
            let objects = String(decoding: try Self.git(revListArgs, in: repo), as: UTF8.self)
                .split(separator: "\n")
                .compactMap { $0.split(separator: " ", maxSplits: 1).first.map(String.init) }
            #expect(!objects.isEmpty)

            let batchInput = Data((objects.joined(separator: "\n") + "\n").utf8)
            let batchOutput = try Self.git(["cat-file", "--batch"], in: repo, stdin: batchInput)
            for marker in markers {
                #expect(batchOutput.range(of: Data(marker.utf8)) == nil, "Found marker in checkpoint ref objects")
            }
        }
    }

    @Test("Untracked secret files never enter Vault, Quarantine, or checkpoint refs and stay untouched on restore")
    func untrackedSecretsExcluded() async throws {
        let harness = try Harness()
        do {
            try harness.write("app.txt", "v1\n")
            try harness.write(".env.example", "API_KEY=placeholder\n")
            try Harness.git(["add", "app.txt", ".env.example"], in: harness.repo)
            try Harness.git(["commit", "-q", "-m", "initial"], in: harness.repo)

            let initialSecrets: [(String, String)] = [
                (".env", "MARKER_DOT_ENV_FIRST_9182"),
                (".env.local", "MARKER_ENV_LOCAL_FIRST_8273"),
                ("prod.env", "MARKER_PROD_ENV_FIRST_7364"),
                ("sub/.env.local", "MARKER_SUB_ENV_FIRST_6455"),
                (".envrc", "MARKER_ENVRC_FIRST_5546"),
                ("id_ed25519", "MARKER_SSH_KEY_FIRST_4637"),
                ("certs/server.key", "MARKER_TLS_KEY_FIRST_3728"),
                ("credentials.json", "MARKER_CREDS_FIRST_2819"),
                ("secrets.yaml", "MARKER_SECRETS_YAML_FIRST_1901"),
                (".npmrc", "MARKER_NPMRC_FIRST_0192"),
            ]
            for (path, marker) in initialSecrets {
                try harness.write(path, "TOKEN=\(marker)\n")
            }
            try harness.write("app.txt", "v2\n")
            try harness.write(".env.example", "API_KEY=updated-example\n")

            let saved = try await harness.ask([
                "do": "save",
                "path": harness.repo.path,
                "label": "First",
            ])
            let stateID = try #require(saved["id"] as? String)
            #expect(saved["files"] as? Int == 2)
            let firstMarkers = initialSecrets.map(\.1)

            harness.assertVaultEmpty()
            try harness.assertNoSecretInStore(firstMarkers)
            try harness.assertNoSecretInCheckpointRefs(firstMarkers)

            let updatedSecrets = initialSecrets.map { ($0.0, "\($0.1)_AFTER") }
            for (path, marker) in updatedSecrets {
                try harness.write(path, "TOKEN=\(marker)\n")
            }
            try harness.write("app.txt", "v3\n")
            try harness.write(".env.example", "API_KEY=later-example\n")
            try harness.write("drift.txt", "new\n")

            let preview = try await harness.ask([
                "do": "look_back",
                "path": harness.repo.path,
                "state": stateID,
            ])
            let previewChanges = try #require(preview["changes"] as? [[String: Any]])
            let previewPaths = Set(previewChanges.compactMap { $0["path"] as? String })
            #expect(previewPaths == Set(["app.txt", ".env.example", "drift.txt"]))

            let secretPreview = try await harness.ask([
                "do": "look_back",
                "path": harness.repo.path,
                "state": stateID,
                "files": [".env", "prod.env"],
            ])
            let secretChanges = try #require(secretPreview["changes"] as? [[String: Any]])
            #expect(secretChanges.isEmpty)

            let restored = try await harness.ask([
                "do": "go_back",
                "path": harness.repo.path,
                "state": stateID,
            ])
            let restoredFiles = Set((restored["files"] as? [String]) ?? [])
            let movedAside = Set((restored["moved_aside"] as? [String]) ?? [])
            #expect(restoredFiles == Set(["app.txt", ".env.example"]))
            #expect(movedAside == Set(["drift.txt"]))
            let movedTo = try #require(restored["moved_to"] as? String)
            #expect(((try? FileManager.default.subpathsOfDirectory(atPath: movedTo)) ?? []) == ["drift.txt"])
            #expect(try harness.read("app.txt") == "v2\n")
            #expect(try harness.read(".env.example") == "API_KEY=updated-example\n")

            for (path, marker) in updatedSecrets {
                #expect(try harness.read(path) == "TOKEN=\(marker)\n")
            }

            let allMarkers = firstMarkers + updatedSecrets.map(\.1)
            harness.assertVaultEmpty()
            try harness.assertNoSecretInStore(allMarkers)
            try harness.assertNoSecretInCheckpointRefs(allMarkers)

            await harness.finish()
        } catch {
            await harness.finish()
            throw error
        }
    }

    @Test("Staged and tracked secret edits stay out of checkpoint refs and sidecars")
    func stagedAndTrackedSecretsExcluded() async throws {
        let harness = try Harness()
        do {
            try harness.write("app.txt", "base\n")
            try harness.write("id_rsa", "committed-placeholder\n")
            try Harness.git(["add", "app.txt", "id_rsa"], in: harness.repo)
            try Harness.git(["commit", "-q", "-m", "initial"], in: harness.repo)

            let stagedDotEnv = "MARKER_STAGED_DOT_ENV_4411"
            let stagedProdEnv = "MARKER_STAGED_PROD_ENV_5522"
            let editedTrackedKey = "MARKER_TRACKED_KEY_6633"
            try harness.write(".env", "SECRET=\(stagedDotEnv)\n")
            try harness.write("prod.env", "SECRET=\(stagedProdEnv)\n")
            try Harness.git(["add", ".env", "prod.env"], in: harness.repo)
            try harness.write("id_rsa", "\(editedTrackedKey)\n")
            try harness.write("app.txt", "dirty\n")

            let saved = try await harness.ask([
                "do": "save",
                "path": harness.repo.path,
                "label": "Staged secrets",
            ])
            let stateID = try #require(saved["id"] as? String)
            #expect(saved["files"] as? Int == 1)
            let initialMarkers = [stagedDotEnv, stagedProdEnv, editedTrackedKey]

            harness.assertVaultEmpty()
            try harness.assertNoSecretInStore(initialMarkers)
            try harness.assertNoSecretInCheckpointRefs(initialMarkers, excludingHead: true)

            let rawRef = try #require(
                String(
                    decoding: try Harness.git(["for-each-ref", "--format=%(refname)", "refs/deckel/checkpoints"], in: harness.repo),
                    as: UTF8.self
                ).split(separator: "\n").map(String.init).first
            )
            let treeFiles = Set(
                String(
                    decoding: try Harness.git(["ls-tree", "-r", "--name-only", rawRef], in: harness.repo),
                    as: UTF8.self
                ).split(separator: "\n").map(String.init)
            )
            #expect(!treeFiles.contains(".env"))
            #expect(!treeFiles.contains("prod.env"))
            #expect(!treeFiles.contains("id_rsa"))
            let stagedFiles = Set(
                String(
                    decoding: try Harness.git(["ls-tree", "-r", "--name-only", "\(rawRef)^2:staged"], in: harness.repo),
                    as: UTF8.self
                ).split(separator: "\n").map(String.init)
            )
            #expect(!stagedFiles.contains(".env"))
            #expect(!stagedFiles.contains("prod.env"))
            #expect(!stagedFiles.contains("id_rsa"))

            let laterDotEnv = "MARKER_STAGED_DOT_ENV_AFTER_7744"
            let laterProdEnv = "MARKER_STAGED_PROD_ENV_AFTER_8855"
            let laterTrackedKey = "MARKER_TRACKED_KEY_AFTER_9966"
            try harness.write(".env", "SECRET=\(laterDotEnv)\n")
            try harness.write("prod.env", "SECRET=\(laterProdEnv)\n")
            try harness.write("id_rsa", "\(laterTrackedKey)\n")
            try harness.write("app.txt", "later\n")

            let secretStageBefore = try Harness.git(["ls-files", "-s", "-z"], in: harness.repo)
                .split(separator: 0, omittingEmptySubsequences: true)
                .map { String(decoding: $0, as: UTF8.self) }
                .filter { line in
                    guard let tab = line.firstIndex(of: "\t") else { return false }
                    return [".env", "prod.env", "id_rsa"].contains(String(line[line.index(after: tab)...]))
                }
            #expect(secretStageBefore.count == 3)

            _ = try await harness.ask([
                "do": "go_back",
                "path": harness.repo.path,
                "state": stateID,
            ])

            #expect(try harness.read("app.txt") == "dirty\n")
            #expect(try harness.read(".env") == "SECRET=\(laterDotEnv)\n")
            #expect(try harness.read("prod.env") == "SECRET=\(laterProdEnv)\n")
            #expect(try harness.read("id_rsa") == "\(laterTrackedKey)\n")
            let secretStageAfter = try Harness.git(["ls-files", "-s", "-z"], in: harness.repo)
                .split(separator: 0, omittingEmptySubsequences: true)
                .map { String(decoding: $0, as: UTF8.self) }
                .filter { line in
                    guard let tab = line.firstIndex(of: "\t") else { return false }
                    return [".env", "prod.env", "id_rsa"].contains(String(line[line.index(after: tab)...]))
                }
            #expect(secretStageAfter == secretStageBefore)
            #expect(String(decoding: try Harness.git(["show", ":app.txt"], in: harness.repo), as: UTF8.self) == "base\n")

            let allMarkers = initialMarkers + [laterDotEnv, laterProdEnv, laterTrackedKey]
            harness.assertVaultEmpty()
            try harness.assertNoSecretInStore(allMarkers)
            try harness.assertNoSecretInCheckpointRefs(allMarkers, excludingHead: true)

            await harness.finish()
        } catch {
            await harness.finish()
            throw error
        }
    }

    @Test("Gitignored .env and prod.env are never cloned into Vault or touched on restore")
    func gitignoredSecretsExcluded() async throws {
        let harness = try Harness()
        do {
            try harness.write(".gitignore", ".env\n.env.local\n*.env\n")
            try harness.write("app.txt", "v1\n")
            try Harness.git(["add", ".gitignore", "app.txt"], in: harness.repo)
            try Harness.git(["commit", "-q", "-m", "initial"], in: harness.repo)

            let firstDotEnv = "MARKER_IGNORED_DOT_ENV_1010"
            let firstLocalEnv = "MARKER_IGNORED_LOCAL_ENV_2020"
            let firstProdEnv = "MARKER_IGNORED_PROD_ENV_3030"
            try harness.write(".env", "SECRET=\(firstDotEnv)\n")
            try harness.write(".env.local", "SECRET=\(firstLocalEnv)\n")
            try harness.write("prod.env", "SECRET=\(firstProdEnv)\n")
            try harness.write("app.txt", "v2\n")

            let saved = try await harness.ask([
                "do": "save",
                "path": harness.repo.path,
                "label": "With ignored env",
            ])
            let stateID = try #require(saved["id"] as? String)
            #expect(saved["files"] as? Int == 1)

            let firstMarkers = [firstDotEnv, firstLocalEnv, firstProdEnv]
            harness.assertVaultEmpty()
            try harness.assertNoSecretInStore(firstMarkers)
            try harness.assertNoSecretInCheckpointRefs(firstMarkers)

            let laterDotEnv = "MARKER_IGNORED_DOT_ENV_4040"
            let laterLocalEnv = "MARKER_IGNORED_LOCAL_ENV_5050"
            let laterProdEnv = "MARKER_IGNORED_PROD_ENV_6060"
            try harness.write(".env", "SECRET=\(laterDotEnv)\n")
            try harness.write(".env.local", "SECRET=\(laterLocalEnv)\n")
            try harness.write("prod.env", "SECRET=\(laterProdEnv)\n")
            try harness.write("app.txt", "v3\n")
            try harness.write("extra.txt", "temp\n")

            let restored = try await harness.ask([
                "do": "go_back",
                "path": harness.repo.path,
                "state": stateID,
            ])
            #expect(restored["files"] as? [String] == ["app.txt"])
            #expect(restored["moved_aside"] as? [String] == ["extra.txt"])
            let movedTo = try #require(restored["moved_to"] as? String)
            #expect(((try? FileManager.default.subpathsOfDirectory(atPath: movedTo)) ?? []) == ["extra.txt"])
            #expect(try harness.read("app.txt") == "v2\n")
            #expect(try harness.read(".env") == "SECRET=\(laterDotEnv)\n")
            #expect(try harness.read(".env.local") == "SECRET=\(laterLocalEnv)\n")
            #expect(try harness.read("prod.env") == "SECRET=\(laterProdEnv)\n")

            let allMarkers = firstMarkers + [laterDotEnv, laterLocalEnv, laterProdEnv]
            harness.assertVaultEmpty()
            try harness.assertNoSecretInStore(allMarkers)
            try harness.assertNoSecretInCheckpointRefs(allMarkers)

            await harness.finish()
        } catch {
            await harness.finish()
            throw error
        }
    }

    @Test("Reviewed content must still match when a restore seals the worktree")
    func changedAfterReview() async throws {
        let harness = try Harness()
        do {
            try harness.write("a.txt", "initial")
            try Harness.git(["add", "a.txt"], in: harness.repo)
            try Harness.git(["commit", "-q", "-m", "initial"], in: harness.repo)
            let saved = try await harness.ask(["do": "save", "path": harness.repo.path])
            let id = try #require(saved["id"] as? String)
            try harness.write("a.txt", "first")
            let preview = try await harness.ask(["do": "look_back", "path": harness.repo.path, "state": id])
            let tree = try #require(preview["tree"] as? String)
            try harness.write("a.txt", "other")
            await #expect(throws: NSError.self) {
                _ = try await harness.ask(["do": "go_back", "path": harness.repo.path, "state": id, "tree": tree])
            }
            #expect(try harness.read("a.txt") == "other")
            await harness.finish()
        } catch {
            await harness.finish()
            throw error
        }
    }

    @Test("Ignored files require a fresh review and undo restores absence")
    func chosenIgnored() async throws {
        let h = try Harness()
        do {
            try h.write(".gitignore", "cache/\n.env\n")
            try Harness.git(["add", ".gitignore"], in: h.repo)
            try Harness.git(["commit", "-qm", "base"], in: h.repo)
            try h.write("cache/file", "one")
            try h.write(".env", "do not copy")
            let saved = try await h.ask(["do": "save", "path": h.repo.path, "ignored": ["cache/file", ".env"]])
            #expect(saved["ignored"] as? [String] == ["cache/file"])
            let id = try #require(saved["id"] as? String)
            try h.write("cache/file", "two")
            let preview = try await h.ask(["do": "look_back", "path": h.repo.path, "state": id])
            let tree = try #require(preview["tree"] as? String)
            try h.write("cache/file", "new")
            await #expect(throws: NSError.self) {
                _ = try await h.ask(["do": "go_back", "path": h.repo.path, "state": id, "tree": tree])
            }
            #expect(try h.read("cache/file") == "new")
            try FileManager.default.removeItem(at: h.repo.appendingPathComponent("cache/file"))
            let result = try await h.ask(["do": "go_back", "path": h.repo.path, "state": id])
            #expect(try h.read("cache/file") == "one")
            let before = try #require(result["before"] as? [String: Any])
            let undo = try #require(before["id"] as? String)
            _ = try await h.ask(["do": "go_back", "path": h.repo.path, "state": undo, "is_undo": true])
            #expect(!h.exists("cache/file"))
            await h.finish()
        } catch {
            await h.finish()
            throw error
        }
    }

    @Test("is_undo scopes restore to passed paths and skips missing paths")
    func isUndoScopesAndSkipsMissing() async throws {
        let harness = try Harness()
        do {
            try harness.write("a.txt", "one\n")
            try harness.write("b.txt", "one\n")
            try Harness.git(["add", "a.txt", "b.txt"], in: harness.repo)
            try Harness.git(["commit", "-q", "-m", "initial"], in: harness.repo)

            try harness.write("a.txt", "two\n")
            let checkpoint = try await harness.ask([
                "do": "save",
                "path": harness.repo.path,
                "label": "Point A",
            ])
            let checkpointID = try #require(checkpoint["id"] as? String)

            try harness.write("a.txt", "three\n")
            try harness.write("b.txt", "three\n")
            try harness.write("temp.txt", "draft\n")

            let restored = try await harness.ask([
                "do": "go_back",
                "path": harness.repo.path,
                "state": checkpointID,
            ])
            let files = try #require(restored["files"] as? [String])
            let movedAside = try #require(restored["moved_aside"] as? [String])
            let before = try #require(restored["before"] as? [String: Any])
            let beforeID = try #require(before["id"] as? String)
            #expect(Set(files) == Set(["a.txt", "b.txt"]))
            #expect(movedAside == ["temp.txt"])
            #expect(!harness.exists("temp.txt"))

            try harness.write("keep.txt", "newer edit\n")

            _ = try await harness.ask([
                "do": "go_back",
                "path": harness.repo.path,
                "state": beforeID,
                "files": files + movedAside,
                "is_undo": true,
            ])
            #expect(try harness.read("a.txt") == "three\n")
            #expect(try harness.read("b.txt") == "three\n")
            #expect(try harness.read("temp.txt") == "draft\n")
            #expect(try harness.read("keep.txt") == "newer edit\n")

            try harness.write("a.txt", "four\n")
            await #expect(throws: Error.self) {
                _ = try await harness.ask([
                    "do": "go_back",
                    "path": harness.repo.path,
                    "state": beforeID,
                    "files": ["a.txt", "vanished.txt"],
                    "is_undo": false,
                ])
            }
            #expect(try harness.read("a.txt") == "four\n")

            _ = try await harness.ask([
                "do": "go_back",
                "path": harness.repo.path,
                "state": beforeID,
                "files": ["a.txt", "vanished.txt"],
                "is_undo": true,
            ])
            #expect(try harness.read("a.txt") == "three\n")
            #expect(try harness.read("b.txt") == "three\n")
            #expect(try harness.read("keep.txt") == "newer edit\n")

            try harness.write("a.txt", "five\n")
            await #expect(throws: Error.self) {
                _ = try await harness.ask([
                    "do": "go_back",
                    "path": harness.repo.path,
                    "state": beforeID,
                    "files": ["a.txt", "vanished.txt"],
                ])
            }
            #expect(try harness.read("a.txt") == "five\n")
            #expect(try harness.read("b.txt") == "three\n")
            #expect(try harness.read("keep.txt") == "newer edit\n")

            await harness.finish()
        } catch {
            await harness.finish()
            throw error
        }
    }

    @Test("Partial restore requesting secret paths leaves them and other files untouched")
    func partialRestoreSkipsSecrets() async throws {
        let harness = try Harness()
        do {
            try harness.write("a.txt", "v1\n")
            try harness.write("b.txt", "v1\n")
            try Harness.git(["add", "a.txt", "b.txt"], in: harness.repo)
            try Harness.git(["commit", "-q", "-m", "initial"], in: harness.repo)

            let saved = try await harness.ask([
                "do": "save",
                "path": harness.repo.path,
                "label": "Clean",
            ])
            let stateID = try #require(saved["id"] as? String)

            let dotEnvMarker = "MARKER_PARTIAL_DOT_ENV_1122"
            let prodEnvMarker = "MARKER_PARTIAL_PROD_ENV_3344"
            try harness.write("a.txt", "v2\n")
            try harness.write("b.txt", "v2\n")
            try harness.write(".env", "KEY=\(dotEnvMarker)\n")
            try harness.write("prod.env", "KEY=\(prodEnvMarker)\n")

            let restored = try await harness.ask([
                "do": "go_back",
                "path": harness.repo.path,
                "state": stateID,
                "files": ["a.txt", ".env", "prod.env"],
            ])
            #expect(restored["files"] as? [String] == ["a.txt"])
            #expect(try harness.read("a.txt") == "v1\n")
            #expect(try harness.read("b.txt") == "v2\n")
            #expect(try harness.read(".env") == "KEY=\(dotEnvMarker)\n")
            #expect(try harness.read("prod.env") == "KEY=\(prodEnvMarker)\n")

            harness.assertVaultEmpty()
            try harness.assertNoSecretInStore([dotEnvMarker, prodEnvMarker])
            try harness.assertNoSecretInCheckpointRefs([dotEnvMarker, prodEnvMarker])

            await harness.finish()
        } catch {
            await harness.finish()
            throw error
        }
    }

    @Test("Raw sidecar index omits staged secrets while keeping non-secret index flags")
    func rawSidecarExcludesSecrets() async throws {
        let harness = try Harness()
        do {
            try harness.write("app.txt", "base\n")
            try harness.write("flagged.txt", "keep\n")
            try Harness.git(["add", "app.txt", "flagged.txt"], in: harness.repo)
            try Harness.git(["commit", "-q", "-m", "initial"], in: harness.repo)
            try Harness.git(["update-index", "--skip-worktree", "--", "flagged.txt"], in: harness.repo)

            let dotEnvMarker = "MARKER_RAW_DOT_ENV_1357"
            let prodEnvMarker = "MARKER_RAW_PROD_ENV_2468"
            try harness.write(".env", "SECRET=\(dotEnvMarker)\n")
            try harness.write("prod.env", "SECRET=\(prodEnvMarker)\n")
            try Harness.git(["add", ".env", "prod.env"], in: harness.repo)
            try harness.write("app.txt", "dirty\n")

            _ = try await harness.ask([
                "do": "save",
                "path": harness.repo.path,
                "label": "Raw sidecar",
            ])

            let rawRef = try #require(
                String(
                    decoding: try Harness.git(["for-each-ref", "--format=%(refname)", "refs/deckel/checkpoints"], in: harness.repo),
                    as: UTF8.self
                ).split(separator: "\n").map(String.init).first
            )
            let rawIndexData = try Harness.git(["cat-file", "blob", "\(rawRef)^2:index"], in: harness.repo)
            let tempIndex = harness.root.appendingPathComponent("raw-sidecar.index")
            try rawIndexData.write(to: tempIndex)
            let tagged = try Harness.git(["ls-files", "-v", "-z"], in: harness.repo, extraEnvironment: ["GIT_INDEX_FILE": tempIndex.path])
                .split(separator: 0, omittingEmptySubsequences: true)
                .map { String(decoding: $0, as: UTF8.self) }
            #expect(tagged.contains("S flagged.txt"))
            #expect(!tagged.contains { $0.hasSuffix(" .env") || $0.hasSuffix(" prod.env") })

            let markers = [dotEnvMarker, prodEnvMarker]
            harness.assertVaultEmpty()
            try harness.assertNoSecretInStore(markers)
            try harness.assertNoSecretInCheckpointRefs(markers)

            await harness.finish()
        } catch {
            await harness.finish()
            throw error
        }
    }

    @Test("Full restore preserves intent-to-add, skip-worktree, and assume-unchanged on secret index entries")
    func publishStagingPreservesSecretIndexFlags() async throws {
        let harness = try Harness()
        do {
            try harness.write("app.txt", "v1\n")
            try harness.write("credentials.json", "{\"key\":\"placeholder\"}\n")
            try harness.write("prod.env", "KEY=placeholder\n")
            try Harness.git(["add", "app.txt", "credentials.json", "prod.env"], in: harness.repo)
            try Harness.git(["commit", "-q", "-m", "initial"], in: harness.repo)

            let itaMarker = "MARKER_ITA_ENV_1111"
            let skipMarker = "MARKER_SKIP_CREDS_2222"
            let assumeMarker = "MARKER_ASSUME_PROD_3333"
            try harness.write(".env", "SECRET=\(itaMarker)\n")
            try Harness.git(["add", "-f", "-N", "--", ".env"], in: harness.repo)
            try harness.write("credentials.json", "{\"key\":\"\(skipMarker)\"}\n")
            try Harness.git(["update-index", "--skip-worktree", "--", "credentials.json"], in: harness.repo)
            try harness.write("prod.env", "KEY=\(assumeMarker)\n")
            try Harness.git(["update-index", "--assume-unchanged", "--", "prod.env"], in: harness.repo)
            try harness.write("app.txt", "v2\n")

            let saved = try await harness.ask([
                "do": "save",
                "path": harness.repo.path,
                "label": "With flagged secrets",
            ])
            let stateID = try #require(saved["id"] as? String)
            let markers = [itaMarker, skipMarker, assumeMarker]

            harness.assertVaultEmpty()
            try harness.assertNoSecretInStore(markers)
            try harness.assertNoSecretInCheckpointRefs(markers, excludingHead: true)

            try harness.write("app.txt", "v3\n")
            _ = try await harness.ask([
                "do": "go_back",
                "path": harness.repo.path,
                "state": stateID,
            ])

            #expect(try harness.read("app.txt") == "v2\n")
            #expect(try harness.read(".env") == "SECRET=\(itaMarker)\n")
            #expect(try harness.read("credentials.json") == "{\"key\":\"\(skipMarker)\"}\n")
            #expect(try harness.read("prod.env") == "KEY=\(assumeMarker)\n")

            let statusEntries = try Harness.git(["status", "--porcelain=v2", "-z", "-uno"], in: harness.repo)
                .split(separator: 0, omittingEmptySubsequences: true)
                .map { String(decoding: $0, as: UTF8.self) }
            #expect(statusEntries.contains { $0.hasPrefix("1 .A ") && $0.hasSuffix(" .env") })

            let cachedFiles = Set(
                try Harness.git(["diff", "--cached", "--name-only", "-z"], in: harness.repo)
                    .split(separator: 0, omittingEmptySubsequences: true)
                    .map { String(decoding: $0, as: UTF8.self) }
            )
            #expect(!cachedFiles.contains(".env"))
            #expect(!cachedFiles.contains("credentials.json"))
            #expect(!cachedFiles.contains("prod.env"))

            let tagged = try Harness.git(["ls-files", "-v", "-z"], in: harness.repo)
                .split(separator: 0, omittingEmptySubsequences: true)
                .map { String(decoding: $0, as: UTF8.self) }
            #expect(tagged.contains("S credentials.json"))
            #expect(tagged.contains("h prod.env"))

            harness.assertVaultEmpty()
            try harness.assertNoSecretInStore(markers)
            try harness.assertNoSecretInCheckpointRefs(markers, excludingHead: true)

            await harness.finish()
        } catch {
            await harness.finish()
            throw error
        }
    }

    @Test("File and directory collisions involving secrets stay untouched and out of Quarantine")
    func secretFileDirectoryCollisionsStayOutOfQuarantine() async throws {
        let harnessA = try Harness()
        do {
            try harnessA.write("app.txt", "v1\n")
            try harnessA.write(".env/README.md", "folder readme\n")
            try Harness.git(["add", "app.txt", ".env/README.md"], in: harnessA.repo)
            try Harness.git(["commit", "-q", "-m", "initial"], in: harnessA.repo)

            let saved = try await harnessA.ask([
                "do": "save",
                "path": harnessA.repo.path,
                "label": "Dir named .env",
            ])
            let stateID = try #require(saved["id"] as? String)

            let markerA = "MARKER_COLLISION_FILE_4455"
            try FileManager.default.removeItem(at: harnessA.repo.appendingPathComponent(".env", isDirectory: true))
            try harnessA.write(".env", "SECRET=\(markerA)\n")
            try harnessA.write("app.txt", "v2\n")

            let preview = try await harnessA.ask([
                "do": "look_back",
                "path": harnessA.repo.path,
                "state": stateID,
            ])
            let previewPaths = Set(((preview["changes"] as? [[String: Any]]) ?? []).compactMap { $0["path"] as? String })
            #expect(previewPaths == Set(["app.txt"]))

            let restored = try await harnessA.ask([
                "do": "go_back",
                "path": harnessA.repo.path,
                "state": stateID,
            ])
            #expect(restored["files"] as? [String] == ["app.txt"])
            #expect((restored["moved_aside"] as? [String])?.isEmpty == true)
            #expect(try harnessA.read("app.txt") == "v1\n")
            #expect(try harnessA.read(".env") == "SECRET=\(markerA)\n")

            harnessA.assertQuarantineEmpty()
            harnessA.assertVaultEmpty()
            try harnessA.assertNoSecretInStore([markerA])
            try harnessA.assertNoSecretInCheckpointRefs([markerA])

            await harnessA.finish()
        } catch {
            await harnessA.finish()
            throw error
        }

        let harnessB = try Harness()
        do {
            try harnessB.write("app.txt", "v1\n")
            try harnessB.write("config", "plain file\n")
            try Harness.git(["add", "app.txt", "config"], in: harnessB.repo)
            try Harness.git(["commit", "-q", "-m", "initial"], in: harnessB.repo)

            let saved = try await harnessB.ask([
                "do": "save",
                "path": harnessB.repo.path,
                "label": "File named config",
            ])
            let stateID = try #require(saved["id"] as? String)

            let markerB = "MARKER_COLLISION_DIR_6677"
            try FileManager.default.removeItem(at: harnessB.repo.appendingPathComponent("config"))
            try harnessB.write("config/.env", "SECRET=\(markerB)\n")
            try harnessB.write("app.txt", "v2\n")

            let preview = try await harnessB.ask([
                "do": "look_back",
                "path": harnessB.repo.path,
                "state": stateID,
            ])
            let previewPaths = Set(((preview["changes"] as? [[String: Any]]) ?? []).compactMap { $0["path"] as? String })
            #expect(previewPaths == Set(["app.txt"]))

            let restored = try await harnessB.ask([
                "do": "go_back",
                "path": harnessB.repo.path,
                "state": stateID,
            ])
            #expect(restored["files"] as? [String] == ["app.txt"])
            #expect((restored["moved_aside"] as? [String])?.isEmpty == true)
            #expect(try harnessB.read("app.txt") == "v1\n")
            #expect(try harnessB.read("config/.env") == "SECRET=\(markerB)\n")

            harnessB.assertQuarantineEmpty()
            harnessB.assertVaultEmpty()
            try harnessB.assertNoSecretInStore([markerB])
            try harnessB.assertNoSecretInCheckpointRefs([markerB])

            await harnessB.finish()
        } catch {
            await harnessB.finish()
            throw error
        }
    }
}
