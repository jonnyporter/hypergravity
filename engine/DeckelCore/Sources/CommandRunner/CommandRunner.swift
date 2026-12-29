import Darwin
import Foundation
import DeckelModel
import os

/// Does what `Mutex` does, which needs macOS 15.
private struct Locked<Value: Sendable>: Sendable {
    private let lock: OSAllocatedUnfairLock<Value>

    init(_ value: Value) { lock = OSAllocatedUnfairLock(initialState: value) }

    func withLock<Result>(_ body: (inout Value) throws -> Result) rethrows -> Result {
        try lock.withLockUnchecked(body)
    }
}

// MARK: - Process Registry for Cancellation

public final class ActiveProcessHandle: Sendable {
    private struct ProcessStartTime: Sendable, Equatable {
        let sec: Int
        let usec: Int32
    }

    private struct State: Sendable {
        var pid: pid_t?
        var startTime: ProcessStartTime?
        var generation: UInt64 = 0
        var cancelled = false
    }

    private let state = Locked(State())

    public init() {}

    public var wasCancelled: Bool {
        state.withLock { $0.cancelled }
    }

    func setPID(_ pid: pid_t?) {
        let startTime = pid.flatMap(Self.readStartTime(pid:))
        let cancelTarget: (pid: pid_t, startTime: ProcessStartTime, generation: UInt64)? = state.withLock { s in
            s.generation &+= 1
            s.pid = pid
            s.startTime = startTime
            guard s.cancelled, let pid, let startTime else { return nil }
            return (pid, startTime, s.generation)
        }
        if let cancelTarget {
            stopGroup(pid: cancelTarget.pid, expectedStartTime: cancelTarget.startTime, generation: cancelTarget.generation)
        }
    }

    public func terminateProcessGroup() {
        let cancelTarget: (pid: pid_t, startTime: ProcessStartTime, generation: UInt64)? = state.withLock { s in
            s.cancelled = true
            guard let pid = s.pid, let startTime = s.startTime else { return nil }
            return (pid, startTime, s.generation)
        }
        if let cancelTarget {
            stopGroup(pid: cancelTarget.pid, expectedStartTime: cancelTarget.startTime, generation: cancelTarget.generation)
        }
    }

    private func stopGroup(pid: pid_t, expectedStartTime: ProcessStartTime, generation: UInt64) {
        guard pid > 0, Self.readStartTime(pid: pid) == expectedStartTime else { return }
        _ = Darwin.kill(-pid, SIGTERM)
        DispatchQueue.global(qos: .userInitiated).asyncAfter(deadline: .now() + 0.35) { [weak self] in
            guard let self else { return }
            let stillActive = self.state.withLock { $0.generation == generation && $0.pid == pid && $0.startTime == expectedStartTime }
            guard stillActive, Self.readStartTime(pid: pid) == expectedStartTime else { return }
            _ = Darwin.kill(-pid, SIGKILL)
        }
    }

    private static func readStartTime(pid: pid_t) -> ProcessStartTime? {
        guard pid > 0 else { return nil }
        var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
        var info = kinfo_proc()
        var size = MemoryLayout<kinfo_proc>.stride
        let rc = mib.withUnsafeMutableBufferPointer { ptr in
            Darwin.sysctl(ptr.baseAddress, UInt32(ptr.count), &info, &size, nil, 0)
        }
        guard rc == 0, size > 0, info.kp_proc.p_stat != CChar(SZOMB) else { return nil }
        let start = info.kp_proc.p_un.__p_starttime
        return ProcessStartTime(sec: start.tv_sec, usec: start.tv_usec)
    }
}

/// Decodes streaming UTF-8 byte chunks without corrupting multi-byte scalars split across read boundaries.
struct UTF8StreamDecoder: Sendable {
    private var pending: [UInt8] = []

    mutating func decode(_ bytes: ArraySlice<UInt8>) -> String {
        guard !bytes.isEmpty else { return "" }
        let combined: [UInt8]
        if pending.isEmpty {
            combined = Array(bytes)
        } else {
            var merged = pending
            merged.append(contentsOf: bytes)
            pending.removeAll(keepingCapacity: true)
            combined = merged
        }
        let split = Self.completePrefixEnd(in: combined)
        if split < combined.count {
            pending.append(contentsOf: combined[split...])
        }
        return split > 0 ? String(decoding: combined[0..<split], as: UTF8.self) : ""
    }

