import Darwin
import Foundation

/// Run only after signature verification and comparison of the staged tree.
/// Importing the CLI never calls main, so no listener, recovery or settings.
enum HelperWarmup {
    static func process(in app: URL, home: URL) -> Process {
        let task = Process()
        task.executableURL = app.appending(path: "Contents/Resources/helper/bin/hypergravity-helper")
        task.arguments = ["-I", "-B", "-c", "import hypergravity_server.cli"]
        task.currentDirectoryURL = home
        task.environment = ["HOME": home.path, "TMPDIR": home.path, "PATH": "/usr/bin:/bin"]
        task.standardInput = FileHandle.nullDevice
        task.standardOutput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        task.qualityOfService = .utility
        return task
    }

    /// The normal startup trial remains authoritative, including for older helpers.
    static func run(_ task: Process, timeout: TimeInterval = 12) {
        let done = DispatchSemaphore(value: 0)
        task.terminationHandler = { _ in done.signal() }
        do { try task.run() } catch { return }
        if done.wait(timeout: .now() + timeout) == .timedOut, task.isRunning {
            kill(task.processIdentifier, SIGKILL)
        }
        task.waitUntilExit()
    }
}
