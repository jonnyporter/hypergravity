import CryptoKit
import Foundation
import Security
import UpdateKit

typealias Key = Curve25519.Signing.PrivateKey

enum Failure: Error { case usage, storage, mismatch, passphrase }

func query(_ name: String) -> [String: Any] {
    [kSecClass as String: kSecClassGenericPassword,
     kSecAttrService as String: "net.oovra.hypergravity.updates.v1",
     kSecAttrAccount as String: name,
     kSecAttrSynchronizable as String: false]
}

func create(_ name: String) throws -> Key {
    let key = Key()
    var attributes = query(name)
    attributes[kSecValueData as String] = key.rawRepresentation
    attributes[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
    guard SecItemAdd(attributes as CFDictionary, nil) == errSecSuccess else { throw Failure.storage }
    return key
}

func load(_ name: String) throws -> Key {
    var attributes = query(name)
    attributes[kSecReturnData as String] = true
    var value: CFTypeRef?
    guard SecItemCopyMatching(attributes as CFDictionary, &value) == errSecSuccess,
          let data = value as? Data else { throw Failure.storage }
    return try Key(rawRepresentation: data)
}

do {
    let args = Array(CommandLine.arguments.dropFirst())
    #if TRIAL
    if args == ["trial"] { exit(0) }
    #endif
    guard args.count >= 2, ["active", "spare"].contains(args[1]) else { throw Failure.usage }
    let name = args[1]
    let key: Key
    let creating = args == ["create", name]
    #if TRIAL
    guard let file = ProcessInfo.processInfo.environment["TRIAL_KEY"] else { throw Failure.usage }
    let location = URL(filePath: file)
    if creating {
        key = Key()
        try key.rawRepresentation.write(to: location, options: .withoutOverwriting)
    } else {
        key = try Key(rawRepresentation: Data(contentsOf: location))
    }
    #else
    key = try creating ? create(name) : load(name)
    #endif
    if args.count == 3, args[0] == "save", name == "spare" {
        try Spare.save(key, to: URL(filePath: args[2]))
        #if TRIAL
        guard let file = ProcessInfo.processInfo.environment["TRIAL_KEY"] else { throw Failure.usage }
        try FileManager.default.removeItem(atPath: file)
        #else
        guard try load(name).publicKey.rawRepresentation == key.publicKey.rawRepresentation,
              SecItemDelete(query(name) as CFDictionary) == errSecSuccess else { throw Failure.storage }
        #endif
        print("Verified Hypergravity-spare.json and removed the spare from the Keychain.")
    } else if args.count == 2, ["create", "public"].contains(args[0]) {
        print(key.publicKey.rawRepresentation.base64EncodedString())
    } else if (5...6).contains(args.count), name == "active", args[0] == "sign" {
        let publicKeys = try JSONDecoder().decode([String: Data].self, from: Data(contentsOf: URL(filePath: args[2])))
        guard publicKeys[args[1]] == key.publicKey.rawRepresentation else { throw Failure.mismatch }
        let list = try JSONDecoder().decode(UpdateList.self, from: Data(contentsOf: URL(filePath: args[3])))
        var signers = [name: key]
        if args.count == 6 {
            let spare = try Spare.read(URL(filePath: args[5]))
            guard publicKeys["spare"] == spare.publicKey.rawRepresentation else { throw Failure.mismatch }
            signers["spare"] = spare
        }
        try list.signed(by: signers).write(to: URL(filePath: args[4]), options: .withoutOverwriting)
    } else {
        throw Failure.usage
    }
} catch {
    FileHandle.standardError.write(Data("release-key: \(error as? Failure ?? .usage)\n".utf8))
    exit(1)
}