    mutating func flush() -> String {
        guard !pending.isEmpty else { return "" }
        defer { pending.removeAll(keepingCapacity: false) }
        return String(decoding: pending, as: UTF8.self)
    }

    private static func completePrefixEnd(in bytes: [UInt8]) -> Int {
        let count = bytes.count
        guard count > 0 else { return 0 }
        let minCheck = max(0, count - 3)
        var i = count - 1
        while i >= minCheck {
            let b = bytes[i]
            if (b & 0b1100_0000) == 0b1000_0000 {
                i -= 1
                continue
            }
            let expectedLength: Int
            if b < 0x80 {
                return count
            } else if b >= 0xC2 && b <= 0xDF {
                expectedLength = 2
            } else if b >= 0xE0 && b <= 0xEF {
                expectedLength = 3
            } else if b >= 0xF0 && b <= 0xF4 {
                expectedLength = 4
            } else {
                return count
            }
            return (count - i) < expectedLength ? i : count
        }
        return count
    }
}

// MARK: - Bounded Data Buffer

private final class LockedOutputAccumulator: Sendable {
    private struct Storage: Sendable {
        var data = Data()
        var truncated = false
    }

    private let maxBytes: Int
    /// Keep the last bytes instead of the first ones. In a long build log the error is at the end.
    private let keepsEnd: Bool
    private let storage = Locked(Storage())

    init(maxBytes: Int, keepsEnd: Bool) {
        self.maxBytes = maxBytes
        self.keepsEnd = keepsEnd
    }

    func append(_ bytes: UnsafeRawBufferPointer) {
        storage.withLock { s in
            if keepsEnd {
                s.data.append(bytes.bindMemory(to: UInt8.self))
                if s.data.count > maxBytes * 2 {
                    s.data = Data(s.data.suffix(maxBytes))
                    s.truncated = true
                }
                return
            }
            guard !s.truncated else { return }
            let remaining = maxBytes - s.data.count
            if remaining <= 0 {
                s.truncated = true
                return
            }
            if bytes.count <= remaining {
                s.data.append(bytes.bindMemory(to: UInt8.self))
            } else {
                s.data.append(bytes.bindMemory(to: UInt8.self).baseAddress!, count: remaining)
                s.truncated = true
            }
        }
    }

    func snapshot() -> Data {
        storage.withLock { keepsEnd ? Data($0.data.suffix(maxBytes)) : $0.data }
    }

    var wasTruncated: Bool {
        storage.withLock { $0.truncated }
    }
}

// MARK: - CommandRunner

public struct CommandRunner: Sendable {
    public static let shared = CommandRunner()

    public static let safeGitPrefixArgs: [String] = [
        "-c", "core.fsmonitor=false",
        "-c", "core.hooksPath=/dev/null",
    ]

    /// Variables that point Git at one particular repository (the list from `git rev-parse --local-env-vars`).
    /// Git sets them for hooks, so a `deckel` started from a hook must not pass them on: they would
    /// redirect every command to the hook's repository and index instead of the one that was asked for.
    public static let repositoryEnvironmentKeys: [String] = [
        "GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_QUARANTINE_PATH",
        "GIT_PREFIX", "GIT_NAMESPACE", "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE", "GIT_REPLACE_REF_BASE",
        "GIT_NO_REPLACE_OBJECTS", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
        "GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS",
        "GIT_EXTERNAL_DIFF", "GIT_DIFF_OPTS", "GIT_ATTR_SOURCE",
    ]

    public init() {}

    public func safeGitEnvironment(
        base: [String: String]? = nil,
        extra: [String: String] = [:]
    ) -> [String: String] {
        var env = base ?? ProcessInfo.processInfo.environment
        for key in Self.repositoryEnvironmentKeys {
            env.removeValue(forKey: key)
        }
        env["PATH"] = ToolResolver.shared.resolvedPATH()
        env["GIT_OPTIONAL_LOCKS"] = "0"
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_NO_LAZY_FETCH"] = "1"
        env["LC_ALL"] = "en_US.UTF-8"
        for (k, v) in extra {
            env[k] = v
        }
        return env
    }

