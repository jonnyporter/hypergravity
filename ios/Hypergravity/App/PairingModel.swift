import Foundation

/// Finds the Mac behind a code or a link, or at another address. Shared by the screens that pair.
@MainActor
final class PairingModel: ObservableObject {
    enum Phase: Equatable {
        case ready
        case looking
        case problem(String)
    }

    @Published private(set) var phase: Phase = .ready

    @Published var address = ""
    @Published var relay = ""
    @Published var room = ""

    private var macName = ""
    /// The Mac the filled-in addresses belong to, with the keys for it. Those come from a code and
    /// nobody types them.
    private var filled: ConnectionConfig?
    private var task: Task<Void, Never>?

    var isLooking: Bool { phase == .looking }

    var problem: String? {
        if case let .problem(text) = phase { return text }
        return nil
    }

    /// Shows what the phone is paired with now.
    func fill(from config: ConnectionConfig?) {
        guard !isLooking else { return }
        phase = .ready
        macName = config?.macName ?? ""
        // Plain http is what it assumes anyway.
        let known = config?.normalizedLANURL ?? ""
        address = known.hasPrefix("http://") ? String(known.dropFirst(7)) : known
        relay = config?.normalizedWormholeURL ?? ""
        room = config?.wormholeRoomID ?? ""
        filled = config
    }

    /// Clears any filled addresses, relay fields, and keys (for unpair, computer switch, or adding a new computer).
    func reset() {
        task?.cancel()
        task = nil
        phase = .ready
        macName = ""
        address = ""
        relay = ""
        room = ""
        filled = nil
    }

    func forgetProblem() {
        if problem != nil { phase = .ready }
    }

    /// A scanned code or a pasted link holds everything at once.
    func use(link: String, appState: AppState) {
        guard !isLooking else { return }
        guard !link.isEmpty else {
            phase = .problem(Copy.Pairing.nothingToPaste)
            return
        }
        guard let config = ConnectionConfig.parsePairingURI(link) else {
            phase = .problem(ConnectionConfig.isFromOldMac(link)
                ? Copy.Screen.labelUpdateHypergravityOnYourMacThenScan  // words: draft
                : Copy.Screen.labelNotAHypergravityPairingCodeOrLink)
            return
        }
        fill(from: config)
        connect(with: config, appState: appState)
    }

    /// The same Mac at the address, or through the relay, that stands in the fields.
    func connect(appState: AppState) {
        guard !isLooking else { return }
        func clean(_ text: String) -> String { text.trimmingCharacters(in: .whitespacesAndNewlines) }
        let (address, relay, room) = (clean(address), clean(relay), clean(room))

        guard var config = filled else {
            phase = .problem(Copy.Screen.labelPasteThePairingLinkFromYourMac)  // words: draft
            return
        }
        var lan = ""
        if !address.isEmpty {
            guard let valid = ConnectionConfig.validatedRemoteBaseURL(address) else {
                phase = .problem(Copy.Screen.labelInvalidAddressUseAFormatLike)
                return
            }
            lan = valid
        }
        var validRelay: String?
        if !relay.isEmpty || !room.isEmpty {
            validRelay = ConnectionConfig.validatedWormholeRelayURL(relay)
            guard validRelay != nil else {
                phase = .problem(Copy.Screen.labelInvalidRelayAddressItMustStartWith)
                return
            }
            guard ConnectionConfig.isValidWormholeRoomID(room) else {
                phase = .problem(Copy.Screen.labelInvalidRelayRoomItHasToLetters)
                return
            }
        }
        (config.lanURL, config.wormholeURL, config.wormholeRoomID) = (lan, validRelay, validRelay == nil ? nil : room)
        guard !lan.isEmpty || config.hasValidWormhole else {
            phase = .problem(Copy.Screen.labelEnterAWiFiAddressOrThe)  // words: draft
            return
        }
        config.activeRoute = lan.isEmpty ? .wormhole : .lan
        connect(with: config, appState: appState)
    }

    private func connect(with config: ConnectionConfig, appState: AppState) {
        phase = .looking
        task?.cancel()
        task = Task {
            do {
                try await appState.pair(with: config)
                phase = .ready
            } catch {
                guard !Task.isCancelled else { return }
                phase = appState.pairingMessage(for: error, with: config).map(Phase.problem) ?? .ready
            }
        }
    }

    func stop() {
        task?.cancel()
        task = nil
        if isLooking { phase = .ready }
    }
}
