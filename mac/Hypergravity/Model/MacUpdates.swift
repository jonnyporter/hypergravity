import AppKit
import Observation
import OSLog
import UpdateDelivery
import UpdateKit

struct UpdateActivity: Decodable {
    let busy: Bool
    let pid: pid_t
    let build: String?
}

@MainActor @Observable
final class MacUpdates {
    static let shared = MacUpdates()
    private let log = Logger(subsystem: "net.oovra.hypergravity", category: "updates")

    private(set) var browser: BrowserUpdates?
    private(set) var phase = UpdatePhase.manual
    private(set) var saved = UpdateState()
    private(set) var ready: UpdateRelease?
    private(set) var running: UpdateVersion?
    private(set) var acceptedQuit = false
    private var job: Task<Void, Never>?
    @ObservationIgnored private var timer: Task<Void, Never>?
    @ObservationIgnored private var requests: UpdateRequests?
    @ObservationIgnored private var wake: NSObjectProtocol?
    @ObservationIgnored private var lastAttempt: Date?
    @ObservationIgnored private var readingRequest = false
    @ObservationIgnored private var pendingRequest = false
    @ObservationIgnored private var session: UpdateSession?
    @ObservationIgnored private var copy: InstalledCopy?
    private(set) var moveWarning: String?
    @ObservationIgnored private weak var app: AppModel?

    var working: Bool { job != nil }
    var previous: PreviousApp? {
        guard let old = saved.previous, old.until > Date() else { return nil }
        return old
    }

    static func due(_ state: UpdateState, at now: Date) -> Bool {
        state.automatic && now >= nextCheck(state)
    }

    static func nextCheck(_ state: UpdateState) -> Date {
        (state.lastAttempt ?? state.lastCheck ?? .distantPast).addingTimeInterval(86400)
    }

    /// Builds without signing keys take a separate, nonblocking launch path.
    func startBrowserChecks(prefs: UserDefaults = .standard) {
        guard browser == nil, Bundle.main.object(forInfoDictionaryKey: "HGUpdateKeys") == nil,
              Bundle.main.object(forInfoDictionaryKey: "HGUpdateURL") == nil else { return }
        browser = BrowserUpdates(prefs: prefs)
        browser?.start()
    }

    /// Called after AppKit has checked in, before starting the bundled helper.
    func begin(_ app: AppModel, offerMove: Bool) async -> Bool {
        self.app = app
        do {
            let files = app.supervisor.files
            let claimed = try await Task.detached { () throws -> UpdateSession? in
                guard let source = UpdateSource.current() else { return nil }
                let root = source.supportFolder
                guard files.settings.path == root.appending(path: "config.json").path,
                      files.database.path == root.appending(path: "hypergravity.db").path else { throw UpdateFault.access }
                let storage = try UpdateStorage()
                return try UpdateSession(source, storage: storage)
            }.value
            guard let claimed else { return true }
            running = claimed.source.running
            session = claimed
            if claimed.startingUpdate {
                try await proveStartup(claimed, supervisor: app.supervisor)
            } else {
                if offerMove && !claimed.source.installed {
                    do {
                        if let target = try await chooseCopy(claimed, first: true) {
                            try await Task.detached { try claimed.open(target) }.value
                            return false
                        }
                    } catch UpdateFault.exchanging {
                        return false
                    } catch is CancellationError {
                        // Continue from the original.
                    } catch {
                        moveWarning = problem(error)
                    }
                }
                try await Task.detached { try claimed.beforeFirstUse() }.value
            }
            try await read(claimed)
            phase = claimed.source.installed ? (claimed.source.writable ? .idle : .readOnly) : .move
            if phase == .idle { try watch(claimed) }
            return true
        } catch {
            if session?.startingUpdate == true || error as? UpdateFault == .recovering || error as? UpdateFault == .exchanging {
                await app.supervisor.stop()
                return false
            }
            session = nil
            phase = .disabled
            log.error("Updates disabled because the update files are unavailable.")
            return true
        }
    }

    private func proveStartup(_ claimed: UpdateSession, supervisor: HelperSupervisor) async throws {
        supervisor.start(trial: true)
        try await Self.prove(build: claimed.source.running.build) {
            guard let server = supervisor.running, let pid = supervisor.ownedPID,
                  let settings = supervisor.readSettings() else { return nil }
            let client = APIClient(config: settings.connection(port: server.port))
            let status: UpdateActivity = try await client.send(method: "GET", path: "/api/updates/activity", timeout: 5)
            return (pid, status)
        } report: { pid, build in
            try await Task.detached { try claimed.healthy(helper: pid, build: build) }.value
        } committed: {
            try await Task.detached { try claimed.committed() }.value
        }
        await supervisor.commitUpdate()
    }

