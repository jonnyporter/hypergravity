import Foundation
import Network

/// What carries the packets to the Mac and back: a socket at home, or the relay from far away.
/// A line is good for one greeting. Once it has ended, for whatever reason, the next one is new.
protocol MacLine: AnyObject, Sendable {
    /// Returns when packets can be written.
    func open() async throws
    /// The next packet, for one reader. Throws when the line has ended.
    func read() async throws -> Data
    /// In the order of the calls, without waiting.
    func write(_ packet: Data)
    /// Returns once most of what was written is on its way.
    func room() async
    /// At any time, and more than once. Nobody waits here any more after it.
    func close()
}

struct LineEnded: Error {}

/// How much was written and is not on its way yet.
private final class Unsent: @unchecked Sendable {
    private static let limit = 512 * 1024
    private let lock = NSLock()
    private var count = 0
    private var isClosed = false
    private var waiting: [CheckedContinuation<Void, Never>] = []

    func change(_ by: Int) {
        lock.lock()
        count += by
        let free = count <= Self.limit ? waiting : []
        if !free.isEmpty { waiting = [] }
        lock.unlock()
        free.forEach { $0.resume() }
    }

    func room() async {
        await withCheckedContinuation { continuation in
            lock.lock()
            let hasRoom = isClosed || count <= Self.limit
            if !hasRoom { waiting.append(continuation) }
            lock.unlock()
            if hasRoom { continuation.resume() }
        }
    }

    func close() {
        lock.lock()
        isClosed = true
        let all = waiting
        waiting = []
        lock.unlock()
        all.forEach { $0.resume() }
    }
}

/// Something that is waited for once, and that ends for one reason, whichever comes first.
private final class Once: @unchecked Sendable {
    private let lock = NSLock()
    private var continuation: CheckedContinuation<Void, Error>?
    private var result: Result<Void, Error>?

    func wait() async throws {
        try await withCheckedThrowingContinuation { continuation in
            lock.lock()
            let known = result
            if known == nil { self.continuation = continuation }
            lock.unlock()
            if let known { continuation.resume(with: known) }
        }
    }

    func end(with result: Result<Void, Error>) {
        lock.lock()
        let waiting = continuation
        continuation = nil
        if self.result == nil { self.result = result }
        lock.unlock()
        waiting?.resume(with: result)
    }
}

/// Two bytes of length before each packet, over TCP.
final class HomeLine: MacLine, @unchecked Sendable {
    /// A Wi-Fi that is gone for longer than this does not come back in time.
    private static let patience: DispatchTimeInterval = .seconds(1)

    private let connection: NWConnection
    private let queue = DispatchQueue(label: "net.oovra.hypergravity.line", qos: .userInitiated)
    private let unsent = Unsent()
    private let ready = Once()
    // Only touched on the queue.
    private var isViable = true
    // Only the one reader touches these.
    private var came = Data()
    private var start = 0

    init?(base: String) {
        guard let connection = Self.connection(to: base) else { return nil }
        self.connection = connection
    }

    /// `base` as it stands in the code, such as http://192.168.1.24:8765. Only host and port count.
    static func connection(to base: String) -> NWConnection? {
        guard let parts = URLComponents(string: base), let host = parts.host, !host.isEmpty,
              let port = UInt16(exactly: parts.port ?? 80).flatMap(NWEndpoint.Port.init(rawValue:)) else { return nil }
        let tcp = NWProtocolTCP.Options()
        tcp.noDelay = true
        let parameters = NWParameters(tls: nil, tcp: tcp)
        parameters.preferNoProxies = true
        // Nobody at home is found over mobile data. Known at once, the next way is tried at once.
        if isAtHome(host) { parameters.prohibitedInterfaceTypes = [.cellular] }
        return NWConnection(
            host: NWEndpoint.Host(host.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))), port: port, using: parameters
        )
    }

    /// Addresses that only mean something in the network the phone is in.
    static func isAtHome(_ host: String) -> Bool {
        let clean = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]")).lowercased()
        guard !clean.isEmpty else { return false }
        if [".local", ".lan", ".home.arpa", ".internal", ".localdomain"].contains(where: clean.hasSuffix) {
            return true
        }
        if !clean.contains(".") && !clean.contains(":") {
            return true
        }
        if let address = IPv4Address(clean)?.rawValue {
            return switch (address[0], address[1]) {
            case (10, _), (192, 168), (169, 254): true
            case (172, let second): (16...31).contains(second)
            default: false
            }
        }
        if let address = IPv6Address(clean)?.rawValue {
            // Unique Local Addresses (fc00::/7) and Link-Local (fe80::/10).
            if (address[0] & 0xfe) == 0xfc { return true }
            if address[0] == 0xfe && (address[1] & 0xc0) == 0x80 { return true }
        }
        return false
    }

    /// Only fail immediately on `.waiting` when the failure is definitive (refused port or no local interface).
    /// Transient `.waiting` states on Wi-Fi (ARP resolution, path setup, Local Network check) are allowed to
    /// settle until `.ready`, `.failed`, or the caller's timeout.
    static func shouldFailImmediately(on error: NWError, path: NWPath?) -> Bool {
        if case .posix(.ECONNREFUSED) = error { return true }
        guard let path else { return false }
        guard path.status == .unsatisfied else { return false }
        if case .posix(.ENETUNREACH) = error { return true }
        if case .posix(.ENETDOWN) = error { return true }
        if #available(iOS 14.2, macOS 11.0, *), path.unsatisfiedReason == .localNetworkDenied {
            return true
        }
        return path.unsatisfiedReason == .notAvailable
    }

    func open() async throws {
        connection.stateUpdateHandler = { [weak self] state in
            switch state {
            case .ready:
                self?.ready.end(with: .success(()))
            case let .failed(error):
                self?.ready.end(with: .failure(error))
                self?.close()
            case let .waiting(error):
                if Self.shouldFailImmediately(on: error, path: self?.connection.currentPath) {
                    // No local route is available (e.g. cellular only) or port refused; try the next route right away.
                    self?.ready.end(with: .failure(error))
                    self?.close()
                }
            default:
                break
            }
        }
        connection.viabilityUpdateHandler = { [weak self] isViable in
            guard let self else { return }
            self.isViable = isViable
            guard !isViable else { return }
            queue.asyncAfter(deadline: .now() + Self.patience) { [weak self] in
                if self?.isViable == false { self?.close() }
            }
        }
        connection.start(queue: queue)
        try await ready.wait()
    }

    func read() async throws -> Data {
        while true {
            if came.count - start >= 2 {
                let body = start + 2
                let end = body + Int(came[start]) << 8 + Int(came[start + 1])
                if came.count >= end {
                    start = end
                    return came.subdata(in: body..<end)
                }
            }
            came.removeSubrange(0..<start)
            start = 0
            came.append(try await more())
        }
    }

    private func more() async throws -> Data {
        try await withCheckedThrowingContinuation { continuation in
            connection.receive(minimumIncompleteLength: 1, maximumLength: 256 * 1024) { data, _, _, error in
                if let data, !data.isEmpty {
                    continuation.resume(returning: data)
                } else {
                    continuation.resume(throwing: error ?? LineEnded())
                }
            }
        }
    }

    func write(_ packet: Data) {
        var framed = Data(capacity: 2 + packet.count)
        framed.append(contentsOf: [UInt8(packet.count >> 8), UInt8(packet.count & 0xff)])
        framed.append(packet)
        let size = framed.count
        unsent.change(size)
        connection.send(content: framed, completion: .contentProcessed { [unsent] _ in unsent.change(-size) })
    }

    func room() async { await unsent.room() }

    func close() {
        ready.end(with: .failure(LineEnded()))
        connection.cancel()
        unsent.close()
    }
}

