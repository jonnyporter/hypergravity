import CryptoKit
import Foundation

/// Noise_IKpsk2_25519_AESGCM_SHA256: the handshake of WireGuard, with the ciphers CryptoKit has.
///
/// Written after revision 34 of https://noiseprotocol.org/noise.html, only this pattern and only
/// the side that calls. The side of the Mac is `server/hypergravity_server/noise.py`. Both are
/// checked against the public vectors in `tests/Channel/Tests/ChannelTests/vector.json`.
enum Noise {
    typealias PrivateKey = Curve25519.KeyAgreement.PrivateKey
    typealias PublicKey = Curve25519.KeyAgreement.PublicKey

    static let name = Data("Noise_IKpsk2_25519_AESGCM_SHA256".utf8)
    static let keySize = 32
    static let tagSize = 16
    static let maxPacket = 65535
    static let rekeyAfter: UInt64 = 1024
}

/// What came was not made with the right key, or is not what was sent.
struct NoiseError: Error {}

private func nonce(_ count: UInt64) -> AES.GCM.Nonce {
    let bytes = [UInt8](repeating: 0, count: 4) + withUnsafeBytes(of: count.bigEndian, Array.init)
    // Twelve bytes are always a nonce.
    return try! AES.GCM.Nonce(data: bytes)
}

private func lock(_ data: Data, _ key: SymmetricKey, _ count: UInt64, _ known: Data = Data()) throws -> Data {
    let box = try AES.GCM.seal(data, using: key, nonce: nonce(count), authenticating: known)
    return box.ciphertext + box.tag
}

private func unlock(_ box: Data, _ key: SymmetricKey, _ count: UInt64, _ known: Data = Data()) throws -> Data {
    guard box.count >= Noise.tagSize else { throw NoiseError() }
    do {
        let parts = try AES.GCM.SealedBox(
            nonce: nonce(count), ciphertext: box.dropLast(Noise.tagSize), tag: box.suffix(Noise.tagSize)
        )
        return try AES.GCM.open(parts, using: key, authenticating: known)
    } catch {
        throw NoiseError()
    }
}

/// What both sides know so far. Every key in it seals one thing, so the nonce is always 0.
private struct Symmetric {
    private(set) var hash = Noise.name  // Exactly 32 bytes, so it is taken as it is.
    private var chain = Noise.name
    private var key = SymmetricKey(size: .bits256)

    init(prologue: Data, responder: Data) {
        mix(hash: prologue)
        mix(hash: responder)
    }

    mutating func mix(hash data: Data) {
        hash = Data(SHA256.hash(data: hash + data))
    }

    private func expand(_ material: Data, _ parts: Int) -> [Data] {
        let made = HKDF<SHA256>.deriveKey(
            inputKeyMaterial: SymmetricKey(data: material), salt: chain, info: Data(),
            outputByteCount: parts * Noise.keySize
        ).withUnsafeBytes { Data($0) }
        return (0..<parts).map { made.subdata(in: $0 * Noise.keySize..<($0 + 1) * Noise.keySize) }
    }

    mutating func mix(key material: Data) {
        let made = expand(material, 2)
        chain = made[0]
        key = SymmetricKey(data: made[1])
    }

    /// The token "e" of a handshake with a shared secret.
    mutating func mix(ephemeral: Data) {
        mix(hash: ephemeral)
        mix(key: ephemeral)
    }

    mutating func mix(own: Noise.PrivateKey, other: Data) throws {
        do {
            let secret = try own.sharedSecretFromKeyAgreement(with: Noise.PublicKey(rawRepresentation: other))
            mix(key: secret.withUnsafeBytes { Data($0) })
        } catch {
            throw NoiseError()
        }
    }

    mutating func mix(secret: Data) {
        let made = expand(secret, 3)
        chain = made[0]
        mix(hash: made[1])
        key = SymmetricKey(data: made[2])
    }

    mutating func encrypt(_ data: Data) throws -> Data {
        let box = try lock(data, key, 0, hash)
        mix(hash: box)
        return box
    }

    mutating func decrypt(_ box: Data) throws -> Data {
        let data = try unlock(box, key, 0, hash)
        mix(hash: box)
        return data
    }

    /// The key for what this side sends, and the key for what the Mac sends.
    func split() -> [Data] { expand(Data(), 2) }
}

/// Makes the first message, and reads the one answer to it.
struct NoiseInitiator {
    let message: Data
    private let state: Symmetric
    private let own: Noise.PrivateKey
    private let ephemeral: Noise.PrivateKey

    init(
        own: Noise.PrivateKey, mac: Data, prologue: Data, payload: Data, ephemeral: Noise.PrivateKey = .init()
    ) throws {
        var state = Symmetric(prologue: prologue, responder: mac)
        let first = ephemeral.publicKey.rawRepresentation
        state.mix(ephemeral: first)
        try state.mix(own: ephemeral, other: mac)
        let me = try state.encrypt(own.publicKey.rawRepresentation)
        try state.mix(own: own, other: mac)
        message = first + me + (try state.encrypt(payload))
        (self.state, self.own, self.ephemeral) = (state, own, ephemeral)
    }

    /// Nothing changes here when the answer is not the right one.
    func finish(secret: Data, answer: Data) throws -> (payload: Data, channel: NoiseChannel, hash: Data) {
        guard answer.count >= Noise.keySize + Noise.tagSize else { throw NoiseError() }
        var state = state
        let theirs = Data(answer.prefix(Noise.keySize))
        state.mix(ephemeral: theirs)
        try state.mix(own: ephemeral, other: theirs)
        try state.mix(own: own, other: theirs)
        state.mix(secret: secret)
        let payload = try state.decrypt(answer.dropFirst(Noise.keySize))
        let keys = state.split()
        return (payload, NoiseChannel(send: keys[0], receive: keys[1]), state.hash)
    }
}

/// The packets after the handshake. One that is missing, doubled, moved or changed does not open,
/// and nothing opens after it. A class, because a copy would use its counts a second time.
final class NoiseChannel {
    private struct Direction {
        private var key: SymmetricKey
        private var count: UInt64 = 0

        init(_ key: Data) { self.key = SymmetricKey(data: key) }

        mutating func next() throws -> (SymmetricKey, UInt64) {
            if count > 0, count.isMultiple(of: Noise.rekeyAfter) {
                // REKEY of the specification. The old key is gone then, so whoever finds the new
                // one cannot read what was sent before.
                key = SymmetricKey(data: try lock(Data(count: Noise.keySize), key, .max).prefix(Noise.keySize))
            }
            count += 1
            return (key, count - 1)
        }
    }

    private var sending: Direction
    private var receiving: Direction?

    init(send: Data, receive: Data) {
        (sending, receiving) = (Direction(send), Direction(receive))
    }

    func seal(_ data: Data) throws -> Data {
        precondition(data.count <= Noise.maxPacket - Noise.tagSize, "Too long for one packet")
        let (key, count) = try sending.next()
        return try lock(data, key, count)
    }

    func open(_ packet: Data) throws -> Data {
        guard var direction = receiving else { throw NoiseError() }
        receiving = nil
        let (key, count) = try direction.next()
        let data = try unlock(packet, key, count)
        receiving = direction
        return data
    }
}
