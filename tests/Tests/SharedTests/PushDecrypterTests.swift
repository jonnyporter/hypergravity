import Foundation
import Security
import Testing
import UserNotifications
@testable import Shared

private final class FakeKeychainClient: PushKeychainClient, @unchecked Sendable {
    struct ItemKey: Hashable {
        let service: String?
        let account: String?
        let accessGroup: String?
    }

    struct Entry {
        var data: Data
        var attributes: [String: Any]
    }

    var entries: [ItemKey: Entry] = [:]
    var defaultAccessGroupForAdd: String?
    var lastQuery: [String: Any]?
    var lastAttributes: [String: Any]?
    var updateStatuses: [OSStatus] = []
    var addStatuses: [OSStatus] = []
    var copyStatuses: [OSStatus] = []
    var deleteStatuses: [OSStatus] = []
    var updateCount = 0
    var addCount = 0
    var copyCount = 0
    var deleteCount = 0

    private func key(for dict: [String: Any]) -> ItemKey {
        ItemKey(
            service: dict[kSecAttrService as String] as? String,
            account: dict[kSecAttrAccount as String] as? String,
            accessGroup: dict[kSecAttrAccessGroup as String] as? String
        )
    }

    func copyMatching(_ query: [String: Any]) -> (status: OSStatus, result: AnyObject?) {
        copyCount += 1
        lastQuery = query
        if !copyStatuses.isEmpty {
            let forced = copyStatuses.removeFirst()
            if forced != errSecSuccess { return (forced, nil) }
        }
        guard let entry = entries[key(for: query)] else {
            return (errSecItemNotFound, nil)
        }
        if query[kSecReturnAttributes as String] as? Bool == true {
            return (errSecSuccess, entry.attributes as NSDictionary)
        }
        return (errSecSuccess, entry.data as NSData)
    }

    func add(_ attributes: [String: Any]) -> (status: OSStatus, result: AnyObject?) {
        addCount += 1
        lastAttributes = attributes
        if !addStatuses.isEmpty {
            let forced = addStatuses.removeFirst()
            if forced != errSecSuccess { return (forced, nil) }
        }
        let itemKey = key(for: attributes)
        guard entries[itemKey] == nil else {
            return (errSecDuplicateItem, nil)
        }
        var storedAttributes = attributes
        if storedAttributes[kSecAttrAccessGroup as String] == nil, let defaultAccessGroupForAdd {
            storedAttributes[kSecAttrAccessGroup as String] = defaultAccessGroupForAdd
        }
        let data = (attributes[kSecValueData as String] as? Data) ?? Data()
        entries[itemKey] = Entry(data: data, attributes: storedAttributes)
        if attributes[kSecReturnAttributes as String] as? Bool == true {
            return (errSecSuccess, storedAttributes as NSDictionary)
        }
        return (errSecSuccess, nil)
    }

    func update(_ query: [String: Any], attributes: [String: Any]) -> OSStatus {
        updateCount += 1
        lastQuery = query
        lastAttributes = attributes
        if !updateStatuses.isEmpty {
            let forced = updateStatuses.removeFirst()
            if forced != errSecSuccess { return forced }
        }
        let itemKey = key(for: query)
        guard var entry = entries[itemKey] else {
            return errSecItemNotFound
        }
        if let data = attributes[kSecValueData as String] as? Data {
            entry.data = data
        }
        for (name, value) in attributes {
            entry.attributes[name] = value
        }
        entries[itemKey] = entry
        return errSecSuccess
    }

    func delete(_ query: [String: Any]) -> OSStatus {
        deleteCount += 1
        lastQuery = query
        if !deleteStatuses.isEmpty {
            let forced = deleteStatuses.removeFirst()
            if forced != errSecSuccess { return forced }
        }
        let itemKey = key(for: query)
        guard entries.removeValue(forKey: itemKey) != nil else {
            return errSecItemNotFound
        }
        return errSecSuccess
    }
}

private struct FakePushKeyReader: PushKeyReading {
    let keys: PhoneKeys?
    func load() -> PhoneKeys? { keys }
}

private final class FakeDeliveredCenter: DeliveredNotificationCenter {
    var delivered: [DeliveredNotificationRecord]
    var fetchCount = 0
    var removedIdentifierBatches: [[String]] = []

