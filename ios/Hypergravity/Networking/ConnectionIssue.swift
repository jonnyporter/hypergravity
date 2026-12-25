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

/// Why the Mac cannot be reached, in terms a person can act on.
enum ConnectionIssue: Equatable, Sendable {
    /// The device has no network at all.
    case offline
    /// On cellular with only a LAN address saved, so there is no way to reach the Mac.
    case needsLocalNetwork(macName: String)
    /// A route should exist, but nothing answered.
    case macUnreachable(macName: String, hasRemoteRoute: Bool, hasWormhole: Bool, onLocalNetwork: Bool)
    /// Something answered, but it is not the paired Mac.
    case identityMismatch(macName: String)
    /// The Mac answered and refused the token.
    case unauthorized(macName: String)

    init?(error: Error, network: NetworkSnapshot?, config: ConnectionConfig?) {
        guard let apiError = error as? APIError else { return nil }
        let macName = config?.macName ?? "your Mac"
        switch apiError {
        case .unauthorized:
            self = .unauthorized(macName: macName)
        case .untrustedServer:
            self = .identityMismatch(macName: macName)
        case .networkError:
            let hasTailscale = config?.normalizedTailscaleURL != nil
            let hasWormhole = config?.hasValidWormhole == true
            let hasRemoteRoute = hasTailscale || hasWormhole
            let hasLocalLink = network?.hasLocalLink ?? true
            if network?.isOnline == false {
                self = .offline
            } else if !hasLocalLink && !hasRemoteRoute {
                self = .needsLocalNetwork(macName: macName)
            } else {
                self = .macUnreachable(
                    macName: macName,
                    hasRemoteRoute: hasRemoteRoute,
                    hasWormhole: hasWormhole,
                    onLocalNetwork: hasLocalLink
                )
            }
        case .notConfigured, .invalidURL, .forbidden, .serverError, .decodingError:
            return nil
        }
    }

    var title: String {
        switch self {
        case .offline: return "You’re offline"
        case let .needsLocalNetwork(macName): return "\(macName) is on your local network"
        case let .macUnreachable(macName, _, _, _): return "Can’t reach \(macName)"
        case let .identityMismatch(macName): return "That isn’t \(macName)"
        case .unauthorized: return "Pairing expired"
        }
    }

    var message: String {
        switch self {
        case .offline:
            return "Hypergravity will reconnect when you’re back online."
        case .needsLocalNetwork:
            return "You’re on cellular. Join the same Wi-Fi as your Mac, or re-scan your Mac QR code to enable Wormhole E2EE."
        case let .macUnreachable(_, hasRemoteRoute, hasWormhole, onLocalNetwork):
            if !onLocalNetwork {
                if hasWormhole {
                    return "Check that your Mac is awake and running Hypergravity so its Wormhole E2EE tunnel stays online."
                }
                return "You’re on cellular. Join the same Wi-Fi as your Mac, or scan a Wormhole E2EE QR code from your Mac."
            }
            if hasRemoteRoute {
                return "Check that your Mac is awake and that Hypergravity is running on it."
            }
            return "Check that your Mac is awake, running Hypergravity, and on this Wi-Fi."
        case .identityMismatch:
            return "Another device answered at the saved address, so your token wasn’t sent. If you reinstalled Hypergravity on your Mac, pair again."
        case .unauthorized:
            return "Your Mac no longer accepts this token. Scan its QR code to pair again."
        }
    }

    /// Short form for tight spaces, such as beneath the Mac's name.
    var statusLabel: String {
        switch self {
        case .offline: return "Offline"
        case .needsLocalNetwork: return "Local network only"
        case .macUnreachable: return "Unreachable"
        case .identityMismatch: return "Unverified host"
        case .unauthorized: return "Pairing expired"
        }
    }

    var systemImage: String {
        switch self {
        case .offline: return "wifi.slash"
        case .needsLocalNetwork: return "wifi.router"
        case .macUnreachable: return "desktopcomputer.trianglebadge.exclamationmark"
        case .identityMismatch: return "lock.trianglebadge.exclamationmark"
        case .unauthorized: return "key.slash"
        }
    }

    /// Whether opening the pairing screen could fix this. Otherwise, trying again might.
    var isFixedByPairing: Bool {
        switch self {
        case .needsLocalNetwork, .identityMismatch, .unauthorized: return true
        case .offline, .macUnreachable: return false
        }
    }

    var pairingActionTitle: String {
        if case .needsLocalNetwork = self { return "Scan Wormhole QR" }
        return "Pair Again"
    }
}

extension Error {
    /// True for work this app cancelled itself, which is never worth telling anyone about.
    var isCancellation: Bool {
        if self is CancellationError { return true }
        return (self as? URLError)?.code == .cancelled
    }
}