    public func runGit(
        _ arguments: [String],
        in directory: URL,
        extraEnvironment: [String: String] = [:],
        stdinData: Data? = nil,
        timeoutSeconds: Double = 30,
        literalPathspecs: Bool = true,
        includeSafePrefix: Bool = true,
        maxOutputBytes: Int = 64 * 1024 * 1024
    ) async throws -> CommandResult {
        let gitPath = ToolResolver.shared.gitPath
        var fullArgs: [String] = []
        if includeSafePrefix {
            fullArgs.append(contentsOf: Self.safeGitPrefixArgs)
        }
        if literalPathspecs {
            fullArgs.append("--literal-pathspecs")
        }
        fullArgs.append(contentsOf: arguments)
        let env = safeGitEnvironment(extra: extraEnvironment)
        return try await run(
            executable: gitPath,
            arguments: fullArgs,
            workingDirectory: directory,
            environment: env,
            stdinData: stdinData,
            timeoutSeconds: timeoutSeconds,
            maxOutputBytes: maxOutputBytes
        )
    }

    public func run(
        executable: String,
        arguments: [String],
        workingDirectory: URL? = nil,
        environment: [String: String]? = nil,
        stdinData: Data? = nil,
        timeoutSeconds: Double = 60,
        maxOutputBytes: Int = 16 * 1024 * 1024,
        handle: ActiveProcessHandle? = nil,
        keepsEndOfOutput: Bool = false,
        stopsLeftoverProcesses: Bool = false,
        onOutput: (@Sendable (String) -> Void)? = nil
    ) async throws -> CommandResult {
        let resolvedExecutable = ToolResolver.shared.resolveExecutable(executable)
        let env = environment ?? defaultEnvironment()

        return try await withTaskCancellationHandler {
            try await runSpawned(
                executable: resolvedExecutable,
                arguments: arguments,
                workingDirectory: workingDirectory,
                environment: env,
                stdinData: stdinData,
                timeoutSeconds: timeoutSeconds,
                maxOutputBytes: maxOutputBytes,
                handle: handle,
                keepsEndOfOutput: keepsEndOfOutput,
                stopsLeftoverProcesses: stopsLeftoverProcesses,
                onOutput: onOutput
            )
        } onCancel: {
            handle?.terminateProcessGroup()
        }
    }