/// Each packet as one text in base64, through a room at the relay that the Mac waits in.
final class RelayedLine: MacLine, @unchecked Sendable {
    private let session: URLSession
    private let task: URLSessionWebSocketTask
    private let unsent = Unsent()
    private let lock = NSLock()
    private var queue: [String] = []
    private var isSending = false

    /// The proof opens the room and nothing else, so it goes nowhere but to the relay itself.
    private final class NoRedirects: NSObject, URLSessionTaskDelegate {
        func urlSession(
            _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
            newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void
        ) {
            completionHandler(nil)
        }
    }

    /// `relay` begins with https, or with http for one on this same device.
    init?(relay: String, room: String, proof: String) {
        guard relay.hasPrefix("http"), let url = URL(string: "ws\(relay.dropFirst(4))/v1/wormhole/\(room)") else { return nil }
        var request = URLRequest(url: url)
        request.setValue("client", forHTTPHeaderField: "X-Wormhole-Role")
        request.setValue(proof, forHTTPHeaderField: "X-Wormhole-Auth")
        let configuration = URLSessionConfiguration.ephemeral
        configuration.waitsForConnectivity = false
        session = URLSession(configuration: configuration, delegate: NoRedirects(), delegateQueue: nil)
        task = session.webSocketTask(with: request)
        task.maximumMessageSize = 90_000
    }

    /// Whether the relay takes the phone shows when the first packet is read.
    func open() async throws { task.resume() }

    private struct Word: Decodable {
        let online: Bool?
    }

    /// Why the relay did not let the phone in, when it said so.
    private var refusal: MacChannelError? {
        switch (task.response as? HTTPURLResponse)?.statusCode {
        case 401, 403: .relay(.keyRefused)
        case 429: .relay(.tooManyDevices)
        case 503: .relay(.macNotThere)
        default: nil
        }
    }

    func read() async throws -> Data {
        while true {
            let message: URLSessionWebSocketTask.Message
            do { message = try await task.receive() } catch { throw refusal ?? error }
            guard case let .string(text) = message else { throw LineEnded() }
            if text.utf8.first == UInt8(ascii: "{") {
                // From the relay itself, since base64 has no such sign: whether the Mac is there.
                if (try? JSONDecoder().decode(Word.self, from: Data(text.utf8)))?.online == false {
                    throw MacChannelError.relay(.macNotThere)
                }
                continue
            }
            // Nothing at all says that the Mac has ended this line, which the relay cannot do for it.
            guard !text.isEmpty, let packet = Data(base64Encoded: text) else { throw LineEnded() }
            return packet
        }
    }

    func write(_ packet: Data) {
        let text = packet.base64EncodedString()
        unsent.change(text.utf8.count)
        lock.lock()
        queue.append(text)
        let isFirst = !isSending
        isSending = true
        lock.unlock()
        if isFirst { sendNext() }
    }

    private func sendNext() {
        lock.lock()
        let text = queue.isEmpty ? nil : queue.removeFirst()
        isSending = text != nil
        lock.unlock()
        guard let text else { return }
        task.send(.string(text)) { [weak self] error in
            guard let self else { return }
            unsent.change(-text.utf8.count)
            if error == nil { sendNext() } else { close() }
        }
    }

    func room() async { await unsent.room() }

    func close() {
        task.cancel(with: .goingAway, reason: nil)
        session.finishTasksAndInvalidate()
        unsent.close()
    }
}
