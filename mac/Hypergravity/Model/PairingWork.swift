import Foundation
import Observation

/// What the pairing window shows: a code that is there at once and does not run out while the window
/// is open, and the device that came in with it.
///
/// The window itself is the question whether a device may come in. It says what the device may do,
/// nothing happens until somebody uses the code, and the code is worth nothing once the window is
/// closed. So it answers the helper's question about full access, and no second sheet opens on top.
@MainActor @Observable
final class PairingWork {
    /// One attempt to let a device in. Another choice begins another one.
    struct Round: Hashable, Sendable {
        var kind: DeviceKind
        var rights: DeviceRights
        var number = 0
    }

    private(set) var round: Round
    private(set) var link: String?
    private(set) var problem: String?
    private(set) var arrived: PairedPhone?
    /// A link was taken along and may be opened on the device after this window has closed.
    private(set) var isElsewhere = false

    /// The devices that were here before this round.
    @ObservationIgnored private var known: Set<String>?

    var kind: DeviceKind { round.kind }
    var rights: DeviceRights { round.rights }

    init(kind: DeviceKind = .phone) {
        round = Round(kind: kind, rights: Self.usualRights(of: kind))
    }

    /// One's own phone may do everything. Another computer begins with looking, as in the helper.
    static func usualRights(of kind: DeviceKind) -> DeviceRights { kind == .phone ? .all : .look }

    func pair(_ kind: DeviceKind) { begin(kind, Self.usualRights(of: kind)) }

    func allow(_ rights: DeviceRights) {
        guard rights != round.rights else { return }
        begin(round.kind, rights)
    }

    func pairAnother() { begin(round.kind, round.rights) }

    func tookLink() { isElsewhere = true }

    private func begin(_ kind: DeviceKind, _ rights: DeviceRights) {
        link = nil
        problem = nil
        arrived = nil
        known = nil
        isElsewhere = false
        round = Round(kind: kind, rights: rights, number: round.number + 1)
    }

    /// Runs while the window waits for a device: a new code well before the time of this one is over.
    /// The one before it stays good, since somebody may be scanning it right now.
    func keepFresh(_ app: AppModel) async {
        guard app.isConnected, let client = app.client, arrived == nil else { return }
        let round = round
        await app.lookForPhones()
        guard !Task.isCancelled, round == self.round else { return }
        resume(with: app.phones)
        guard arrived == nil else { return }
        // A code of the round before may allow something else.
        if round.number > 0 { await app.forgetPairingCodes() }
        while !Task.isCancelled, round == self.round, arrived == nil {
            var pause = 3
            do {
                let code = try await client.makeShownPairingCode(kind: round.kind, rights: round.rights)
                guard !Task.isCancelled, round == self.round, arrived == nil else { return }
                // An older helper says neither. Its codes are for phones, with all rights.
                if code.kind ?? .phone == round.kind, code.rights ?? .all == round.rights {
                    link = code.link
                    problem = nil
                    pause = max(3, code.seconds / 2)
                } else {
                    await app.forgetPairingCodes()
                    link = nil
                    problem = Copy.Places.olderHelper
                }
            } catch {
                guard !Task.isCancelled, round == self.round else { return }
                link = nil
                problem = error.localizedDescription
            }
            try? await Task.sleep(for: .seconds(pause))
        }
    }

    /// A phone may have used the displayed code while the window was covered.
    func resume(with devices: [PairedPhone]) {
        if known == nil { known = Set(devices.map(\.id)) }
        else { look(at: devices) }
    }

    /// Somebody came in who was not here before. The code has done its work.
    func look(at devices: [PairedPhone]) {
        guard arrived == nil, let known, let device = devices.first(where: { !known.contains($0.id) }) else { return }
        arrived = device
        link = nil
        problem = nil
    }

    /// While the helper is away its codes are gone too.
    func lost() {
        guard arrived == nil else { return }
        link = nil
        known = nil
    }
}

#if HG_TESTING
extension PairingWork {
    static func example(_ kind: DeviceKind, arrived: PairedPhone? = nil) -> PairingWork {
        let work = PairingWork(kind: kind)
        work.arrived = arrived
        if arrived == nil { work.link = "https://example.invalid/demo" }
        return work
    }
}
#endif
