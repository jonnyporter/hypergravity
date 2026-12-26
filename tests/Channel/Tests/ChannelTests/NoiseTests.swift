import CryptoKit
import XCTest
@testable import Channel

/// Against vectors that others have made, the same ones as for the side of the Mac.
final class NoiseTests: XCTestCase {
    struct Vector: Decodable {
        struct Message: Decodable { let payload: String; let ciphertext: String }
        let init_prologue: String
        let init_psks: [String]
        let init_static: String
        let init_ephemeral: String
        let init_remote_static: String
        let handshake_hash: String
        let messages: [Message]
    }

    private let vector = try! JSONDecoder().decode(
        Vector.self, from: Data(contentsOf: Bundle.module.url(forResource: "vector", withExtension: "json")!)
    )

    private func bytes(_ hex: String) -> Data {
        Data(stride(from: 0, to: hex.count, by: 2).map { at in
            let start = hex.index(hex.startIndex, offsetBy: at)
            return UInt8(hex[start..<hex.index(start, offsetBy: 2)], radix: 16)!
        })
    }

    private func initiator(prologue: String? = nil) throws -> NoiseInitiator {
        try NoiseInitiator(
            own: .init(rawRepresentation: bytes(vector.init_static)), mac: bytes(vector.init_remote_static),
            prologue: bytes(prologue ?? vector.init_prologue), payload: bytes(vector.messages[0].payload),
            ephemeral: .init(rawRepresentation: bytes(vector.init_ephemeral))
        )
    }

    func testThePublicVector() throws {
        let noise = try initiator()
        XCTAssertEqual(noise.message, bytes(vector.messages[0].ciphertext))
        let (payload, channel, hash) = try noise.finish(
            secret: bytes(vector.init_psks[0]), answer: bytes(vector.messages[1].ciphertext)
        )
        XCTAssertEqual(payload, bytes(vector.messages[1].payload))
        XCTAssertEqual(hash, bytes(vector.handshake_hash))
        for (at, message) in vector.messages.enumerated().dropFirst(2) {
            if at.isMultiple(of: 2) {
                XCTAssertEqual(try channel.seal(bytes(message.payload)), bytes(message.ciphertext))
            } else {
                XCTAssertEqual(try channel.open(bytes(message.ciphertext)), bytes(message.payload))
            }
        }
    }

    func testAnAnswerThatIsNotExactlyTheRightOne() throws {
        let noise = try initiator()
        let right = bytes(vector.messages[1].ciphertext)
        for at in 0..<right.count * 8 {
            // The highest bit of a point is ignored by X25519, but it is part of what was agreed on.
            var wrong = right
            wrong[at / 8] ^= 1 << (at % 8)
            XCTAssertThrowsError(try noise.finish(secret: bytes(vector.init_psks[0]), answer: wrong), "Bit \(at)")
        }
        for wrong in [Data(), right.dropLast(), right + [0], Data(right.dropFirst()), Data(count: right.count)] {
            XCTAssertThrowsError(try noise.finish(secret: bytes(vector.init_psks[0]), answer: wrong))
        }
        XCTAssertThrowsError(try noise.finish(secret: Data(count: 32), answer: right))
        XCTAssertThrowsError(try initiator(prologue: "4847").finish(secret: bytes(vector.init_psks[0]), answer: right))
        // None of it did any harm to the greeting itself.
        XCTAssertNoThrow(try noise.finish(secret: bytes(vector.init_psks[0]), answer: right))
    }

    func testNothingOpensAfterAPacketThatDidNot() throws {
        let one = Data(count: 32), two = Data(repeating: 1, count: 32)
        let phone = NoiseChannel(send: one, receive: two), mac = NoiseChannel(send: two, receive: one)
        let packets = try (0..<4).map { try mac.seal(Data([$0])) }
        XCTAssertEqual(try phone.open(packets[0]), Data([0]))
        XCTAssertThrowsError(try phone.open(packets[2]))
        XCTAssertThrowsError(try phone.open(packets[1]))
        // The other direction is not touched by that.
        XCTAssertEqual(try mac.open(phone.seal(Data([9]))), Data([9]))
        for bad in [Data(), Data(count: 15), Data(count: 16)] {
            XCTAssertThrowsError(try NoiseChannel(send: one, receive: two).open(bad))
        }
    }

    func testNewKeysAfterAWhile() throws {
        let one = Data(count: 32), two = Data(repeating: 1, count: 32)
        let phone = NoiseChannel(send: one, receive: two), mac = NoiseChannel(send: two, receive: one)
        var last = Data()
        for _ in 0...1024 { last = try phone.seal(Data("x".utf8)); _ = try mac.open(last) }
        // REKEY(k) = the first 32 bytes of ENCRYPT(k, 2^64 - 1, "", zeros). The count goes on.
        let largest = try AES.GCM.Nonce(data: Data(count: 4) + Data(repeating: 0xff, count: 8))
        let key = SymmetricKey(data: try AES.GCM.seal(Data(count: 32), using: SymmetricKey(data: one), nonce: largest).ciphertext)
        let count = try AES.GCM.Nonce(data: Data(count: 10) + [4, 0])
        let box = try AES.GCM.seal(Data("x".utf8), using: key, nonce: count)
        XCTAssertEqual(last, box.ciphertext + box.tag)
    }

    func testAPointThatGivesTheSameSecretToEverybody() {
        for bad in [Data(count: 32), Data([1]) + Data(count: 31)] {
            XCTAssertThrowsError(try NoiseInitiator(own: .init(), mac: bad, prologue: Data(), payload: Data()))
        }
    }

    // MARK: The keys of a phone

    func testTheKeysAsOneText() throws {
        let mac = Base64URL.encodeNoPad(Data(repeating: 7, count: 32)), invite = Base64URL.encodeNoPad(Data((0..<32)))
        let keys = try XCTUnwrap(PhoneKeys.forCode(mac: mac, invite: invite))
        XCTAssertEqual(PhoneKeys(token: keys.token), keys)
        XCTAssertEqual(PhoneKeys.forCode(mac: mac, invite: invite), keys, "A second try is the same phone")
        let other = try XCTUnwrap(PhoneKeys.forCode(mac: mac, invite: Base64URL.encodeNoPad(Data((1..<33)))))
        XCTAssertNotEqual(other.own, keys.own)
        for bad in ["", "v3.", keys.token + "A", String(keys.token.dropLast(4)), String(keys.token.dropFirst(3)), "an-old-key"] {
            XCTAssertNil(PhoneKeys(token: bad))
        }
        XCTAssertNil(PhoneKeys.forCode(mac: mac, invite: "short"))
        XCTAssertNil(PhoneKeys.forCode(mac: "", invite: invite))
    }

    func testBase64WithoutPadding() {
        for count in 0..<70 {
            let data = Data((0..<count).map { UInt8(truncatingIfNeeded: $0 &* 37) })
            XCTAssertEqual(Base64URL.decodeNoPad(Base64URL.encodeNoPad(data)), count == 0 ? nil : data)
        }
        for bad in ["a", "ab=", "a+b/", "ä", " ab", "ab\n"] { XCTAssertNil(Base64URL.decodeNoPad(bad), bad) }
    }
}
