import CryptoKit
import Foundation

enum PushBoxError: Error, Equatable, Sendable {
    case invalidKey
    case invalidEncoding
    case invalidLength
    case unsupportedVersion
    case decryptionFailed
    case encryptionFailed
}

/// Seals and opens end-to-end encrypted v1 push payloads using X25519, HKDF-SHA256, and AES-256-GCM.
///
/// Envelope layout: `base64url_nopad(0x01 || epk[32] || ciphertext || tag[16])`.
/// Matches `server/hypergravity_server/push_crypto.py`.
enum PushBox {
    static let version: UInt8 = 0x01
    static let nonceSize = 12
    static let infoPrefix = Data("HG3 push v1:".utf8)
    static let aadPrefix = Data("HG3P".utf8) + Data([version])

    static func seal(
        _ plaintext: Data,
        macPrivateKey: Data,
        phonePublicKey: Data,
        secret: Data,
        ephemeralPrivateKey: Noise.PrivateKey = .init()
    ) throws -> String {
        guard macPrivateKey.count == Noise.keySize,
              phonePublicKey.count == Noise.keySize,
              secret.count == Noise.keySize else {
            throw PushBoxError.invalidKey
        }
        do {
            let macPriv = try Noise.PrivateKey(rawRepresentation: macPrivateKey)
            let phonePub = try Noise.PublicKey(rawRepresentation: phonePublicKey)
            let epk = ephemeralPrivateKey.publicKey.rawRepresentation
            let macPub = macPriv.publicKey.rawRepresentation

            let ssE = try ephemeralPrivateKey.sharedSecretFromKeyAgreement(with: phonePub)
            let ssS = try macPriv.sharedSecretFromKeyAgreement(with: phonePub)
            let key = deriveKey(ssE: ssE, ssS: ssS, secret: secret, epk: epk, macPub: macPub, phonePub: phonePublicKey)

            let nonce = try AES.GCM.Nonce(data: Data(count: nonceSize))
            let aad = aadPrefix + epk
            let sealed = try AES.GCM.seal(plaintext, using: key, nonce: nonce, authenticating: aad)
            let envelope = Data([version]) + epk + sealed.ciphertext + sealed.tag
            return Base64URL.encodeNoPad(envelope)
        } catch let error as PushBoxError {
            throw error
        } catch {
            throw PushBoxError.encryptionFailed
        }
    }

    static func seal<T: Encodable>(
        _ payload: T,
        macPrivateKey: Data,
        phonePublicKey: Data,
        secret: Data,
        ephemeralPrivateKey: Noise.PrivateKey = .init(),
        encoder: JSONEncoder = JSONEncoder()
    ) throws -> String {
        let data = try encoder.encode(payload)
        return try seal(
            data,
            macPrivateKey: macPrivateKey,
            phonePublicKey: phonePublicKey,
            secret: secret,
            ephemeralPrivateKey: ephemeralPrivateKey
        )
    }

    static func open(_ box: String, keys: PhoneKeys) throws -> Data {
        try open(box, macPublicKey: keys.mac, phonePrivateKey: keys.own, secret: keys.secret)
    }

    static func open(
        _ box: String,
        macPublicKey: Data,
        phonePrivateKey: Data,
        secret: Data
    ) throws -> Data {
        guard macPublicKey.count == Noise.keySize,
              phonePrivateKey.count == Noise.keySize,
              secret.count == Noise.keySize else {
            throw PushBoxError.invalidKey
        }
        guard let raw = Base64URL.decodeNoPad(box), Base64URL.encodeNoPad(raw) == box else {
            throw PushBoxError.invalidEncoding
        }
        guard raw.count >= 1 + Noise.keySize + Noise.tagSize else {
            throw PushBoxError.invalidLength
        }
        guard raw.first == version else {
            throw PushBoxError.unsupportedVersion
        }

        let body = raw.dropFirst(1)
        let epk = Data(body.prefix(Noise.keySize))
        let ctAndTag = body.dropFirst(Noise.keySize)
        guard ctAndTag.count >= Noise.tagSize else {
            throw PushBoxError.invalidLength
        }

        do {
            let phonePriv = try Noise.PrivateKey(rawRepresentation: phonePrivateKey)
            let ephemeralPub = try Noise.PublicKey(rawRepresentation: epk)
            let macPub = try Noise.PublicKey(rawRepresentation: macPublicKey)
            let phonePub = phonePriv.publicKey.rawRepresentation

            let ssE = try phonePriv.sharedSecretFromKeyAgreement(with: ephemeralPub)
            let ssS = try phonePriv.sharedSecretFromKeyAgreement(with: macPub)
            let key = deriveKey(ssE: ssE, ssS: ssS, secret: secret, epk: epk, macPub: macPublicKey, phonePub: phonePub)

            let nonce = try AES.GCM.Nonce(data: Data(count: nonceSize))
            let aad = aadPrefix + epk
            let sealed = try AES.GCM.SealedBox(
                nonce: nonce,
                ciphertext: ctAndTag.dropLast(Noise.tagSize),
                tag: ctAndTag.suffix(Noise.tagSize)
            )
            return try AES.GCM.open(sealed, using: key, authenticating: aad)
        } catch let error as PushBoxError {
            throw error
        } catch {
            throw PushBoxError.decryptionFailed
        }
    }

    static func open<T: Decodable>(
        _ type: T.Type,
        from box: String,
        keys: PhoneKeys,
        decoder: JSONDecoder = JSONDecoder()
    ) throws -> T {
        let data = try open(box, keys: keys)
        return try decoder.decode(type, from: data)
    }

    private static func deriveKey(
        ssE: SharedSecret,
        ssS: SharedSecret,
        secret: Data,
        epk: Data,
        macPub: Data,
        phonePub: Data
    ) -> SymmetricKey {
        let ikm = ssE.withUnsafeBytes { Data($0) } + ssS.withUnsafeBytes { Data($0) } + secret
        let info = infoPrefix + macPub + phonePub
        return HKDF<SHA256>.deriveKey(
            inputKeyMaterial: SymmetricKey(data: ikm),
            salt: epk,
            info: info,
            outputByteCount: Noise.keySize
        )
    }
}
