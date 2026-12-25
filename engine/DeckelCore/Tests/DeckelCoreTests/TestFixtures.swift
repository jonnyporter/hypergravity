import Foundation
import DeckelCore

final class TempGitFixture: Sendable {
    let baseURL: URL
    let mainRepoURL: URL
    let storeDirURL: URL

    init(name: String = UUID().uuidString) async throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory
            .appendingPathComponent("deckel-test-\(name)-\(UUID().uuidString.prefix(8))", isDirectory: true)
            .resolvingSymlinksInPath()
        let repo = root.appendingPathComponent("demo-repo", isDirectory: true)
        let storeDir = root.appendingPathComponent("store", isDirectory: true)

        try fm.createDirectory(at: repo, withIntermediateDirectories: true)
        try fm.createDirectory(at: storeDir, withIntermediateDirectories: true)

        self.baseURL = root
        self.mainRepoURL = repo
        self.storeDirURL = storeDir

        try await runGit(["init", "-b", "main"], in: repo)
        try await runGit(["config", "user.name", "Deckel Test"], in: repo)
        try await runGit(["config", "user.email", "test@oovra.local"], in: repo)
    }

    func cleanup() {
        try? FileManager.default.removeItem(at: baseURL)
    }

    @discardableResult
    func runGit(_ args: [String], in dir: URL? = nil) async throws -> CommandResult {
        let res = try await CommandRunner.shared.runGit(args, in: dir ?? mainRepoURL)
        guard res.succeeded else {
            throw DeckelError.commandFailed(executable: "git \(args.joined(separator: " "))", exitCode: res.exitCode, stderr: res.stderrString)
        }
        return res
    }

    func writeFile(_ relativePath: String, content: String, in dir: URL? = nil) throws {
        let target = (dir ?? mainRepoURL).appendingPathComponent(relativePath)
        try FileManager.default.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data(content.utf8).write(to: target)
    }

    func readFile(_ relativePath: String, in dir: URL? = nil) throws -> String {
        let target = (dir ?? mainRepoURL).appendingPathComponent(relativePath)
        return try String(contentsOf: target, encoding: .utf8)
    }

    func commitAll(_ message: String, in dir: URL? = nil) async throws {
        try await runGit(["add", "-A"], in: dir)
        try await runGit(["commit", "-m", message], in: dir)
    }

    func addLinkedWorktree(folderName: String, branchName: String) async throws -> URL {
        let wtURL = baseURL.appendingPathComponent(folderName, isDirectory: true)
        try await runGit(["worktree", "add", "-b", branchName, wtURL.path])
        return wtURL.resolvingSymlinksInPath()
    }
}
