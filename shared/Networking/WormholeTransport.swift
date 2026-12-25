import Foundation
import CryptoKit
import Security

// MARK: - Base64URL (RFC 4648 §5, No Padding)

enum Base64URL {
    private static let allowedBytes: Set<UInt8> = {
        var set = Set<UInt8>()
        for b in UInt8(ascii: "A")...UInt8(ascii: "Z") { set.insert(b) }
        for b in UInt8(ascii: "a")...UInt8(ascii: "z") { set.insert(b) }
        for b in UInt8(ascii: "0")...UInt8(ascii: "9") { set.insert(b) }
        set.insert(UInt8(ascii: "-"))
        set.insert(UInt8(ascii: "_"))
        return set
    }()

    static func encodeNoPad(_ data: Data) -> String {
        data.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    static func decodeNoPad(_ raw: String) -> Data? {
        guard !raw.isEmpty else { return nil }
        for byte in raw.utf8 {
            guard allowedBytes.contains(byte) else { return nil }
        }
        var standard = raw
            .replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/")
        let remainder = standard.count % 4
        if remainder == 1 {
            return nil
        }
        if remainder > 0 {
            standard.append(String(repeating: "=", count: 4 - remainder))
        }
        return Data(base64Encoded: standard)
    }

    static func decodeFlexible(_ raw: String) -> Data? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return Data() }
        if trimmed.contains("-") || trimmed.contains("_") {
            let unpadded = trimmed.replacingOccurrences(of: "=", with: "")
            return decodeNoPad(unpadded)
        }
        var standard = trimmed
        let remainder = standard.count % 4
        if remainder == 1 { return nil }
        if remainder > 0 {
            standard.append(String(repeating: "=", count: 4 - remainder))
        }
        return Data(base64Encoded: standard)
    }
}

// MARK: - Wormhole v2 Cryptography (HKDF-SHA256 + HMAC-SHA256 Handshake + AES-256-GCM)

enum WormholeCryptoError: LocalizedError, Sendable {
    case invalidMasterKey
    case invalidRoomID
    case handshakeRequired
    case handshakeFailed
    case malformedEnvelope
    case unsupportedVersion(Int)
    case replayDetected(received: UInt64, lastSeen: UInt64)
    case invalidNonce
    case invalidCiphertext
    case authenticationFailed
    case invalidPayload
    case frameTooLarge

    var errorDescription: String? {
        switch self {
        case .invalidMasterKey:
            return "Wormhole key must decode to exactly 32 bytes."
        case .invalidRoomID:
            return "Wormhole room ID is invalid."
        case .handshakeRequired:
            return "Wormhole v2 session handshake has not completed."
        case .handshakeFailed:
            return "Wormhole v2 handshake authentication failed."
        case .malformedEnvelope:
            return "Malformed Wormhole E2EE envelope."
        case let .unsupportedVersion(version):
            return "Unsupported Wormhole envelope version (\(version))."
        case let .replayDetected(received, lastSeen):
            return "Rejected replayed Wormhole frame (seq \(received) <= \(lastSeen))."
        case .invalidNonce:
            return "Invalid Wormhole AES-GCM nonce."
        case .invalidCiphertext:
            return "Invalid Wormhole ciphertext."
        case .authenticationFailed:
            return "Wormhole E2EE authentication failed."
        case .invalidPayload:
            return "Decrypted Wormhole payload is not valid JSON."
        case .frameTooLarge:
            return "Wormhole payload exceeds the maximum frame size."
        }
    }
}

struct WormholeKeys: Sendable {
    let masterKey: Data
    let authProofB64: String
    let handshakeKey: SymmetricKey
}

func deriveWormholeKeys(masterKey: Data, roomID: String) throws -> WormholeKeys {
    guard masterKey.count == 32 else {
        throw WormholeCryptoError.invalidMasterKey
    }
    guard !roomID.isEmpty else {
        throw WormholeCryptoError.invalidRoomID
    }

    let ikm = SymmetricKey(data: masterKey)
    let emptySalt = Data()

    let authKey = HKDF<SHA256>.deriveKey(
        inputKeyMaterial: ikm,
        salt: emptySalt,
        info: Data("hypergravity-wormhole-auth-v1:\(roomID)".utf8),
        outputByteCount: 32
    )
    let authProofData = authKey.withUnsafeBytes { Data($0) }

    let handshakeKey = HKDF<SHA256>.deriveKey(
        inputKeyMaterial: ikm,
        salt: emptySalt,
        info: Data("hypergravity-wormhole-hs-v2:\(roomID)".utf8),
        outputByteCount: 32
    )

    return WormholeKeys(
        masterKey: masterKey,
        authProofB64: Base64URL.encodeNoPad(authProofData),
        handshakeKey: handshakeKey
    )
}

private struct WormholeEnvelope: Codable {
    let v: Int
    let s: UInt64
    let n: String
    let c: String
}

/// Stateful per-connection Wormhole v2 AES-256-GCM envelope cipher for the iOS client (`i2m` send, `m2i` receive).
struct WormholeCipher: Sendable {
    static let protocolVersion = 2

    private struct EstablishedSession: Sendable {
        let cn: String
        let hn: String
        let sessionID: String
        let m2iKey: SymmetricKey
        let i2mKey: SymmetricKey
    }

    let keys: WormholeKeys
    let roomID: String
    private var session: EstablishedSession?
    private(set) var sendSeq: UInt64 = 0
    private(set) var lastRecvSeq: UInt64 = 0

    init(keys: WormholeKeys, roomID: String) {
        self.keys = keys
        self.roomID = roomID
    }

    var isEstablished: Bool {
        session != nil
    }

    var activeSessionID: String? {
        session?.sessionID
    }

    mutating func resetSession() {
        session = nil
        sendSeq = 0
        lastRecvSeq = 0
    }

    /// Verifies `wormhole_welcome` signature in constant time and derives fresh per-connection v2 session keys.
    mutating func establishSession(cn: String, cnBytes: Data, hn: String, hnBytes: Data, sigB64: String) throws -> String {
        guard cnBytes.count == 16, hnBytes.count == 16 else {
            throw WormholeCryptoError.handshakeFailed
        }
        guard let sigData = Base64URL.decodeNoPad(sigB64), sigData.count == 32 else {
            throw WormholeCryptoError.handshakeFailed
        }

        let transcript = Data("v2:\(roomID):\(cn):\(hn)".utf8)
        guard HMAC<SHA256>.isValidAuthenticationCode(
            sigData,
            authenticating: transcript,
            using: keys.handshakeKey
        ) else {
            throw WormholeCryptoError.handshakeFailed
        }

        var salt = Data(capacity: 32)
        salt.append(cnBytes)
        salt.append(hnBytes)

        let ikm = SymmetricKey(data: keys.masterKey)
        let m2iKey = HKDF<SHA256>.deriveKey(
            inputKeyMaterial: ikm,
            salt: salt,
            info: Data("hypergravity-wormhole-m2i-v2:\(roomID)".utf8),
            outputByteCount: 32
        )
        let i2mKey = HKDF<SHA256>.deriveKey(
            inputKeyMaterial: ikm,
            salt: salt,
            info: Data("hypergravity-wormhole-i2m-v2:\(roomID)".utf8),
            outputByteCount: 32
        )

        let sessionID = "\(cn):\(hn)"
        self.session = EstablishedSession(
            cn: cn,
            hn: hn,
            sessionID: sessionID,
            m2iKey: m2iKey,
            i2mKey: i2mKey
        )
        self.sendSeq = 0
        self.lastRecvSeq = 0
        return sessionID
    }

