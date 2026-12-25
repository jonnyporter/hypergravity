import CryptoKit
import Darwin
import DeckelModel
import Foundation

/// The only code that replaces a live Git index. It prepares the new index next to the old one, takes
/// Git's own `index.lock`, checks that nobody changed the index meanwhile, and swaps it in one step.
public enum IndexPublisher {
    /// Throws when another process, such as an agent running `git commit`, holds the index.
    public static func requireUnlocked(worktree: Worktree) throws {
        let lockPath = URL(fileURLWithPath: worktree.gitDir).appendingPathComponent("index.lock").path
        if FileManager.default.fileExists(atPath: lockPath) {
            throw DeckelError.gitLockPresent(lockPath)
        }
    }

    public static func update(
        worktree: Worktree,
        prepare: @Sendable (String) async throws -> Void
    ) async throws {
        let fm = FileManager.default
        let gitDirURL = URL(fileURLWithPath: worktree.gitDir)
        let liveIndexURL = gitDirURL.appendingPathComponent("index")
        let lockURL = gitDirURL.appendingPathComponent("index.lock")

        // Respect any existing Git index lock; never clobber an active agent's lock.
        try requireUnlocked(worktree: worktree)

        let originalDigest = digest(of: liveIndexURL)
        let tempIndexURL = gitDirURL.appendingPathComponent(".deckel-index-\(UUID().uuidString)")
        defer { try? fm.removeItem(at: tempIndexURL) }

        if fm.fileExists(atPath: liveIndexURL.path) {
            try fm.copyItem(at: liveIndexURL, to: tempIndexURL)
        }

        try await prepare(tempIndexURL.path)

        // Acquire exclusive index.lock with O_CREAT | O_EXCL before publishing
        let lockFD = Darwin.open(lockURL.path, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC, 0o600)
        guard lockFD >= 0 else {
            throw DeckelError.gitLockPresent(lockURL.path)
        }
        Darwin.close(lockFD)
        defer { try? fm.removeItem(at: lockURL) }

        // Revalidate live index did not change while preparing the temporary index
        guard digest(of: liveIndexURL) == originalDigest else {
            throw DeckelError.patchConflict("The staging area changed while Deckel was updating it. Refresh and try again.")
        }

        // Publish atomically on the same directory/volume
        if fm.fileExists(atPath: tempIndexURL.path) {
            guard Darwin.rename(tempIndexURL.path, liveIndexURL.path) == 0 else {
                throw DeckelError.commandFailed(executable: "rename", exitCode: errno, stderr: String(cString: strerror(errno)))
            }
        }
    }

    private static func digest(of url: URL) -> SHA256Digest? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return SHA256.hash(data: data)
    }
}
