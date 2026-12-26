import Foundation
import Security

// The app calls these instead of the ones of the system, since they are nearer. So the Keychain of whoever
// runs the tests is never touched.

nonisolated(unsafe) private(set) var keychain: [String: Data] = [:]

private func place(_ query: CFDictionary) -> String {
    let query = query as! [String: Any]
    return "\(query[kSecAttrService as String]!) \(query[kSecAttrAccount as String]!)"
}

func SecItemCopyMatching(_ query: CFDictionary, _ result: UnsafeMutablePointer<AnyObject?>?) -> OSStatus {
    guard let data = keychain[place(query)] else { return errSecItemNotFound }
    result?.pointee = data as AnyObject
    return errSecSuccess
}

func SecItemAdd(_ item: CFDictionary, _ result: UnsafeMutablePointer<AnyObject?>?) -> OSStatus {
    keychain[place(item)] = ((item as! [String: Any])[kSecValueData as String] as! Data)
    return errSecSuccess
}

func SecItemUpdate(_ query: CFDictionary, _ changes: CFDictionary) -> OSStatus {
    guard keychain[place(query)] != nil else { return errSecItemNotFound }
    keychain[place(query)] = ((changes as! [String: Any])[kSecValueData as String] as! Data)
    return errSecSuccess
}

@discardableResult
func SecItemDelete(_ query: CFDictionary) -> OSStatus {
    keychain.removeValue(forKey: place(query)) == nil ? errSecItemNotFound : errSecSuccess
}

// The contract runner has no person at the phone to authorize a hook.
@MainActor
enum FaceCheck {
    static func confirmHook() async throws -> Bool { false }
}
