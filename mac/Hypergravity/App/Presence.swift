import AppKit
import CoreGraphics
import Observation

/// Thin wrapper that reports Mac activity, idle seconds, and focused session to `POST /api/presence`.
@MainActor
final class Presence {
    private let desk: Desk
    private var model = MacPresenceModel()
    private var loop: Task<Void, Never>?
    private var appObservers: [NSObjectProtocol] = []
    private var workspaceObservers: [NSObjectProtocol] = []
    private var distributedObservers: [NSObjectProtocol] = []
    private var wasConnected = false
    private var isScreenSleeping = false
    private var isLocked = false
    private var isSending = false
    private var inFlightActive = false
    private var sendTask: Task<Void, Never>?
    private var needsTick = false
    private var isStopped = false

    private static let tickInterval: Duration = .seconds(10)

    init(desk: Desk) {
        self.desk = desk
    }

    func start() {
        #if !HG_TESTING
        isStopped = false
        observeSystem()
        follow()
        loop = Task { [weak self] in
            while !Task.isCancelled {
                await self?.tick()
                try? await Task.sleep(for: Self.tickInterval)
            }
        }
        #endif
    }

    func stop() async {
        isStopped = true
        loop?.cancel()
        loop = nil
        for observer in appObservers { NotificationCenter.default.removeObserver(observer) }
        appObservers = []
        for observer in workspaceObservers { NSWorkspace.shared.notificationCenter.removeObserver(observer) }
        workspaceObservers = []
        for observer in distributedObservers { DistributedNotificationCenter.default().removeObserver(observer) }
        distributedObservers = []
        #if !HG_TESTING
        let pending = sendTask
        let wasSendingActive = inFlightActive
        pending?.cancel()
        await pending?.value
        if model.shouldSendInactiveOnStop(inFlightActive: wasSendingActive),
           desk.app.isConnected,
           let client = desk.app.client {
            _ = try? await client.reportPresence(PresenceUpdate(active: false), timeout: 2)
        }
        #endif
    }

    private func follow() {
        guard !isStopped else { return }
        let (connected, _, _, _) = withObservationTracking {
            (
                desk.app.isConnected,
                desk.app.preferences.notifications,
                desk.app.notificationPermission,
                desk.current?.sessionID
            )
        } onChange: { [weak self] in
            Task { @MainActor in self?.follow() }
        }
        if connected && !wasConnected {
            model.reset()
        }
        wasConnected = connected
        Task { [weak self] in await self?.tick() }
    }

    private func observeSystem() {
        let appCenter = NotificationCenter.default
        for name in [NSApplication.didBecomeActiveNotification, NSApplication.didResignActiveNotification] {
            appObservers.append(appCenter.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor in await self?.tick() }
            })
        }

        let workspaceCenter = NSWorkspace.shared.notificationCenter
        for name in [NSWorkspace.screensDidSleepNotification, NSWorkspace.willSleepNotification] {
            workspaceObservers.append(workspaceCenter.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor in
                    self?.isScreenSleeping = true
                    await self?.tick()
                }
            })
        }
        for name in [NSWorkspace.screensDidWakeNotification, NSWorkspace.didWakeNotification] {
            workspaceObservers.append(workspaceCenter.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor in
                    self?.isScreenSleeping = false
                    await self?.tick()
                }
            })
        }

        let distributedCenter = DistributedNotificationCenter.default()
        distributedObservers.append(distributedCenter.addObserver(
            forName: NSNotification.Name("com.apple.screenIsLocked"), object: nil, queue: .main
        ) { [weak self] _ in
            Task { @MainActor in
                self?.isLocked = true
                await self?.tick()
            }
        })
        distributedObservers.append(distributedCenter.addObserver(
            forName: NSNotification.Name("com.apple.screenIsUnlocked"), object: nil, queue: .main
        ) { [weak self] _ in
            Task { @MainActor in
                self?.isLocked = false
                await self?.tick()
            }
        })
    }

    private func tick() async {
        #if !HG_TESTING
        guard !isStopped, desk.app.isConnected, let client = desk.app.client else { return }
        if isSending {
            needsTick = true
            return
        }
        let now = Date()
        let canAlert = desk.app.preferences.notifications != .off
            && desk.app.notificationPermission != .denied
        guard let update = model.nextUpdate(
            isAppActive: NSApplication.shared.isActive,
            isScreenLocked: isScreenSleeping || isLocked,
            idleSeconds: Self.idleSeconds(),
            activeSessionID: desk.current?.sessionID,
            canAlertOnMac: canAlert,
            now: now
        ) else { return }

        isSending = true
        inFlightActive = update.active
        let task = Task { @MainActor [weak self] in
            do {
                _ = try await client.reportPresence(update, timeout: 5)
                guard let self, !self.isStopped else { return }
                self.model.markSent(update, at: now)
            } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
                self?.model.markUnsupported()
            } catch {
                guard let self, !self.isStopped else { return }
                self.model.markFailed(at: now)
            }
        }
        sendTask = task
        await task.value
        sendTask = nil
        inFlightActive = false
        isSending = false
        if needsTick && !isStopped {
            needsTick = false
            Task { [weak self] in await self?.tick() }
        }
        #endif
    }

    #if !HG_TESTING
    private static func idleSeconds() -> TimeInterval {
        let anyEvent = CGEventType(rawValue: UInt32.max)!
        return CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: anyEvent)
    }
    #endif
}
