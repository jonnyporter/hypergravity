import AppKit
import Accessibility
import UserNotifications

/// Thin macOS wrapper over `MacNotificationState` for banners, actions, dismissal, and Dock badge.
@MainActor
final class Notifier: NSObject, UNUserNotificationCenterDelegate {
    private let desk: Desk
    private var state = MacNotificationState()
    private var lastSessions: [SessionSummary] = []
    private var lastApprovals: [ApprovalRequest] = []
    private var lastQuestions: [UserQuestion] = []
    private var lastActiveEventIDs: Set<String> = []
    private var activeObserver: NSObjectProtocol?

    init(desk: Desk) {
        self.desk = desk
        super.init()
    }

    func refreshCategories() {
        #if !HG_TESTING
        UNUserNotificationCenter.current().setNotificationCategories(Self.categories())
        #endif
    }

    func start() {
        #if !HG_TESTING
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.setNotificationCategories(Self.categories())
        refreshPermission()
        activeObserver = NotificationCenter.default.addObserver(
            forName: NSApplication.didBecomeActiveNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in
                self?.refreshPermission()
                self?.reconcileDelivered()
            }
        }
        #endif
        desk.app.onNotificationSnapshot = { [weak self] sessions, approvals, questions, isAfterLoss in
            self?.handleSnapshot(sessions: sessions, approvals: approvals, questions: questions, isAfterLoss: isAfterLoss)
        }
        desk.app.onNotificationsChanged = { [weak self] in
            self?.reapplyPreferences()
        }
        desk.app.onRefreshNotificationPermission = { [weak self] in
            self?.refreshPermission()
        }
        updateBadge(MacNotificationState.badgeLabel(for: desk.app.sessions, choice: desk.app.preferences.notifications))
    }

    func stop() {
        if let activeObserver { NotificationCenter.default.removeObserver(activeObserver) }
        activeObserver = nil
    }

    private func handleSnapshot(
        sessions: [SessionSummary],
        approvals: [ApprovalRequest],
        questions: [UserQuestion],
        isAfterLoss: Bool
    ) {
        let wasSeeded = state.isSeeded
        if wasSeeded, !isAfterLoss, isAppActive, NSWorkspace.shared.isVoiceOverEnabled,
           let id = desk.current?.sessionID,
           let work = sessions.first(where: { $0.id == id })?.work,
           let line = work.announcement(after: lastSessions.first(where: { $0.id == id })?.work) {
            AccessibilityNotification.Announcement(line).post()
        }
        lastSessions = sessions
        lastApprovals = approvals
        lastQuestions = questions
        let update = state.process(
            MacNotificationState.Snapshot(
                sessions: sessions,
                approvals: approvals,
                questions: questions,
                isAfterLoss: isAfterLoss,
                choice: desk.app.preferences.notifications,
                isAppActive: isAppActive,
                activeSessionID: desk.current?.sessionID
            )
        )
        lastActiveEventIDs = update.alertableEventIDs
        updateBadge(update.badgeLabel)
        if !update.toDismiss.isEmpty { takeBack(update.toDismiss) }
        for item in update.toPost { send(item) }
        if !wasSeeded { reconcileDelivered() }
    }

    private func reapplyPreferences() {
        let sessions = lastSessions.isEmpty ? desk.app.sessions : lastSessions
        updateBadge(MacNotificationState.badgeLabel(for: sessions, choice: desk.app.preferences.notifications))
        if desk.app.hasSessions {
            handleSnapshot(sessions: lastSessions, approvals: lastApprovals, questions: lastQuestions, isAfterLoss: false)
            reconcileDelivered()
        }
    }

    private var isAppActive: Bool {
        #if HG_TESTING
        Driver.pretendsInFront ?? false
        #else
        NSApplication.shared.isActive
        #endif
    }

    private func refreshPermission() {
        #if HG_TESTING
        desk.app.setNotificationPermission(.unknown)
        #else
        let center = UNUserNotificationCenter.current()
        Task { [weak self] in
            let settings = await center.notificationSettings()
            let permission: NotificationPermission
            switch settings.authorizationStatus {
            case .notDetermined: permission = .notDetermined
            case .denied: permission = .denied
            case .authorized, .provisional, .ephemeral: permission = .authorized
            @unknown default: permission = .unknown
            }
            self?.desk.app.setNotificationPermission(permission)
        }
        #endif
    }

    private func updateBadge(_ label: String?) {
        #if !HG_TESTING
        if NSApplication.shared.dockTile.badgeLabel != label {
            NSApplication.shared.dockTile.badgeLabel = label
        }
        #else
        _ = label
        #endif
    }

    private func send(_ item: MacNotificationState.Told) {
        let decision = item.decision
        #if HG_TESTING
        Driver.note("notification [\(decision.category.rawValue)] \(decision.title): \(decision.body)")
        #else
        let content = UNMutableNotificationContent()
        content.title = decision.title
        if let subtitle = decision.subtitle, !subtitle.isEmpty { content.subtitle = subtitle }
        content.body = decision.body
        content.categoryIdentifier = decision.category.rawValue
        if let thread = decision.threadIdentifier { content.threadIdentifier = thread }
        var userInfo: [String: String] = [
            "event_id": decision.eventID,
            "session": item.sessionID,
        ]
        if let asksID = decision.asksID { userInfo["asks_id"] = asksID }
        content.userInfo = userInfo
        if decision.hasSound { content.sound = .default }
        let center = UNUserNotificationCenter.current()
        Task { [weak self] in
            // Ask only when the first alert is due and the choice is not Off.
            guard (try? await center.requestAuthorization(options: [.alert, .sound, .badge])) == true else {
                self?.refreshPermission()
                return
            }
            self?.refreshPermission()
            guard let self,
                  self.state.isActive(item.eventID),
                  NotificationPolicy.shouldAlert(state: item.state, choice: self.desk.app.preferences.notifications) else {
                return
            }
            try? await center.add(UNNotificationRequest(identifier: decision.eventID, content: content, trigger: nil))
        }
        #endif
    }

    private func takeBack(_ ids: [String]) {
        guard !ids.isEmpty else { return }
        #if !HG_TESTING
        UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: ids)
        #endif
    }

    private func reconcileDelivered() {
        #if !HG_TESTING
        guard state.isSeeded else { return }
        let center = UNUserNotificationCenter.current()
        Task { [weak self] in
            let delivered = await center.deliveredNotifications().map { notification in
                (
                    identifier: notification.request.identifier,
                    eventID: notification.request.content.userInfo["event_id"] as? String
                )
            }
            guard let self, self.state.isSeeded else { return }
            let stale = MacNotificationState.staleDeliveredIdentifiers(
                delivered: delivered,
                activeEventIDs: self.lastActiveEventIDs
            )
            if !stale.isEmpty {
                center.removeDeliveredNotifications(withIdentifiers: stale)
            }
        }
        #endif
    }

    #if !HG_TESTING
    private static func categories() -> Set<UNNotificationCategory> {
        Set(MacNotificationState.categories.map { spec in
            let actions = spec.actions.map { action in
                var options: UNNotificationActionOptions = []
                if action.requiresForeground { options.insert(.foreground) }
                if action.requiresAuthentication { options.insert(.authenticationRequired) }
                if action.isDestructive { options.insert(.destructive) }
                return UNNotificationAction(identifier: action.id.rawValue, title: action.title, options: options)
            }
            return UNNotificationCategory(identifier: spec.identifier, actions: actions, intentIdentifiers: [])
        })
    }
    #endif

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        notification.request.content.sound != nil ? [.banner, .list, .sound] : [.banner, .list]
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        let identifier = response.notification.request.identifier
        let rawAction = response.actionIdentifier
        let userInfo = response.notification.request.content.userInfo
        let eventID = (userInfo["event_id"] as? String) ?? identifier
        let session = userInfo["session"] as? String
        await act(rawAction: rawAction, eventID: eventID, sessionID: session)
    }

    private func act(rawAction: String, eventID: String, sessionID: String?) async {
        guard rawAction != UNNotificationDismissActionIdentifier else { return }
        let actionID: NotificationActionID?
        if rawAction == UNNotificationDefaultActionIdentifier {
            actionID = nil
        } else if let known = NotificationActionID(rawValue: rawAction) {
            actionID = known
        } else {
            return
        }
        switch state.handleAction(eventID: eventID, actionID: actionID, userInfoSessionID: sessionID) {
        case let .decide(approval, decision):
            if decision == .approveAlways || decision == .approveHook {
                desk.show(approval.sessionID)
                desk.current?.look(at: approval)
            }
            switch await desk.app.decideFromNotification(approval, decision) {
            case .sent, .conflict:
                takeBack([eventID])
            case .failed:
                break
            }
        case let .open(id, approval):
            if desk.app.hasSessions, desk.app.session(id) == nil {
                desk.openMain()
                takeBack([eventID])
                return
            }
            if !state.isActive(eventID) { takeBack([eventID]) }
            desk.show(id)
            if let approval { desk.current?.look(at: approval) }
        case .ignore:
            if !state.isActive(eventID) { takeBack([eventID]) }
        }
    }
}
