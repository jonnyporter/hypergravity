import Foundation

/// View-free form validation for adding or editing a standalone HTTPS endpoint on iPhone.
struct PhoneEndpointDraft: Equatable, Sendable, CustomStringConvertible, CustomDebugStringConvertible {
    enum ValidationError: LocalizedError, Equatable, Sendable {
        case emptyName
        case invalidURL
        case emptyModel
        case missingKey

        var errorDescription: String? {
            switch self {
            case .emptyName: return PhoneLocalStoreError.invalidEndpointName.errorDescription
            case .invalidURL: return Copy.PhoneLocal.addressURLError
            case .emptyModel: return PhoneLocalStoreError.invalidModelID.errorDescription
            case .missingKey: return Copy.PhoneLocal.endpointEmptyKeyError
            }
        }
    }

    struct Validated: Equatable, Sendable {
        let endpoint: PhoneLocalEndpoint
        let newKey: String?
    }

    var id: String?
    var name: String
    var endpointProtocol: AgentInfo.EndpointProtocol
    var baseURL: String
    var modelID: String
    var apiKey: String
    var hasExistingKey: Bool

    init(
        id: String? = nil,
        name: String = "",
        endpointProtocol: AgentInfo.EndpointProtocol = .openai,
        baseURL: String = "",
        modelID: String = "",
        apiKey: String = "",
        hasExistingKey: Bool = false
    ) {
        self.id = id
        self.name = name
        self.endpointProtocol = endpointProtocol
        self.baseURL = baseURL
        self.modelID = modelID
        self.apiKey = apiKey
        self.hasExistingKey = hasExistingKey
    }

    init(endpoint: PhoneLocalEndpoint, hasExistingKey: Bool) {
        self.init(
            id: endpoint.id,
            name: endpoint.name,
            endpointProtocol: endpoint.endpointProtocol,
            baseURL: endpoint.baseURL,
            modelID: endpoint.modelID,
            apiKey: "",
            hasExistingKey: hasExistingKey
        )
    }

    var isEditing: Bool { id != nil }

    var description: String {
        "PhoneEndpointDraft(name: \(name), protocol: \(endpointProtocol.rawValue), modelID: \(modelID), hasExistingKey: \(hasExistingKey), apiKey: \(apiKey.isEmpty ? "empty" : "[redacted]"))"
    }

    var debugDescription: String { description }

    func validate(newID: @autoclosure () -> String = PhoneLocalBackendID.endpointPrefix + UUID().uuidString) -> Result<Validated, ValidationError> {
        let cleanName = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanName.isEmpty else {
            return .failure(.emptyName)
        }
        guard let normalizedURL = PhoneEndpointURL.validate(baseURL) else {
            return .failure(.invalidURL)
        }
        guard let cleanModelID = PhoneLocalBackendID.sanitizedModelID(modelID) else {
            return .failure(.emptyModel)
        }
        let trimmedKey = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        let keyToSave: String?
        if trimmedKey.isEmpty {
            if isEditing && hasExistingKey {
                keyToSave = nil
            } else {
                return .failure(.missingKey)
            }
        } else {
            keyToSave = trimmedKey
        }
        let resolvedID = id ?? newID()
        let endpoint = PhoneLocalEndpoint(
            id: resolvedID,
            name: cleanName,
            endpointProtocol: endpointProtocol,
            baseURL: normalizedURL,
            modelID: cleanModelID
        )
        return .success(Validated(endpoint: endpoint, newKey: keyToSave))
    }
}

/// View-free orchestration for copying standalone iPhone sessions to the Mac helper.
enum PhoneLocalCopyCoordinator {
    enum CopyOutcome: Equatable, Sendable {
        case nothingPending
        case copied(addedSessions: Int, updatedSessions: Int, deletedTombstones: Int, partialError: String?)
        case unsupported
        case failed(String)
        case cancelled
    }

    static func isImportUnsupported(_ error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        return apiError.statusCode == 404 || apiError.statusCode == 405
    }

    static func defaultBackendID(
        appleAvailability: AppleModelAvailability,
        endpoints: [PhoneLocalEndpoint],
        keyPresence: [String: Bool]
    ) -> String {
        if appleAvailability.isAvailable {
            return PhoneLocalBackendID.appleFoundation
        }
        if let firstReady = endpoints.first(where: {
            keyPresence[$0.id] == true
                && PhoneEndpointURL.validate($0.baseURL) != nil
                && !$0.modelID.isEmpty
        }) {
            return firstReady.id
        }
        return PhoneLocalBackendID.appleFoundation
    }

    /// Sends unsynced messages once, guarding against missing `a8-2` routes (404/405),
    /// unacknowledged results (to prevent auto-copy loops), and mid-flight pairing changes.
    static func copyPending(
        from store: PhoneLocalStore,
        isPaired: Bool,
        isConnectedToMac: Bool,
        macImportUnsupported: Bool,
        isStillCurrent: @Sendable () async -> Bool = { true },
        send: @Sendable (PhoneImportRequest) async throws -> PhoneImportResponse
    ) async -> CopyOutcome {
        guard isPaired, isConnectedToMac, !macImportUnsupported else {
            return .nothingPending
        }
        let batch: PhoneImportBatch?
        do {
            batch = try await store.buildImportBatch()
        } catch {
            return .failed(error.localizedDescription)
        }
        guard let batch else {
            return .nothingPending
        }

        let response: PhoneImportResponse
        do {
            response = try await send(batch.request)
        } catch is CancellationError {
            return .cancelled
        } catch {
            if error.isCancellation || Task.isCancelled {
                return .cancelled
            }
            if isImportUnsupported(error) {
                return .unsupported
            }
            return .failed(Copy.PhoneLocal.copyFailedNote)
        }

        guard !Task.isCancelled, await isStillCurrent() else {
            return .cancelled
        }

        do {
            try await store.applyImportResponse(response, sentMessageIDs: batch.sentMessageIDs)
        } catch {
            return .failed(error.localizedDescription)
        }

        var added = 0
        var updated = 0
        var deleted = 0
        var acknowledged: Set<String> = []
        for item in response.imported {
            guard batch.sentMessageIDs[item.clientSessionID] != nil else { continue }
            switch item.status {
            case .created:
                added += 1
                acknowledged.insert(item.clientSessionID)
            case .updated:
                updated += 1
                acknowledged.insert(item.clientSessionID)
            case .existing:
                acknowledged.insert(item.clientSessionID)
            case .deleted:
                deleted += 1
                acknowledged.insert(item.clientSessionID)
            case .unknown:
                continue
            }
        }
        let sentIDs = Set(batch.sentMessageIDs.keys)
        let partialError = sentIDs.subtracting(acknowledged).isEmpty ? nil : Copy.PhoneLocal.copyFailedNote
        return .copied(
            addedSessions: added,
            updatedSessions: updated,
            deletedTombstones: deleted,
            partialError: partialError
        )
    }
}
