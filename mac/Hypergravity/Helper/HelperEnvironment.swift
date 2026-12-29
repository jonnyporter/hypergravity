import Foundation

/// What the helper sees of the outside. An app opened from the Dock gets a short PATH without
/// the person's own tools, so commands like npm or pytest would not be found. The login shell
/// knows the full one.
enum HelperEnvironment {
    private static let savedPathKey = "HelperPath"

    static func make(
        from base: [String: String] = ProcessInfo.processInfo.environment,
        defaults: UserDefaults = .standard
    ) async -> [String: String] {
        var result = clean(base)
        if base["HYPERGRAVITY_KEEP_PATH"] != nil { return result }
        if let saved = defaults.string(forKey: savedPathKey) {
            result["PATH"] = saved
            // Asked again in the background, for the next start.
            Task.detached(priority: .utility) {
                if let path = await loginPath(base) { defaults.set(path, forKey: savedPathKey) }
            }
        } else if let path = await loginPath(base) {
            defaults.set(path, forKey: savedPathKey)
            result["PATH"] = path
        }
        return result
    }

    /// Leaves out what would lead Python or the loader to files outside the app.
    static func clean(_ base: [String: String]) -> [String: String] {
        base.filter { name, _ in
            !["PYTHON", "DYLD_", "VIRTUAL_ENV", "CONDA_", "__CF", "XPC_"].contains { name.hasPrefix($0) }
        }
    }

    static func loginPath(_ base: [String: String], timeout: Duration = .seconds(5)) async -> String? {
        let mark = "hypergravity-path:"
        let process = Process()
        let shell = loginShell(base)
        process.executableURL = URL(fileURLWithPath: shell)
        // Without +m, interactive zsh tries to grab the controlling terminal and stops on SIGTTOU/SIGTTIN.
        let isZsh = URL(fileURLWithPath: shell).lastPathComponent == "zsh"
        process.arguments = (isZsh ? ["+m"] : []) + ["-ilc", "printf '\\n\(mark)%s\\n' \"$PATH\""]
        process.environment = clean(base)
        process.standardInput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        // A file and not a pipe: something the shell leaves running could hold a pipe open.
        let answer = FileManager.default.temporaryDirectory.appending(path: "hypergravity-\(UUID().uuidString)")
        FileManager.default.createFile(atPath: answer.path, contents: nil)
        defer { try? FileManager.default.removeItem(at: answer) }
        guard let output = try? FileHandle(forWritingTo: answer) else { return nil }
        process.standardOutput = output
        let ended = ExitCode()
        process.terminationHandler = { ended.set($0.terminationStatus) }
        do { try process.run() } catch { return nil }
        let last = Task {
            try await Task.sleep(for: timeout)
            kill(process.processIdentifier, SIGKILL)
        }
        _ = await ended.value()
        last.cancel()
        try? output.close()
        let data = (try? Data(contentsOf: answer)) ?? Data()
        let path = String(decoding: data, as: UTF8.self)
            .split(whereSeparator: \.isNewline)
            .last { $0.hasPrefix(mark) }?
            .dropFirst(mark.count)
        guard let path, path.contains("/") else { return nil }
        return String(path)
    }

    private static func loginShell(_ base: [String: String]) -> String {
        if let shell = base["SHELL"], shell.hasPrefix("/") { return shell }
        if let entry = getpwuid(getuid()), let shell = entry.pointee.pw_shell { return String(cString: shell) }
        return "/bin/zsh"
    }
}
