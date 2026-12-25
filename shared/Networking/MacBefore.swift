import CryptoKit
import Foundation
import Network

/// The Mac this phone was paired with before version 3. Its key opens nothing any more, so the
/// code is scanned once. This file can go once nobody has such a phone any more.
struct MacBefore: Equatable, Sendable {
    enum Version: Sendable { case today, before }

    let name: String
    /// Where it was at home, such as http://192.168.1.24:8765.
    let address: String
    /// Shows that this phone was paired then, without the key itself.
    let proof: String

    init(name: String, address: String, token: String) {
        let hash = SHA256.hash(data: Data("HG3 before\(token)".utf8))
        (self.name, self.address, proof) = (name, address, hash.map { String(format: "%02x", $0) }.joined())
    }

    /// Calls at home and asks for nothing. A Mac from today shows its person the code then, and one
    /// from before does not know the question. Nil when it is not there.
    func call(within seconds: TimeInterval = 3) async -> Version? {
        guard let connection = HomeLine.connection(to: address) else { return nil }
        connection.stateUpdateHandler = { [weak connection] in if case .waiting = $0 { connection?.cancel() } }
        connection.start(queue: .global(qos: .userInitiated))
        let request = "GET /health HTTP/1.1\r\nHost: mac\r\nX-Hypergravity-Before: \(proof)\r\nConnection: close\r\n\r\n"
        connection.send(content: Data(request.utf8), completion: .idempotent)
        let late = Task {
            try await Task.sleep(for: .seconds(seconds))
            connection.cancel()
        }
        defer {
            late.cancel()
            connection.cancel()
        }
        var answer = Data()
        while answer.count < 16_384, let more = await Self.next(connection) { answer.append(more) }
        let words = String(decoding: answer, as: UTF8.self)
        guard words.hasPrefix("HTTP/1."), words.contains("\"Hypergravity\"") else { return nil }
        return words.contains("\r\nUpgrade: HG3\r\n") ? .today : .before
    }

    private static func next(_ connection: NWConnection) async -> Data? {
        await withCheckedContinuation { waiting in
            connection.receive(minimumIncompleteLength: 1, maximumLength: 16_384) { data, _, _, _ in
                waiting.resume(returning: data)
            }
        }
    }
}