    init(delivered: [DeliveredNotificationRecord] = []) {
        self.delivered = delivered
    }

    func fetchDeliveredRecords(completion: @escaping ([DeliveredNotificationRecord]) -> Void) {
        fetchCount += 1
        completion(delivered)
    }

    func removeDeliveredNotifications(withIdentifiers identifiers: [String]) {
        removedIdentifierBatches.append(identifiers)
        let removed = Set(identifiers)
        delivered.removeAll { removed.contains($0.requestIdentifier) }
    }
}

private struct DecrypterPushVector: Decodable {
    let macPubHex: String
    let phonePrivHex: String
    let secretHex: String
    let box: String

    enum CodingKeys: String, CodingKey {
        case macPubHex = "mac_pub_hex"
        case phonePrivHex = "phone_priv_hex"
        case secretHex = "secret_hex"
        case box
    }
}

private func hexData(_ hex: String) -> Data {
    var data = Data()
    data.reserveCapacity(hex.count / 2)
    var index = hex.startIndex
    while index < hex.endIndex {
        let next = hex.index(index, offsetBy: 2)
        data.append(UInt8(hex[index..<next], radix: 16)!)
        index = next
    }
    return data
}

private func makePair() throws -> (macPriv: Noise.PrivateKey, phoneKeys: PhoneKeys) {
    let macPriv = Noise.PrivateKey()
    let phonePriv = Noise.PrivateKey()
    let secret = Data(0..<32)
    let phoneKeys = try #require(PhoneKeys(
        mac: macPriv.publicKey.rawRepresentation,
        secret: secret,
        own: phonePriv.rawRepresentation
    ))
    return (macPriv, phoneKeys)
}

struct PushKeyStoreTests {
    @Test func savesLoadsUpdatesAndClearsInSharedAccessGroup() throws {
        let (_, keys) = try makePair()
        let (_, updatedKeys) = try makePair()
        let client = FakeKeychainClient()
        let group = "ABC1234567.net.oovra.hypergravity.shared"

        let store = KeychainPushKeyStore(
            requireAccessGroup: true,
            resolveAccessGroup: { group },
            client: client
        )

        try store.save(keys)
        #expect(client.updateCount == 1)
        #expect(client.addCount == 1)
        #expect(client.lastAttributes?[kSecAttrService as String] as? String == PushKeyStore.service)
        #expect(client.lastAttributes?[kSecAttrAccount as String] as? String == PushKeyStore.account)
        #expect(client.lastAttributes?[kSecAttrAccessGroup as String] as? String == group)
        #expect(client.lastAttributes?[kSecAttrAccessible as String] as? String == (PushKeyStore.accessible as String))
        #expect(store.load() == keys)
        #expect(client.lastQuery?[kSecAttrAccessGroup as String] as? String == group)

        let otherGroup = KeychainPushKeyStore(
            accessGroup: "ABC1234567.other.group",
            requireAccessGroup: true,
            client: client
        )
        let otherService = KeychainPushKeyStore(
            service: "net.oovra.other",
            accessGroup: group,
            requireAccessGroup: true,
            client: client
        )
        let otherAccount = KeychainPushKeyStore(
            account: "other_account",
            accessGroup: group,
            requireAccessGroup: true,
            client: client
        )
        #expect(otherGroup.load() == nil)
        #expect(otherService.load() == nil)
        #expect(otherAccount.load() == nil)

        try store.save(updatedKeys)
        #expect(client.updateCount == 2)
        #expect(client.addCount == 1)
        #expect(client.lastQuery?[kSecAttrAccessGroup as String] as? String == group)
        #expect(store.load() == updatedKeys)

        try store.clear()
        #expect(client.deleteCount == 1)
        #expect(client.lastQuery?[kSecAttrAccessGroup as String] as? String == group)
        #expect(store.load() == nil)

        // Clearing an already absent item is a no-op.
        try store.clear()
        #expect(client.deleteCount == 2)
    }

