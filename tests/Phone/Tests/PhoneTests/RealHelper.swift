import Darwin
import Foundation
import XCTest
@testable import Phone

/// The helper of the Mac in a process and a folder of its own. Phones reach it at [::1], so nobody else finds it.
final class RealHelper {
    private static func realPath(_ path: String) -> String {
        guard let resolved = realpath(path, nil) else { return path }
        defer { free(resolved) }
        return String(cString: resolved)
    }

    let port: Int
    let folder = URL(fileURLWithPath: RealHelper.realPath(ProcessInfo.processInfo.environment["TMPDIR"] ?? NSTemporaryDirectory()))
        .appendingPathComponent("hg-phone-\(UUID().uuidString)")
    var project: URL { folder.appendingPathComponent("project") }
    private let process = Process()
    private var token = ""

    var address: String { "http://[::1]:\(port)" }
    var widgetCredentials: WidgetConnectionCredentials { .init(loopbackPort: port, token: token) }

    /// `settings` is what an older version has left.
    init(settings: [String: Any] = [:], contracts: Bool = false, fixture: String? = nil) async throws {
        let server = URL(fileURLWithPath: #filePath).resolvingSymlinksInPath().deletingLastPathComponent()
            .appendingPathComponent("../../../../server").standardizedFileURL
        let python = ProcessInfo.processInfo.environment["HYPERGRAVITY_PYTHON"] ?? server.path + "/.venv/bin/python"
        guard FileManager.default.isExecutableFile(atPath: python) else {
            throw XCTSkip("Set HYPERGRAVITY_PYTHON to a Python that has the packages of the helper")
        }
        port = Self.freePort()
        for name in ["programs", "Trash", "project"] {
            try FileManager.default.createDirectory(at: folder.appendingPathComponent(name), withIntermediateDirectories: true)
        }
        let file = folder.appendingPathComponent("config.json")
        if !settings.isEmpty { try JSONSerialization.data(withJSONObject: settings).write(to: file) }
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = ["-m", "hypergravity_server.cli", "--port", "\(port)", "--no-lms-autostart", "--no-qr"]
        process.currentDirectoryURL = folder
        let tools = ProcessInfo.processInfo.environment["DEVELOPER_DIR"].map { "\($0)/usr/bin:" } ?? ""
        process.environment = [
            "HOME": folder.path, "PATH": tools + "/usr/bin:/bin", "SHELL": "/bin/false",
            "TMPDIR": folder.path, "PYTHONPATH": server.path,
            "PYTHONDONTWRITEBYTECODE": "1", "HYPERGRAVITY_CONFIG": file.path, "HYPERGRAVITY_HOST": "0:0:0:0:0:0:0:1",
            "HYPERGRAVITY_DB": folder.appendingPathComponent("helper.db").path, "HYPERGRAVITY_LMS_BIN": "none",
            "HYPERGRAVITY_AGENTS_IN": folder.appendingPathComponent("programs").path, "HYPERGRAVITY_ENGINE": "none",
            "HYPERGRAVITY_TRASH": folder.appendingPathComponent("Trash").path, "HYPERGRAVITY_DISABLE_MDNS": "1",
            "HYPERGRAVITY_LM_STUDIO_URL": "http://127.0.0.1:9", "HYPERGRAVITY_DISABLE_WORMHOLE": "1",
        ]
        (process.standardOutput, process.standardError) = (FileHandle.nullDevice, FileHandle.nullDevice)
        if contracts {
            process.environment?["HYPERGRAVITY_KEYCHAIN"] = "memory"
            process.arguments = ["-m", "tests.contract_helper", "\(port)"]
            if let fixture { process.arguments?.append(fixture) }
            process.standardError = FileHandle.standardError
        }
        try process.run()
        for _ in 0..<300 where token.isEmpty {
            if !process.isRunning { break }
            try await Task.sleep(for: .milliseconds(100))
            guard (try? await ask("GET", "/health")) != nil else { continue }
            let saved = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as? [String: Any]
            token = saved?["token"] as? String ?? ""
        }
        guard !token.isEmpty else {
            end()
            throw URLError(.cannotConnectToHost)
        }
    }

    func end() {
        if process.isRunning { process.terminate() }
        process.waitUntilExit()
        try? FileManager.default.removeItem(at: folder)
    }

    var client: APIClient {
        client(decoder: JSONDecoder())
    }

    func client(decoder: JSONDecoder) -> APIClient {
        APIClient(config: .init(macName: "Test", lanURL: "http://127.0.0.1:\(port)", token: token),
                  urlSessionConfiguration: .ephemeral, decoder: decoder)
    }

    /// As the app on the Mac asks.
    @discardableResult
    func ask(_ method: String, _ path: String, _ body: [String: Any]? = nil) async throws -> [String: Any] {
        var request = URLRequest(url: URL(string: "http://127.0.0.1:\(port)\(path)")!)
        request.httpMethod = method
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let (data, answer) = try await URLSession.shared.data(for: request)
        let status = (answer as? HTTPURLResponse)?.statusCode
        guard status == 200 else {
            XCTFail("\(method) \(path) returned \(status ?? 0)")
            throw URLError(.badServerResponse)
        }
        return try JSONSerialization.jsonObject(with: data) as? [String: Any] ?? [:]
    }

    /// The names under which the Mac knows its phones.
    var phones: [String] {
        get async throws { (try await ask("GET", "/api/devices")["devices"] as? [[String: Any]] ?? []).compactMap { $0["id"] as? String } }
    }

    /// What a new code says, with the address of this test.
    func code() async throws -> String {
        var link = URLComponents(string: try await ask("POST", "/api/pairing")["pairing_uri"] as! String)!
        link.queryItems = link.queryItems!.map { $0.name == "lan" ? URLQueryItem(name: "lan", value: address) : $0 }
        return link.string!
    }

    func newSession(_ title: String) async throws -> String {
        let session = try await ask("POST", "/api/sessions", ["title": title, "workspace_path": project.path, "model_id": "model"])
        return try XCTUnwrap(session["id"] as? String)
    }

    private static func freePort() -> Int {
        let socket = socket(AF_INET, SOCK_STREAM, 0)
        defer { close(socket) }
        var address = sockaddr_in()
        address.sin_family = sa_family_t(AF_INET)
        var size = socklen_t(MemoryLayout<sockaddr_in>.size)
        return withUnsafeMutablePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(socket, $0, size)
                getsockname(socket, $0, &size)
            }
            return Int(UInt16(bigEndian: $0.pointee.sin_port))
        }
    }
}
