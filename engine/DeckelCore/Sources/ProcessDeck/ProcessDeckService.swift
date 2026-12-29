import CommandRunner
import Darwin
import Foundation
import DeckelModel

@_silgen_name("proc_pidpath")
private func darwin_proc_pidpath(_ pid: Int32, _ buffer: UnsafeMutableRawPointer, _ buffersize: UInt32) -> Int32

public actor ProcessDeckService {
    private let runner: CommandRunner

    private static let knownDevExecutables: Set<String> = [
        "node", "vite", "next", "bun", "deno", "npm", "pnpm", "yarn", "tsx", "ts-node",
        "esbuild", "webpack", "turbopack", "parcel",
        "python", "python3", "uvicorn", "gunicorn", "flask", "django", "pytest",
        "ruby", "rails", "puma", "bundle",
        "swift", "swift-frontend", "swiftc", "xcodebuild", "sourcekit-lsp",
        "cargo", "rustc", "go", "java", "gradle", "mvn", "php", "elixir", "beam.smp",
        "claude", "codex", "aider", "cursor", "antigravity",
    ]

    private static let agentTokens: Set<String> = [
        "claude", "codex", "aider", "cursor", "antigravity", "agy", "gemini", "opencode",
        "kiro-cli", "copilot", "pi", "muse", "fx", "grok",
    ]

    /// Programs that run a script. What matters is the script, not the interpreter.
    private static let interpreters: Set<String> = [
        "node", "bun", "deno", "python", "ruby", "php", "sh", "bash", "zsh", "env", "tsx", "npx", "uv",
    ]

    private static let protectedExecutableNames: Set<String> = [
        "launchd", "kernel_task", "WindowServer", "loginwindow", "ControlCenter",
        "AirPlayXPCHelper", "rapportd", "mDNSResponder", "sharingd", "Finder",
        "Dock", "SystemUIServer", "cfprefsd", "distnoted", "UserEventAgent",
        "coreaudiod", "bluetoothd", "SecurityAgent", "sshd", "postgres", "mysqld",
        "mongod", "redis-server", "com.docker.backend", "OrbStack",
        "Antigravity", "Antigravity Helper", "Xcode", "Terminal", "iTerm2",
        "Ghostty", "Warp", "Safari", "Google Chrome", "tmux", "screen", "mariadbd", "dockerd",
    ]

    public init(runner: CommandRunner = .shared) {
        self.runner = runner
    }

    // MARK: - Live Process Identity Verification via sysctl KERN_PROC_PID

    public nonisolated static func readLiveProcessKey(pid: Int32) -> ProcessKey? {
        guard pid > 0 else { return nil }
        var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
        var info = kinfo_proc()
        var size = MemoryLayout<kinfo_proc>.stride
        let rc = mib.withUnsafeMutableBufferPointer { ptr in
            Darwin.sysctl(ptr.baseAddress, UInt32(ptr.count), &info, &size, nil, 0)
        }
        guard rc == 0, size > 0 else { return nil }
        // A zombie has exited already and only waits for its parent to collect the exit code.
        guard info.kp_proc.p_stat != CChar(SZOMB) else { return nil }
        let uid = info.kp_eproc.e_ucred.cr_uid
        let startTime = info.kp_proc.p_un.__p_starttime
        return ProcessKey(
            pid: pid,
            uid: uid,
            startSec: UInt64(max(0, startTime.tv_sec)),
            startUsec: UInt64(max(0, startTime.tv_usec))
        )
    }

    public nonisolated static func ancestorPIDsOfSelf() -> Set<Int32> {
        var result: Set<Int32> = [Darwin.getpid()]
        var current = Darwin.getppid()
        var guardCounter = 0
        while current > 1 && guardCounter < 64 {
            result.insert(current)
            guard let ppid = readParentPID(pid: current), ppid != current else { break }
            current = ppid
            guardCounter += 1
        }
        result.insert(1)
        return result
    }

    nonisolated static func readParentPID(pid: Int32) -> Int32? {
        var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
        var info = kinfo_proc()
        var size = MemoryLayout<kinfo_proc>.stride
        let rc = mib.withUnsafeMutableBufferPointer { ptr in
            Darwin.sysctl(ptr.baseAddress, UInt32(ptr.count), &info, &size, nil, 0)
        }
        guard rc == 0, size > 0 else { return nil }
        return info.kp_eproc.e_ppid
    }

    public nonisolated static func readExecutablePath(pid: Int32) -> String? {
        guard pid > 0 else { return nil }
        var buffer = [CChar](repeating: 0, count: 4096) // PROC_PIDPATHINFO_MAXSIZE
        let len = darwin_proc_pidpath(pid, &buffer, UInt32(buffer.count))
        guard len > 0 else { return nil }
        let bytes = buffer.prefix(Int(len)).map { UInt8(bitPattern: $0) }
        return String(decoding: bytes, as: UTF8.self)
    }

    /// The real argument list. `ps` joins arguments with spaces, which cannot be taken apart again.
    nonisolated static func readArguments(pid: Int32) -> [String]? {
        var mib: [Int32] = [CTL_KERN, KERN_PROCARGS2, pid]
        var size = 0
        guard sysctl(&mib, 3, nil, &size, nil, 0) == 0, size > MemoryLayout<Int32>.size else { return nil }
        var buffer = [UInt8](repeating: 0, count: size)
        guard sysctl(&mib, 3, &buffer, &size, nil, 0) == 0, size > MemoryLayout<Int32>.size else { return nil }
        let count = Int(buffer.withUnsafeBytes { $0.loadUnaligned(as: Int32.self) })
        // Layout: argument count, executable path, padding, then the arguments, each ended by a zero byte.
        var position = MemoryLayout<Int32>.size
        while position < size, buffer[position] != 0 { position += 1 }
        while position < size, buffer[position] == 0 { position += 1 }
        var arguments: [String] = []
        while arguments.count < count, position < size {
            let end = buffer[position..<size].firstIndex(of: 0) ?? size
            arguments.append(String(decoding: buffer[position..<end], as: UTF8.self))
            position = end + 1
        }
        // Node programs replace their arguments with a title such as "npm run dev".
        if let title = arguments.first, title.contains(" "), arguments.dropFirst().allSatisfy(\.isEmpty) {
            return title.split(separator: " ").map(String.init)
        }
        return arguments.isEmpty ? nil : arguments
    }

    // MARK: - Sampling

    public func sample(workspaces: [Workspace]) async -> [ProcessRow] {
        await sample(workspaces: workspaces, patience: 8).rows
    }

    /// On a Mac that is very busy there can be no answer in time. Then this is not the same as nothing.
    func sample(workspaces: [Workspace], patience: Double) async -> (rows: [ProcessRow], isComplete: Bool) {
        async let psTask = processList(patience: patience)
        async let lsofTask = runner.run(
            executable: ToolResolver.shared.lsofPath,
            arguments: ["-nP", "-iTCP", "-sTCP:LISTEN", "-F0pcuftnP"],
            timeoutSeconds: patience
        )

        guard let parsedPS = await psTask else { return ([], false) }
        let lsofRes = try? await lsofTask
        let listenersByPID = (lsofRes != nil) ? Self.parseLSOFListeners(lsofRes!.stdout) : [:]

        let myUID = Darwin.getuid()
        let ancestors = Self.ancestorPIDsOfSelf()

        // Candidate filter: any TCP listener, or any known dev/agent process owned by user, or high CPU/RAM
        var candidates: [ParsedPSRow] = []
        let psByPID = Dictionary(parsedPS.map { ($0.pid, $0) }, uniquingKeysWith: { first, _ in first })

        var tools: [Int32: ToolClass] = [:]
        var executablePaths: [Int32: String] = [:]
        for row in parsedPS {
            let hasListeners = (listenersByPID[row.pid]?.isEmpty == false)
            guard hasListeners || row.uid == myUID else { continue }
            let exePath = Self.readExecutablePath(pid: row.pid) ?? row.executablePath
            executablePaths[row.pid] = exePath
            let tool = Self.classifyTool(
                executablePath: exePath,
                arguments: Self.readArguments(pid: row.pid) ?? row.commandLine.split(separator: " ").map(String.init)
            )
            tools[row.pid] = tool
            let isKnownDev = tool.isDevTool || tool.isAgent
            let isHot = row.cpuPercent >= 150.0 || row.rssBytes >= 2 * 1024 * 1024 * 1024
            if hasListeners || isKnownDev || isHot {
                candidates.append(row)
            }
        }

        // Batch-fetch CWDs for candidate PIDs owned by current user
        let cwdPIDs = candidates.filter { $0.uid == myUID }.map(\.pid)
        let cwdsByPID = await fetchWorkingDirectories(pids: cwdPIDs)

        let allWorktrees = workspaces.flatMap(\.worktrees)
        let watchedRoots = Array(Set(workspaces.map(\.watchedRootPath)))

        var rows: [ProcessRow] = []
        for item in candidates {
            let key = Self.readLiveProcessKey(pid: item.pid) ?? ProcessKey(
                pid: item.pid,
                uid: item.uid,
                startSec: 0,
                startUsec: 0
            )
            let resolvedExePath = executablePaths[item.pid] ?? Self.readExecutablePath(pid: item.pid) ?? item.executablePath
            let resolvedName = (resolvedExePath as NSString).lastPathComponent
            let rawPorts = listenersByPID[item.pid] ?? []
            // Deduplicate dual-stack IPv4+IPv6 listeners on the same port number for crisp UI pills
            var seenPorts: Set<UInt16> = []
            let ports = rawPorts.sorted { $0.port < $1.port }.filter { seenPorts.insert($0.port).inserted }
            let cwd = cwdsByPID[item.pid]
            let tool = tools[item.pid] ?? ToolClass(label: resolvedName, isDevTool: false, isAgent: false)

            // Attribute to workspace via cwd -> command line -> parent chain
            let attribution = Self.attributeWorkspace(
                pid: item.pid,
                cwd: cwd,
                commandLine: item.commandLine,
                psByPID: psByPID,
                cwdsByPID: cwdsByPID,
                worktrees: allWorktrees,
                workspaces: workspaces
            )

            var flags: Set<ProcessFlag> = []
            if tool.isAgent { flags.insert(.agent) }
            if tool.isDevTool || !ports.isEmpty { flags.insert(.devServer) }
            if item.cpuPercent >= 150.0 { flags.insert(.highCPU) }
            if item.rssBytes >= 2 * 1024 * 1024 * 1024 { flags.insert(.highMemory) }

            let insideWatched = cwd.map { path in
                watchedRoots.contains { path == $0 || path.hasPrefix($0 + "/") }
            } ?? false
            if item.ppid == 1 && tool.isDevTool && insideWatched && item.elapsedSeconds >= 600 {
                flags.insert(.orphan)
            }

            let protection = Self.evaluateProtection(
                pid: item.pid,
                uid: item.uid,
                myUID: myUID,
                ancestors: ancestors,
                executablePath: resolvedExePath,
                name: resolvedName,
                ports: ports
            )
            if protection != nil {
                flags.insert(.protected)
            }

            rows.append(ProcessRow(
                key: key,
                ppid: item.ppid,
                pgid: item.pgid,
                executablePath: resolvedExePath,
                name: resolvedName,
                commandLine: item.commandLine,
                cwd: cwd,
                cpuPercent: item.cpuPercent,
                rssBytes: item.rssBytes,
                elapsedSeconds: item.elapsedSeconds,
                workspaceID: attribution?.workspaceID,
                workspaceName: attribution?.workspaceName,
                toolLabel: tool.label,
                ports: ports,
                flags: flags,
                protectedReason: protection
            ))
        }

        let sorted = rows.sorted { lhs, rhs in
            if lhs.ports.isEmpty != rhs.ports.isEmpty {
                return !lhs.ports.isEmpty
            }
            if lhs.isRunaway != rhs.isRunaway {
                return lhs.isRunaway
            }
            if lhs.cpuPercent != rhs.cpuPercent {
                return lhs.cpuPercent > rhs.cpuPercent
            }
            return lhs.key.pid < rhs.key.pid
        }
        return (sorted, lsofRes != nil)
    }

    private func processList(patience: Double = 8) async -> [ParsedPSRow]? {
        let found = try? await runner.run(
            executable: ToolResolver.shared.psPath,
            arguments: ["-axww", "-o", "pid=,ppid=,pgid=,uid=,%cpu=,rss=,etime=,args="],
            environment: ["LC_CTYPE": "en_US.UTF-8", "LC_NUMERIC": "C"],
            timeoutSeconds: patience
        )
        return found.flatMap { $0.succeeded ? Self.parsePSOutput($0.stdoutString) : nil }
    }

    /// Everything that comes from this process, the nearest first.
    func descendants(of pid: Int32) async -> [Int32] {
        let children = Dictionary(grouping: await processList() ?? [], by: \.ppid)
        var found: [Int32] = [], next = [pid]
        while !next.isEmpty {
            next = next.flatMap { children[$0]?.map(\.pid) ?? [] }.filter { !found.contains($0) && $0 != pid }
            found += next
        }
        return found
    }

    /// Every port that is open right now.
    func listeners() async -> [ListeningPort] {
        let found = try? await runner.run(
            executable: ToolResolver.shared.lsofPath, arguments: ["-nP", "-iTCP", "-sTCP:LISTEN", "-F0pcuftnP"], timeoutSeconds: 6
        )
        return found.map { Self.parseLSOFListeners($0.stdout).values.flatMap(\.self) } ?? []
    }

    private func fetchWorkingDirectories(pids: [Int32]) async -> [Int32: String] {
        guard !pids.isEmpty else { return [:] }
        var result: [Int32: String] = [:]
        var unresolved: [Int32] = []
        for pid in pids {
            if let cwd = Self.readProcessCWD(pid: pid) {
                result[pid] = cwd
            } else {
                unresolved.append(pid)
            }
        }
        if !unresolved.isEmpty {
            let chunkSize = 120
            var offset = 0
            while offset < unresolved.count {
                let end = min(offset + chunkSize, unresolved.count)
                let pidList = unresolved[offset..<end].map(String.init).joined(separator: ",")
                if let res = try? await runner.run(
                    executable: ToolResolver.shared.lsofPath,
                    arguments: ["-a", "-p", pidList, "-d", "cwd", "-F0pn"],
                    timeoutSeconds: 6
                ) {
                    for (pid, cwd) in Self.parseLSOFCWDs(res.stdout) {
                        result[pid] = cwd
                    }
                }
                offset = end
            }
        }
        return result
    }

    private nonisolated static func readProcessCWD(pid: Int32) -> String? {
        var vnodeInfo = proc_vnodepathinfo()
        let expectedSize = Int32(MemoryLayout<proc_vnodepathinfo>.stride)
        let bytes = proc_pidinfo(pid, PROC_PIDVNODEPATHINFO, 0, &vnodeInfo, expectedSize)
        guard bytes == expectedSize else { return nil }
        let path: String = withUnsafePointer(to: &vnodeInfo.pvi_cdir.vip_path) { ptr in
            ptr.withMemoryRebound(to: CChar.self, capacity: Int(MAXPATHLEN)) { cStr in
                String(cString: cStr)
            }
        }
        return path.isEmpty ? nil : path
    }

    // MARK: - Confirmed Signaling (SIGTERM / SIGKILL) with Strict ProcessKey Check

    public func gracefulStop(row: ProcessRow) async throws {
        try sendVerifiedSignal(SIGTERM, to: row)
    }

    public func forceKill(row: ProcessRow) async throws {
        try sendVerifiedSignal(SIGKILL, to: row)
    }

    private func sendVerifiedSignal(_ signal: Int32, to row: ProcessRow) throws {
        let pid = row.key.pid
        if row.isProtected {
            throw DeckelError.protectedProcess(pid: pid, reason: row.protectedReason ?? "Protected process")
        }
        let ancestors = Self.ancestorPIDsOfSelf()
        func checkProtection(path: String, name: String) throws {
            if let reason = Self.evaluateProtection(
                pid: pid,
                uid: row.key.uid,
                myUID: Darwin.getuid(),
                ancestors: ancestors,
                executablePath: path,
                name: name,
                ports: row.ports
            ) {
                throw DeckelError.protectedProcess(pid: pid, reason: reason)
            }
        }
        try checkProtection(path: row.executablePath, name: row.name)

        // Read the live process immediately before signaling. The number may belong to another process by
        // now, and the same process may have become another program.
        guard let liveKey = Self.readLiveProcessKey(pid: pid) else {
            throw DeckelError.processNotFound(pid: pid)
        }
        guard liveKey == row.key,
              let livePath = Self.readExecutablePath(pid: pid), livePath == row.executablePath else {
            throw DeckelError.processIdentityMismatch(pid: pid)
        }
        try checkProtection(path: livePath, name: (livePath as NSString).lastPathComponent)

        let rc = Darwin.kill(pid, signal)
        if rc != 0 {
            let err = errno
            if err == ESRCH {
                throw DeckelError.processNotFound(pid: pid)
            }
            throw DeckelError.signalFailed(pid: pid, errno: err)
        }
    }

    // MARK: - Port-Freed Verification (250ms / 1s / 3s)

    public func verifyTerminationAndPorts(
        row: ProcessRow,
        intervalsMs: [Int] = [250, 1000, 3000],
        onSnapshot: (@Sendable (PortVerificationSnapshot) async -> Void)? = nil
    ) async -> [PortVerificationSnapshot] {
        var snapshots: [PortVerificationSnapshot] = []
        let targetPorts = Array(Set(row.ports.map(\.port))).sorted()
        var previousElapsed = 0

        for intervalMs in intervalsMs {
            let deltaMs = max(0, intervalMs - previousElapsed)
            previousElapsed = intervalMs
            if deltaMs > 0 {
                try? await Task.sleep(for: .milliseconds(deltaMs))
            }

            let liveKey = Self.readLiveProcessKey(pid: row.key.pid)
            let exited = (liveKey == nil || liveKey != row.key)

            let lsofRes = try? await runner.run(
                executable: ToolResolver.shared.lsofPath,
                arguments: ["-nP", "-iTCP", "-sTCP:LISTEN", "-F0pcuftnP"],
                timeoutSeconds: 6
            )

            var portStates: [UInt16: PortReleaseState] = [:]
            if let lsofRes {
                let listenersByPID = Self.parseLSOFListeners(lsofRes.stdout)
                let allListeners = listenersByPID.values.flatMap { $0 }

                for port in targetPorts {
                    let holders = allListeners.filter { $0.port == port }
                    if holders.isEmpty {
                        portStates[port] = .freed
                    } else if holders.contains(where: { $0.pid == row.key.pid }) {
                        portStates[port] = .stillHeld(pid: row.key.pid)
                    } else if let rebound = holders.first {
                        portStates[port] = .rebound(newPID: rebound.pid, processName: rebound.processName)
                    }
                }
            } else {
                for port in targetPorts {
                    portStates[port] = .unknown
                }
            }

            let label = intervalMs < 1000 ? "\(intervalMs)ms" : "\(intervalMs / 1000)s"
            let snap = PortVerificationSnapshot(
                pid: row.key.pid,
                processExited: exited,
                portStates: portStates,
                checkpointLabel: label
            )
            snapshots.append(snap)
            await onSnapshot?(snap)

            let allFreed = targetPorts.allSatisfy { portStates[$0] == .freed }
            if exited && allFreed && snapshots.count >= 2 {
                // Require at least two clear samples when ports exist, or exit confirmed
                break
            }
        }
        return snapshots
    }

    // MARK: - Public Pure Parsers (Unit-Testable)

    public struct ParsedPSRow: Sendable, Equatable {
        public let pid: Int32
        public let ppid: Int32
        public let pgid: Int32
        public let uid: UInt32
        public let cpuPercent: Double
        public let rssBytes: UInt64
        public let elapsedSeconds: Int
        public let executablePath: String
        public let name: String
        public let commandLine: String
    }

    public nonisolated static func parsePSOutput(_ output: String) -> [ParsedPSRow] {
        var rows: [ParsedPSRow] = []
        for rawLine in output.split(whereSeparator: \.isNewline) {
            let line = rawLine.trimmingCharacters(in: .whitespaces)
            guard !line.isEmpty else { continue }

            // Parse first 7 whitespace-delimited columns: pid ppid pgid uid %cpu rss etime
            let scanner = line.utf8
            var tokens: [String] = []
            var idx = scanner.startIndex

            func skipSpaces() {
                while idx < scanner.endIndex && (scanner[idx] == 32 || scanner[idx] == 9) {
                    idx = scanner.index(after: idx)
                }
            }

            func nextToken() -> String? {
                skipSpaces()
                guard idx < scanner.endIndex else { return nil }
                let start = idx
                while idx < scanner.endIndex && scanner[idx] != 32 && scanner[idx] != 9 {
                    idx = scanner.index(after: idx)
                }
                return String(decoding: scanner[start..<idx], as: UTF8.self)
            }

            for _ in 0..<7 {
                guard let tok = nextToken() else { break }
                tokens.append(tok)
            }
            guard tokens.count == 7,
                  let pid = Int32(tokens[0]),
                  let ppid = Int32(tokens[1]),
                  let pgid = Int32(tokens[2]),
                  let uid = UInt32(tokens[3]),
                  // Some languages write 3,5 instead of 3.5.
                  let cpu = Double(tokens[4].replacingOccurrences(of: ",", with: ".")),
                  let rssKB = UInt64(tokens[5]) else {
                continue
            }

            let elapsed = parseElapsedSeconds(tokens[6])
            skipSpaces()
            let remainder = String(decoding: scanner[idx..<scanner.endIndex], as: UTF8.self)
            guard !remainder.isEmpty else { continue }

            // `args=` full command line without truncated `comm=` column
            let exePath = extractExecutableToken(remainder)
            let name = (exePath as NSString).lastPathComponent
            let cmdLine = remainder

            rows.append(ParsedPSRow(
                pid: pid,
                ppid: ppid,
                pgid: pgid,
                uid: uid,
                cpuPercent: cpu,
                rssBytes: rssKB * 1024,
                elapsedSeconds: elapsed,
                executablePath: exePath,
                name: name,
                commandLine: cmdLine
            ))
        }
        return rows
    }

    /// Parses `/usr/sbin/lsof -nP -iTCP -sTCP:LISTEN -F0pcuftnP` output (NUL-separated fields, newline-separated records)
    /// supporting IPv4, IPv6, wildcard binds (`*:3000`, `[::1]:5173`), and multiple listeners per PID.
    public nonisolated static func parseLSOFListeners(_ data: Data) -> [Int32: [ListeningPort]] {
        var result: [Int32: [ListeningPort]] = [:]
        var currentPID: Int32?
        var currentCommand = ""
        var currentFamily: IPFamily = .unknown

        for recordData in data.split(separator: 10, omittingEmptySubsequences: true) {
            let fields = recordData.split(separator: 0, omittingEmptySubsequences: true).map {
                String(decoding: $0, as: UTF8.self)
            }
            for field in fields {
                guard let prefix = field.first else { continue }
                let value = String(field.dropFirst())
                switch prefix {
                case "p":
                    currentPID = Int32(value)
                    currentCommand = ""
                    currentFamily = .unknown
                case "c":
                    currentCommand = value
                case "t":
                    if value == "IPv4" {
                        currentFamily = .ipv4
                    } else if value == "IPv6" {
                        currentFamily = .ipv6
                    } else {
                        currentFamily = .unknown
                    }
                case "n":
                    guard let pid = currentPID,
                          let parsed = parseEndpoint(value) else { continue }
                    let portItem = ListeningPort(
                        port: parsed.port,
                        address: parsed.address,
                        family: currentFamily == .unknown ? parsed.inferredFamily : currentFamily,
                        pid: pid,
                        processName: currentCommand
                    )
                    var list = result[pid] ?? []
                    if !list.contains(portItem) {
                        list.append(portItem)
                        result[pid] = list
                    }
                default:
                    break
                }
            }
        }
        return result
    }

    public nonisolated static func parseLSOFCWDs(_ data: Data) -> [Int32: String] {
        var result: [Int32: String] = [:]
        var currentPID: Int32?
        for recordData in data.split(separator: 10, omittingEmptySubsequences: true) {
            let fields = recordData.split(separator: 0, omittingEmptySubsequences: true).map {
                String(decoding: $0, as: UTF8.self)
            }
            for field in fields {
                guard let prefix = field.first else { continue }
                let value = String(field.dropFirst())
                if prefix == "p" {
                    currentPID = Int32(value)
                } else if prefix == "n", let pid = currentPID, value.hasPrefix("/") {
                    result[pid] = URL(fileURLWithPath: value).resolvingSymlinksInPath().path
                }
            }
        }
        return result
    }

    // MARK: - Classification, Attribution & Protection Guards

    private nonisolated static func parseEndpoint(_ raw: String) -> (address: String, port: UInt16, inferredFamily: IPFamily)? {
        // Examples: "*:5173", "127.0.0.1:3000", "[::1]:8080", "[::]:3000", "127.0.0.1:8080 (LISTEN)"
        let clean = raw.split(separator: " ").first.map(String.init) ?? raw
        guard let lastColon = clean.lastIndex(of: ":") else { return nil }
        let portStr = String(clean[clean.index(after: lastColon)...])
        guard let port = UInt16(portStr) else { return nil }
        let addr = String(clean[..<lastColon])
        let family: IPFamily = addr.hasPrefix("[") ? .ipv6 : .ipv4
        return (addr, port, family)
    }

    private nonisolated static func extractExecutableToken(_ argsLine: String) -> String {
        // Handle macOS `.app/Contents/MacOS/<Name>` paths that contain spaces
        if let macosRange = argsLine.range(of: ".app/Contents/MacOS/") {
            let after = argsLine[macosRange.upperBound...]
            if let spaceAfter = after.firstIndex(of: " ") {
                return String(argsLine[..<spaceAfter])
            }
            return argsLine
        }
        if let firstSpace = argsLine.firstIndex(of: " ") {
            return String(argsLine[..<firstSpace])
        }
        return argsLine
    }

    private nonisolated static func parseElapsedSeconds(_ raw: String) -> Int {
        // Formats: "mm:ss", "hh:mm:ss", "dd-hh:mm:ss"
        var days = 0
        var timePart = raw
        if let dash = raw.firstIndex(of: "-") {
            days = Int(raw[..<dash]) ?? 0
            timePart = String(raw[raw.index(after: dash)...])
        }
        let comps = timePart.split(separator: ":").compactMap { Int($0) }
        switch comps.count {
        case 2:
            return days * 86400 + comps[0] * 60 + comps[1]
        case 3:
            return days * 86400 + comps[0] * 3600 + comps[1] * 60 + comps[2]
        default:
            return 0
        }
    }

    private struct ToolClass {
        var label: String
        var isDevTool: Bool
        var isAgent: Bool
    }

    /// Goes by the names of the program and of the script it runs. Folder names and other arguments do not
    /// count, or `tail /tmp/claude/log.txt` would show up as an agent.
    private nonisolated static func classifyTool(executablePath: String, arguments: [String]) -> ToolClass {
        let executable = programName(executablePath)
        // Claude Code runs from a file named after its version, and next renames itself, so both names count.
        var names = [executable]
        if let first = arguments.first { names.append(programName(first)) }

        if names.contains(where: interpreters.contains) {
            var rest = arguments.dropFirst()
            while let argument = rest.first {
                rest = rest.dropFirst()
                if argument == "-m", let module = rest.first {
                    names.append(programName(module))
                    break
                }
                // Code given on the command line is not a script name.
                if ["-c", "-e", "--eval", "-p"].contains(argument) { break }
                let name = programName(argument)
                if argument.hasPrefix("-") || argument.contains("=") || interpreters.contains(name) || name == "run" { continue }
                names.append(name)
                // node_modules/vite/bin/vite.js, node_modules/next/dist/bin/next, node_modules/@scope/name/cli.js
                let parts = argument.split(separator: "/").map(String.init)
                if let modules = parts.lastIndex(of: "node_modules") {
                    names += parts[(modules + 1)...].prefix(2).map(programName)
                }
                break
            }
        }

        for name in names {
            if let agent = agentTokens.first(where: { name == $0 || name.hasPrefix($0 + "-") }) {
                return ToolClass(label: agent, isDevTool: true, isAgent: true)
            }
        }
        if names.contains(where: { $0 == "next" || $0.hasPrefix("next-") }) {
            return ToolClass(label: "next", isDevTool: true, isAgent: false)
        }
        // The script says more than its interpreter.
        if let known = names.last(where: knownDevExecutables.contains) {
            return ToolClass(label: known, isDevTool: true, isAgent: false)
        }
        return ToolClass(label: (executablePath as NSString).lastPathComponent, isDevTool: false, isAgent: false)
    }

    /// "/opt/homebrew/bin/python3.12" and "vite.js" become "python" and "vite".
    private nonisolated static func programName(_ path: String) -> String {
        var name = (path as NSString).lastPathComponent.lowercased()
        for suffix in [".js", ".mjs", ".cjs", ".ts", ".py", ".rb"] where name.hasSuffix(suffix) {
            name = String(name.dropLast(suffix.count))
        }
        if name.hasPrefix("python"), name.dropFirst(6).allSatisfy({ $0.isNumber || $0 == "." }) { return "python" }
        return name
    }

    public nonisolated static func evaluateProtection(
        pid: Int32,
        uid: UInt32,
        myUID: UInt32,
        ancestors: Set<Int32>,
        executablePath: String,
        name: String,
        ports: [ListeningPort]
    ) -> String? {
        if pid <= 1 {
            return "System kernel / launchd PID"
        }
        if pid == Darwin.getpid() {
            return "Deckel application process"
        }
        if ancestors.contains(pid) {
            return "Ancestor process of Deckel"
        }
        if uid != myUID {
            return "Owned by another user (UID \(uid))"
        }
        if protectedExecutableNames.contains(name) {
            return "Protected system or infrastructure service (\(name))"
        }
        let systemFolders = ["/System/", "/usr/libexec/", "/usr/sbin/", "/sbin/", "/Library/Apple/", "/Library/SystemExtensions/"]
        if systemFolders.contains(where: executablePath.hasPrefix) {
            return "macOS system service"
        }
        if executablePath.hasPrefix("/Library/PrivilegedHelperTools/") || name.hasPrefix("com.docker.") {
            return "Background service of an installed app (\(name))"
        }
        // The app itself and its helpers. Command line tools an app brings along, such as Xcode's
        // compilers, are in other folders and stay available.
        let home = NSHomeDirectory()
        // Some apps keep themselves or their helpers in Application Support (Discord, Adobe). So do some
        // coding agents, and those are what the deck is for.
        let isInstalled = ["/Applications/", home + "/Applications/"].contains(where: executablePath.hasPrefix)
            || (["/Library/Application Support/", home + "/Library/Application Support/"].contains(where: executablePath.hasPrefix)
                && !classifyTool(executablePath: executablePath, arguments: []).isAgent)
        if isInstalled, let bundle = executablePath.range(of: ".app/Contents/") {
            let inside = executablePath[bundle.upperBound...]
            if ["MacOS/", "Frameworks/", "PlugIns/", "XPCServices/", "Library/"].contains(where: inside.hasPrefix) {
                let app = (String(executablePath[..<bundle.lowerBound]) as NSString).lastPathComponent
                return "Installed app (\(app)). Quit it from the app itself"
            }
        }
        let airplayPorts: Set<UInt16> = [5000, 7000]
        if (name == "ControlCenter" || name.contains("AirPlay")) && ports.contains(where: { airplayPorts.contains($0.port) }) {
            return "macOS AirPlay / Control Center"
        }
        return nil
    }

    private nonisolated static func attributeWorkspace(
        pid: Int32,
        cwd: String?,
        commandLine: String,
        psByPID: [Int32: ParsedPSRow],
        cwdsByPID: [Int32: String],
        worktrees: [Worktree],
        workspaces: [Workspace]
    ) -> (workspaceID: String, workspaceName: String)? {
        let workspaceNameByRepoID = Dictionary(workspaces.map { ($0.id, $0.name) }, uniquingKeysWith: { first, _ in first })
        let sortedWorktrees = worktrees.sorted { $0.rootPath.count > $1.rootPath.count }

        func normalizePath(_ raw: String) -> String {
            URL(fileURLWithPath: raw).resolvingSymlinksInPath().path
        }

        let normalizedWorktrees: [(id: String, name: String, rootPath: String)] = sortedWorktrees.map { wt in
            let repoName = workspaceNameByRepoID[wt.repoID] ?? wt.name
            return (wt.id, repoName, normalizePath(wt.rootPath))
        }

        func matchPath(_ candidatePath: String?) -> (String, String)? {
            guard let candidatePath, !candidatePath.isEmpty else { return nil }
            let norm = normalizePath(candidatePath)
            for wt in normalizedWorktrees {
                if norm == wt.rootPath || norm.hasPrefix(wt.rootPath + "/") {
                    return (wt.id, wt.name)
                }
            }
            return nil
        }

        if let direct = matchPath(cwd) {
            return direct
        }

        // Check if command line mentions a worktree root path
        for wt in sortedWorktrees where commandLine.contains(wt.rootPath) {
            let repoName = workspaceNameByRepoID[wt.repoID] ?? wt.name
            return (wt.id, repoName)
        }
        for wt in normalizedWorktrees where commandLine.contains(wt.rootPath) {
            return (wt.id, wt.name)
        }

        // Walk parent PID chain up to 6 hops
        var cursor = psByPID[pid]?.ppid ?? 0
        var depth = 0
        while cursor > 1 && depth < 6 {
            if let parentMatch = matchPath(cwdsByPID[cursor]) {
                return parentMatch
            }
            cursor = psByPID[cursor]?.ppid ?? 0
            depth += 1
        }
        return nil
    }
}
