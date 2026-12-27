import Foundation

/// Where the helper keeps its things. The same places as when it runs in Terminal, so a phone
/// that was paired before stays paired.
struct HelperFiles: Equatable, Sendable {
    let settings: URL
    let database: URL
    let log: URL

    var lock: URL { URL(fileURLWithPath: database.path + ".lock") }

    static func current(environment: [String: String] = ProcessInfo.processInfo.environment) -> HelperFiles {
        let home = homeFolder(environment)
        let folder = home.appending(path: ".hypergravity")
        func file(_ name: String, _ fallback: URL) -> URL {
            guard let path = environment[name], !path.isEmpty else { return fallback }
            return URL(fileURLWithPath: (path as NSString).expandingTildeInPath)
        }
        let logs = environment["HYPERGRAVITY_LOGS"].map { URL(fileURLWithPath: $0) }
            ?? home.appending(path: "Library/Logs/Hypergravity")
        return HelperFiles(
            settings: file("HYPERGRAVITY_CONFIG", folder.appending(path: "config.json")),
            database: file("HYPERGRAVITY_DB", folder.appending(path: "hypergravity.db")),
            log: logs.appending(path: "helper.log")
        )
    }

    /// The helper follows HOME, so the app has to as well.
    static func homeFolder(_ environment: [String: String] = ProcessInfo.processInfo.environment) -> URL {
        if let home = environment["HOME"], home.hasPrefix("/") { return URL(fileURLWithPath: home) }
        return FileManager.default.homeDirectoryForCurrentUser
    }
}

/// The parts of the helper's settings file the app needs. The app only reads it; the helper
/// is the one that writes.
struct SavedSettings: Equatable, Sendable {
    static let defaultPort = 8765

    /// The port before there is a settings file, by the same rule as in the helper.
    static func firstPort(_ environment: [String: String] = ProcessInfo.processInfo.environment) -> Int {
        environment["HYPERGRAVITY_PORT"].flatMap { Int($0) } ?? defaultPort
    }

    var port: Int
    var token: String
    var serverID: String
    /// Something is paired that may know the port.
    var hasDevices = false
    /// Paired devices find this Mac over the relay too, and learn the new port there. It is on unless somebody turned it off.
    var hasRelay = true

    enum ReadError: Error { case damaged }

    /// `nil` while there is no file, as on a Mac that never ran Hypergravity.
    static func read(
        from file: URL,
        environment: [String: String] = ProcessInfo.processInfo.environment
    ) throws -> SavedSettings? {
        guard FileManager.default.fileExists(atPath: file.path) else { return nil }
        guard let data = try? Data(contentsOf: file),
              let values = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let token = values["token"] as? String, !token.isEmpty else {
            throw ReadError.damaged
        }
        return SavedSettings(
            port: environment["HYPERGRAVITY_PORT"].flatMap { Int($0) } ?? values["port"] as? Int ?? defaultPort,
            token: token,
            serverID: values["server_id"] as? String ?? "",
            // One from an older version still has to scan the new code, and it knocks where this Mac was.
            hasDevices: (values["devices"] as? [String: Any])?.isEmpty == false || values["before"] is [String: Any],
            hasRelay: values["wormhole_url"].map { ($0 as? String)?.contains("://") == true } ?? true
        )
    }

    /// How the app reaches its own helper. Held in memory only.
    func connection(port: Int) -> ConnectionConfig {
        ConnectionConfig(
            macName: Host.current().localizedName ?? "This Mac",
            lanURL: "http://127.0.0.1:\(port)",
            tailscaleURL: nil,
            token: token,
            activeRoute: .lan,
            serverID: serverID.isEmpty ? nil : serverID
        )
    }
}

/// What a running helper writes next to its database.
struct HelperLock: Decodable, Equatable, Sendable {
    let pid: Int32
    let port: Int
    let serverID: String?
    let startedBy: String?

    enum CodingKeys: String, CodingKey {
        case pid, port
        case serverID = "server_id"
        case startedBy = "started_by"
    }

    static func read(from file: URL) -> HelperLock? {
        guard let data = try? Data(contentsOf: file),
              let lock = try? JSONDecoder().decode(HelperLock.self, from: data) else { return nil }
        // The file of a helper that was killed stays behind.
        return kill(lock.pid, 0) == 0 || errno == EPERM ? lock : nil
    }
}