    @Test func handlesDuplicateAddRaceMissingAccessGroupAndErrors() throws {
        let (_, keys) = try makePair()
        let (_, competingKeys) = try makePair()
        let group = "ABC1234567.net.oovra.hypergravity.shared"

        let raceClient = FakeKeychainClient()
        let itemKey = FakeKeychainClient.ItemKey(
            service: PushKeyStore.service,
            account: PushKeyStore.account,
            accessGroup: group
        )
        // Simulate a concurrent writer inserting the item between update and add.
        raceClient.entries[itemKey] = .init(data: Data(competingKeys.token.utf8), attributes: [:])
        raceClient.updateStatuses = [errSecItemNotFound]

        let raceStore = KeychainPushKeyStore(
            accessGroup: group,
            requireAccessGroup: true,
            client: raceClient
        )
        try raceStore.save(keys)
        #expect(raceClient.updateCount == 2)
        #expect(raceClient.addCount == 1)
        #expect(raceStore.load() == keys)

        let unentitledClient = FakeKeychainClient()
        let missingGroupStore = KeychainPushKeyStore(
            requireAccessGroup: true,
            resolveAccessGroup: { nil },
            client: unentitledClient
        )
        #expect(throws: PushKeyStoreError.missingAccessGroup) {
            try missingGroupStore.save(keys)
        }
        #expect(missingGroupStore.load() == nil)
        #expect(throws: PushKeyStoreError.missingAccessGroup) {
            try missingGroupStore.clear()
        }
        #expect(unentitledClient.updateCount == 0)
        #expect(unentitledClient.addCount == 0)
        #expect(unentitledClient.copyCount == 0)
        #expect(unentitledClient.deleteCount == 0)

        let failingClient = FakeKeychainClient()
        failingClient.updateStatuses = [errSecInteractionNotAllowed]
        let failingStore = KeychainPushKeyStore(
            accessGroup: group,
            requireAccessGroup: true,
            client: failingClient
        )
        #expect(throws: PushKeyStoreError.keychainFailure(errSecInteractionNotAllowed)) {
            try failingStore.save(keys)
        }

        let clearFailClient = FakeKeychainClient()
        let clearFailStore = KeychainPushKeyStore(
            accessGroup: group,
            requireAccessGroup: true,
            client: clearFailClient
        )
        try clearFailStore.save(keys)
        clearFailClient.deleteStatuses = [errSecInteractionNotAllowed]
        #expect(throws: PushKeyStoreError.keychainFailure(errSecInteractionNotAllowed)) {
            try clearFailStore.clear()
        }
        #expect(clearFailStore.load() == keys)

        let corruptClient = FakeKeychainClient()
        corruptClient.entries[itemKey] = .init(data: Data("not-a-v3-token".utf8), attributes: [:])
        let corruptStore = KeychainPushKeyStore(
            accessGroup: group,
            requireAccessGroup: true,
            client: corruptClient
        )
        #expect(corruptStore.load() == nil)
    }

    @Test func resolvesSharedAccessGroupWithAndWithoutTeamPrefix() {
        #expect(
            PushKeyStore.resolveAccessGroup(from: "TEAM123456.net.oovra.hypergravity")
                == "TEAM123456.net.oovra.hypergravity.shared"
        )
        #expect(
            PushKeyStore.resolveAccessGroup(from: "TEAM123456.net.oovra.hypergravity.shared")
                == "TEAM123456.net.oovra.hypergravity.shared"
        )
        #expect(
            PushKeyStore.resolveAccessGroup(from: "net.oovra.hypergravity")
                == "net.oovra.hypergravity.shared"
        )
        #expect(
            PushKeyStore.resolveAccessGroup(from: "net.oovra.hypergravity.shared")
                == "net.oovra.hypergravity.shared"
        )
        #expect(PushKeyStore.resolveAccessGroup(from: "other.bundle") == nil)
        #expect(PushKeyStore.resolveAccessGroup(from: "TEAM123456.other.bundle") == nil)
        #expect(PushKeyStore.resolveAccessGroup(from: "A.B.net.oovra.hypergravity") == nil)
        #expect(PushKeyStore.resolveAccessGroup(from: "foo.net.oovra.hypergravity.extra") == nil)
        #expect(PushKeyStore.resolveAccessGroup(from: ".net.oovra.hypergravity") == nil)
        #expect(PushKeyStore.resolveAccessGroup(from: ".net.oovra.hypergravity.shared") == nil)
        #expect(PushKeyStore.resolveAccessGroup(from: "no-dot") == nil)
        #expect(PushKeyStore.resolveAccessGroup(from: ".missing-prefix") == nil)
        #expect(PushKeyStore.resolveAccessGroup(from: "") == nil)
    }

    @Test func lookupDefaultAccessGroupCachesAndHandlesRaceAndMissingAttributes() {
        let seedKey = FakeKeychainClient.ItemKey(
            service: PushKeyStore.seedService,
            account: PushKeyStore.seedAccount,
            accessGroup: nil
        )

        // Adds seed item on miss and caches the resolved group.
        let addClient = FakeKeychainClient()
        addClient.defaultAccessGroupForAdd = "TEAM123456.net.oovra.hypergravity"
        let addCache = PushAccessGroupCache()
        #expect(
            PushKeyStore.lookupDefaultAccessGroup(client: addClient, cache: addCache)
                == "TEAM123456.net.oovra.hypergravity.shared"
        )
        #expect(addClient.copyCount == 1)
        #expect(addClient.addCount == 1)
        #expect(addClient.lastAttributes?[kSecAttrService as String] as? String == PushKeyStore.seedService)
        #expect(addClient.lastAttributes?[kSecAttrAccount as String] as? String == PushKeyStore.seedAccount)
        #expect(addClient.lastAttributes?[kSecAttrAccessible as String] as? String == (PushKeyStore.accessible as String))
        #expect(
            PushKeyStore.lookupDefaultAccessGroup(client: addClient, cache: addCache)
                == "TEAM123456.net.oovra.hypergravity.shared"
        )
        #expect(addClient.copyCount == 1)
        #expect(addClient.addCount == 1)

        // Retries copyMatching when add hits errSecDuplicateItem.
        let raceClient = FakeKeychainClient()
        raceClient.entries[seedKey] = .init(
            data: Data(),
            attributes: [kSecAttrAccessGroup as String: "net.oovra.hypergravity"]
        )
        raceClient.copyStatuses = [errSecItemNotFound, errSecSuccess]
        let raceCache = PushAccessGroupCache()
        #expect(
            PushKeyStore.lookupDefaultAccessGroup(client: raceClient, cache: raceCache)
                == "net.oovra.hypergravity.shared"
        )
        #expect(raceClient.copyCount == 2)
        #expect(raceClient.addCount == 1)

        // Missing or unrelated attribute returns nil without poisoning the cache.
        let missingAttrClient = FakeKeychainClient()
        missingAttrClient.entries[seedKey] = .init(data: Data(), attributes: [:])
        let missingAttrCache = PushAccessGroupCache()
        #expect(PushKeyStore.lookupDefaultAccessGroup(client: missingAttrClient, cache: missingAttrCache) == nil)
        missingAttrClient.entries[seedKey] = .init(
            data: Data(),
            attributes: [kSecAttrAccessGroup as String: "TEAM999999.net.oovra.hypergravity.shared"]
        )
        #expect(
            PushKeyStore.lookupDefaultAccessGroup(client: missingAttrClient, cache: missingAttrCache)
                == "TEAM999999.net.oovra.hypergravity.shared"
        )

        // Read error returns nil without caching nil.
        let errorClient = FakeKeychainClient()
        errorClient.copyStatuses = [errSecInteractionNotAllowed]
        let errorCache = PushAccessGroupCache()
        #expect(PushKeyStore.lookupDefaultAccessGroup(client: errorClient, cache: errorCache) == nil)
    }
}

