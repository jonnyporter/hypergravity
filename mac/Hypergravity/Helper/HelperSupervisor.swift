import Foundation
import Observation

/// Keeps exactly one helper running for as long as the app runs.
///
/// A helper that is already there, for example one started in Terminal, is used and left alone.
/// Otherwise the app starts its own, starts it again when it crashes, and stops it at the end.
@MainActor
@Observable
final class HelperSupervisor {
    struct Running: Equatable, Sendable {
        enum Owner: Equatable, Sendable {
            case app
            /// Started by someone else: in Terminal, or by another copy of the app.
            case other
        }

        let port: Int
        let serverID: String
        let version: String
        let owner: Owner
    }

    enum State: Equatable, Sendable {
        case starting
        case running(Running)
        /// It ended without being asked to. `count` times in a row without a longer good run.
        case restarting(count: Int)
        /// Another program uses the port that a paired device may know.
        case portTaken(port: Int, free: Int?, devicesFollow: Bool = true)
        case damagedSettings
        case failed(String)
        case stopped
    }

    /// Times in seconds, short in tests.
    struct Timing: Sendable {
        var pauses: [Double] = [1, 2, 4, 8, 16, 30]
        /// After this long a crash counts as the first one again.
        var goodRun: Double = 60
        var startLimit: Double = 40
        var poll: Double = 0.1
        var watch: Double = 3
    }

    @ObservationIgnored var onChange: () -> Void = {}
    private(set) var state: State = .starting {
        didSet { if state != oldValue { onChange() } }
    }
    /// How often a helper went away that was not asked to. What it did then was cut off.
    private(set) var losses = 0
    enum Step { case settings, checking, launching, waiting }
    /// So many ports in a row are tried without asking.
    private static let mostMoves = 5
    private(set) var step: Step = .settings

    #if HG_TESTING
    func showForTesting(_ state: State, step: Step) {
        self.state = state
        self.step = step
    }
    #endif

    var ownedPID: pid_t? { running?.owner == .app ? own?.pid : nil }

    var previewSecret: String? {
        guard running?.owner == .app else { return nil }
        return (own as? HelperProcess)?.appSecret
    }

    var running: Running? {
        if case let .running(running) = state { return running }
        return nil
    }

    let files: HelperFiles
    @ObservationIgnored private let launcher: any HelperLaunching
    @ObservationIgnored private let probe: any PortAsking
    @ObservationIgnored private let timing: Timing
    @ObservationIgnored private var loop: Task<Void, Never>?
    @ObservationIgnored private var preflight: Task<PreflightResult, Never>?
    @ObservationIgnored private var own: (any RunningHelper)?

    private enum PreflightResult: Sendable {
        case damagedSettings
        case running(Running)
        case portTaken(port: Int, settings: SavedSettings?)
        case launched(helper: any RunningHelper, port: Int, trial: Bool, settings: SavedSettings?)
        case failed(String)
        case cancelled
    }

    private nonisolated static func preflightStart(
        files: HelperFiles,
        probe: any PortAsking,
        launcher: any HelperLaunching,
        newPort: Int?,
        trial: Bool
    ) async -> PreflightResult {
        guard !Task.isCancelled else { return .cancelled }
        let settings: SavedSettings?
        do {
            settings = try SavedSettings.read(from: files.settings)
        } catch {
            return .damagedSettings
        }
        guard !Task.isCancelled else { return .cancelled }
        var checkedPorts: [Int: PortAnswer] = [:]
        if let settings, !settings.serverID.isEmpty {
            var ports = [settings.port]
            if let lock = HelperLock.read(from: files.lock), lock.port != settings.port {
                ports.insert(lock.port, at: 0)
            }
            for port in ports {
                let answer = await probe.ask(port: port)
                checkedPorts[port] = answer
                if case let .helper(serverID, version) = answer, serverID == settings.serverID {
                    return .running(Running(port: port, serverID: serverID, version: version, owner: .other))
                }
                if Task.isCancelled { return .cancelled }
            }
        }
        let port = newPort ?? settings?.port ?? SavedSettings.firstPort()
        let portAnswer: PortAnswer
        if let cached = checkedPorts[port] {
            portAnswer = cached
        } else {
            portAnswer = await probe.ask(port: port)
        }
        guard !Task.isCancelled else { return .cancelled }
        guard portAnswer == .nobody else {
            return .portTaken(port: port, settings: settings)
        }
        do {
            let helper = try await launcher.launch(port: port, savePort: newPort != nil, trial: trial)
            if Task.isCancelled {
                await helper.stop()
                return .cancelled
            }
            return .launched(helper: helper, port: port, trial: trial, settings: settings)
        } catch {
            return .failed(error.localizedDescription)
        }
    }
    @ObservationIgnored private var isStopping = false
    @ObservationIgnored private var trial = false