    static func prove(build: String, until end: SuspendingClock.Instant = .now.advanced(by: .seconds(120)),
                      probe: () async throws -> (pid_t, UpdateActivity)?,
                      report: (pid_t, String) async throws -> Void, committed: () async throws -> Bool) async throws {
        var reported = false
        while SuspendingClock.now < end {
            try Task.checkCancellation()
            if !reported, let (pid, status) = try? await probe() {
                guard status.pid == pid, status.build == build, SuspendingClock.now < end else { throw UpdateFault.startup }
                try await report(pid, build)
                reported = true
            }
            if try await committed() { return }
            try await Task.sleep(for: .milliseconds(200))
        }
        throw UpdateFault.startup
    }

    private func read(_ claimed: UpdateSession, manual: Bool = false) async throws {
        let (state, offer) = try await Task.detached {
            let state = try claimed.storage.state()
            // An expired key or old format in the cache must allow a fresh check.
            let offer = try? claimed.storage.offered(claimed.source, manual: manual)
            // The terminal report can wait when the disk is full.
            if state.notice == "restoreFailed" { try? claimed.report(offer) }
            else { try claimed.report(offer) }
            return (state, offer)
        }.value
        saved = state
        ready = offer
    }

    private func watch(_ claimed: UpdateSession) throws {
        requests = try UpdateRequests(claimed.storage) { [weak self] in
            Task { @MainActor in self?.readRequest() }
        }
        wake = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification, object: nil, queue: .main
        ) { [weak self] _ in
            Task { @MainActor in self?.schedule() }
        }
        readRequest()
        schedule()
    }

    private func readRequest() {
        guard let session, requests != nil, !acceptedQuit else { return }
        guard !readingRequest, !working else { pendingRequest = true; return }
        readingRequest = true
        pendingRequest = false
        Task {
            let request = try? await Task.detached { try session.terminalRequest() }.value
            readingRequest = false
            guard requests != nil, !acceptedQuit else { return }
            if let request {
                NSApp.activate()
                Desk.shared.openSettings(.general)
                if request == "check" { check(manual: true) }
                else if request == ready?.build { review() }
            }
            if pendingRequest { readRequest() }
        }
    }

    private func schedule() {
        timer?.cancel()
        guard requests != nil, !working, !acceptedQuit, saved.automatic else { return }
        let next = max(Self.nextCheck(saved), lastAttempt?.addingTimeInterval(86400) ?? .distantPast)
        timer = Task {
            do { try await Task.sleep(for: .seconds(max(0, next.timeIntervalSinceNow))) }
            catch { return }
            if !Task.isCancelled { check(manual: false) }
        }
    }

    func stop() {
        browser?.stop()
        requests = nil
        if let wake { NSWorkspace.shared.notificationCenter.removeObserver(wake) }
        wake = nil
        timer?.cancel()
        job?.cancel()
    }

    func cancel() {
        if phase.stoppable { job?.cancel() }
    }

    private func perform(_ body: @escaping @MainActor (UpdateSession) async throws -> Void) {
        guard let session, !working, !acceptedQuit else { return }
        job = Task {
            defer {
                job = nil
                if pendingRequest { readRequest() }
                schedule()
            }
            do {
                try await body(session)
                if !acceptedQuit && phase != .move { phase = .idle }
            } catch is CancellationError {
                phase = session.source.installed ? .idle : .move
            } catch {
                let message = problem(error)
                if phase == .checking {
                    try? await read(session)
                }
                if !session.source.installed {
                    moveWarning = message
                    phase = .move
                } else {
                    phase = .problem(message)
                }
                log.error("Update stopped. \(message, privacy: .public)")
            }
        }
    }

    private func problem(_ error: Error) -> String {
        switch error {
        case UpdateFault.cost: Copy.Updates.cost
        case UpdateFault.manual, ListError.manual: Copy.Updates.manual
        case UpdateFault.access: Copy.Updates.space
        case UpdateFault.startup: Copy.Updates.help
        case UpdateFault.busy, UpdateFault.bundleBusy: Copy.Updates.busy
        case UpdateFault.interrupted, UpdateFault.network:
            phase == .checking ? Copy.Updates.interrupted : Copy.Updates.resume
        default: Copy.Updates.checkFailed
        }
    }

    private func change(_ edit: @escaping @Sendable (inout UpdateState) -> Void) async throws {
        guard let session else { throw UpdateFault.manual }
        saved = try await Task.detached { try session.storage.change(edit) }.value
    }

    func automatic(_ on: Bool) {
        perform { _ in try await self.change { $0.automatic = on } }
    }

    func check(manual: Bool) {
        if let browser { browser.check(); return }
        guard phase.canReview else { return }
        perform { claimed in
            self.phase = .checking
            self.lastAttempt = Date()
            try await self.change { $0.lastAttempt = Date() }
            let delivery = UpdateDelivery(claimed.source)
            do {
                _ = try await delivery.check(claimed.storage, manual: manual)
            } catch UpdateFault.cost where manual {
                try await self.consentToCost()
                _ = try await delivery.check(claimed.storage, manual: manual, allowCost: true)
            }
            try await self.read(claimed, manual: manual)
            self.phase = .idle
            if manual, let release = self.ready { try await self.ask(claimed, release: release) }
        }
    }

    func review(back: Bool = false) {
        guard phase.canReview, back ? previous != nil : ready != nil else { return }
        let selected = back ? nil : ready
        perform { try await self.ask($0, release: selected) }
    }

    private func activity() async throws -> UpdateActivity {
        guard let app, let pid = app.supervisor.ownedPID, let client = app.client else { throw UpdateFault.startup }
        let value: UpdateActivity = try await client.send(method: "GET", path: "/api/updates/activity", timeout: 5)
        guard value.pid == pid, value.build == running?.build else { throw UpdateFault.startup }
        return UpdateActivity(busy: value.busy || app.usingVoice || !app.busySessions.isEmpty || !app.activeApps.isEmpty,
                              pid: pid, build: value.build)
    }

    static func whenIdle(force: Bool, activity: () async throws -> UpdateActivity,
                         waiting: () async throws -> Void) async throws -> pid_t {
        while true {
            try Task.checkCancellation()
            let status = try await activity()
            try Task.checkCancellation()
            if force || !status.busy { return status.pid }
            try await waiting()
        }
    }

    private func waitForIdle(force: Bool) async throws -> pid_t {
        try await Self.whenIdle(force: force, activity: activity) {
            phase = .waiting
            try await Task.sleep(for: .seconds(2))
        }
    }

    private func ask(_ claimed: UpdateSession, release: UpdateRelease?) async throws {
        let target = release.map { UpdateVersion($0.version, $0.build) } ?? previous?.version
        guard let target else { throw UpdateFault.expired }
        let busy = try await activity().busy
        let prompt = SurePrompt(Copy.Updates.prompt(from: claimed.source.running, to: target, release: release, busy: busy))
        prompt.dismissTitle = Copy.Updates.later
        if release != nil { prompt.alternatives.append(Copy.Updates.skip) }
        if busy { prompt.alternatives.append(Copy.Updates.now) }
        guard try await prompt.ask() != nil else { return }
        if let release, prompt.choice == Copy.Updates.skip {
            try await change { $0.skipped = release.build }
            try await read(claimed)
            return
        }
        let force = prompt.choice == Copy.Updates.now
        if let release {
            do { try await download(release, claimed, allowCost: false) }
            catch UpdateFault.cost {
                try await consentToCost()
                try await download(release, claimed, allowCost: true)
            }
        }
        try Task.checkCancellation()
        phase = .verifying
        let staged = try await Task.detached { try claimed.storage.prepare(release, from: claimed.source) }.value
        let pid = try await waitForIdle(force: force)
        try Task.checkCancellation()
        phase = .restarting
        try await Task.detached { try claimed.handOff(staged, helper: pid) }.value
        quit()
    }

    private func consentToCost() async throws {
        guard try await SurePrompt(Copy.Updates.connection).ask() != nil else { throw UpdateFault.cost }
    }

    private func download(_ release: UpdateRelease, _ claimed: UpdateSession, allowCost: Bool) async throws {
        phase = .downloading(0)
        try await UpdateDelivery(claimed.source).download(release, storage: claimed.storage, allowCost: allowCost) { count in
            let percent = count * 100 / release.size
            Task { @MainActor in
                if case .downloading(let last) = self.phase, percent > last { self.phase = .downloading(percent) }
            }
        }
    }

    private func chooseCopy(_ claimed: UpdateSession, first: Bool) async throws -> InstalledCopy? {
        let asked = try claimed.storage.state().declinedMove
        guard !first || !asked, let plan = claimed.source.applications() else { return nil }
        let offer = try await Task.detached { try plan.offer() }.value
        let accepted = try await FirstInstall.confirm(offer, destination: plan.destination, first: first, asked: asked) {
            try await self.change { $0.declinedMove = true }
        } present: { facts in
            self.moveWarning = offer == .older || offer == .foreign ? facts.title : nil
            let prompt = SurePrompt(facts)
            prompt.isNotice = self.moveWarning != nil
            prompt.beforeFirstWindow = first
            return try await prompt.ask() != nil
        }
        guard accepted else { return nil }
        if !first, app?.supervisor.running != nil { _ = try await waitForIdle(force: false) }
        try Task.checkCancellation()
        phase = .verifying
        return try await FirstInstall.prepare(plan, choice: offer, session: claimed, first: first)
    }

    func install() {
        guard phase == .move else { return }
        perform { claimed in
            guard let target = try await self.chooseCopy(claimed, first: false) else { return }
            self.copy = target
            self.phase = .restarting
            self.quit()
        }
    }

    /// Called after drafts have been flushed and the helper has stopped.
    func openInstalledCopy() async {
        guard let session, let copy else { return }
        do { try await Task.detached { try session.open(copy) }.value }
        catch { log.error("The installed copy could not be opened.") }
    }

    func news() {
        perform { _ in
            if let running = self.running {
                let facts = self.saved.installed.map(Copy.Updates.notes) ?? []
                _ = try await Copy.Updates.newsPrompt(running.version, notes: facts).ask()
            }
            try await self.change { $0.notice = nil }
        }
    }

    private func quit() {
        acceptedQuit = true
        NSApp.terminate(nil)
    }
}