struct NotificationDecrypterTests {
    @Test func decryptsSafeApprovalAndTagsEventIDAndFields() throws {
        let (macPriv, phoneKeys) = try makePair()
        let phonePub = try Noise.PrivateKey(rawRepresentation: phoneKeys.own).publicKey.rawRepresentation
        let payload = PushPayload(
            kind: .alert,
            eventID: "approval:7f3a1c",
            sessionID: "550e8400-e29b-41d4-a716-446655440000",
            title: "Run tests",
            project: "harbor-api",
            body: "Waiting to run `pytest`",
            why: "approval",
            asksID: "7f3a1c",
            atStake: false,
            fitsBanner: true,
            mayAlways: true,
            badge: 3,
            quiet: false,
            dismissIDs: [" approval:old ", "", "approval:old", "approval:7f3a1c", "approval:prev"],
            state: "needs_you"
        )
        let box = try PushBox.seal(payload, macPrivateKey: macPriv.rawRepresentation, phonePublicKey: phonePub, secret: phoneKeys.secret)

        let result = NotificationDecrypter.decrypt(userInfo: ["box": box], keyStore: FakePushKeyReader(keys: phoneKeys))
        #expect(result.didDecrypt)
        #expect(result.title == "Run tests")
        #expect(result.subtitle == "harbor-api")
        #expect(result.body == "Waiting to run `pytest`")
        #expect(result.category == .commandSafeAlways)
        #expect(result.hasSound)
        #expect(result.badge == 3)
        #expect(result.threadIdentifier == "550e8400-e29b-41d4-a716-446655440000")
        #expect(result.eventID == "approval:7f3a1c")
        #expect(result.dismissIDs == ["approval:old", "approval:prev"])

        let missingResult = NotificationDecrypter.decrypt(userInfo: ["box": box], keyStore: FakePushKeyReader(keys: nil))
        #expect(!missingResult.didDecrypt)

        let content = UNMutableNotificationContent()
        content.userInfo = ["box": box]
        NotificationDecrypter.apply(result, to: content)

        #expect(content.title == "Run tests")
        #expect(content.subtitle == "harbor-api")
        #expect(content.body == "Waiting to run `pytest`")
        #expect(content.categoryIdentifier == NotificationCategory.commandSafeAlways.rawValue)
        #expect(content.sound == .default)
        #expect(content.badge == NSNumber(value: 3))
        #expect(content.threadIdentifier == "550e8400-e29b-41d4-a716-446655440000")
        #expect(content.userInfo[NotificationDecrypter.boxKey] == nil)
        #expect(content.userInfo[NotificationDecrypter.eventIDKey] as? String == "approval:7f3a1c")
        #expect(content.userInfo[NotificationDecrypter.sessionIDKey] as? String == "550e8400-e29b-41d4-a716-446655440000")
        #expect(content.userInfo[NotificationDecrypter.asksIDKey] as? String == "7f3a1c")
        #expect(content.userInfo[NotificationDecrypter.whyKey] as? String == "approval")
        #expect(content.userInfo[NotificationDecrypter.stateKey] as? String == "needs_you")
        #expect(content.userInfo[NotificationDecrypter.atStakeKey] as? Bool == false)
        #expect(content.userInfo[NotificationDecrypter.fitsBannerKey] as? Bool == true)
    }

