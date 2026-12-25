import Foundation
import Security
import StoreKit

struct TipTierDescriptor: Identifiable, Sendable {
    let id: String
    let title: String
    let subtitle: String
    let fallbackPrice: String
    let systemImage: String
    let isPopular: Bool
}

@MainActor
final class TipJarManager: ObservableObject {
    static let productIDs: [String] = [
        "net.oovra.hypergravity.tip.1",
        "net.oovra.hypergravity.tip.3",
        "net.oovra.hypergravity.tip.5",
        "net.oovra.hypergravity.tip.10"
    ]

    static let tiers: [TipTierDescriptor] = [
        TipTierDescriptor(
            id: "net.oovra.hypergravity.tip.1",
            title: "Photon Tip",
            subtitle: "Keep the local black hole spinning",
            fallbackPrice: "$1.00",
            systemImage: "sparkle",
            isPopular: false
        ),
        TipTierDescriptor(
            id: "net.oovra.hypergravity.tip.3",
            title: "Orbital Coffee",
            subtitle: "Fuel late-night local AI hacking",
            fallbackPrice: "$3.00",
            systemImage: "cup.and.saucer.fill",
            isPopular: false
        ),
        TipTierDescriptor(
            id: "net.oovra.hypergravity.tip.5",
            title: "Accretion Boost",
            subtitle: "Help cover the free Wormhole LTE relay",
            fallbackPrice: "$5.00",
            systemImage: "hurricane",
            isPopular: true
        ),
        TipTierDescriptor(
            id: "net.oovra.hypergravity.tip.10",
            title: "Supermassive Supporter",
            subtitle: "Massive boost for independent open local AI",
            fallbackPrice: "$10.00",
            systemImage: "sparkles",
            isPopular: false
        )
    ]

    private struct StoredTipRecord: Codable {
        var donated: Bool
        var transactionIDs: [UInt64]
    }

    private static let keychainService = "net.oovra.hypergravity"
    private static let keychainLocalAccount = "tip_jar_donated"
    private static let keychainSyncAccount = "tip_jar_donated_sync"
    private static let donatedDefaultsKey = "net.oovra.hypergravity.tipjar.donated"
    private static let transactionIDsDefaultsKey = "net.oovra.hypergravity.tipjar.transaction_ids"
    private static let kvsDonatedKey = "net.oovra.hypergravity.tipjar.donated"
    private static let kvsTransactionIDsKey = "net.oovra.hypergravity.tipjar.transaction_ids"
    private static let turnsCountDefaultsKey = "net.oovra.hypergravity.tipjar.turns_count"
    private static let lastPromptTurnDefaultsKey = "net.oovra.hypergravity.tipjar.last_prompt_turn"

    @Published private(set) var products: [Product] = []
    @Published private(set) var isLoadingProducts: Bool = false
    @Published private(set) var hasLoadedProducts: Bool = false
    @Published private(set) var purchasingProductID: String?
    @Published private(set) var hasDonated: Bool
    @Published var justDonated: Bool = false
    @Published var shouldPresentTipPrompt: Bool = false
    @Published var statusMessage: String?
    @Published var errorMessage: String?

    @Published private(set) var completedTurnsCount: Int
    @Published private(set) var lastPromptTurnCount: Int

    private var recordedTransactionIDs: Set<UInt64> = []
    private var updatesTask: Task<Void, Never>?
    private var reconciliationTask: Task<Void, Never>?
    private var kvsObserver: NSObjectProtocol?

