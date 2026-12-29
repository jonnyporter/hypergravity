import Foundation
import UserNotifications
import WidgetKit

/// Decrypts incoming push payloads, tags `userInfo["event_id"]`, and sweeps resolved alerts.
final class NotificationService: UNNotificationServiceExtension {
    private let lock = NSLock()
    private var contentHandler: ((UNNotificationContent) -> Void)?
    private var bestAttemptContent: UNMutableNotificationContent?
    private var hasDelivered = false

    override func didReceive(
        _ request: UNNotificationRequest,
        withContentHandler contentHandler: @escaping (UNNotificationContent) -> Void
    ) {
        let initialFallback = (request.content.mutableCopy() as? UNMutableNotificationContent)
            ?? UNMutableNotificationContent()
        NotificationDecrypter.applyFallback(to: initialFallback)

        lock.lock()
        self.contentHandler = contentHandler
        self.bestAttemptContent = initialFallback
        self.hasDelivered = false
        lock.unlock()

        let output = NotificationDecrypter.decrypt(userInfo: request.content.userInfo, keyStore: PushKeyStore.shared)
        let updated = (request.content.mutableCopy() as? UNMutableNotificationContent)
            ?? UNMutableNotificationContent()
        NotificationDecrypter.apply(output, to: updated)

        // Swap in a finished copy so expiry never reads a content object being mutated.
        lock.lock()
        if hasDelivered {
            lock.unlock()
            return
        }
        self.bestAttemptContent = updated
        lock.unlock()

        if NotificationDecrypter.updateGlanceSnapshot(for: output) != nil {
            WidgetCenter.shared.reloadAllTimelines()
        }

        guard !output.dismissIDs.isEmpty else {
            deliver(updated)
            return
        }

        let center = UNUserNotificationCenter.current()
        NotificationDecrypter.sweepDelivered(matching: output.dismissIDs, in: center) { [weak self] in
            self?.deliver(updated)
        }
    }

    override func serviceExtensionTimeWillExpire() {
        lock.lock()
        let content = bestAttemptContent
        lock.unlock()
        if let content {
            deliver(content)
        }
    }

    private func deliver(_ content: UNNotificationContent) {
        lock.lock()
        guard !hasDelivered, let handler = contentHandler else {
            lock.unlock()
            return
        }
        hasDelivered = true
        contentHandler = nil
        bestAttemptContent = nil
        lock.unlock()
        handler(content)
    }
}