    @Test func decryptsSharedVectorAndSilencesReadyOrZeroBadge() throws {
        let url = try #require(Bundle.module.url(forResource: "push_vector", withExtension: "json"))
        let vector = try JSONDecoder().decode(DecrypterPushVector.self, from: Data(contentsOf: url))
        let keys = try #require(PhoneKeys(
            mac: hexData(vector.macPubHex),
            secret: hexData(vector.secretHex),
            own: hexData(vector.phonePrivHex)
        ))

        let vectorResult = NotificationDecrypter.decrypt(userInfo: ["box": vector.box], keys: keys)
        #expect(vectorResult.didDecrypt)
        #expect(vectorResult.title == "Fix router clash")
        #expect(vectorResult.subtitle == "harbor-api")
        #expect(vectorResult.category == .commandReview)
        #expect(vectorResult.badge == 2)
        #expect(vectorResult.eventID == "approval:7f3a1c")
        #expect(vectorResult.dismissIDs == ["approval:6a1b2c"])
        #expect(vectorResult.atStake == true)
        #expect(vectorResult.fitsBanner == false)

        let (macPriv, phoneKeys) = try makePair()
        let phonePub = try Noise.PrivateKey(rawRepresentation: phoneKeys.own).publicKey.rawRepresentation
        let ready = PushPayload(
            kind: .alert,
            eventID: "work:s1:checked:1",
            sessionID: "s1",
            title: "Tests finished",
            body: "34 passed",
            why: "checked",
            badge: 0,
            state: "ready"
        )
        let box = try PushBox.seal(ready, macPrivateKey: macPriv.rawRepresentation, phonePublicKey: phonePub, secret: phoneKeys.secret)
        let readyResult = NotificationDecrypter.decrypt(userInfo: ["box": box], keys: phoneKeys)

        let content = UNMutableNotificationContent()
        content.sound = .default
        NotificationDecrypter.apply(readyResult, to: content)
        #expect(content.sound == nil)
        #expect(content.badge == NSNumber(value: 0))
        #expect(content.categoryIdentifier == NotificationCategory.plain.rawValue)
        #expect(content.userInfo[NotificationDecrypter.eventIDKey] as? String == "work:s1:checked:1")

        let noBadge = PushPayload(
            kind: .alert,
            eventID: "work:s1:checked:2",
            sessionID: "s1",
            title: "Tests finished",
            body: "34 passed",
            why: "checked",
            badge: nil,
            state: "ready"
        )
        let noBadgeBox = try PushBox.seal(noBadge, macPrivateKey: macPriv.rawRepresentation, phonePublicKey: phonePub, secret: phoneKeys.secret)
        let noBadgeResult = NotificationDecrypter.decrypt(userInfo: ["box": noBadgeBox], keys: phoneKeys)
        let spoofedBadgeContent = UNMutableNotificationContent()
        spoofedBadgeContent.badge = NSNumber(value: 9)
        NotificationDecrypter.apply(noBadgeResult, to: spoofedBadgeContent)
        #expect(spoofedBadgeContent.badge == nil)
    }

    @Test func unknownKeyMissingBoxAndTamperedPayloadUseFallbackAndStripSpoofedFields() throws {
        let (macPriv, rightKeys) = try makePair()
        let (_, wrongKeys) = try makePair()
        let phonePub = try Noise.PrivateKey(rawRepresentation: rightKeys.own).publicKey.rawRepresentation
        let payload = PushPayload(
            kind: .alert,
            eventID: "approval:1",
            sessionID: "s1",
            title: "Clean dist",
            body: "Deletes dist",
            why: "approval",
            asksID: "1",
            atStake: true,
            fitsBanner: true,
            badge: 1
        )
        let box = try PushBox.seal(payload, macPrivateKey: macPriv.rawRepresentation, phonePublicKey: phonePub, secret: rightKeys.secret)

        var raw = try #require(Base64URL.decodeNoPad(box))
        raw[1 + Noise.keySize] ^= 0x01
        let tamperedBox = Base64URL.encodeNoPad(raw)

        for (badInfo, keysToUse): ([AnyHashable: Any], PhoneKeys?) in [
            (["box": box], wrongKeys),
            (["box": tamperedBox], rightKeys),
            (["box": "not-valid-base64!"], rightKeys),
            (["box": ""], rightKeys),
            ([:], rightKeys),
            (["box": box], nil),
        ] {
            let result = NotificationDecrypter.decrypt(userInfo: badInfo, keys: keysToUse)
            #expect(!result.didDecrypt)
            #expect(result.title == NotificationCopy.appName)
            #expect(result.subtitle == nil)
            #expect(result.body == NotificationCopy.fallbackBody)
            #expect(result.category == .plain)
            #expect(!result.hasSound)
            #expect(result.badge == nil)
            #expect(result.eventID == nil)
            #expect(result.dismissIDs.isEmpty)
        }

        let content = UNMutableNotificationContent()
        content.title = "Spoofed"
        content.subtitle = "Spoofed"
        content.body = "Spoofed"
        content.categoryIdentifier = NotificationCategory.commandSafe.rawValue
        content.sound = .default
        content.badge = NSNumber(value: 9)
        content.threadIdentifier = "spoofed-thread"
        content.userInfo = [
            "box": box,
            "event_id": "spoofed-event",
            "session_id": "spoofed-session",
            "asks_id": "spoofed-asks",
            "why": "approval",
            "state": "needs_you",
            "at_stake": false,
            "fits_banner": true,
        ]
        NotificationDecrypter.applyFallback(to: content)

        #expect(content.title == NotificationCopy.appName)
        #expect(content.subtitle == "")
        #expect(content.body == NotificationCopy.fallbackBody)
        #expect(content.categoryIdentifier == NotificationCategory.plain.rawValue)
        #expect(content.sound == nil)
        #expect(content.threadIdentifier == "")
        #expect(content.badge == nil)
        #expect(content.userInfo["box"] == nil)
        #expect(content.userInfo["event_id"] == nil)
        #expect(content.userInfo["session_id"] == nil)
        #expect(content.userInfo["asks_id"] == nil)
        #expect(content.userInfo["why"] == nil)
        #expect(content.userInfo["state"] == nil)
        #expect(content.userInfo["at_stake"] == nil)
        #expect(content.userInfo["fits_banner"] == nil)
    }

    @Test func clearPayloadPreservesDismissIDsAndBadgeWithoutEventTag() throws {
        let (macPriv, phoneKeys) = try makePair()
        let phonePub = try Noise.PrivateKey(rawRepresentation: phoneKeys.own).publicKey.rawRepresentation
        let clear = PushPayload(
            kind: .clear,
            eventID: "clear:1",
            badge: 0,
            dismissIDs: ["approval:old-1", "approval:old-2"]
        )
        let box = try PushBox.seal(clear, macPrivateKey: macPriv.rawRepresentation, phonePublicKey: phonePub, secret: phoneKeys.secret)

        let result = NotificationDecrypter.decrypt(userInfo: ["box": box], keys: phoneKeys)
        #expect(result.didDecrypt)
        #expect(result.eventID == nil)
        #expect(result.badge == 0)
        #expect(result.category == .plain)
        #expect(!result.hasSound)
        #expect(result.dismissIDs == ["approval:old-1", "approval:old-2"])

        let content = UNMutableNotificationContent()
        content.userInfo = ["box": box, "event_id": "stale"]
        NotificationDecrypter.apply(result, to: content)
        #expect(content.userInfo["event_id"] == nil)
        #expect(content.badge == NSNumber(value: 0))
    }

    @Test func dismissIDsMatchRandomSystemRequestIdentifiers() {
        let delivered = [
            DeliveredNotificationRecord(requestIdentifier: "SYS-9F42-AAAA", userInfo: ["event_id": "approval:6a1b2c"]),
            DeliveredNotificationRecord(requestIdentifier: "SYS-1B03-BBBB", userInfo: ["event_id": "approval:keep"]),
            DeliveredNotificationRecord(requestIdentifier: "SYS-7C88-CCCC", userInfo: ["event_id": "question:q9"]),
            DeliveredNotificationRecord(requestIdentifier: "SYS-4D11-DDDD", userInfo: [:]),
            DeliveredNotificationRecord(requestIdentifier: "SYS-5E22-EEEE", userInfo: ["event_id": 42]),
            DeliveredNotificationRecord(requestIdentifier: "SYS-9F42-AAAA", userInfo: ["event_id": "approval:6a1b2c"]),
        ]

        let matched = NotificationDecrypter.identifiersToRemove(
            matching: ["approval:6a1b2c", " question:q9 ", "", "approval:missing"],
            in: delivered
        )
        #expect(matched == ["SYS-9F42-AAAA", "SYS-7C88-CCCC"])

        let center = FakeDeliveredCenter(delivered: delivered)
        var finished = false
        NotificationDecrypter.sweepDelivered(matching: ["approval:6a1b2c", "question:q9"], in: center) {
            finished = true
        }
        #expect(finished)
        #expect(center.fetchCount == 1)
        #expect(center.removedIdentifierBatches == [["SYS-9F42-AAAA", "SYS-7C88-CCCC"]])
        #expect(center.delivered.map(\.requestIdentifier) == ["SYS-1B03-BBBB", "SYS-4D11-DDDD", "SYS-5E22-EEEE"])

        var emptyFinished = false
        NotificationDecrypter.sweepDelivered(matching: ["", "   "], in: center) {
            emptyFinished = true
        }
        #expect(emptyFinished)
        #expect(center.fetchCount == 1)
        #expect(center.removedIdentifierBatches.count == 1)

        var unmatchedFinished = false
        NotificationDecrypter.sweepDelivered(matching: ["approval:nope"], in: center) {
            unmatchedFinished = true
        }
        #expect(unmatchedFinished)
        #expect(center.fetchCount == 2)
        #expect(center.removedIdentifierBatches.count == 1)
    }

    @Test func multiComputerPushKeyStoreDecryptsInactiveComputerAndTagsServerID() throws {
        let (macPrivA, keysA) = try makePair()
        let (_, keysB) = try makePair()
        let client = FakeKeychainClient()
        let store = KeychainPushKeyStore(
            accessGroup: "TEAM123456.net.oovra.hypergravity.shared",
            requireAccessGroup: true,
            client: client
        )

        try store.saveAll(
            [
                PushKeyEntry(computerKey: "server:pc-a", serverID: "pc-a", token: keysA.token),
                PushKeyEntry(computerKey: "server:pc-b", serverID: "pc-b", token: keysB.token),
            ],
            activeToken: keysB.token
        )
        #expect(store.load() == keysB)
        #expect(store.loadAll().count == 2)

        let phonePubA = try Noise.PrivateKey(rawRepresentation: keysA.own).publicKey.rawRepresentation
        let payload = PushPayload(
            kind: .alert,
            eventID: "ans:pc-a",
            sessionID: "sess-a",
            title: "Build finished",
            body: "All tests passed on PC A",
            why: "checked",
            badge: 1,
            state: "ready"
        )
        let box = try PushBox.seal(
            payload,
            macPrivateKey: macPrivA.rawRepresentation,
            phonePublicKey: phonePubA,
            secret: keysA.secret
        )
        let result = NotificationDecrypter.decrypt(userInfo: ["box": box], keyStore: store)
        #expect(result.didDecrypt)
        #expect(result.serverID == "pc-a")
        #expect(result.computerKey == "server:pc-a")

        let content = UNMutableNotificationContent()
        content.userInfo = ["box": box]
        NotificationDecrypter.apply(result, to: content)
        #expect(content.userInfo[NotificationDecrypter.serverIDKey] as? String == "pc-a")
        #expect(content.userInfo[NotificationDecrypter.computerKeyKey] as? String == "server:pc-a")
    }

    @Test func memoryShareDoesNotChargeDiscreteGPUModelToSystemRAM() throws {
        let statusJSON = """
        {
          "server_id": "pc-1",
          "hostname": "workstation",
          "os": "windows",
          "arch": "x86_64",
          "lan_url": "http://192.0.2.50:8765",
          "wormhole_connected": false,
          "lm_studio_online": true,
          "loaded_models": ["qwen-32b"],
          "default_workspace": "C:\\\\src",
          "memory_total_gb": 64,
          "memory_used_gb": 16,
          "memory_available_gb": 48,
          "swap_used_gb": 0,
          "hardware": {
            "os": "windows",
            "os_name": "Windows 11",
            "arch": "x86_64",
            "cpu": "AMD Ryzen 9 7950X",
            "memory_unified": false,
            "memory_total_gb": 64,
            "memory_used_gb": 16,
            "memory_available_gb": 48,
            "gpu_name": "2x NVIDIA GeForce RTX 4090",
            "gpu_vendor": "nvidia",
            "gpu_backend": "cuda",
            "gpu_count": 2,
            "gpu_memory_total_gb": 48,
            "gpu_memory_used_gb": 24,
            "gpu_memory_available_gb": 24,
            "gpus": []
          }
        }
        """
        let status = try JSONDecoder().decode(ServerStatus.self, from: Data(statusJSON.utf8))
        let modelJSON = """
        {
          "id": "qwen-32b",
          "display_name": "Qwen 32B",
          "loaded": true,
          "size_bytes": 21474836480,
          "max_context_length": 32768
        }
        """
        let model = try JSONDecoder().decode(ModelInfo.self, from: Data(modelJSON.utf8))
        let share = MemoryShare(status: status, models: [model])
        #expect(share != nil)
        #expect(share?.model == 0)
        #expect(share?.apps == 16)
        #expect(share?.free == 48)
        #expect(share?.isModelKnown == true)
        #expect(HardwareWords.shortGPUName("2x NVIDIA GeForce RTX 4090") == "2x RTX 4090")
        #expect(HardwareWords.shortGPUName("NVIDIA GeForce RTX 4070 + AMD Radeon 780M") == "RTX 4070 + 780M")
        #expect(HomeLine.isAtHome("fd12:3456:789a::1") == true)
        #expect(HomeLine.isAtHome("fe80::1") == true)
        #expect(HomeLine.isAtHome("workstation") == true)
        #expect(HomeLine.isAtHome("my-pc.lan") == true)
        #expect(HomeLine.isAtHome("example.com") == false)
    }
}
