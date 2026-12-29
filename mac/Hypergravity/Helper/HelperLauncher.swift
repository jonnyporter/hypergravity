import Foundation
import CryptoKit

/// Exit codes the helper uses when it does not want to run (server/hypergravity_server/lifecycle.py).
enum HelperExit {
    static let alreadyRunning: Int32 = 75
    static let portInUse: Int32 = 76
    static let damagedSettings: Int32 = 78
}

protocol RunningHelper: AnyObject, Sendable {
    var pid: pid_t { get }
    /// Returns when the process has ended.
    func waitForExit() async -> Int32
    func stop() async
    func commitUpdate() throws
}

protocol HelperLaunching: Sendable {
    func launch(port: Int, savePort: Bool, trial: Bool) async throws -> any RunningHelper
}

enum HelperLaunchError: LocalizedError {
    case missing

    var errorDescription: String? {
        Copy.Transport.missingHelper
    }
}

/// Starts the helper that is inside the app.
struct BundledHelper: HelperLaunching {
    let executable: URL
    var arguments = ["-I", "-B", "-m", "hypergravity_server.cli"]
    let files: HelperFiles
    var environment: @Sendable () async -> [String: String] = { await HelperEnvironment.make() }

    static func inside(_ bundle: Bundle, files: HelperFiles) -> BundledHelper {
        let folder = bundle.resourceURL ?? bundle.bundleURL
        return BundledHelper(executable: folder.appending(path: "helper/bin/hypergravity-helper"), files: files)
    }

    func launch(port: Int, savePort: Bool, trial: Bool) async throws -> any RunningHelper {
        let executable = executable
        let arguments = arguments
        let files = files
        let environment = environment
        return try await Task.detached(priority: .userInitiated) {
            guard FileManager.default.isExecutableFile(atPath: executable.path) else {
                throw HelperLaunchError.missing
            }
            let process = Process()
            process.executableURL = executable
            process.arguments = arguments + ["--app-owned", "--port", String(port)] + (savePort ? ["--save-port"] : [])
            process.environment = await environment()
            process.environment?["HYPERGRAVITY_APP_PIPE"] = trial ? "trial" : "1"
            process.currentDirectoryURL = HelperFiles.homeFolder()
            let log = HelperLog.open(files.log)
            process.standardOutput = log ?? FileHandle.nullDevice
            process.standardError = log ?? FileHandle.nullDevice
            let secret = SymmetricKey(size: .bits256).withUnsafeBytes { Data($0).base64EncodedString() }
            return try HelperProcess(process, appSecret: secret)
        }.value
    }
}

/// A helper this app started. The app keeps the writing end of its standard input: when the
/// app goes away, for whatever reason, the helper reads the end of the file and stops.
final class HelperProcess: RunningHelper, @unchecked Sendable {
    private let process: Process
    private let input = Pipe()
    private let exit = ExitCode()

    var pid: pid_t { process.processIdentifier }

    let appSecret: String?

    init(_ process: Process, appSecret: String? = nil) throws {
        self.process = process
        self.appSecret = appSecret
        // Only a trial receives another byte after this line.
        if let appSecret { try input.fileHandleForWriting.write(contentsOf: Data((appSecret + "\n").utf8)) }
        process.standardInput = input
        let exit = exit
        process.terminationHandler = { exit.set($0.terminationStatus) }
        try process.run()
        try? input.fileHandleForReading.close()
    }

    func waitForExit() async -> Int32 { await exit.value() }

    func commitUpdate() throws {
        let pipe = input.fileHandleForWriting
        guard fcntl(pipe.fileDescriptor, F_SETNOSIGPIPE, 1) == 0 else { throw CocoaError(.fileWriteUnknown) }
        try pipe.write(contentsOf: Data([1]))
    }

    /// Asks first. A helper that does not stop within a few seconds is ended together with
    /// everything it started.
    func stop() async {
        guard process.isRunning else { return }
        try? input.fileHandleForWriting.close()
        process.terminate()
        let pid = pid
        let last = Task {
            try await Task.sleep(for: .seconds(6))
            if process.isRunning, kill(-pid, SIGKILL) != 0 { kill(pid, SIGKILL) }
        }
        _ = await waitForExit()
        last.cancel()
    }
}

/// An exit code that many can wait for.
final class ExitCode: @unchecked Sendable {
    private let lock = NSLock()
    private var code: Int32?
    private var waiting: [CheckedContinuation<Int32, Never>] = []

    func set(_ code: Int32) {
        lock.lock()
        self.code = code
        let waiting = waiting
        self.waiting = []
        lock.unlock()
        waiting.forEach { $0.resume(returning: code) }
    }

    func value() async -> Int32 {
        await withCheckedContinuation { continuation in
            lock.lock()
            if let code {
                lock.unlock()
                continuation.resume(returning: code)
            } else {
                waiting.append(continuation)
                lock.unlock()
            }
        }
    }
}

/// The helper's own words, for when something goes wrong. Never holds the token.
enum HelperLog {
    private static let largest = 2_000_000

    static func open(_ file: URL) -> FileHandle? {
        let files = FileManager.default
        try? files.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        let size = (try? files.attributesOfItem(atPath: file.path)[.size] as? Int) ?? 0
        if size > largest {
            let old = file.appendingPathExtension("old")
            try? files.removeItem(at: old)
            try? files.moveItem(at: file, to: old)
        }
        if !files.fileExists(atPath: file.path) {
            files.createFile(atPath: file.path, contents: nil, attributes: [.posixPermissions: 0o600])
        }
        guard let handle = try? FileHandle(forWritingTo: file) else { return nil }
        _ = try? handle.seekToEnd()
        return handle
    }
}