    mutating func encrypt(plaintextJSON: Data) throws -> String {
        guard let session else {
            throw WormholeCryptoError.handshakeRequired
        }
        let nextSeq = sendSeq + 1
        let nonce = AES.GCM.Nonce()
        let aad = Data("\(roomID):i2m:\(session.cn):\(session.hn):\(nextSeq)".utf8)

        let sealed = try AES.GCM.seal(
            plaintextJSON,
            using: session.i2mKey,
            nonce: nonce,
            authenticating: aad
        )

        var combined = Data(capacity: sealed.ciphertext.count + sealed.tag.count)
        combined.append(sealed.ciphertext)
        combined.append(sealed.tag)

        let envelope = WormholeEnvelope(
            v: Self.protocolVersion,
            s: nextSeq,
            n: Base64URL.encodeNoPad(Data(nonce)),
            c: Base64URL.encodeNoPad(combined)
        )
        let encoded = try JSONEncoder().encode(envelope)
        guard let jsonString = String(data: encoded, encoding: .utf8) else {
            throw WormholeCryptoError.malformedEnvelope
        }
        sendSeq = nextSeq
        return jsonString
    }

    mutating func decrypt(envelopeJSON: String) throws -> Data {
        guard let session else {
            throw WormholeCryptoError.handshakeRequired
        }
        guard let envelopeData = envelopeJSON.data(using: .utf8),
              let envelope = try? JSONDecoder().decode(WormholeEnvelope.self, from: envelopeData) else {
            throw WormholeCryptoError.malformedEnvelope
        }

        guard envelope.v == Self.protocolVersion else {
            throw WormholeCryptoError.unsupportedVersion(envelope.v)
        }
        guard envelope.s > 0 else {
            throw WormholeCryptoError.replayDetected(received: envelope.s, lastSeen: lastRecvSeq)
        }
        guard envelope.s > lastRecvSeq else {
            throw WormholeCryptoError.replayDetected(received: envelope.s, lastSeen: lastRecvSeq)
        }

        guard let nonceData = Base64URL.decodeNoPad(envelope.n),
              nonceData.count == 12,
              let nonce = try? AES.GCM.Nonce(data: nonceData) else {
            throw WormholeCryptoError.invalidNonce
        }

        guard let combined = Base64URL.decodeNoPad(envelope.c),
              combined.count >= 16 else {
            throw WormholeCryptoError.invalidCiphertext
        }

        let tagStart = combined.index(combined.endIndex, offsetBy: -16)
        let ciphertext = combined[..<tagStart]
        let tag = combined[tagStart...]

        let sealedBox: AES.GCM.SealedBox
        do {
            sealedBox = try AES.GCM.SealedBox(nonce: nonce, ciphertext: ciphertext, tag: tag)
        } catch {
            throw WormholeCryptoError.invalidCiphertext
        }

        let aad = Data("\(roomID):m2i:\(session.cn):\(session.hn):\(envelope.s)".utf8)
        let plaintext: Data
        do {
            plaintext = try AES.GCM.open(sealedBox, using: session.m2iKey, authenticating: aad)
        } catch {
            throw WormholeCryptoError.authenticationFailed
        }

        // Advance replay floor only after GCM authentication succeeds.
        lastRecvSeq = envelope.s
        return plaintext
    }
}

// MARK: - Synchronous Cancellation Flag

private final class AtomicCancelFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var cancelled = false

    func cancel() {
        lock.lock()
        cancelled = true
        lock.unlock()
    }

    var isCancelled: Bool {
        lock.lock()
        defer { lock.unlock() }
        return cancelled
    }
}

// MARK: - Multiplexed Wormhole v2 E2EE Client

