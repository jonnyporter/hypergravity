import Foundation
import Network

// MARK: - Network Snapshot

/// The parts of an `NWPath` that decide whether, and how, the Mac could be reachable.
struct NetworkSnapshot: Equatable, Sendable {
    let isOnline: Bool
    /// Wi-Fi or Ethernet: the only links that can reach a LAN address directly.
    let hasLocalLink: Bool
    /// Changes when the device moves between networks, including from one Wi-Fi to another.
    private let fingerprint: String

    init(_ path: NWPath) {
        isOnline = path.status == .satisfied
        hasLocalLink = path.usesInterfaceType(.wifi) || path.usesInterfaceType(.wiredEthernet)
        // Interfaces come in order of preference. Only the one in use matters: a cellular radio
        // waking up in the background is not a change of network.
        let primary = path.availableInterfaces.prefix(1).map(\.name)
        let gateways = path.gateways.map { "\($0)" }.sorted()
        fingerprint = (primary + gateways).joined(separator: "|")
    }
}

// MARK: - Connection Issue

/// Why the paired computer cannot be reached, in terms a person can act on.
enum ConnectionIssue: Equatable, Sendable {
    /// The device has no network at all.
    case offline
    /// On cellular with only a LAN address saved, so there is no way to reach the computer.
    case needsLocalNetwork(macName: String, hostOS: String? = nil)
    /// A route should exist, but nothing answered.
    case macUnreachable(macName: String, hasRemoteRoute: Bool, hasWormhole: Bool, onLocalNetwork: Bool, hostOS: String? = nil)
    /// Something answered, but it is not the paired computer.
    case identityMismatch(macName: String, hostOS: String? = nil)
    /// The computer answered and does not know this phone.
    case unauthorized(macName: String)
    /// Nothing answered at home, and the relay says why it does not work there.
    case relay(RelayProblem, macName: String, hostOS: String? = nil)

    init?(error: Error, network: NetworkSnapshot?, config: ConnectionConfig?) {
        guard let apiError = error as? APIError else { return nil }
        let macName = config?.macName ?? ""
        let hostOS = config?.hostOS
        switch apiError {
        case .unauthorized:
            self = .unauthorized(macName: macName)
        case .untrustedServer:
            self = .identityMismatch(macName: macName, hostOS: hostOS)
        case .relay(.replyTooLarge):
            return nil  // The computer is there. Only this one answer did not fit.
        case let .relay(problem):
            self = .relay(problem, macName: macName, hostOS: hostOS)
        case .networkError:
            let hasTailscale = config?.normalizedTailscaleURL != nil
            let hasWormhole = config?.hasValidWormhole == true
            let hasRemoteRoute = hasTailscale || hasWormhole
            let hasLocalLink = network?.hasLocalLink ?? true
            if network?.isOnline == false {
                self = .offline
            } else if !hasLocalLink && !hasRemoteRoute {
                self = .needsLocalNetwork(macName: macName, hostOS: hostOS)
            } else {
                self = .macUnreachable(
                    macName: macName,
                    hasRemoteRoute: hasRemoteRoute,
                    hasWormhole: hasWormhole,
                    onLocalNetwork: hasLocalLink,
                    hostOS: hostOS
                )
            }
        case .notConfigured, .invalidURL, .forbidden, .serverError, .sourceFileMissing, .refused, .decodingError:
            return nil
        }
    }

    var title: String {
        switch self {
        case .offline: return Copy.ConnectionNotice.connectionThisDeviceIsOffline
        case let .needsLocalNetwork(macName, hostOS): return Copy.ConnectionNotice.connectionCanTReachYourFromHere(MacWords.kind(macName, os: hostOS))
        case let .macUnreachable(macName, _, _, _, hostOS), let .relay(_, macName, hostOS): return Copy.ConnectionNotice.connectionCanTReachYourRemote(MacWords.kind(macName, os: hostOS))
        case let .identityMismatch(macName, hostOS): return Copy.ConnectionNotice.connectionCanTVerifyYour(MacWords.kind(macName, os: hostOS))
        case .unauthorized: return Copy.ConnectionNotice.connectionPairingNoLongerValid
        }
    }

    var message: String {
        switch self {
        case .offline:
            return Copy.ConnectionNotice.connectionReconnectsAutomaticallyWhenANetworkIs
        case .needsLocalNetwork:
            return Copy.ConnectionNotice.connectionThisPairingOnlyWorksOnThe
        case let .macUnreachable(_, hasRemoteRoute, _, onLocalNetwork, _):
            let why = !onLocalNetwork || hasRemoteRoute
                ? Copy.ConnectionNotice.connectionYourMacMayBeAsleepOr
                : Copy.ConnectionNotice.connectionYourMacMayBeAsleepOrRemote
            return why + Self.opensByItself
        case let .relay(problem, _, _):
            let words = APIError.relay(problem).localizedDescription
            return problem == .macNotThere
                ? words + Copy.ConnectionNotice.connectionRelaySleep + Self.opensByItself
                : words
        case .identityMismatch:
            return Copy.ConnectionNotice.connectionAnotherComputerAnsweredAtTheSaved
        case .unauthorized:
            return Copy.ConnectionNotice.connectionYourMacNoLongerAcceptsThis
        }
    }

    /// Nobody listens on the Mac while Hypergravity is closed, so the phone can't start it. Nor does it
    /// know whether the switch is on already.
    private static var opensByItself: String {
        Copy.ConnectionNotice.connectionIfItDoesnTOpenAfter(MacWords.opensAtStart)
    }

    /// Whether opening the pairing screen could fix this. Otherwise, trying again might.
    var isFixedByPairing: Bool {
        switch self {
        case .needsLocalNetwork, .identityMismatch, .unauthorized, .relay(.keyRefused, _, _): return true
        case .offline, .macUnreachable, .relay: return false
        }
    }

    var pairingActionTitle: String {
        if case .needsLocalNetwork = self { return Copy.ConnectionNotice.connectionScanCode }
        return Copy.ConnectionNotice.connectionPairAgain
    }
}

extension Error {
    /// True for work this app cancelled itself, which is never worth telling anyone about.
    var isCancellation: Bool {
        if self is CancellationError { return true }
        return (self as? URLError)?.code == .cancelled
    }
}
