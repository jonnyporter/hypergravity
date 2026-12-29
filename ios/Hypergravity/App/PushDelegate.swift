import ActivityKit
import Foundation
import UIKit
import UserNotifications
import WidgetKit

/// Bridges APNs registration, silent pushes, notification categories, and banner actions.
final class PushDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    static var currentEnvironment: APNsEnvironment {
        #if DEBUG
        return .sandbox
        #else
        return .production
        #endif
    }

    private let actionCoordinator = NotificationActionCoordinator()

    @MainActor private static weak var shared: PushDelegate?
    @MainActor private var onDeviceToken: ((String) -> Void)?
    @MainActor private var onSilentPush: ((PushPayload) async -> Void)?
    @MainActor private var onNavigate: ((NotificationNavigationTarget) -> Void)?
    @MainActor private var onSelectComputer: ((String?, String?) -> Void)?
    @MainActor private var onRuleDetail: ((String) -> Void)?
    @MainActor private var onDecisionCompleted: (() -> Void)?
    @MainActor private var clientProvider: (() -> APIClient?)?
    @MainActor private var activeComputerProvider: (() -> ConnectionConfig?)?
    @MainActor private var activeSessionIDProvider: (() -> String?)?
    @MainActor private var bufferedToken: String?
    @MainActor private var pendingNavigation: (target: NotificationNavigationTarget, serverID: String?, computerKey: String?)?
    @MainActor private var pendingRuleDetailID: String?

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        Task { @MainActor [weak self] in
            Self.shared = self
        }
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.setNotificationCategories(Self.categories())
        return true
    }

    @MainActor
    func attach(
        appState: AppState,
        openTarget: @escaping (NotificationNavigationTarget) -> Void
    ) {
        Self.shared = self
        onDeviceToken = { [weak appState] token in
            appState?.didReceiveAPNsToken(token)
        }
        onSilentPush = { [weak appState] payload in
            await appState?.handleSilentPush(payload)
        }
        onNavigate = openTarget
        onSelectComputer = { [weak appState] serverID, computerKey in
            appState?.switchComputerForNotification(serverID: serverID, computerKey: computerKey)
        }
        onRuleDetail = { [weak appState] ruleID in
            appState?.pendingRuleDetailID = ruleID
        }
        onDecisionCompleted = { [weak appState] in
            Task { await appState?.refreshLiveSilently() }
        }
        clientProvider = { [weak appState] in
            appState?.apiClient
        }
        activeComputerProvider = { [weak appState] in
            appState?.connectionConfig
        }
        activeSessionIDProvider = { [weak appState] in
            appState?.currentActiveSessionID
        }

        if let bufferedToken {
            self.bufferedToken = nil
            appState.didReceiveAPNsToken(bufferedToken)
        }
        if let pendingNavigation {
            self.pendingNavigation = nil
            appState.switchComputerForNotification(
                serverID: pendingNavigation.serverID,
                computerKey: pendingNavigation.computerKey
            )
            openTarget(pendingNavigation.target)
        }
        if let pendingRuleDetailID {
            self.pendingRuleDetailID = nil
            appState.pendingRuleDetailID = pendingRuleDetailID
        }
    }

    @MainActor
    static func deliverFromIntent(_ target: NotificationNavigationTarget) {
        shared?.deliverNavigation(target)
    }

    @MainActor
    static func deliverRuleDetailFromIntent(_ ruleID: String) {
        guard let shared else { return }
        if let onRuleDetail = shared.onRuleDetail {
            onRuleDetail(ruleID)
        } else {
            shared.pendingRuleDetailID = ruleID
        }
    }

    func application(
        _ application: UIApplication,
        didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data
    ) {
        let hex = deviceToken.map { String(format: "%02x", $0) }.joined()
        Task { @MainActor [weak self] in
            guard let self else { return }
            if let onDeviceToken {
                onDeviceToken(hex)
            } else {
                bufferedToken = hex
            }
        }
    }

    func application(
        _ application: UIApplication,
        didFailToRegisterForRemoteNotificationsWithError error: Error
    ) {
        // Simulator and offline launches cannot register for APNs tokens.
    }

    func application(
        _ application: UIApplication,
        didReceiveRemoteNotification userInfo: [AnyHashable: Any],
        fetchCompletionHandler completionHandler: @escaping (UIBackgroundFetchResult) -> Void
    ) {
        let decrypted = NotificationDecrypter.decrypt(userInfo: userInfo, keyStore: PushKeyStore.shared)
        guard decrypted.didDecrypt else {
            completionHandler(.noData)
            return
        }
        Task { @MainActor [weak self] in
            guard let self else {
                completionHandler(.noData)
                return
            }
            if let onSilentPush = self.onSilentPush, let payload = decrypted.payload {
                await onSilentPush(payload)
            } else {
                let updatedSnapshot = NotificationDecrypter.updateGlanceSnapshot(for: decrypted)
                if let badge = decrypted.badge {
                    let applied = NotificationPreferenceStore().choice == .off
                        ? 0
                        : NotificationPolicy.badgeCount(needsYou: badge)
                    try? await UNUserNotificationCenter.current().setBadgeCount(applied)
                }
                if !decrypted.dismissIDs.isEmpty {
                    await Self.sweepDelivered(matching: decrypted.dismissIDs)
                }
                var refreshedLive = false
                if let payload = decrypted.payload {
                    await self.updateLiveActivityFromPayload(payload)
                    if payload.kind == .clear {
                        refreshedLive = await Self.refreshGlanceInBackground()
                    }
                }
                if updatedSnapshot != nil || refreshedLive {
                    WidgetCenter.shared.reloadAllTimelines()
                }
            }
            completionHandler(.newData)
        }
    }

    @MainActor
    private static func refreshGlanceInBackground() async -> Bool {
        let assertion = BackgroundAssertion(name: "net.oovra.hypergravity.glanceClear")
        defer { assertion.end() }
        let client = WidgetClient(
            credentialsStore: WidgetConnectionStore.shared,
            snapshotStore: nil,
            timeout: 5
        )
        guard let live = try? await client.fetchGlance() else {
            return false
        }
        GlanceSnapshotCoordinator.save(live)
        return true
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        let sessionID = notification.request.content.userInfo[NotificationDecrypter.sessionIDKey] as? String
        let hasSound = notification.request.content.sound != nil
        Task { @MainActor [weak self] in
            if let sessionID, !sessionID.isEmpty, self?.activeSessionIDProvider?() == sessionID {
                completionHandler([])
                return
            }
            var options: UNNotificationPresentationOptions = [.banner, .list, .badge]
            if hasSound { options.insert(.sound) }
            completionHandler(options)
        }
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse,
        withCompletionHandler completionHandler: @escaping () -> Void
    ) {
        let actionIdentifier = response.actionIdentifier
        let categoryIdentifier = response.notification.request.content.categoryIdentifier
        let userInfo = response.notification.request.content.userInfo
        let outcome = NotificationActionDispatcher.resolve(
            actionIdentifier: actionIdentifier,
            categoryIdentifier: categoryIdentifier,
            userInfo: userInfo
        )
        let asksID = userInfo[NotificationDecrypter.asksIDKey] as? String
        let eventID = userInfo[NotificationDecrypter.eventIDKey] as? String
        let serverID = userInfo[NotificationDecrypter.serverIDKey] as? String
        let computerKey = userInfo[NotificationDecrypter.computerKeyKey] as? String

        switch outcome {
        case let .sendDecision(decision, resolvedAsksID, sessionID):
            Task { @MainActor [weak self] in
                await self?.performBannerDecision(
                    decision: decision,
                    asksID: resolvedAsksID,
                    sessionID: sessionID,
                    eventID: eventID,
                    serverID: serverID,
                    computerKey: computerKey
                )
                completionHandler()
            }
        case .openApproval, .openSession:
            if let target = NotificationActionDispatcher.navigationTarget(for: outcome, asksID: asksID) {
                Task { @MainActor [weak self] in
                    self?.deliverNavigation(target, serverID: serverID, computerKey: computerKey)
                    completionHandler()
                }
            } else {
                completionHandler()
            }
        case .ignore:
            completionHandler()
        }
    }

    @MainActor
    private func deliverNavigation(
        _ target: NotificationNavigationTarget,
        serverID: String? = nil,
        computerKey: String? = nil
    ) {
        if let onNavigate {
            onSelectComputer?(serverID, computerKey)
            onNavigate(target)
        } else {
            pendingNavigation = (target, serverID, computerKey)
        }
    }

    @MainActor
    private func updateLiveActivityFromPayload(_ payload: PushPayload) async {
        guard NotificationPreferenceStore().choice != .off,
              let existing = Self.currentActivity() else {
            return
        }
        guard payload.live != nil || payload.kind == .clear else {
            return
        }
        let reduced = NotificationPolicy.reduce(current: existing.content.state, payload: payload)
        if reduced.shouldShow {
            await existing.update(ActivityContent(state: reduced, staleDate: reduced.staleDate))
        } else {
            await existing.end(ActivityContent(state: LiveState.empty, staleDate: nil), dismissalPolicy: .immediate)
        }
    }

    static func currentActivityState() -> LiveState? {
        currentActivity()?.content.state
    }

    private static func currentActivity() -> Activity<HypergravityActivityAttributes>? {
        Activity<HypergravityActivityAttributes>.activities
            .filter { $0.activityState == .active || $0.activityState == .stale }
            .max { lhs, rhs in
                let lhsActive = lhs.activityState == .active
                let rhsActive = rhs.activityState == .active
                if lhsActive != rhsActive { return !lhsActive && rhsActive }
                return lhs.content.state.updatedAt < rhs.content.state.updatedAt
            }
    }

    @MainActor
    private func performBannerDecision(
        decision: String,
        asksID: String,
        sessionID: String,
        eventID: String?,
        serverID: String? = nil,
        computerKey: String? = nil
    ) async {
        if decision == "always_allow" {
            // A cold launch can deliver the tap before the first scene is ready.
            for _ in 0..<40 {
                if UIApplication.shared.applicationState == .active && clientProvider?() != nil { break }
                try? await Task.sleep(for: .milliseconds(50))
            }
            guard UIApplication.shared.applicationState == .active, clientProvider?() != nil else {
                deliverNavigation(
                    .approvalByID(sessionID: sessionID, asksID: asksID, requiresFaceID: false),
                    serverID: serverID,
                    computerKey: computerKey
                )
                return
            }
        }
        let assertion = BackgroundAssertion(name: "net.oovra.hypergravity.bannerAction")
        defer { assertion.end() }

        let activeConfig = activeComputerProvider?()
        let matchesActive: Bool = {
            guard let activeConfig else { return false }
            if let computerKey, !computerKey.isEmpty {
                return activeConfig.computerKey == computerKey
            }
            if let serverID, !serverID.isEmpty {
                return activeConfig.serverID == serverID
            }
            return true
        }()

        let client: APIClient?
        let transientClient: APIClient?
        if matchesActive, let existing = clientProvider?() {
            client = existing
            transientClient = nil
        } else {
            let stored = ConnectionConfigStore.loadState()
            let matchedConfig = stored.computers.first(where: { cfg in
                guard cfg.isConfigured else { return false }
                if let computerKey, !computerKey.isEmpty, cfg.computerKey == computerKey { return true }
                if let serverID, !serverID.isEmpty, cfg.serverID == serverID { return true }
                return false
            }) ?? (serverID == nil && computerKey == nil ? stored.active : nil)
            if let saved = matchedConfig, saved.isConfigured {
                let made = APIClient(config: saved)
                client = made
                transientClient = made
            } else {
                client = nil
                transientClient = nil
            }
        }

        guard let client else {
            await Self.postFailureAlert()
            return
        }

        let result = await actionCoordinator.runDecision(
            decision: decision,
            asksID: asksID,
            sessionID: sessionID,
            eventID: eventID,
            send: { decision, sessionID, asksID in
                _ = try await client.decideNotificationStep(
                    decision,
                    sessionID: sessionID,
                    asksID: asksID,
                    why: "approval",
                    timeout: 15
                )
            },
            onDismiss: { eventIDs in
                await Self.sweepDelivered(matching: eventIDs)
            },
            onFailure: {
                await Self.postFailureAlert()
            }
        )

        if let transientClient {
            await transientClient.disconnect()
        }
        if result == .sent || result == .conflict {
            onDecisionCompleted?()
        }
    }

    static func categories() -> Set<UNNotificationCategory> {
        Set(NotificationCategory.allCases.map { category in
            let actions = NotificationPolicy.actions(for: category, isMac: false).map { spec in
                var options: UNNotificationActionOptions = []
                if spec.requiresForeground { options.insert(.foreground) }
                if spec.requiresAuthentication { options.insert(.authenticationRequired) }
                if spec.isDestructive { options.insert(.destructive) }
                return UNNotificationAction(identifier: spec.id.rawValue, title: spec.title, options: options)
            }
            return UNNotificationCategory(identifier: category.rawValue, actions: actions, intentIdentifiers: [])
        })
    }

    static func sweepDelivered(matching dismissIDs: [String]) async {
        guard !dismissIDs.isEmpty else { return }
        await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
            NotificationDecrypter.sweepDelivered(
                matching: dismissIDs,
                in: UNUserNotificationCenter.current()
            ) {
                continuation.resume()
            }
        }
    }

    private static func postFailureAlert() async {
        let content = UNMutableNotificationContent()
        content.title = NotificationCopy.appName
        content.body = NotificationCopy.actionFailed
        content.sound = .default
        let request = UNNotificationRequest(
            identifier: "hg-action-failed-\(UUID().uuidString)",
            content: content,
            trigger: nil
        )
        try? await UNUserNotificationCenter.current().add(request)
    }
}

/// Asks iOS for the time to finish something when the app is left meanwhile.
@MainActor
final class BackgroundAssertion {
    private var identifier: UIBackgroundTaskIdentifier = .invalid

    init(name: String) {
        identifier = UIApplication.shared.beginBackgroundTask(withName: name) { [weak self] in
            self?.end()
        }
    }

    func end() {
        guard identifier != .invalid else { return }
        let current = identifier
        identifier = .invalid
        UIApplication.shared.endBackgroundTask(current)
    }
}