actor WormholeClient {
    typealias HTTPResult = (statusCode: Int, contentType: String?, body: Data)

    private enum SendOperationKind {
        case httpRequest(reqID: String)
        case channelOpen(channelID: String)
        case channelEvent(channelID: String)
        case channelClose
    }

    private struct ChannelCallbacks {
        let onEvent: @Sendable (Data) -> Void
        let onClose: @Sendable (Int, String) -> Void
    }

    private struct PendingHTTPRequest {
        let continuation: CheckedContinuation<HTTPResult, Error>
        let generation: Int
        let sendEntryID: UUID
        let timeoutTask: Task<Void, Never>
        var sendTask: Task<Void, Never>?
    }

    private struct PendingChannelOpen {
        let continuation: CheckedContinuation<Void, Error>
        let generation: Int
        let handshakeID: String
        let sendEntryID: UUID
        let timeoutTask: Task<Void, Never>
        var sendTask: Task<Void, Never>?
        var wasTransmitted: Bool = false
    }

    private struct QueuedSendEntry {
        let id: UUID
        let generation: Int
        let continuation: CheckedContinuation<Void, Error>
    }

    private struct HTTPChunkBuffer {
        var status: Int
        var contentType: String?
        let total: Int
        var chunks: [Int: Data]
        var totalDecodedBytes: Int
    }

    private static let maxWebSocketMessageBytes = 16 * 1024 * 1024
    private static let maxOutboundEnvelopeBytes = 15 * 1024 * 1024
    private static let maxReassembledHTTPBytes = 32 * 1024 * 1024
    private static let maxHTTPChunkCount = 4096
    private static let keepaliveIntervalSeconds: TimeInterval = 25.0
    private static let pingFrame = #"{"type":"wormhole_ping"}"#

    let relayBaseURL: String
    let roomID: String
    private let wsURL: URL
    private let keys: WormholeKeys
    private var cipher: WormholeCipher
    private var expectedServerID: String?

    private let urlSession: URLSession
    private let redirectDelegate: StrictRedirectDelegate

    private var wsTask: URLSessionWebSocketTask?
    private var connectionGeneration = 0
    private var isRelayConnected = false
    private(set) var hostOnline = false
    private var isPermanentlyDisconnected = false

    // Per-connection v2 handshake & health-verification state
    private var pendingClientNonce: String?
    private var pendingClientNonceBytes: Data?
    private var hasSeenInitialPeerStatus = false
    private var verifiedServerID: String?
    private var verifiedGeneration: Int?
    private var verifiedHandshakeID: String?
    private var isSessionHealthVerified = false

    // Keepalive liveness tracking
    private var lastReceivedAt: Date = Date()
    private var lastKeepalivePingSentAt: Date?

    private var connectTask: Task<Void, Error>?
    private var connectAttemptID: UUID?
    private var receiveTask: Task<Void, Never>?
    private var keepaliveTask: Task<Void, Never>?
    private var reconnectTask: Task<Void, Never>?

    private var handshakeWaiters: [UUID: CheckedContinuation<(Int, String), Error>] = [:]
    private var pendingHTTPRequests: [String: PendingHTTPRequest] = [:]
    private var pendingHTTPChunks: [String: HTTPChunkBuffer] = [:]
    private var pendingChannelOpens: [String: PendingChannelOpen] = [:]
    private var activeChannels: [String: ChannelCallbacks] = [:]

    // Strict cancellable FIFO lock for encrypting + sending frames so sequence numbers never reorder.
    private var isSending = false
    private var sendQueue: [QueuedSendEntry] = []
    private var cancelledSendIDs: Set<UUID> = []

    init(
        relayBaseURL: String,
        roomID: String,
        masterKeyB64: String,
        expectedServerID: String? = nil
    ) throws {
        guard let normalized = ConnectionConfig.validatedWormholeRelayURL(relayBaseURL) else {
            throw APIError.invalidURL(relayBaseURL)
        }
        guard ConnectionConfig.isValidWormholeRoomID(roomID) else {
            throw WormholeCryptoError.invalidRoomID
        }
        guard let masterKey = Base64URL.decodeNoPad(masterKeyB64), masterKey.count == 32 else {
            throw WormholeCryptoError.invalidMasterKey
        }
        guard let wsURL = Self.buildWormholeWebSocketURL(baseURL: normalized, roomID: roomID) else {
            throw APIError.invalidURL(relayBaseURL)
        }

        self.relayBaseURL = normalized
        self.roomID = roomID
        self.wsURL = wsURL
        self.keys = try deriveWormholeKeys(masterKey: masterKey, roomID: roomID)
        self.cipher = WormholeCipher(keys: self.keys, roomID: roomID)
        let trimmedExpected = expectedServerID?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.expectedServerID = (trimmedExpected?.isEmpty == false) ? trimmedExpected : nil
        self.redirectDelegate = StrictRedirectDelegate()

        let configuration = URLSessionConfiguration.default
        configuration.timeoutIntervalForRequest = 30
        configuration.timeoutIntervalForResource = 300
        configuration.waitsForConnectivity = false
        self.urlSession = URLSession(
            configuration: configuration,
            delegate: redirectDelegate,
            delegateQueue: nil
        )
    }

    deinit {
        connectTask?.cancel()
        receiveTask?.cancel()
        keepaliveTask?.cancel()
        reconnectTask?.cancel()
        wsTask?.cancel(with: .goingAway, reason: nil)
        urlSession.invalidateAndCancel()
    }

    static func buildWormholeWebSocketURL(baseURL: String, roomID: String) -> URL? {
        guard let normalized = ConnectionConfig.validatedWormholeRelayURL(baseURL) else {
            return nil
        }
        let wsBase: String
        if normalized.lowercased().hasPrefix("https://") {
            wsBase = "wss://" + normalized.dropFirst("https://".count)
        } else if normalized.lowercased().hasPrefix("http://") {
            guard let host = URLComponents(string: normalized)?.host,
                  ConnectionConfig.isLoopbackHost(host) else {
                return nil
            }
            wsBase = "ws://" + normalized.dropFirst("http://".count)
        } else {
            return nil
        }
        return URL(string: "\(wsBase)/v1/wormhole/\(roomID)")
    }

    func setExpectedServerID(_ serverID: String?) {
        let trimmed = serverID?.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalized = (trimmed?.isEmpty == false) ? trimmed : nil
        if expectedServerID != normalized {
            expectedServerID = normalized
            if let expected = normalized, verifiedServerID != expected {
                clearVerificationState()
            }
        }
    }

    func isVerifiedForCurrentGeneration(expectedServerID overrideExpected: String? = nil) -> Bool {
        let requiredID = overrideExpected ?? expectedServerID
        guard isRelayConnected,
              let activeHandshakeID = cipher.activeSessionID,
              isSessionHealthVerified,
              verifiedGeneration == connectionGeneration,
              verifiedHandshakeID == activeHandshakeID else {
            return false
        }
        if let requiredID, !requiredID.isEmpty {
            return verifiedServerID == requiredID
        }
        return true
    }

    func invalidateVerification() {
        clearVerificationState()
    }

    private func clearVerificationState() {
        verifiedServerID = nil
        verifiedGeneration = nil
        verifiedHandshakeID = nil
        isSessionHealthVerified = false
    }

    func disconnect() {
        isPermanentlyDisconnected = true
        reconnectTask?.cancel()
        reconnectTask = nil
        tearDownSocket(error: CancellationError(), allowAutoReconnect: false)
        urlSession.invalidateAndCancel()
    }

    func resetConnection() {
        guard !isPermanentlyDisconnected else { return }
        reconnectTask?.cancel()
        reconnectTask = nil
        tearDownSocket(
            error: APIError.networkError("Wormhole connection reset."),
            allowAutoReconnect: false
        )
    }

    // MARK: - Per-Generation Unauthenticated /health Verification

    func verifyHealth(expectedServerID overrideExpected: String? = nil, timeout: TimeInterval = 6.0) async throws -> HealthResponse {
        try Task.checkCancellation()
        if let overrideExpected {
            setExpectedServerID(overrideExpected)
        }
        let targetExpectedID = overrideExpected ?? expectedServerID

        let (gen, handshakeID) = try await ensureSessionReady(timeout: min(max(timeout, 3.0), 10.0))
        try Task.checkCancellation()

        let result: HTTPResult
        do {
            result = try await performHTTPInternal(
                method: "GET",
                path: "/health",
                headers: ["Accept": "application/json"],
                body: nil,
                timeout: timeout,
                requiresVerifiedIdentity: false,
                pinnedSession: (gen, handshakeID)
            )
        } catch is CancellationError {
            throw CancellationError()
        } catch {
            // Reset the relay socket if a /health probe times out or drops on a stale connection.
            if gen == connectionGeneration {
                resetConnection()
            }
            throw error
        }

        try Task.checkCancellation()
        guard gen == connectionGeneration, cipher.activeSessionID == handshakeID else {
            throw APIError.networkError("Wormhole connection changed during health verification.")
        }

        if (300...399).contains(result.statusCode) {
            clearVerificationState()
            throw APIError.untrustedServer("Wormhole host attempted a redirect during health check.")
        }
        guard (200...299).contains(result.statusCode) else {
            clearVerificationState()
            throw APIError.serverError(
                statusCode: result.statusCode,
                message: Self.extractErrorDetail(from: result.body)
            )
        }

        let health: HealthResponse
        do {
            health = try JSONDecoder().decode(HealthResponse.self, from: result.body)
        } catch {
            clearVerificationState()
            throw APIError.untrustedServer("Wormhole peer is not a valid Hypergravity server.")
        }

        if let expected = targetExpectedID, !expected.isEmpty {
            guard let actual = health.serverID, actual == expected else {
                clearVerificationState()
                throw APIError.untrustedServer(
                    "Wormhole host does not match the paired Mac's server identity."
                )
            }
        }

        // Recheck generation and handshake session after decoding before recording trust.
        guard gen == connectionGeneration, cipher.activeSessionID == handshakeID else {
            throw APIError.networkError("Wormhole connection changed during health verification.")
        }

        verifiedServerID = health.serverID
        verifiedGeneration = gen
        verifiedHandshakeID = handshakeID
        isSessionHealthVerified = true
        return health
    }

    private func ensureVerifiedSession(timeout: TimeInterval) async throws -> (Int, String) {
        try Task.checkCancellation()
        let (gen, handshakeID) = try await ensureSessionReady(timeout: timeout)
        try Task.checkCancellation()
        if isVerifiedForCurrentGeneration() && verifiedGeneration == gen && verifiedHandshakeID == handshakeID {
            return (gen, handshakeID)
        }
        _ = try await verifyHealth(expectedServerID: expectedServerID, timeout: max(timeout, 6.0))
        try Task.checkCancellation()
        guard let activeHandshakeID = cipher.activeSessionID,
              isVerifiedForCurrentGeneration() else {
            throw APIError.untrustedServer("Wormhole host identity verification failed.")
        }
        return (connectionGeneration, activeHandshakeID)
    }

    // MARK: - REST RPC over Wormhole

    func performHTTP(
        method: String,
        path: String,
        headers: [String: String] = [:],
        body: Data? = nil,
        timeout: TimeInterval = 30
    ) async throws -> HTTPResult {
        try Task.checkCancellation()
        let hasAuthHeader = headers.keys.contains { $0.caseInsensitiveCompare("Authorization") == .orderedSame }
        let sessionPair: (Int, String)
        if hasAuthHeader {
            sessionPair = try await ensureVerifiedSession(timeout: min(max(timeout, 3.0), 10.0))
        } else {
            sessionPair = try await ensureSessionReady(timeout: min(max(timeout, 3.0), 10.0))
        }
        try Task.checkCancellation()

        do {
            return try await performHTTPInternal(
                method: method,
                path: path,
                headers: headers,
                body: body,
                timeout: timeout,
                requiresVerifiedIdentity: hasAuthHeader,
                pinnedSession: sessionPair
            )
        } catch is CancellationError {
            throw CancellationError()
        } catch {
            if path == "/health" && sessionPair.0 == connectionGeneration {
                resetConnection()
            }
            throw error
        }
    }

    private func performHTTPInternal(
        method: String,
        path: String,
        headers: [String: String],
        body: Data?,
        timeout: TimeInterval,
        requiresVerifiedIdentity: Bool,
        pinnedSession: (Int, String)
    ) async throws -> HTTPResult {
        let (generation, handshakeID) = pinnedSession
        try Task.checkCancellation()

        let reqID = UUID().uuidString.lowercased()
        let sendEntryID = UUID()
        let cancelFlag = AtomicCancelFlag()

        let bodyB64 = body.map { $0.base64EncodedString() } ?? ""
        let payload: [String: Any] = [
            "kind": "http_req",
            "req_id": reqID,
            "method": method.uppercased(),
            "path": path,
            "headers": headers,
            "body_b64": bodyB64
        ]
        let payloadData = try JSONSerialization.data(withJSONObject: payload, options: [])
        guard payloadData.count <= Self.maxOutboundEnvelopeBytes else {
            throw WormholeCryptoError.frameTooLarge
        }

        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<HTTPResult, Error>) in
                if Task.isCancelled || cancelFlag.isCancelled {
                    continuation.resume(throwing: CancellationError())
                    return
                }
                guard generation == connectionGeneration,
                      isRelayConnected,
                      cipher.activeSessionID == handshakeID,
                      !isPermanentlyDisconnected else {
                    continuation.resume(throwing: APIError.networkError("Wormhole session changed before request could be sent."))
                    return
                }
                if requiresVerifiedIdentity && !isVerifiedForCurrentGeneration() {
                    continuation.resume(throwing: APIError.untrustedServer("Wormhole host identity is not verified on the current session."))
                    return
                }

                let timeoutTask = Task { [weak self] in
                    let clampedTimeout = max(0.5, timeout)
                    try? await Task.sleep(nanoseconds: UInt64(clampedTimeout * 1_000_000_000))
                    guard !Task.isCancelled else { return }
                    cancelFlag.cancel()
                    await self?.failPendingHTTP(
                        reqID: reqID,
                        error: APIError.networkError("Wormhole request timed out.")
                    )
                }

                let sendTask = Task { [weak self] in
                    guard let self else {
                        timeoutTask.cancel()
                        return
                    }
                    do {
                        try await self.sendEncryptedJSON(
                            payloadData,
                            entryID: sendEntryID,
                            generation: generation,
                            handshakeID: handshakeID,
                            requiresVerifiedIdentity: requiresVerifiedIdentity,
                            cancelFlag: cancelFlag,
                            operation: .httpRequest(reqID: reqID)
                        )
                    } catch {
                        timeoutTask.cancel()
                        await self.failPendingHTTP(reqID: reqID, error: error)
                    }
                }

                pendingHTTPRequests[reqID] = PendingHTTPRequest(
                    continuation: continuation,
                    generation: generation,
                    sendEntryID: sendEntryID,
                    timeoutTask: timeoutTask,
                    sendTask: sendTask
                )
            }
        } onCancel: {
            cancelFlag.cancel()
            Task { [weak self] in
                await self?.cancelPendingHTTP(reqID: reqID, sendEntryID: sendEntryID)
            }
        }
    }

    // MARK: - Session WebSocket Tunnel over Wormhole

    /// For one session, or for another socket of the helper by its path.
    func openChannel(
        channelID: String = UUID().uuidString.lowercased(),
        sessionID: String? = nil,
        path: String? = nil,
        authHeader: String,
        timeout: TimeInterval = 8.0,
        onEvent: @escaping @Sendable (Data) -> Void,
        onClose: @escaping @Sendable (Int, String) -> Void
    ) async throws -> String {
        try Task.checkCancellation()
        let (generation, handshakeID) = try await ensureVerifiedSession(timeout: min(max(timeout, 3.0), 10.0))
        try Task.checkCancellation()

        let sendEntryID = UUID()
        let cancelFlag = AtomicCancelFlag()

        var openPayload: [String: Any] = [
            "kind": "ws_open",
            "channel_id": channelID,
            "auth": authHeader
        ]
        openPayload["session_id"] = sessionID
        openPayload["path"] = path
        let openData = try JSONSerialization.data(withJSONObject: openPayload, options: [])

        do {
            try await withTaskCancellationHandler {
                try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
                    if Task.isCancelled || cancelFlag.isCancelled {
                        continuation.resume(throwing: CancellationError())
                        return
                    }
                    guard generation == connectionGeneration,
                          isRelayConnected,
                          cipher.activeSessionID == handshakeID,
                          isVerifiedForCurrentGeneration(),
                          !isPermanentlyDisconnected else {
                        continuation.resume(throwing: APIError.networkError("Wormhole session changed before opening channel."))
                        return
                    }

                    activeChannels[channelID] = ChannelCallbacks(onEvent: onEvent, onClose: onClose)

                    let timeoutTask = Task { [weak self] in
                        let clampedTimeout = max(1.0, timeout)
                        try? await Task.sleep(nanoseconds: UInt64(clampedTimeout * 1_000_000_000))
                        guard !Task.isCancelled else { return }
                        cancelFlag.cancel()
                        await self?.failPendingChannelOpen(
                            channelID: channelID,
                            error: APIError.networkError("Wormhole session channel open timed out.")
                        )
                    }

                    let sendTask = Task { [weak self] in
                        guard let self else {
                            timeoutTask.cancel()
                            return
                        }
                        do {
                            try await self.sendEncryptedJSON(
                                openData,
                                entryID: sendEntryID,
                                generation: generation,
                                handshakeID: handshakeID,
                                requiresVerifiedIdentity: true,
                                cancelFlag: cancelFlag,
                                operation: .channelOpen(channelID: channelID)
                            )
                        } catch {
                            timeoutTask.cancel()
                            await self.failPendingChannelOpen(channelID: channelID, error: error)
                        }
                    }

                    pendingChannelOpens[channelID] = PendingChannelOpen(
                        continuation: continuation,
                        generation: generation,
                        handshakeID: handshakeID,
                        sendEntryID: sendEntryID,
                        timeoutTask: timeoutTask,
                        sendTask: sendTask,
                        wasTransmitted: false
                    )
                }
            } onCancel: {
                cancelFlag.cancel()
                Task { [weak self] in
                    await self?.cancelPendingChannelOpen(channelID: channelID, sendEntryID: sendEntryID)
                }
            }
            return channelID
        } catch {
            activeChannels.removeValue(forKey: channelID)
            throw error
        }
    }

    func sendChannelEvent(channelID: String, payloadData: Data) async throws {
        try Task.checkCancellation()
        guard activeChannels[channelID] != nil,
              isRelayConnected,
              let handshakeID = cipher.activeSessionID else {
            throw APIError.networkError("Wormhole session channel is closed.")
        }
        guard let payloadObject = try? JSONSerialization.jsonObject(with: payloadData) else {
            throw WormholeCryptoError.invalidPayload
        }
        let message: [String: Any] = [
            "kind": "ws_send",
            "channel_id": channelID,
            "payload": payloadObject
        ]
        let data = try JSONSerialization.data(withJSONObject: message, options: [])
        guard data.count <= Self.maxOutboundEnvelopeBytes else {
            throw WormholeCryptoError.frameTooLarge
        }

        let sendEntryID = UUID()
        let generation = connectionGeneration
        let cancelFlag = AtomicCancelFlag()

        try await withTaskCancellationHandler {
            try await sendEncryptedJSON(
                data,
                entryID: sendEntryID,
                generation: generation,
                handshakeID: handshakeID,
                requiresVerifiedIdentity: true,
                cancelFlag: cancelFlag,
                operation: .channelEvent(channelID: channelID)
            )
        } onCancel: {
            cancelFlag.cancel()
            Task { [weak self] in
                await self?.cancelQueuedSend(entryID: sendEntryID)
            }
        }
    }

    func closeChannel(channelID: String) async {
        let hadActive = activeChannels.removeValue(forKey: channelID) != nil
        var shouldSendClose = hadActive
        var closeGen = connectionGeneration
        var closeHandshakeID = cipher.activeSessionID

        if let pending = pendingChannelOpens.removeValue(forKey: channelID) {
            pending.timeoutTask.cancel()
            pending.sendTask?.cancel()
            cancelQueuedSend(entryID: pending.sendEntryID)
            pending.continuation.resume(throwing: CancellationError())
            shouldSendClose = pending.wasTransmitted
            closeGen = pending.generation
            closeHandshakeID = pending.handshakeID
        }

        guard shouldSendClose,
              isRelayConnected,
              closeGen == connectionGeneration,
              let handshakeID = closeHandshakeID,
              cipher.activeSessionID == handshakeID else {
            return
        }

        await sendCompensatingClose(channelID: channelID, generation: closeGen, handshakeID: handshakeID)
    }

    private func sendCompensatingClose(channelID: String, generation: Int, handshakeID: String) async {
        guard isRelayConnected,
              generation == connectionGeneration,
              cipher.activeSessionID == handshakeID else {
            return
        }
        let message: [String: Any] = [
            "kind": "ws_close",
            "channel_id": channelID
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: message, options: []) else { return }
        let entryID = UUID()
        let cancelFlag = AtomicCancelFlag()
        try? await sendEncryptedJSON(
            data,
            entryID: entryID,
            generation: generation,
            handshakeID: handshakeID,
            requiresVerifiedIdentity: false,
            cancelFlag: cancelFlag,
            operation: .channelClose
        )
    }

    // MARK: - Relay Connection & v2 Handshake Lifecycle

    private func ensureSessionReady(timeout: TimeInterval) async throws -> (Int, String) {
        guard !isPermanentlyDisconnected else {
            throw CancellationError()
        }
        try Task.checkCancellation()

        try await ensureRelayConnected(timeout: timeout)
        try Task.checkCancellation()

        if let activeID = cipher.activeSessionID, hostOnline, isRelayConnected {
            return (connectionGeneration, activeID)
        }

        let waitID = UUID()
        let cancelFlag = AtomicCancelFlag()

        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<(Int, String), Error>) in
                if Task.isCancelled || cancelFlag.isCancelled {
                    continuation.resume(throwing: CancellationError())
                    return
                }
                if let activeID = cipher.activeSessionID, hostOnline, isRelayConnected {
                    continuation.resume(returning: (connectionGeneration, activeID))
                    return
                }
                handshakeWaiters[waitID] = continuation
                Task { [weak self] in
                    let waitSeconds = min(max(timeout, 2.0), 6.0)
                    try? await Task.sleep(nanoseconds: UInt64(waitSeconds * 1_000_000_000))
                    guard !Task.isCancelled else { return }
                    await self?.failHandshakeWaiter(
                        id: waitID,
                        error: APIError.networkError("Your Mac is offline or did not complete the Wormhole v2 handshake.")
                    )
                }
            }
        } onCancel: {
            cancelFlag.cancel()
            Task { [weak self] in
                await self?.failHandshakeWaiter(id: waitID, error: CancellationError())
            }
        }
    }

    private func ensureRelayConnected(timeout: TimeInterval) async throws {
        if isRelayConnected, wsTask != nil {
            return
        }
        if let existing = connectTask {
            try await existing.value
            return
        }

        let attemptID = UUID()
        let task = Task<Void, Error> { [weak self] in
            guard let self else { throw CancellationError() }
            try await self.openRelaySocket(timeout: timeout, attemptID: attemptID)
        }
        connectTask = task
        connectAttemptID = attemptID
        do {
            try await task.value
            if connectAttemptID == attemptID {
                connectTask = nil
                connectAttemptID = nil
            }
        } catch {
            if connectAttemptID == attemptID {
                connectTask = nil
                connectAttemptID = nil
            }
            throw error
        }
    }

    private func openRelaySocket(timeout: TimeInterval, attemptID: UUID) async throws {
        guard !isPermanentlyDisconnected else { throw CancellationError() }
        try Task.checkCancellation()

        reconnectTask?.cancel()
        reconnectTask = nil
        receiveTask?.cancel()
        receiveTask = nil
        keepaliveTask?.cancel()
        keepaliveTask = nil
        wsTask?.cancel(with: .goingAway, reason: nil)
        wsTask = nil

        connectionGeneration += 1
        let generation = connectionGeneration
        isRelayConnected = false
        hostOnline = false
        hasSeenInitialPeerStatus = false
        pendingClientNonce = nil
        pendingClientNonceBytes = nil
        lastKeepalivePingSentAt = nil
        lastReceivedAt = Date()
        clearVerificationState()
        cipher.resetSession()

        var request = URLRequest(url: wsURL)
        request.timeoutInterval = min(max(timeout, 4.0), 12.0)
        request.setValue("client", forHTTPHeaderField: "X-Wormhole-Role")
        request.setValue(keys.authProofB64, forHTTPHeaderField: "X-Wormhole-Auth")

        let task = urlSession.webSocketTask(with: request)
        task.maximumMessageSize = Self.maxWebSocketMessageBytes
        wsTask = task
        task.resume()

        do {
            try await task.send(.string(Self.pingFrame))
            guard !Task.isCancelled,
                  generation == connectionGeneration,
                  wsTask === task,
                  !isPermanentlyDisconnected else {
                task.cancel(with: .goingAway, reason: nil)
                throw CancellationError()
            }

            isRelayConnected = true
            lastReceivedAt = Date()

            // Immediately initiate Wormhole v2 handshake on the fresh WebSocket.
            let (cn, cnBytes) = try Self.generateRandomNonce16()
            pendingClientNonce = cn
            pendingClientNonceBytes = cnBytes
            let helloFrame = Self.encodeHelloFrame(cn: cn)
            try await task.send(.string(helloFrame))

            guard !Task.isCancelled,
                  generation == connectionGeneration,
                  wsTask === task,
                  !isPermanentlyDisconnected else {
                task.cancel(with: .goingAway, reason: nil)
                throw CancellationError()
            }

            startReceiveLoop(for: task, generation: generation)
            startKeepaliveLoop(for: task, generation: generation)
        } catch {
            let mapped = mapHandshakeError(task: task, fallback: error)
            task.cancel(with: .abnormalClosure, reason: nil)
            if generation == connectionGeneration && wsTask === task {
                wsTask = nil
                isRelayConnected = false
                hostOnline = false
                pendingClientNonce = nil
                pendingClientNonceBytes = nil
                clearVerificationState()
                cipher.resetSession()
            }
            throw mapped
        }
    }

    private func initiateHandshakeOnActiveSocket(generation: Int) {
        guard generation == connectionGeneration,
              isRelayConnected,
              let task = wsTask,
              !isPermanentlyDisconnected else {
            return
        }
        cipher.resetSession()
        clearVerificationState()
        guard let (cn, cnBytes) = try? Self.generateRandomNonce16() else { return }
        pendingClientNonce = cn
        pendingClientNonceBytes = cnBytes
        let helloFrame = Self.encodeHelloFrame(cn: cn)
        Task { [weak self] in
            do {
                try await task.send(.string(helloFrame))
            } catch {
                await self?.handleRelaySocketError(error, from: task, generation: generation)
            }
        }
    }

    private static func generateRandomNonce16() throws -> (String, Data) {
        var bytes = Data(count: 16)
        let status = bytes.withUnsafeMutableBytes { buf -> OSStatus in
            guard let base = buf.baseAddress else { return errSecParam }
            return SecRandomCopyBytes(kSecRandomDefault, 16, base)
        }
        if status != errSecSuccess {
            let fallbackKey = SymmetricKey(size: .bits128)
            bytes = fallbackKey.withUnsafeBytes { Data($0) }
        }
        return (Base64URL.encodeNoPad(bytes), bytes)
    }

    private static func encodeHelloFrame(cn: String) -> String {
        #"{"v":2,"type":"wormhole_hello","cn":"\#(cn)"}"#
    }

    private func startReceiveLoop(for task: URLSessionWebSocketTask, generation: Int) {
        receiveTask?.cancel()
        receiveTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    let message = try await task.receive()
                    guard let self else { break }
                    await self.handleRelayFrame(message, from: task, generation: generation)
                } catch {
                    guard let self else { break }
                    await self.handleRelaySocketError(error, from: task, generation: generation)
                    break
                }
            }
        }
    }

    private func startKeepaliveLoop(for task: URLSessionWebSocketTask, generation: Int) {
        keepaliveTask?.cancel()
        keepaliveTask = Task { [weak self] in
            let intervalNS = UInt64(Self.keepaliveIntervalSeconds * 1_000_000_000)
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: intervalNS)
                guard !Task.isCancelled, let self else { break }
                let sent = await self.sendKeepalivePing(for: task, generation: generation)
                if !sent { break }
            }
        }
    }

    private func sendKeepalivePing(for task: URLSessionWebSocketTask, generation: Int) async -> Bool {
        guard generation == connectionGeneration,
              wsTask === task,
              isRelayConnected,
              !isPermanentlyDisconnected else {
            return false
        }

        // Dead-socket detection: if no frame arrived since the prior keepalive ping, tear down and reconnect.
        if let priorPing = lastKeepalivePingSentAt, lastReceivedAt < priorPing {
            handleRelaySocketError(
                APIError.networkError("Wormhole relay connection timed out (no pong received)."),
                from: task,
                generation: generation
            )
            return false
        }

        lastKeepalivePingSentAt = Date()
        do {
            try await task.send(.string(Self.pingFrame))
            return true
        } catch {
            handleRelaySocketError(error, from: task, generation: generation)
            return false
        }
    }

    // MARK: - Strict Cancellable FIFO Encrypted Sending

    private func acquireSendLock(entryID: UUID, generation: Int, cancelFlag: AtomicCancelFlag) async throws {
        if Task.isCancelled || cancelFlag.isCancelled || cancelledSendIDs.remove(entryID) != nil {
            throw CancellationError()
        }
        guard generation == connectionGeneration, isRelayConnected, !isPermanentlyDisconnected else {
            throw APIError.networkError("Wormhole relay is not connected.")
        }
        if !isSending {
            isSending = true
            return
        }
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            if Task.isCancelled || cancelFlag.isCancelled || cancelledSendIDs.remove(entryID) != nil {
                continuation.resume(throwing: CancellationError())
                return
            }
            guard generation == connectionGeneration, isRelayConnected, !isPermanentlyDisconnected else {
                continuation.resume(throwing: APIError.networkError("Wormhole relay is not connected."))
                return
            }
            sendQueue.append(QueuedSendEntry(id: entryID, generation: generation, continuation: continuation))
        }
    }

    private func releaseSendLock() {
        while !sendQueue.isEmpty {
            let next = sendQueue.removeFirst()
            if cancelledSendIDs.remove(next.id) != nil {
                next.continuation.resume(throwing: CancellationError())
                continue
            }
            if next.generation != connectionGeneration || !isRelayConnected || isPermanentlyDisconnected {
                next.continuation.resume(throwing: APIError.networkError("Wormhole relay connection changed."))
                continue
            }
            next.continuation.resume()
            return
        }
        isSending = false
    }

    private func cancelQueuedSend(entryID: UUID) {
        if let idx = sendQueue.firstIndex(where: { $0.id == entryID }) {
            let entry = sendQueue.remove(at: idx)
            entry.continuation.resume(throwing: CancellationError())
        } else {
            cancelledSendIDs.insert(entryID)
            if cancelledSendIDs.count > 256 {
                cancelledSendIDs.removeAll()
                cancelledSendIDs.insert(entryID)
            }
        }
    }

    private func failAllQueuedSends(with error: Error) {
        let queued = sendQueue
        sendQueue.removeAll()
        cancelledSendIDs.removeAll()
        for entry in queued {
            entry.continuation.resume(throwing: error)
        }
    }

    private func sendEncryptedJSON(
        _ plaintextJSON: Data,
        entryID: UUID,
        generation: Int,
        handshakeID: String,
        requiresVerifiedIdentity: Bool,
        cancelFlag: AtomicCancelFlag,
        operation: SendOperationKind
    ) async throws {
        try await acquireSendLock(entryID: entryID, generation: generation, cancelFlag: cancelFlag)
        defer { releaseSendLock() }

        // Recheck cancellation, generation, handshake session, and identity verification at send queue head.
        if Task.isCancelled || cancelFlag.isCancelled || cancelledSendIDs.remove(entryID) != nil {
            throw CancellationError()
        }
        switch operation {
        case let .httpRequest(reqID):
            guard pendingHTTPRequests[reqID] != nil else { throw CancellationError() }
        case let .channelOpen(channelID):
            guard pendingChannelOpens[channelID] != nil else { throw CancellationError() }
        case let .channelEvent(channelID):
            guard activeChannels[channelID] != nil else { throw CancellationError() }
        case .channelClose:
            break
        }
        guard generation == connectionGeneration,
              isRelayConnected,
              let task = wsTask,
              !isPermanentlyDisconnected,
              cipher.activeSessionID == handshakeID else {
            throw APIError.networkError("Wormhole session changed before transmission.")
        }
        if requiresVerifiedIdentity && !isVerifiedForCurrentGeneration() {
            throw APIError.untrustedServer("Wormhole host identity verification required on current session.")
        }

        let envelope = try cipher.encrypt(plaintextJSON: plaintextJSON)
        guard envelope.utf8.count <= Self.maxWebSocketMessageBytes else {
            throw WormholeCryptoError.frameTooLarge
        }

        if case let .channelOpen(channelID) = operation {
            pendingChannelOpens[channelID]?.wasTransmitted = true
        }
        try await task.send(.string(envelope))
    }

    // MARK: - Incoming Frame Dispatch

    private func handleRelayFrame(
        _ message: URLSessionWebSocketTask.Message,
        from task: URLSessionWebSocketTask,
        generation: Int
    ) {
        guard generation == connectionGeneration, wsTask === task else { return }

        // Every received frame proves relay liveness.
        lastReceivedAt = Date()
        lastKeepalivePingSentAt = nil

        let text: String
        switch message {
        case let .string(str):
            text = str
        case let .data(data):
            guard let decoded = String(data: data, encoding: .utf8) else { return }
            text = decoded
        @unknown default:
            return
        }

        // Check cleartext relay/handshake control frames (`wormhole_pong`, `wormhole_peer`, `wormhole_welcome`).
        if let rawData = text.data(using: .utf8),
           let obj = try? JSONSerialization.jsonObject(with: rawData) as? [String: Any],
           let controlType = obj["type"] as? String {
            switch controlType {
            case "wormhole_pong":
                return
            case "wormhole_peer":
                let role = obj["role"] as? String
                let online = obj["online"] as? Bool ?? false
                if role == "host" {
                    handleHostPresenceChanged(online: online, generation: generation)
                }
                return
            case "wormhole_welcome":
                handleHandshakeWelcome(obj, from: task, generation: generation)
                return
            default:
                return
            }
        }

        // Reject any encrypted data frame before v2 handshake completes.
        guard cipher.isEstablished else {
            return
        }

        let plaintext: Data
        do {
            plaintext = try cipher.decrypt(envelopeJSON: text)
        } catch {
            // Drop unauthenticated or replayed frames without disturbing valid state.
            return
        }

        guard let inner = try? JSONSerialization.jsonObject(with: plaintext) as? [String: Any],
              let kind = inner["kind"] as? String else {
            return
        }

        switch kind {
        case "http_resp":
            handleHTTPResponse(inner)
        case "http_resp_chunk":
            handleHTTPResponseChunk(inner)
        case "ws_opened":
            handleChannelOpened(inner)
        case "ws_closed":
            handleChannelClosed(inner)
        case "ws_event":
            handleChannelEvent(inner)
        default:
            break
        }
    }

    private func handleHandshakeWelcome(
        _ obj: [String: Any],
        from task: URLSessionWebSocketTask,
        generation: Int
    ) {
        guard generation == connectionGeneration, wsTask === task else { return }
        let version = (obj["v"] as? Int) ?? (obj["v"] as? NSNumber)?.intValue
        guard version == WormholeCipher.protocolVersion,
              let cn = obj["cn"] as? String,
              let hn = obj["hn"] as? String,
              let sig = obj["sig"] as? String else {
            return
        }
        guard let expectedCN = pendingClientNonce,
              let expectedCNBytes = pendingClientNonceBytes,
              cn == expectedCN else {
            // Stale welcome for an earlier nonce; ignore.
            return
        }
        guard let hnBytes = Base64URL.decodeNoPad(hn), hnBytes.count == 16 else {
            tearDownSocket(
                error: APIError.untrustedServer("Wormhole host sent an invalid handshake nonce."),
                allowAutoReconnect: false
            )
            return
        }

        do {
            let sessionID = try cipher.establishSession(
                cn: cn,
                cnBytes: expectedCNBytes,
                hn: hn,
                hnBytes: hnBytes,
                sigB64: sig
            )
            pendingClientNonce = nil
            pendingClientNonceBytes = nil
            hostOnline = true
            clearVerificationState()

            let waiters = handshakeWaiters
            handshakeWaiters.removeAll()
            for (_, cont) in waiters {
                cont.resume(returning: (generation, sessionID))
            }
        } catch {
            tearDownSocket(
                error: APIError.untrustedServer("Wormhole v2 handshake authentication failed."),
                allowAutoReconnect: false
            )
        }
    }

    private func handleHostPresenceChanged(online: Bool, generation: Int) {
        guard generation == connectionGeneration else { return }

        if !online {
            hasSeenInitialPeerStatus = true
            let wasActive = hostOnline || cipher.isEstablished
            hostOnline = false
            pendingClientNonce = nil
            pendingClientNonceBytes = nil
            clearVerificationState()
            cipher.resetSession()

            if wasActive {
                let offlineError = APIError.networkError("Your Mac disconnected from the Wormhole relay.")
                failAllInFlightRequests(with: offlineError)
                let channels = activeChannels
                activeChannels.removeAll()
                for (_, callbacks) in channels {
                    callbacks.onClose(1001, "Mac host offline")
                }
            }
            return
        }

        // Host is online.
        // If this is the initial presence notification right after WS open and our initial
        // wormhole_hello is already in flight, wait for its wormhole_welcome without racing a duplicate hello.
        if !hasSeenInitialPeerStatus && !cipher.isEstablished && pendingClientNonce != nil {
            hasSeenInitialPeerStatus = true
            hostOnline = true
            return
        }

        // Host transitioned offline -> online OR replaced an existing host (online -> online).
        // Always clear verification, invalidate old channels/in-flight RPCs, and re-run v2 handshake!
        hasSeenInitialPeerStatus = true
        let wasEstablished = hostOnline || cipher.isEstablished
        hostOnline = true
        clearVerificationState()
        cipher.resetSession()

        if wasEstablished {
            let reconnectError = APIError.networkError("Your Mac reconnected to the Wormhole relay.")
            failPendingRequestsAndOpens(with: reconnectError)
            let channels = activeChannels
            activeChannels.removeAll()
            for (_, callbacks) in channels {
                callbacks.onClose(1012, "Mac host reconnected")
            }
        }

        initiateHandshakeOnActiveSocket(generation: generation)
    }

    private func handleHTTPResponse(_ inner: [String: Any]) {
        guard let reqID = inner["req_id"] as? String,
              let pending = pendingHTTPRequests.removeValue(forKey: reqID) else {
            return
        }
        pending.timeoutTask.cancel()
        pending.sendTask?.cancel()
        pendingHTTPChunks.removeValue(forKey: reqID)

        let status = (inner["status"] as? Int) ?? (inner["status"] as? NSNumber)?.intValue ?? 500
        let contentType = inner["content_type"] as? String
        let bodyB64 = inner["body_b64"] as? String ?? ""
        let bodyData = Base64URL.decodeFlexible(bodyB64) ?? Data()
        pending.continuation.resume(returning: (statusCode: status, contentType: contentType, body: bodyData))
    }

    private func handleHTTPResponseChunk(_ inner: [String: Any]) {
        guard let reqID = inner["req_id"] as? String,
              pendingHTTPRequests[reqID] != nil else {
            return
        }

        let status = (inner["status"] as? Int) ?? (inner["status"] as? NSNumber)?.intValue ?? 500
        let contentType = inner["content_type"] as? String
        let idx = (inner["idx"] as? Int) ?? (inner["idx"] as? NSNumber)?.intValue ?? -1
        let total = (inner["total"] as? Int) ?? (inner["total"] as? NSNumber)?.intValue ?? 0
        let bodyB64 = inner["body_b64"] as? String ?? ""

        guard total > 0, total <= Self.maxHTTPChunkCount, idx >= 0, idx < total else {
            failPendingHTTP(reqID: reqID, error: APIError.networkError("Malformed chunked Wormhole HTTP response."))
            return
        }

        guard let chunkData = Base64URL.decodeFlexible(bodyB64) else {
            failPendingHTTP(reqID: reqID, error: APIError.networkError("Invalid base64 in Wormhole HTTP response chunk."))
            return
        }

        var buffer = pendingHTTPChunks[reqID] ?? HTTPChunkBuffer(
            status: status,
            contentType: contentType,
            total: total,
            chunks: [:],
            totalDecodedBytes: 0
        )

        guard buffer.total == total else {
            failPendingHTTP(reqID: reqID, error: APIError.networkError("Inconsistent chunk total in Wormhole HTTP response."))
            return
        }

        if buffer.chunks[idx] == nil {
            let newSize = buffer.totalDecodedBytes + chunkData.count
            guard newSize <= Self.maxReassembledHTTPBytes else {
                failPendingHTTP(
                    reqID: reqID,
                    error: APIError.serverError(
                        statusCode: 413,
                        message: "Wormhole HTTP response exceeded the 32 MiB safety limit."
                    )
                )
                return
            }
            buffer.chunks[idx] = chunkData
            buffer.totalDecodedBytes = newSize
        }
        if buffer.contentType == nil, let contentType {
            buffer.contentType = contentType
        }
        if idx == 0 {
            buffer.status = status
        }

        if buffer.chunks.count == buffer.total {
            pendingHTTPChunks.removeValue(forKey: reqID)
            guard let pending = pendingHTTPRequests.removeValue(forKey: reqID) else { return }
            pending.timeoutTask.cancel()
            pending.sendTask?.cancel()

            var combined = Data(capacity: buffer.totalDecodedBytes)
            for i in 0..<buffer.total {
                guard let part = buffer.chunks[i] else {
                    pending.continuation.resume(
                        throwing: APIError.networkError("Missing chunk \(i) in Wormhole HTTP response.")
                    )
                    return
                }
                combined.append(part)
            }
            pending.continuation.resume(
                returning: (statusCode: buffer.status, contentType: buffer.contentType, body: combined)
            )
        } else {
            pendingHTTPChunks[reqID] = buffer
        }
    }

    private func handleChannelOpened(_ inner: [String: Any]) {
        guard let channelID = inner["channel_id"] as? String else { return }
        guard let pending = pendingChannelOpens.removeValue(forKey: channelID) else {
            // Late acknowledgement for an already-cancelled/timed-out open: dispose cleanly.
            if activeChannels[channelID] == nil,
               let handshakeID = cipher.activeSessionID {
                let gen = connectionGeneration
                Task { [weak self] in
                    await self?.sendCompensatingClose(channelID: channelID, generation: gen, handshakeID: handshakeID)
                }
            }
            return
        }
        pending.timeoutTask.cancel()
        pending.continuation.resume()
    }

    private func handleChannelClosed(_ inner: [String: Any]) {
        guard let channelID = inner["channel_id"] as? String else { return }
        let code = (inner["code"] as? Int) ?? (inner["code"] as? NSNumber)?.intValue ?? 1000
        let reason = (inner["reason"] as? String) ?? "Closed"

        if let pending = pendingChannelOpens.removeValue(forKey: channelID) {
            pending.timeoutTask.cancel()
            pending.sendTask?.cancel()
            cancelQueuedSend(entryID: pending.sendEntryID)
            activeChannels.removeValue(forKey: channelID)
            let err: Error
            switch code {
            case 4401:
                err = APIError.unauthorized
            case 4403:
                err = APIError.forbidden(reason)
            case 4404:
                err = APIError.serverError(statusCode: 404, message: reason)
            default:
                err = APIError.networkError(reason)
            }
            pending.continuation.resume(throwing: err)
            return
        }

        if let callbacks = activeChannels.removeValue(forKey: channelID) {
            callbacks.onClose(code, reason)
        }
    }

    private func handleChannelEvent(_ inner: [String: Any]) {
        guard let channelID = inner["channel_id"] as? String,
              let callbacks = activeChannels[channelID],
              let payload = inner["payload"],
              JSONSerialization.isValidJSONObject(payload),
              let payloadData = try? JSONSerialization.data(withJSONObject: payload, options: []) else {
            return
        }
        callbacks.onEvent(payloadData)
    }

    private func handleRelaySocketError(
        _ error: Error,
        from task: URLSessionWebSocketTask,
        generation: Int
    ) {
        guard generation == connectionGeneration, wsTask === task else { return }
        let mapped = mapHandshakeError(task: task, fallback: error)
        let shouldReconnect = !isPermanentlyDisconnected && !activeChannels.isEmpty
        tearDownSocket(error: mapped, allowAutoReconnect: shouldReconnect)
    }

    private func tearDownSocket(error: Error, allowAutoReconnect: Bool) {
        connectionGeneration += 1
        connectTask?.cancel()
        connectTask = nil
        connectAttemptID = nil
        receiveTask?.cancel()
        receiveTask = nil
        keepaliveTask?.cancel()
        keepaliveTask = nil
        wsTask?.cancel(with: .normalClosure, reason: nil)
        wsTask = nil
        isRelayConnected = false
        hostOnline = false
        hasSeenInitialPeerStatus = false
        pendingClientNonce = nil
        pendingClientNonceBytes = nil
        lastKeepalivePingSentAt = nil
        clearVerificationState()
        cipher.resetSession()

        failAllQueuedSends(with: error)
        failAllInFlightRequests(with: error)

        let channels = activeChannels
        activeChannels.removeAll()
        for (_, callbacks) in channels {
            callbacks.onClose(1006, error.localizedDescription)
        }

        if allowAutoReconnect && !isPermanentlyDisconnected {
            scheduleBackgroundReconnect()
        }
    }

    private func scheduleBackgroundReconnect() {
        reconnectTask?.cancel()
        reconnectTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            guard !Task.isCancelled, let self else { return }
            _ = try? await self.ensureRelayConnected(timeout: 6.0)
        }
    }

    private func failAllInFlightRequests(with error: Error) {
        let waiters = handshakeWaiters
        handshakeWaiters.removeAll()
        for (_, cont) in waiters {
            cont.resume(throwing: error)
        }
        failPendingRequestsAndOpens(with: error)
    }

    private func failPendingRequestsAndOpens(with error: Error) {
        pendingHTTPChunks.removeAll()

        let httpReqs = pendingHTTPRequests
        pendingHTTPRequests.removeAll()
        for (_, pending) in httpReqs {
            pending.timeoutTask.cancel()
            pending.sendTask?.cancel()
            cancelQueuedSend(entryID: pending.sendEntryID)
            pending.continuation.resume(throwing: error)
        }

        let openReqs = pendingChannelOpens
        pendingChannelOpens.removeAll()
        for (_, pending) in openReqs {
            pending.timeoutTask.cancel()
            pending.sendTask?.cancel()
            cancelQueuedSend(entryID: pending.sendEntryID)
            pending.continuation.resume(throwing: error)
        }
    }

    private func cancelPendingHTTP(reqID: String, sendEntryID: UUID) {
        cancelQueuedSend(entryID: sendEntryID)
        failPendingHTTP(reqID: reqID, error: CancellationError())
    }

    private func failPendingHTTP(reqID: String, error: Error) {
        pendingHTTPChunks.removeValue(forKey: reqID)
        if let pending = pendingHTTPRequests.removeValue(forKey: reqID) {
            pending.timeoutTask.cancel()
            pending.sendTask?.cancel()
            cancelQueuedSend(entryID: pending.sendEntryID)
            pending.continuation.resume(throwing: error)
        }
    }

    private func cancelPendingChannelOpen(channelID: String, sendEntryID: UUID) {
        cancelQueuedSend(entryID: sendEntryID)
        failPendingChannelOpen(channelID: channelID, error: CancellationError())
    }

    private func failPendingChannelOpen(channelID: String, error: Error) {
        if let pending = pendingChannelOpens.removeValue(forKey: channelID) {
            pending.timeoutTask.cancel()
            pending.sendTask?.cancel()
            cancelQueuedSend(entryID: pending.sendEntryID)
            activeChannels.removeValue(forKey: channelID)
            pending.continuation.resume(throwing: error)

            if pending.wasTransmitted {
                let gen = pending.generation
                let hsID = pending.handshakeID
                Task { [weak self] in
                    await self?.sendCompensatingClose(channelID: channelID, generation: gen, handshakeID: hsID)
                }
            }
        }
    }

    private func failHandshakeWaiter(id: UUID, error: Error) {
        if let cont = handshakeWaiters.removeValue(forKey: id) {
            cont.resume(throwing: error)
        }
    }

    private func mapHandshakeError(task: URLSessionWebSocketTask, fallback: Error) -> Error {
        // HTTP 101 Switching Protocols is a successful WebSocket upgrade, never an error.
        if let http = task.response as? HTTPURLResponse, http.statusCode != 101 {
            switch http.statusCode {
            case 401, 403:
                return APIError.untrustedServer(
                    "Wormhole relay rejected room authentication. Scan a fresh QR code from your Mac."
                )
            case 503:
                return APIError.networkError("Your Mac is offline on the Wormhole relay.")
            case 429:
                return APIError.networkError("Too many devices connected to this Wormhole room.")
            default:
                return APIError.networkError("Wormhole relay returned HTTP \(http.statusCode).")
            }
        }
        if fallback.isCancellation {
            return CancellationError()
        }
        if let apiError = fallback as? APIError {
            return apiError
        }
        return APIError.networkError(fallback.localizedDescription)
    }

    private static func extractErrorDetail(from data: Data) -> String {
        if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            for key in ["detail", "error", "message"] {
                if let val = obj[key] as? String, !val.isEmpty {
                    return val
                }
            }
        }
        if let raw = String(data: data, encoding: .utf8),
           !raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return String(raw.prefix(240))
        }
        return "Request failed."
    }
}