    init() {
        NSUbiquitousKeyValueStore.default.synchronize()

        let syncRecord = Self.readKeychainRecord(account: Self.keychainSyncAccount, synchronizable: true)
        let localRecord = Self.readKeychainRecord(account: Self.keychainLocalAccount, synchronizable: false)
        let kvsDonated = NSUbiquitousKeyValueStore.default.bool(forKey: Self.kvsDonatedKey)
        let kvsTxIDs = Self.decodeTransactionIDs(
            NSUbiquitousKeyValueStore.default.array(forKey: Self.kvsTransactionIDsKey) as? [String]
        )
        let defaultsDonated = UserDefaults.standard.bool(forKey: Self.donatedDefaultsKey)
        let defaultsTxIDs = Self.decodeTransactionIDs(
            UserDefaults.standard.stringArray(forKey: Self.transactionIDsDefaultsKey)
        )

        var mergedIDs = Set<UInt64>()
        if let syncRecord { mergedIDs.formUnion(syncRecord.transactionIDs) }
        if let localRecord { mergedIDs.formUnion(localRecord.transactionIDs) }
        mergedIDs.formUnion(kvsTxIDs)
        mergedIDs.formUnion(defaultsTxIDs)
        self.recordedTransactionIDs = mergedIDs

        let donated = (syncRecord?.donated == true)
            || (localRecord?.donated == true)
            || kvsDonated
            || defaultsDonated
            || !mergedIDs.isEmpty
        self.hasDonated = donated

        if donated {
            let record = StoredTipRecord(donated: true, transactionIDs: mergedIDs.sorted())
            _ = Self.persistRecord(record)
        }

        self.completedTurnsCount = UserDefaults.standard.integer(forKey: Self.turnsCountDefaultsKey)
        self.lastPromptTurnCount = UserDefaults.standard.integer(forKey: Self.lastPromptTurnDefaultsKey)

        kvsObserver = NotificationCenter.default.addObserver(
            forName: NSUbiquitousKeyValueStore.didChangeExternallyNotification,
            object: NSUbiquitousKeyValueStore.default,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.syncFromCloudStore()
            }
        }

