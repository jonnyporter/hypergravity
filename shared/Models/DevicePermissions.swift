#if !HG_TESTING && !SWIFT_PACKAGE
import AVFoundation
import Speech
import UserNotifications

@MainActor
struct DevicePermissions {
    let settings: (AccessItem) -> Void

    func read() async -> AccessReport {
        var report = AccessReport()
        let status = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
        report[.notifications] = status == .authorized || status == .provisional
        #if os(macOS)
        guard AVCaptureDevice.default(for: .audio) != nil else { return report }
        #endif
        report[.microphone] = AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
        report[.speech] = SFSpeechRecognizer.authorizationStatus() == .authorized
        return report
    }

    func ask(_ item: AccessItem) async {
        switch item {
        case .notifications:
            let center = UNUserNotificationCenter.current()
            let status = await center.notificationSettings().authorizationStatus
            guard !Task.isCancelled else { return }
            if status == .notDetermined {
                _ = try? await center.requestAuthorization(options: [.alert, .sound, .badge])
            } else if status == .denied { settings(item) }
        case .microphone:
            switch AVCaptureDevice.authorizationStatus(for: .audio) {
            case .notDetermined: _ = await AVCaptureDevice.requestAccess(for: .audio)
            case .denied, .restricted: settings(item)
            default: break
            }
        case .speech:
            switch SFSpeechRecognizer.authorizationStatus() {
            case .notDetermined:
                await withCheckedContinuation { continuation in
                    SFSpeechRecognizer.requestAuthorization { _ in continuation.resume() }
                }
            case .denied, .restricted: settings(item)
            default: break
            }
        default: break
        }
    }
}
#endif
