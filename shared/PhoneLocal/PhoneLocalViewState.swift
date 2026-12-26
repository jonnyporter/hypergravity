import Foundation

/// Pure state and decisions for standalone iPhone conversations, offline/unpaired entry,
/// backend selection, and Copy to Mac banners.
struct PhoneLocalViewState: Equatable, Sendable {
    enum CopyBanner: Equatable, Sendable {
        case hidden
        case ready(count: Int, message: String, buttonTitle: String)
        case copying(count: Int, message: String)
        case olderMac(count: Int, message: String)
        case failed(count: Int, message: String, buttonTitle: String)
    }

    struct BackendChoice: Identifiable, Equatable, Sendable {
        let id: String
        let title: String
        let subtitle: String?
        let limitNote: String?
        let isAvailable: Bool
        let unavailableMessage: String?
        let endpointProtocol: AgentInfo.EndpointProtocol?
        let host: String?
        let modelID: String
        let hasSavedKey: Bool
    }

    var sessions: [PhoneLocalSession]
    var endpoints: [PhoneLocalEndpoint]
    var endpointKeyPresence: [String: Bool]
    var appleAvailability: AppleModelAvailability
    var isPaired: Bool
    var isConnectedToMac: Bool
    var autoCopyEnabled: Bool
    var isCopying: Bool
    var macImportUnsupported: Bool
    var lastCopyError: String?
    var dailyUsageCount: Int

    init(
        sessions: [PhoneLocalSession] = [],
        endpoints: [PhoneLocalEndpoint] = [],
        endpointKeyPresence: [String: Bool] = [:],
        appleAvailability: AppleModelAvailability = .unavailable(reason: .unsupportedOS),
        isPaired: Bool = false,
        isConnectedToMac: Bool = false,
        autoCopyEnabled: Bool = false,
        isCopying: Bool = false,
        macImportUnsupported: Bool = false,
        lastCopyError: String? = nil,
        dailyUsageCount: Int = 0
    ) {
        self.sessions = sessions.sorted { lhs, rhs in
            if lhs.updatedAt != rhs.updatedAt { return lhs.updatedAt > rhs.updatedAt }
            return lhs.createdAt > rhs.createdAt
        }
        self.endpoints = endpoints
        self.endpointKeyPresence = endpointKeyPresence
        self.appleAvailability = appleAvailability
        self.isPaired = isPaired
        self.isConnectedToMac = isConnectedToMac
        self.autoCopyEnabled = autoCopyEnabled
        self.isCopying = isCopying
        self.macImportUnsupported = macImportUnsupported
        self.lastCopyError = lastCopyError
        self.dailyUsageCount = max(0, dailyUsageCount)
    }

    // MARK: - Unpaired and offline entry

    /// Keep the entry outlined on PairScreen and OfflineHome so pairing or retry stays primary.
    var showsStandaloneEntry: Bool {
        !isPaired || !isConnectedToMac
    }

    var standaloneEntryTitle: String {
        Copy.PhoneLocal.entry
    }

    var standaloneEntryIsOutlined: Bool {
        true
    }

    // MARK: - Session list

    var isEmpty: Bool {
        sessions.isEmpty
    }

    var emptyMessage: String {
        Copy.PhoneLocal.empty
    }

    var pendingSessions: [PhoneLocalSession] {
        sessions.filter(\.isPendingCopy)
    }

    var pendingCopyCount: Int {
        pendingSessions.count
    }

    func statusLabel(for session: PhoneLocalSession) -> String {
        if session.deletedOnMac {
            return Copy.PhoneLocal.deletedOnMac
        }
        if session.isPendingCopy {
            return macImportUnsupported
                ? Copy.PhoneLocal.waitingForUpdatedMac
                : Copy.PhoneLocal.pendingSyncStatus
        }
        switch session.syncState {
        case .localOnly:
            return session.messages.isEmpty
                ? Copy.PhoneLocal.localOnlyStatus
                : Copy.PhoneLocal.syncedStatus
        case .pendingSync, .synced:
            return Copy.PhoneLocal.syncedStatus
        }
    }

    // MARK: - Copy to Mac banner

    private var trimmedCopyError: String? {
        guard let lastCopyError else { return nil }
        let trimmed = lastCopyError.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    var copyBanner: CopyBanner {
        let count = pendingCopyCount
        guard count > 0, isPaired, isConnectedToMac else {
            return .hidden
        }
        if isCopying {
            return .copying(count: count, message: Copy.PhoneLocal.copying(count))
        }
        if macImportUnsupported {
            return .olderMac(count: count, message: Copy.PhoneLocal.olderMacCopyError)
        }
        if let error = trimmedCopyError {
            return .failed(
                count: count,
                message: error,
                buttonTitle: Copy.PhoneLocal.copyToMacButton
            )
        }
        return .ready(
            count: count,
            message: Copy.PhoneLocal.copyToMacBanner(count),
            buttonTitle: Copy.PhoneLocal.copyToMacButton
        )
    }

    /// Auto-copy stays off by default and never loops after an error or older-Mac 404.
    var shouldAutoCopy: Bool {
        autoCopyEnabled
            && isPaired
            && isConnectedToMac
            && !isCopying
            && !macImportUnsupported
            && trimmedCopyError == nil
            && pendingCopyCount > 0
    }

    // MARK: - Backends and composer

    var backendChoices: [BackendChoice] {
        var choices: [BackendChoice] = [
            BackendChoice(
                id: PhoneLocalBackendID.appleFoundation,
                title: Copy.PhoneLocal.appleModelName,
                subtitle: nil,
                limitNote: Copy.PhoneLocal.appleModelLimitNote,
                isAvailable: appleAvailability.isAvailable,
                unavailableMessage: appleAvailability.message,
                endpointProtocol: nil,
                host: nil,
                modelID: PhoneLocalBackendID.appleFoundation,
                hasSavedKey: false
            ),
        ]

        for endpoint in endpoints {
            let hasKey = endpointKeyPresence[endpoint.id] == true
            let validURL = PhoneEndpointURL.validate(endpoint.baseURL) != nil
            let available = hasKey && validURL && !endpoint.modelID.isEmpty
            let unavailableMessage: String?
            if !validURL {
                unavailableMessage = Copy.PhoneLocal.addressURLError
            } else if !hasKey {
                unavailableMessage = Copy.PhoneLocal.endpointKeyMissingError
            } else if endpoint.modelID.isEmpty {
                unavailableMessage = Copy.PhoneLocal.endpointUnavailable
            } else {
                unavailableMessage = nil
            }
            choices.append(
                BackendChoice(
                    id: endpoint.id,
                    title: endpoint.name,
                    subtitle: hasKey ? Copy.PhoneLocal.keySaved : Copy.PhoneLocal.keyMissing,
                    limitNote: nil,
                    isAvailable: available,
                    unavailableMessage: unavailableMessage,
                    endpointProtocol: endpoint.endpointProtocol,
                    host: endpoint.host,
                    modelID: endpoint.modelID,
                    hasSavedKey: hasKey
                )
            )
        }

        return choices
    }

    func canSend(draft: String, selectedBackendID: String, isGenerating: Bool) -> Bool {
        guard !isGenerating,
              !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              let choice = backendChoices.first(where: { $0.id == selectedBackendID }) else {
            return false
        }
        return choice.isAvailable
    }

    // MARK: - Settings metadata

    var dailyUsageLabel: String {
        Copy.PhoneLocal.dailyUsage(dailyUsageCount)
    }

    var autoCopyTitle: String {
        Copy.PhoneLocal.autoCopySwitch
    }
}