        startTransactionListener()
        reconciliationTask = Task { [weak self] in
            guard let self else { return }
            await self.reconcileUnfinishedTransactions()
            await self.loadProducts()
        }
    }

    deinit {
        updatesTask?.cancel()
        reconciliationTask?.cancel()
        if let kvsObserver {
            NotificationCenter.default.removeObserver(kvsObserver)
        }
    }

    var productsByID: [String: Product] {
        Dictionary(uniqueKeysWithValues: products.map { ($0.id, $0) })
    }

    /// Call only when a chat turn finishes cleanly while the agent is idle.
    func recordCompletedUsageTurn() {
        completedTurnsCount += 1
        UserDefaults.standard.set(completedTurnsCount, forKey: Self.turnsCountDefaultsKey)

        guard !hasDonated else { return }

        if completedTurnsCount == 5 ||
            (completedTurnsCount > 5 && completedTurnsCount - lastPromptTurnCount >= 15) {
            lastPromptTurnCount = completedTurnsCount
            UserDefaults.standard.set(lastPromptTurnCount, forKey: Self.lastPromptTurnDefaultsKey)
            shouldPresentTipPrompt = true
        }
    }

    func dismissPrompt() {
        shouldPresentTipPrompt = false
        justDonated = false
        statusMessage = nil
        errorMessage = nil
    }

    func loadProducts() async {
        guard !isLoadingProducts else { return }
        isLoadingProducts = true
        defer {
            isLoadingProducts = false
            hasLoadedProducts = true
        }

        do {
            let fetched = try await Product.products(for: Self.productIDs)
            products = fetched.sorted { $0.price < $1.price }
        } catch {
            // Leave products empty so the sheet gracefully falls back to preview pricing.
            products = []
        }
    }

    func purchase(_ product: Product) async {
        guard purchasingProductID == nil else { return }
        purchasingProductID = product.id
        errorMessage = nil
        statusMessage = nil
        defer { purchasingProductID = nil }

        do {
            let result = try await product.purchase()
            switch result {
            case let .success(verification):
                switch verification {
                case let .verified(transaction):
                    await handleVerifiedTransaction(transaction, celebrate: true)
                case let .unverified(_, verificationError):
                    errorMessage = "Could not verify purchase: \(verificationError.localizedDescription)"
                }
            case .pending:
                statusMessage = "Purchase is pending approval. Thank you for supporting Hypergravity!"
            case .userCancelled:
                break
            @unknown default:
                break
            }
        } catch {
            errorMessage = "Purchase could not be completed: \(error.localizedDescription)"
        }
    }

    // MARK: - Single Idempotent Transaction Handler

    private func startTransactionListener() {
        updatesTask?.cancel()
        updatesTask = Task { [weak self] in
            for await result in Transaction.updates {
                guard !Task.isCancelled else { break }
                if case let .verified(transaction) = result,
                   Self.productIDs.contains(transaction.productID) {
                    await self?.handleVerifiedTransaction(transaction, celebrate: true)
                }
            }
        }
    }

    private func reconcileUnfinishedTransactions() async {
        for await result in Transaction.unfinished {
            guard !Task.isCancelled else { break }
            if case let .verified(transaction) = result,
               Self.productIDs.contains(transaction.productID) {
                await handleVerifiedTransaction(transaction, celebrate: false)
            }
        }
    }

    private func handleVerifiedTransaction(_ transaction: Transaction, celebrate: Bool) async {
        // Never mark refunded/revoked transactions as donations or trigger celebration.
        if transaction.revocationDate != nil {
            await transaction.finish()
            return
        }

        let alreadyRecorded = recordedTransactionIDs.contains(transaction.id)
        var updatedIDs = recordedTransactionIDs
        updatedIDs.insert(transaction.id)
        let record = StoredTipRecord(donated: true, transactionIDs: updatedIDs.sorted())

        // Persist durably BEFORE finishing the StoreKit transaction so crashes never lose supporter status.
        guard Self.persistRecord(record) else {
            errorMessage = "Could not save your supporter status securely. Please try again in a moment."
            return
        }

        recordedTransactionIDs = updatedIDs
        hasDonated = true
        shouldPresentTipPrompt = false
        errorMessage = nil
        statusMessage = nil
        if celebrate && !alreadyRecorded {
            justDonated = true
        }

        await transaction.finish()
    }

    private func syncFromCloudStore() {
        let kvs = NSUbiquitousKeyValueStore.default
        let kvsDonated = kvs.bool(forKey: Self.kvsDonatedKey)
        let kvsIDs = Self.decodeTransactionIDs(kvs.array(forKey: Self.kvsTransactionIDsKey) as? [String])
        if kvsDonated || !kvsIDs.isEmpty {
            recordedTransactionIDs.formUnion(kvsIDs)
            hasDonated = true
            shouldPresentTipPrompt = false
            let record = StoredTipRecord(donated: true, transactionIDs: recordedTransactionIDs.sorted())
            _ = Self.persistRecord(record)
        }
    }

    // MARK: - Durable Persistence (Keychain + iCloud KVS + UserDefaults)

    private static func decodeTransactionIDs(_ raw: [String]?) -> [UInt64] {
        guard let raw else { return [] }
        return raw.compactMap { UInt64($0) }
    }

    @discardableResult
    private static func persistRecord(_ record: StoredTipRecord) -> Bool {
        let syncStatus = writeKeychainRecord(record, account: keychainSyncAccount, synchronizable: true)
        let localStatus = writeKeychainRecord(record, account: keychainLocalAccount, synchronizable: false)
        let keychainSaved = (syncStatus == errSecSuccess) || (localStatus == errSecSuccess)

        let idStrings = record.transactionIDs.map(String.init)
        let kvs = NSUbiquitousKeyValueStore.default
        kvs.set(record.donated, forKey: kvsDonatedKey)
        kvs.set(idStrings, forKey: kvsTransactionIDsKey)
        kvs.synchronize()

        UserDefaults.standard.set(record.donated, forKey: donatedDefaultsKey)
        UserDefaults.standard.set(idStrings, forKey: transactionIDsDefaultsKey)

        return keychainSaved
    }

    private static func readKeychainRecord(account: String, synchronizable: Bool) -> StoredTipRecord? {
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: keychainService,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]
        if synchronizable {
            query[kSecAttrSynchronizable as String] = kCFBooleanTrue
        }
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess, let data = result as? Data else {
            return nil
        }
        if let decoded = try? JSONDecoder().decode(StoredTipRecord.self, from: data) {
            return decoded
        }
        // Backward compatibility with earlier "1" string format.
        if let value = String(data: data, encoding: .utf8), value == "1" {
            return StoredTipRecord(donated: true, transactionIDs: [])
        }
        return nil
    }

    private static func writeKeychainRecord(
        _ record: StoredTipRecord,
        account: String,
        synchronizable: Bool
    ) -> OSStatus {
        guard let data = try? JSONEncoder().encode(record) else {
            return errSecParam
        }
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: keychainService,
            kSecAttrAccount as String: account
        ]
        if synchronizable {
            query[kSecAttrSynchronizable as String] = kCFBooleanTrue
        }
        let updateAttributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlock
        ]
        let updateStatus = SecItemUpdate(query as CFDictionary, updateAttributes as CFDictionary)
        if updateStatus == errSecSuccess {
            return errSecSuccess
        }
        guard updateStatus == errSecItemNotFound else {
            return updateStatus
        }

        var addAttributes = query
        addAttributes[kSecValueData as String] = data
        addAttributes[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock
        return SecItemAdd(addAttributes as CFDictionary, nil)
    }
}