    private func defaultEnvironment() -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = ToolResolver.shared.resolvedPATH()
        return env
    }

    private func runSpawned(
        executable: String,
        arguments: [String],
        workingDirectory: URL?,
        environment: [String: String],
        stdinData: Data?,
        timeoutSeconds: Double,
        maxOutputBytes: Int,
        handle: ActiveProcessHandle?,
        keepsEndOfOutput: Bool,
        stopsLeftoverProcesses: Bool,
        onOutput: (@Sendable (String) -> Void)?
    ) async throws -> CommandResult {
        let startTime = Date()

        return try await withCheckedThrowingContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                var stdoutFDs: [Int32] = [-1, -1]
                var stderrFDs: [Int32] = [-1, -1]
                var stdinFDs: [Int32] = [-1, -1]

                guard Darwin.pipe(&stdoutFDs) == 0 else {
                    continuation.resume(throwing: DeckelError.commandFailed(
                        executable: executable,
                        exitCode: -1,
                        stderr: "Failed to create stdout pipe (errno \(errno))"
                    ))
                    return
                }
                guard Darwin.pipe(&stderrFDs) == 0 else {
                    Darwin.close(stdoutFDs[0])
                    Darwin.close(stdoutFDs[1])
                    continuation.resume(throwing: DeckelError.commandFailed(
                        executable: executable,
                        exitCode: -1,
                        stderr: "Failed to create stderr pipe (errno \(errno))"
                    ))
                    return
                }

                let hasStdin = stdinData != nil
                if hasStdin {
                    guard Darwin.pipe(&stdinFDs) == 0 else {
                        Darwin.close(stdoutFDs[0]); Darwin.close(stdoutFDs[1])
                        Darwin.close(stderrFDs[0]); Darwin.close(stderrFDs[1])
                        continuation.resume(throwing: DeckelError.commandFailed(
                            executable: executable,
                            exitCode: -1,
                            stderr: "Failed to create stdin pipe (errno \(errno))"
                        ))
                        return
                    }
                }

                // Mark parent-side ends CLOEXEC
                _ = fcntl(stdoutFDs[0], F_SETFD, FD_CLOEXEC)
                _ = fcntl(stderrFDs[0], F_SETFD, FD_CLOEXEC)
                if hasStdin {
                    _ = fcntl(stdinFDs[1], F_SETFD, FD_CLOEXEC)
                    // A command that exits before reading all input must not end this process with SIGPIPE.
                    _ = fcntl(stdinFDs[1], F_SETNOSIGPIPE, 1)
                }

                var fileActions: posix_spawn_file_actions_t?
                posix_spawn_file_actions_init(&fileActions)
                defer { posix_spawn_file_actions_destroy(&fileActions) }

                posix_spawn_file_actions_adddup2(&fileActions, stdoutFDs[1], STDOUT_FILENO)
                posix_spawn_file_actions_adddup2(&fileActions, stderrFDs[1], STDERR_FILENO)
                posix_spawn_file_actions_addclose(&fileActions, stdoutFDs[0])
                posix_spawn_file_actions_addclose(&fileActions, stdoutFDs[1])
                posix_spawn_file_actions_addclose(&fileActions, stderrFDs[0])
                posix_spawn_file_actions_addclose(&fileActions, stderrFDs[1])

                if hasStdin {
                    posix_spawn_file_actions_adddup2(&fileActions, stdinFDs[0], STDIN_FILENO)
                    posix_spawn_file_actions_addclose(&fileActions, stdinFDs[0])
                    posix_spawn_file_actions_addclose(&fileActions, stdinFDs[1])
                } else {
                    posix_spawn_file_actions_addopen(&fileActions, STDIN_FILENO, "/dev/null", O_RDONLY, 0)
                }

                if let cwd = workingDirectory?.path {
                    posix_spawn_file_actions_addchdir_np(&fileActions, cwd)
                }

                var spawnAttrs: posix_spawnattr_t?
                posix_spawnattr_init(&spawnAttrs)
                defer { posix_spawnattr_destroy(&spawnAttrs) }

                // This thread belongs to a pool that blocks signals. Without a reset the command and everything it
                // starts would inherit that and never see SIGTERM, SIGINT or SIGCHLD.
                var noSignals = sigset_t()
                sigemptyset(&noSignals)
                posix_spawnattr_setsigmask(&spawnAttrs, &noSignals)
                var allSignals = sigset_t()
                sigfillset(&allSignals)
                posix_spawnattr_setsigdefault(&spawnAttrs, &allSignals)

                let flags = Int16(POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_CLOEXEC_DEFAULT | POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_SETSIGDEF)
                posix_spawnattr_setflags(&spawnAttrs, flags)
                posix_spawnattr_setpgroup(&spawnAttrs, 0)

                let cArgStrings = [executable] + arguments
                var cArgs: [UnsafeMutablePointer<CChar>?] = cArgStrings.map { strdup($0) }
                cArgs.append(nil)
                defer {
                    for ptr in cArgs { if let ptr { free(ptr) } }
                }

                let cEnvStrings = environment.map { "\($0.key)=\($0.value)" }
                var cEnvs: [UnsafeMutablePointer<CChar>?] = cEnvStrings.map { strdup($0) }
                cEnvs.append(nil)
                defer {
                    for ptr in cEnvs { if let ptr { free(ptr) } }
                }

                var childPID: pid_t = 0
                let spawnResult = posix_spawn(
                    &childPID,
                    executable,
                    &fileActions,
                    &spawnAttrs,
                    cArgs,
                    cEnvs
                )

                // Close child-side ends in parent immediately
                Darwin.close(stdoutFDs[1])
                Darwin.close(stderrFDs[1])
                if hasStdin {
                    Darwin.close(stdinFDs[0])
                }

                guard spawnResult == 0 else {
                    Darwin.close(stdoutFDs[0])
                    Darwin.close(stderrFDs[0])
                    if hasStdin { Darwin.close(stdinFDs[1]) }
                    let errMsg = String(cString: strerror(spawnResult))
                    continuation.resume(throwing: DeckelError.commandFailed(
                        executable: executable,
                        exitCode: spawnResult,
                        stderr: "posix_spawn failed: \(errMsg)"
                    ))
                    return
                }

                let spawnedPID = childPID
                handle?.setPID(spawnedPID)

                let stdoutAcc = LockedOutputAccumulator(maxBytes: maxOutputBytes, keepsEnd: keepsEndOfOutput)
                let stderrAcc = LockedOutputAccumulator(maxBytes: maxOutputBytes, keepsEnd: keepsEndOfOutput)
                let ended = Self.serve(
                    pid: spawnedPID,
                    stdinFD: hasStdin ? stdinFDs[1] : -1,
                    stdinData: stdinData ?? Data(),
                    outputs: [(stdoutFDs[0], stdoutAcc), (stderrFDs[0], stderrAcc)],
                    timeoutSeconds: timeoutSeconds,
                    stopsLeftoverProcesses: stopsLeftoverProcesses,
                    onOutput: onOutput
                )
                handle?.setPID(nil)

                let waitStatus = ended.status
                let wasTimedOut = ended.timedOut
                let wasCancelled = handle?.wasCancelled ?? false
                let duration = Date().timeIntervalSince(startTime)

                let exitCode: Int32
                let signalCode: Int32?
                if (waitStatus & 0x7F) == 0 {
                    // Normal exit (WIFEXITED)
                    exitCode = (waitStatus >> 8) & 0xFF
                    signalCode = nil
                } else {
                    // Terminated by signal (WIFSIGNALED)
                    signalCode = waitStatus & 0x7F
                    exitCode = 128 + (signalCode ?? 0)
                }

                let result = CommandResult(
                    executable: executable,
                    arguments: arguments,
                    exitCode: exitCode,
                    signalCode: signalCode,
                    stdout: stdoutAcc.snapshot(),
                    stderr: stderrAcc.snapshot(),
                    timedOut: wasTimedOut,
                    cancelled: wasCancelled,
                    durationSeconds: duration,
                    outputTruncated: stdoutAcc.wasTruncated
                )
                continuation.resume(returning: result)
            }
        }
    }
}

