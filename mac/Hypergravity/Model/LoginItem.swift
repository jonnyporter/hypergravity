import Observation
import ServiceManagement

/// Whether the Mac opens Hypergravity when it starts. macOS keeps the answer and it can be
/// changed in System Settings too, so it is read again each time it is shown.
@MainActor
@Observable
final class LoginItem {
    enum State: Equatable, Sendable {
        case off, on
        /// Asked for, but macOS wants a yes in System Settings first.
        case needsApproval
    }

    /// The part of macOS that keeps it.
    struct Keeper {
        var read: @MainActor () -> State
        var add: @MainActor () throws -> Void
        var remove: @MainActor () throws -> Void
        var openSettings: @MainActor () -> Void
    }

    private(set) var state: State
    private(set) var problem: String?

    @ObservationIgnored private let keeper: Keeper

    init(keeper: Keeper = .standard) {
        self.keeper = keeper
        state = keeper.read()
    }

    var isOn: Bool { state == .on }

    /// Someone may have come back from System Settings.
    func look() {
        let new = keeper.read()
        if new != state { state = new }
        if new == .on { problem = nil }
    }

    func set(_ on: Bool) {
        problem = nil
        do {
            if on { try keeper.add() } else { try keeper.remove() }
        } catch {
            // Refused, and yet macOS may only wait for a yes.
            if keeper.read() != .needsApproval {
                problem = on
                    ? "macOS did not take it. You can add Hypergravity in System Settings under Login Items."
                    : "macOS did not take it. You can remove Hypergravity in System Settings under Login Items."
            }
        }
        state = keeper.read()
    }

    func openSettings() { keeper.openSettings() }
}

extension LoginItem.Keeper {
    static var standard: Self {
        #if HG_TESTING
        // A test copy never touches what the Mac opens.
        var state = LoginItem.State.off
        return Self(read: { state }, add: { state = .on }, remove: { state = .off }, openSettings: {})
        #else
        let service = SMAppService.mainApp
        return Self(
            read: {
                switch service.status {
                case .enabled: return .on
                case .requiresApproval: return .needsApproval
                default: return .off
                }
            },
            add: { try service.register() },
            remove: { try service.unregister() },
            openSettings: { SMAppService.openSystemSettingsLoginItems() }
        )
        #endif
    }
}
