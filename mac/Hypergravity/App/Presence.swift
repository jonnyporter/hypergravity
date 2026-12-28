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
    var screenChanged: (Bool, Bool) -> Void = { _, _ in }
    private var screen = ScreenActivity()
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
        for name in [NSWorkspace.screensDidSleepNotification, NSWorkspace.willSleepNotification,
                     NSWorkspace.screensDidWakeNotification, NSWorkspace.didWakeNotification,
                     NSWorkspace.sessionDidResignActiveNotification, NSWorkspace.sessionDidBecomeActiveNotification] {
            workspaceObservers.append(workspaceCenter.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.changed(name) }
            })
        }
        let distributedCenter = DistributedNotificationCenter.default()
        for name in [ScreenActivity.lock, ScreenActivity.unlock] {
            distributedObservers.append(distributedCenter.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.changed(name) }
            })
        }
    }

    func changed(_ name: Notification.Name) {
        if name == NSWorkspace.didWakeNotification {
            desk.app.refresh(all: true)
            desk.app.refreshNotificationPermission()
        }
        screen.update(name)
        screenChanged(screen.locked, screen.asleep)
        Task { [weak self] in await self?.tick() }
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
            isScreenLocked: screen.asleep || screen.locked,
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

/// A wake or a session switch alone cannot undo a screen lock.
struct ScreenActivity {
    static let lock = Notification.Name("com.apple.screenIsLocked")
    static let unlock = Notification.Name("com.apple.screenIsUnlocked")
    private var screenLocked = false
    private var sessionInactive = false
    private var displayAsleep = false
    private var macAsleep = false
    var locked: Bool { screenLocked || sessionInactive }
    var asleep: Bool { displayAsleep || macAsleep }

    mutating func update(_ name: Notification.Name) {
        switch name {
        case Self.lock: screenLocked = true
        case Self.unlock: screenLocked = false
        case NSWorkspace.sessionDidResignActiveNotification: sessionInactive = true
        case NSWorkspace.sessionDidBecomeActiveNotification: sessionInactive = false
        case NSWorkspace.screensDidSleepNotification: displayAsleep = true
        case NSWorkspace.screensDidWakeNotification: displayAsleep = false
        case NSWorkspace.willSleepNotification: macAsleep = true
        case NSWorkspace.didWakeNotification: macAsleep = false
        default: break
        }
    }
}