extension CommandRunner {
    /// Feeds input, collects output and waits for the exit, all on the calling thread. Every running command
    /// takes exactly one thread that way. With separate readers, enough commands at once would use up the
    /// thread pool and then wait for each other forever.
    private static func serve(
        pid: pid_t,
        stdinFD: Int32,
        stdinData: Data,
        outputs: [(fd: Int32, accumulator: LockedOutputAccumulator)],
        timeoutSeconds: Double,
        stopsLeftoverProcesses: Bool,
        onOutput: (@Sendable (String) -> Void)?
    ) -> (status: Int32, timedOut: Bool) {
        func now() -> Double { Double(DispatchTime.now().uptimeNanoseconds) / 1e9 }
        let deadline = now() + max(0.1, timeoutSeconds)
        var forceAt = Double.infinity
        var timedOut = false
        var status: Int32 = 0
        var exitedAt: Double?
        var inputFD = stdinFD
        var written = 0
        var open: [(fd: Int32, accumulator: LockedOutputAccumulator, decoder: UTF8StreamDecoder)] = outputs.map {
            ($0.fd, $0.accumulator, UTF8StreamDecoder())
        }
        var buffer = [UInt8](repeating: 0, count: 65536)

        for fd in [stdinFD] + outputs.map(\.fd) where fd >= 0 {
            _ = fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK)
        }
        func closeInput() {
            if inputFD >= 0 { Darwin.close(inputFD) }
            inputFD = -1
        }
        func checkExit() {
            guard exitedAt == nil else { return }
            let result = waitpid(pid, &status, WNOHANG)
            if result == pid || (result == -1 && errno != EINTR) { exitedAt = now() }
        }