    init(
        files: HelperFiles = .current(),
        launcher: (any HelperLaunching)? = nil,
        probe: any PortAsking = HelperProbe(),
        timing: Timing = Timing()
    ) {
        self.files = files
        self.launcher = launcher ?? BundledHelper.inside(.main, files: files)
        self.probe = probe
        self.timing = timing
    }

    /// Starts, or tries again. A port given here is kept in the settings file.
    func start(newPort: Int? = nil, trial: Bool = false) {
        guard !isStopping, own == nil else { return }
        if trial { self.trial = true }
        loop?.cancel()
        state = .starting
        let files = files
        let probe = probe
        let launcher = launcher
        let startedDuringTrial = self.trial
        // Begin reading settings, probing the port, and launching the helper off the main actor
        // immediately so Python boots in parallel with AppKit and SwiftUI window setup.
        let preflight = Task.detached(priority: .userInitiated) {
            await Self.preflightStart(
                files: files,
                probe: probe,
                launcher: launcher,
                newPort: newPort,
                trial: startedDuringTrial
            )
        }
        self.preflight?.cancel()
        self.preflight = preflight
        loop = Task(priority: .userInitiated) { [weak self] in
            await self?.run(newPort: newPort, initialPreflight: preflight)
        }
    }

    /// Only the updater's durable commit lets this helper accept changes.
    func commitUpdate() async {
        guard trial else { return }
        trial = false
        do { try own?.commitUpdate() }
        catch { await own?.stop() }
    }

    /// Stops the helper the app started. One started by someone else goes on.
    func stop() async {
        isStopping = true
        let pending = preflight
        preflight = nil
        pending?.cancel()
        loop?.cancel()
        if let pending, case let .launched(helper, _, _, _) = await pending.value, helper !== own {
            await helper.stop()
        }
        await own?.stop()
        own = nil
        state = .stopped
    }

    func readSettings() -> SavedSettings? {
        try? SavedSettings.read(from: files.settings)
    }

    // MARK: - The loop

    private func run(newPort: Int?, initialPreflight: Task<PreflightResult, Never>? = nil) async {
        var newPort = newPort
        var crashes = 0
        var moves = 0
        var firstPreflight = initialPreflight

        while !Task.isCancelled, !isStopping {
            let port: Int
            let helper: any RunningHelper
            let startedDuringTrial: Bool
            let currentSettings: SavedSettings?

            if let pending = firstPreflight {
                firstPreflight = nil
                step = .launching
                let result = await pending.value
                if preflight == pending { preflight = nil }
                guard !Task.isCancelled, !isStopping else {
                    if case let .launched(launched, _, _, _) = result { await launched.stop() }
                    return
                }
                switch result {
                case .damagedSettings:
                    state = .damagedSettings
                    return
                case let .running(found):
                    state = .running(found)
                    await watch(found)
                    if !Task.isCancelled {
                        losses += 1
                        state = .starting
                    }
                    continue
                case let .portTaken(takenPort, settings):
                    guard let free = await makeWay(from: takenPort, settings, moves: &moves) else { return }
                    newPort = free
                    continue
                case let .failed(message):
                    state = .failed(message)
                    return
                case .cancelled:
                    return
                case let .launched(launched, launchedPort, launchedTrial, launchedSettings):
                    helper = launched
                    port = launchedPort
                    startedDuringTrial = launchedTrial
                    currentSettings = launchedSettings
                }
            } else {
                step = .settings
                let settings: SavedSettings?
                do {
                    settings = try SavedSettings.read(from: files.settings)
                } catch {
                    state = .damagedSettings
                    return
                }
                currentSettings = settings

                step = .checking
                let (found, checkedPorts) = await findRunning(settings)
                if let found {
                    guard !Task.isCancelled else { return }
                    state = .running(found)
                    await watch(found)
                    if !Task.isCancelled {
                        losses += 1
                        state = .starting
                    }
                    continue
                }

                port = newPort ?? settings?.port ?? SavedSettings.firstPort()
                let portAnswer: PortAnswer
                if let cached = checkedPorts[port] {
                    portAnswer = cached
                } else {
                    portAnswer = await probe.ask(port: port)
                }
                guard portAnswer == .nobody else {
                    guard let free = await makeWay(from: port, settings, moves: &moves) else { return }
                    newPort = free
                    continue
                }
                guard !Task.isCancelled, !isStopping else { return }

                step = .launching
                startedDuringTrial = trial
                do {
                    helper = try await launcher.launch(port: port, savePort: newPort != nil, trial: startedDuringTrial)
                } catch {
                    state = .failed(error.localizedDescription)
                    return
                }
            }
            // The app may have been asked to quit, or to try again, while this one was starting.
            if isStopping || Task.isCancelled {
                await helper.stop()
                return
            }
            own = helper
            step = .waiting
            if startedDuringTrial && !trial {
                do { try helper.commitUpdate() }
                catch { await helper.stop() }
            }

            let startedAt = ContinuousClock.now
            if let running = await waitUntilReady(helper, port: port) {
                (newPort, moves) = (nil, 0)
                if !isStopping { state = .running(running) }
            }
            let code = await helper.waitForExit()
            own = nil
            guard !Task.isCancelled, !isStopping else { return }

            switch code {
            case HelperExit.portInUse:
                guard let free = await makeWay(from: port, currentSettings, moves: &moves) else { return }
                newPort = free
                continue
            case HelperExit.damagedSettings:
                state = .damagedSettings
                return
            default:
                break
            }
            if ContinuousClock.now - startedAt > .seconds(timing.goodRun) { crashes = 0 }
            crashes += 1
            losses += 1
            state = .restarting(count: crashes)
            let pause = timing.pauses[min(crashes, timing.pauses.count) - 1]
            try? await Task.sleep(for: .seconds(pause))
        }
    }

