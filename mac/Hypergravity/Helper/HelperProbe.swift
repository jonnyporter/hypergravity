import Foundation

/// Who answers on a port of this Mac.
enum PortAnswer: Equatable, Sendable {
    case helper(serverID: String, version: String)
    case somethingElse
    case nobody
}

protocol PortAsking: Sendable {
    func ask(port: Int) async -> PortAnswer
    /// The next port nobody uses.
    func freePort(after port: Int) async -> Int?
}

struct HelperProbe: PortAsking {
    private static let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 1.5
        configuration.connectionProxyDictionary = [:]
        return URLSession(configuration: configuration)
    }()

    func ask(port: Int) async -> PortAnswer {
        let listening = await Task.detached(priority: .userInitiated) { Self.isListening(port) }.value
        guard listening, let url = URL(string: "http://127.0.0.1:\(port)/health") else {
            return .nobody
        }
        guard let (data, _) = try? await Self.session.data(from: url),
              let health = try? JSONDecoder().decode(HealthResponse.self, from: data),
              health.app == "Hypergravity", let serverID = health.serverID else {
            return .somethingElse
        }
        return .helper(serverID: serverID, version: health.version)
    }

    func freePort(after port: Int) async -> Int? {
        guard port < 65535 else { return nil }
        return await Task.detached(priority: .userInitiated) {
            ((port + 1)...min(port + 50, 65535)).first { !Self.isListening($0) }
        }.value
    }

    /// Connecting to this Mac is answered at once, so this does not hold anything up.
    static func isListening(_ port: Int) -> Bool {
        guard (1...65535).contains(port) else { return false }
        let handle = socket(AF_INET, SOCK_STREAM, 0)
        guard handle >= 0 else { return false }
        defer { close(handle) }
        var address = sockaddr_in()
        address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        address.sin_family = sa_family_t(AF_INET)
        address.sin_port = in_port_t(port).bigEndian
        address.sin_addr.s_addr = in_addr_t(INADDR_LOOPBACK).bigEndian
        return withUnsafePointer(to: &address) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                connect(handle, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
            }
        }
    }
}
