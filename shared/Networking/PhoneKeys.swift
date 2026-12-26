import CryptoKit
import Foundation

/// What a phone keeps after it has read a code: its own key pair, the key of the Mac, and the
/// secret of the invitation, which only the two of them know.
struct PhoneKeys: Equatable, Sendable {
    /// Of the Mac, public. It is in the code, so nobody else can pose as the Mac.
    let mac: Data
    let secret: Data
    /// Private, made on this phone. It is nowhere else, not even on the Mac.
    let own: Data

    static let version = Data("HG3".utf8)

    init?(mac: Data, secret: Data, own: Data) {
        guard [mac, secret, own].allSatisfy({ $0.count == Noise.keySize }) else { return nil }
        (self.mac, self.secret, self.own) = (mac, secret, own)
    }

    // MARK: From a code

    private static let lock = NSLock()
    private nonisolated(unsafe) static var made: [Data: PhoneKeys] = [:]

    /// The same code gives the same keys for as long as the app runs. The Mac takes a code from one
    /// phone only, so a second try after a lost answer has to come from the same one.
    static func forCode(mac: String, invite: String) -> PhoneKeys? {
        guard let mac = Base64URL.decodeNoPad(mac), let secret = Base64URL.decodeNoPad(invite) else { return nil }
        lock.lock()
        defer { lock.unlock() }
        if let before = made[secret], before.mac == mac { return before }
        let keys = PhoneKeys(mac: mac, secret: secret, own: Noise.PrivateKey().rawRepresentation)
        made[secret] = keys
        return keys
    }

    // MARK: As one text

    private static let prefix = "v3."

    /// It stands where older versions had the one key for everything, so the Keychain needs no
    /// other place for it.
    var token: String { Self.prefix + Base64URL.encodeNoPad(mac + secret + own) }

    /// Nil for the key of an older version. That one lets nobody in any more.
    init?(token: String) {
        guard token.hasPrefix(Self.prefix), let all = Base64URL.decodeNoPad(String(token.dropFirst(Self.prefix.count))),
              all.count == 3 * Noise.keySize else { return nil }
        self.init(mac: all.subdata(in: 0..<32), secret: all.subdata(in: 32..<64), own: all.subdata(in: 64..<96))
    }

    // MARK: Saying hello

    /// Tells the Mac which secret this is about, without giving it away.
    var secretID: Data { Data(SHA256.hash(data: Data("HG3 secret".utf8) + secret).prefix(16)) }

    func greet() throws -> Greeting {
        let own = try Noise.PrivateKey(rawRepresentation: own)
        return Greeting(
            keys: self,
            noise: try NoiseInitiator(own: own, mac: mac, prologue: Self.version, payload: secretID)
        )
    }

    struct Greeting {
        fileprivate let keys: PhoneKeys
        fileprivate let noise: NoiseInitiator

        var hello: Data { PhoneKeys.version + noise.message }

        /// Throws unless the answer is from the Mac of the code.
        func finish(_ answer: Data) throws -> NoiseChannel {
            let (payload, channel, _) = try noise.finish(secret: keys.secret, answer: answer)
            guard payload == keys.mac else { throw NoiseError() }
            return channel
        }
    }
}

// MARK: - Base64URL (RFC 4648, section 5, without padding)

enum Base64URL {
    static func encodeNoPad(_ data: Data) -> String {
        data.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    static func decodeNoPad(_ raw: String) -> Data? {
        guard !raw.isEmpty, raw.utf8.allSatisfy({ byte in
            switch byte {
            case UInt8(ascii: "A")...UInt8(ascii: "Z"), UInt8(ascii: "a")...UInt8(ascii: "z"),
                 UInt8(ascii: "0")...UInt8(ascii: "9"), UInt8(ascii: "-"), UInt8(ascii: "_"): return true
            default: return false
            }
        }) else { return nil }
        let padding = String(repeating: "=", count: (4 - raw.utf8.count % 4) % 4)
        return Data(base64Encoded: raw.replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/") + padding)
    }
}
