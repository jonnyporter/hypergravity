import AppKit
import UserNotifications

/// Tells when a session waits or is done, unless it is in front of the person anyway.
@MainActor
final class Notifier: NSObject, UNUserNotificationCenterDelegate {
    private let desk: Desk
    /// What was told, so it can be taken back once it is answered somewhere else.
    private var told: [String: ApprovalRequest] = [:]

    private enum Category {
        static let command = "command", look = "look", plain = "plain"
    }

    private enum Action {
        static let approve = "approve", reject = "reject", look = "look"
    }

    init(desk: Desk) {
        self.desk = desk
        super.init()
    }

    func start() {
        #if !HG_TESTING
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        let approve = UNNotificationAction(identifier: Action.approve, title: "Approve")
        let reject = UNNotificationAction(identifier: Action.reject, title: "Reject", options: .destructive)
        let look = UNNotificationAction(identifier: Action.look, title: "Look at it", options: .foreground)
        center.setNotificationCategories([
            UNNotificationCategory(identifier: Category.command, actions: [approve, reject], intentIdentifiers: []),
            UNNotificationCategory(identifier: Category.look, actions: [look, reject], intentIdentifiers: []),
            UNNotificationCategory(identifier: Category.plain, actions: [], intentIdentifiers: []),
        ])
        #endif
        desk.app.onNews = { [weak self] in self?.tell($0) }
        desk.app.onAnswered = { [weak self] in self?.takeBack($0) }
    }

    private func tell(_ news: [SessionNews]) {
        let preferences = desk.app.preferences
        for item in news {
            switch item {
            case let .approval(session, approval) where preferences.tellsWaiting && !isSeen(session):
                told[approval.id] = approval
                send(
                    approval.id, session, SessionWords.sentence(approval),
                    approval.fitsInNotification ? Category.command : Category.look, hasSound: true
                )
            case let .question(session, question) where preferences.tellsWaiting && !isSeen(session):
                send(question.id, session, question.question, Category.plain, hasSound: true)
            case let .done(session) where preferences.tellsDone && !isSeen(session):
                send("done-\(session.id)", session, Self.words(session), Category.plain, hasSound: false)
            case let .cutOff(session) where preferences.tellsWaiting && !isSeen(session):
                send("done-\(session.id)", session, "It was cut off before it was done.", Category.plain, hasSound: true)
            default: break
            }
        }
    }

    /// It stops for more than one reason, and only one of them is being done.
    private static func words(_ session: SessionSummary) -> String {
        guard case let .ended(ending) = RunState(session: session), ending.offersToGoOn else { return "It is done." }
        return [ending.title, ending.detail].compactMap { $0 }.joined(separator: ". ") + "."
    }

    private func isSeen(_ session: SessionSummary) -> Bool {
        NSApplication.shared.isActive && desk.current?.sessionID == session.id
    }

    private func send(_ id: String, _ session: SessionSummary, _ text: String, _ category: String, hasSound: Bool) {
        #if HG_TESTING
        Driver.note("notification [\(category)] \(session.title): \(text)")
        #else
        let content = UNMutableNotificationContent()
        content.title = session.title
        content.body = text
        content.categoryIdentifier = category
        content.threadIdentifier = session.id
        content.userInfo = ["session": session.id]
        if hasSound { content.sound = .default }
        let center = UNUserNotificationCenter.current()
        Task {
            // Asked the first time there is something to say, when it is clear what for.
            guard (try? await center.requestAuthorization(options: [.alert, .sound])) == true else { return }
            try? await center.add(UNNotificationRequest(identifier: id, content: content, trigger: nil))
        }
        #endif
    }

    private func takeBack(_ ids: Set<String>) {
        for id in ids { told[id] = nil }
        #if !HG_TESTING
        UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: Array(ids))
        #endif
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions { [.banner, .list, .sound] }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        let id = response.notification.request.identifier
        let action = response.actionIdentifier
        let session = response.notification.request.content.userInfo["session"] as? String
        await act(action, id, session)
    }

    private func act(_ action: String, _ id: String, _ session: String?) async {
        switch action {
        case Action.approve, Action.reject:
            // Only what was shown in this very notification is answered.
            guard let approval = told[id] else { return }
            if action == Action.approve, !approval.fitsInNotification { return }
            await desk.app.decide(approval, action == Action.approve ? .approve : .reject)
        case UNNotificationDismissActionIdentifier: break
        default:
            guard let session else { return }
            desk.show(session)
            if let approval = told[id] { desk.current?.look(at: approval) }
        }
    }
}