    /// Another program is there. While nothing is paired nobody knows the port, so the next free one is as good and nobody is
    /// asked. Otherwise somebody decides, and until then there is none.
    private func makeWay(from port: Int, _ settings: SavedSettings?, moves: inout Int) async -> Int? {
        let free = await probe.freePort(after: port)
        guard !Task.isCancelled else { return nil }
        if let free, settings?.hasDevices != true, moves < Self.mostMoves {
            moves += 1
            return free
        }
        state = .portTaken(port: port, free: free, devicesFollow: settings?.hasRelay != false)
        return nil
    }

    /// A helper that works on the same settings, wherever it listens.
    private func findRunning(_ settings: SavedSettings?) async -> (Running?, [Int: PortAnswer]) {
        guard let settings, !settings.serverID.isEmpty else { return (nil, [:]) }
        var ports = [settings.port]
        if let lock = HelperLock.read(from: files.lock), lock.port != settings.port { ports.insert(lock.port, at: 0) }
        var answers: [Int: PortAnswer] = [:]
        for port in ports {
            let answer = await probe.ask(port: port)
            answers[port] = answer
            if case let .helper(serverID, version) = answer, serverID == settings.serverID {
                return (Running(port: port, serverID: serverID, version: version, owner: .other), answers)
            }
        }
        return (nil, answers)
    }

    /// Returns when the helper of someone else is gone.
    private func watch(_ running: Running) async {
        var missed = 0
        while !Task.isCancelled, !isStopping, missed < 2 {
            try? await Task.sleep(for: .seconds(timing.watch))
            if case let .helper(serverID, _) = await probe.ask(port: running.port), serverID == running.serverID {
                missed = 0
            } else {
                missed += 1
            }
        }
    }

    /// `nil` when it ended, or did not answer in time and was ended.
    private func waitUntilReady(_ helper: any RunningHelper, port: Int) async -> Running? {
        let exit = Task { await helper.waitForExit() }
        let hasEnded = Flag()
        let note = Task {
            _ = await exit.value
            hasEnded.set()
        }
        defer { note.cancel() }
        let started = ContinuousClock.now
        let limit = started + .seconds(timing.startLimit)
        while !hasEnded.isSet, !isStopping {
            if case let .helper(serverID, version) = await probe.ask(port: port) {
                return Running(port: port, serverID: serverID, version: version, owner: .app)
            }
            let now = ContinuousClock.now
            if now > limit {
                await helper.stop()
                return nil
            }
            let elapsed = now - started
            let interval: Double = elapsed < .seconds(1.5)
                ? min(timing.poll, 0.015)
                : (elapsed < .seconds(4) ? min(timing.poll, 0.04) : timing.poll)
            try? await Task.sleep(for: .seconds(interval))
        }
        return nil
    }
}

private final class Flag: @unchecked Sendable {
    private let lock = NSLock()
    private var value = false

    var isSet: Bool { lock.withLock { value } }
    func set() { lock.withLock { value = true } }
}
