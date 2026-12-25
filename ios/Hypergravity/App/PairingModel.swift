import Foundation

/// Finds the Mac behind a code, a link or typed addresses. Shared by the screens that pair.
@MainActor
final class PairingModel: ObservableObject {
    enum Phase: Equatable {
        case ready
        case looking
        case problem(String)
    }

    @Published private(set) var phase: Phase = .ready

    @Published var address = ""
    @Published var key = ""
    @Published var awayKey = ""
    @Published var relay = ""
    @Published var room = ""

    private var macName = ""
    /// The Mac the filled-in addresses belong to.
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
        key = config?.token ?? ""
        relay = config?.normalizedWormholeURL ?? ""
        room = config?.wormholeRoomID ?? ""
        awayKey = config?.wormholeKey ?? ""
        filled = config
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
            phase = .problem("Not a Hypergravity pairing code or link. Open Hypergravity on your Mac and choose Pair a phone.")
            return
        }
        fill(from: config)
        connect(with: config, appState: appState)
    }

    /// Uses what stands in the fields.
    func connect(appState: AppState) {
        guard !isLooking else { return }
        func clean(_ text: String) -> String { text.trimmingCharacters(in: .whitespacesAndNewlines) }
        let (address, key, awayKey, relay, room) = (clean(address), clean(key), clean(awayKey), clean(relay), clean(room))

        guard !key.isEmpty else {
            phase = .problem("Enter the key.")
            return
        }
        var lan = ""
        if !address.isEmpty {
            guard let valid = ConnectionConfig.validatedBaseURL(address) else {
                phase = .problem("Invalid address. Use a format like 192.168.1.24:8765.")
                return
            }
            lan = valid
        }
        var away: (relay: String, room: String, key: String)?
        if !awayKey.isEmpty || !relay.isEmpty || !room.isEmpty {
            guard let validRelay = ConnectionConfig.validatedWormholeRelayURL(relay) else {
                phase = .problem("Invalid relay address. It must start with https.")
                return
            }
            guard ConnectionConfig.isValidWormholeRoomID(room) else {
                phase = .problem("Invalid relay room. It has 16 to 64 letters and digits.")
                return
            }
            guard ConnectionConfig.isValidWormholeKey(awayKey) else {
                phase = .problem("Invalid relay key. Copy the full key and try again.")
                return
            }
            away = (validRelay, room, awayKey)
        }
        guard !lan.isEmpty || away != nil else {
            phase = .problem("Enter a Wi-Fi address, or the 3 relay fields.")
            return
        }

        // The identity that is known belongs to the addresses it came with. With another
        // address the Mac behind it is asked for its own.
        let isUnchanged = filled?.normalizedLANURL == lan
            && filled?.normalizedWormholeURL == away?.relay
            && filled?.wormholeRoomID == away?.room
        let config = ConnectionConfig(
            macName: macName.isEmpty ? "Mac" : macName,
            lanURL: lan,
            tailscaleURL: isUnchanged ? filled?.normalizedTailscaleURL : nil,
            wormholeURL: away?.relay,
            wormholeRoomID: away?.room,
            wormholeKey: away?.key,
            token: key,
            activeRoute: lan.isEmpty ? .wormhole : .lan,
            serverID: isUnchanged ? filled?.serverID : nil
        )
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