        while exitedAt == nil || !open.isEmpty {
            // Once the pipes are closed the exit follows within moments, so look more often.
            var descriptors = open.map { pollfd(fd: $0.fd, events: Int16(POLLIN), revents: 0) }
            if inputFD >= 0 { descriptors.append(pollfd(fd: inputFD, events: Int16(POLLOUT), revents: 0)) }
            let ready = poll(&descriptors, nfds_t(descriptors.count), open.isEmpty ? 2 : 50)

            if ready > 0 {
                if inputFD >= 0, let slot = descriptors.last, slot.revents != 0 {
                    let count = stdinData.withUnsafeBytes { bytes in
                        written < bytes.count ? Darwin.write(inputFD, bytes.baseAddress! + written, bytes.count - written) : 0
                    }
                    if count > 0 { written += count }
                    if written >= stdinData.count || (count < 0 && errno != EAGAIN && errno != EINTR) { closeInput() }
                }
                for (index, output) in open.enumerated().reversed() where descriptors[index].revents != 0 {
                    let count = Darwin.read(output.fd, &buffer, buffer.count)
                    if count > 0 {
                        buffer.withUnsafeBytes { output.accumulator.append(UnsafeRawBufferPointer(rebasing: $0[0..<count])) }
                        if let onOutput {
                            let chunk = open[index].decoder.decode(buffer[0..<count])
                            if !chunk.isEmpty { onOutput(chunk) }
                        }
                    } else if count == 0 || (errno != EAGAIN && errno != EINTR) {
                        if let onOutput {
                            let tail = open[index].decoder.flush()
                            if !tail.isEmpty { onOutput(tail) }
                        }
                        Darwin.close(output.fd)
                        open.remove(at: index)
                    }
                }
            }
            checkExit()

            let time = now()
            if exitedAt == nil {
                if time >= deadline, !timedOut {
                    timedOut = true
                    _ = Darwin.kill(-pid, SIGTERM)
                    forceAt = time + 0.35
                } else if time >= forceAt {
                    _ = Darwin.kill(-pid, SIGKILL)
                    forceAt = .infinity
                }
            } else if let exitedAt, !open.isEmpty, (ready <= 0 && stopsLeftoverProcesses) || time - exitedAt > 1 {
                // The command is done, and pipes are idle (or held open past grace) by a leftover child.
                stopGroup(pid)
                if time - exitedAt > 2 { break }
            }
        }
        closeInput()
        for index in open.indices {
            if let onOutput {
                let tail = open[index].decoder.flush()
                if !tail.isEmpty { onOutput(tail) }
            }
            Darwin.close(open[index].fd)
        }
        if stopsLeftoverProcesses { stopGroup(pid) }
        return (status, timedOut)
    }

    /// Ends whatever is left of a process group whose leader has exited.
    private static func stopGroup(_ pid: pid_t) {
        guard Darwin.kill(-pid, SIGTERM) == 0 else { return }
        for _ in 0..<20 where Darwin.kill(-pid, 0) == 0 { usleep(20_000) }
        _ = Darwin.kill(-pid, SIGKILL)
    }
}

// MARK: - Tool Path Resolver

public final class ToolResolver: Sendable {
    public static let shared = ToolResolver()

    private struct CacheState: Sendable {
        var resolvedPathString: String?
        var executableCache: [String: String] = [:]
    }

    private let cache = Locked(CacheState())

    private let defaultSearchDirs: [String] = [
        "/opt/homebrew/bin",
        "/opt/homebrew/sbin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    ]

    public init() {}

    public func resolvedPATH() -> String {
        if let existing = cache.withLock({ $0.resolvedPathString }) {
            return existing
        }

        var parts: [String] = []
        let envPATH = ProcessInfo.processInfo.environment["PATH"] ?? ""
        for p in envPATH.split(separator: ":").map(String.init) where !p.isEmpty {
            if !parts.contains(p) { parts.append(p) }
        }
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let extraDirs = defaultSearchDirs + [
            "\(home)/.nvm/current/bin",
            "\(home)/.cargo/bin",
            "\(home)/.local/bin",
            "\(home)/bin",
        ]
        for dir in extraDirs where !parts.contains(dir) {
            parts.append(dir)
        }

        let joined = parts.joined(separator: ":")
        cache.withLock { $0.resolvedPathString = joined }
        return joined
    }

    public var gitPath: String {
        resolveExecutable("git")
    }

    public var psPath: String {
        "/bin/ps"
    }

    public var lsofPath: String {
        "/usr/sbin/lsof"
    }

    public func resolveExecutable(_ nameOrPath: String) -> String {
        if nameOrPath.hasPrefix("/") {
            return nameOrPath
        }
        if let cached = cache.withLock({ $0.executableCache[nameOrPath] }) {
            return cached
        }

        let dirs = resolvedPATH().split(separator: ":").map(String.init)
        let fm = FileManager.default
        for dir in dirs {
            let candidate = (dir as NSString).appendingPathComponent(nameOrPath)
            if fm.isExecutableFile(atPath: candidate) {
                cache.withLock { $0.executableCache[nameOrPath] = candidate }
                return candidate
            }
        }
        return nameOrPath
    }

    public func inspectCoreTools() -> [ResolvedToolPath] {
        let names = ["git", "swift", "xcodebuild", "npm", "node", "python3", "ps", "lsof"]
        let fm = FileManager.default
        return names.map { name in
            let resolved = resolveExecutable(name)
            let exists = resolved.hasPrefix("/") && fm.isExecutableFile(atPath: resolved)
            return ResolvedToolPath(name: name, path: exists ? resolved : nil)
        }
    }
}
