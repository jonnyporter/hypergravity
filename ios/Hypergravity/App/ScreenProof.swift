import CryptoKit
import Foundation
import LocalAuthentication

extension AppState {
    func registerScreen(device: String, client: APIClient) async throws {
        guard isConnected, client === apiClient, !deviceIdentityUnsupported, let current = deviceIdentity,
              current.id == device, current.canPrepareScreen else { throw CancellationError() }
        let key = try ScreenProof.prepare(device)
        try Task.checkCancellation()
        let access = try await client.offerScreenKey(key)
        guard access.prepared == true else { throw ScreenProof.Failure.unavailable }
    }
}

/// One key per pairing. Only the wrapped representation is in this phone's Keychain.
enum ScreenProof {
    enum Failure: Error { case unavailable }

    private typealias Key = SecureEnclave.P256.Signing.PrivateKey

    private static func key(_ device: String, context: LAContext, create: Bool) throws -> Key {
        let query: [CFString: Any] = [kSecClass: kSecClassGenericPassword, kSecAttrService: "Hypergravity.Screen",
                                      kSecAttrAccount: device, kSecReturnData: true]
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        if status == errSecSuccess, let saved = item as? Data {
            return try Key(dataRepresentation: saved, authenticationContext: context)
        }
        guard create, status == errSecItemNotFound,
              let access = SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly,
                                                           [.privateKeyUsage, .userPresence], nil) else { throw Failure.unavailable }
        let made = try Key(accessControl: access, authenticationContext: context)
        var add = query
        add[kSecReturnData] = nil
        add[kSecAttrAccessible] = kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly
        add[kSecValueData] = made.dataRepresentation
        guard SecItemAdd(add as CFDictionary, nil) == errSecSuccess else { throw Failure.unavailable }
        return made
    }

    static func prepare(_ device: String) throws -> Data {
        try key(device, context: LAContext(), create: true).publicKey.x963Representation
    }

    static func sign(_ challenge: String, device: String, mode: String, codec: String) async throws -> Data {
        guard Data(base64Encoded: challenge)?.count == 32 else { throw Failure.unavailable }
        let context = LAContext()
        defer { context.invalidate() }
        context.touchIDAuthenticationAllowableReuseDuration = 0
        let reason = mode == "control" ? ScreenWords.confirmControl : ScreenWords.confirmPhone
        guard try await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason) else {
            throw Failure.unavailable
        }
        try Task.checkCancellation()
        let bytes = Data("screen/1|\(challenge)|\(mode)|\(codec)".utf8)
        let signature = try key(device, context: context, create: false).signature(for: bytes)
        return try JSONEncoder().encode(["mode": mode, "codec": codec, "signature": signature.derRepresentation.base64EncodedString()])
    }
}
