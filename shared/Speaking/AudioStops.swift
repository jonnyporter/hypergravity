import Foundation
#if os(iOS)
import AVFoundation
import UIKit
#endif

/// What ends listening and reading aloud from outside the app.
enum AudioStops {
    /// A call or an alarm took over the sound. Its end starts nothing again.
    static func endsForInterruption(type: UInt?) -> Bool { type == 1 }
    /// The headphones were pulled out or went away.
    static func endsForRouteChange(reason: UInt?) -> Bool { reason == 2 }

    /// Calls `stop` for a call, lost headphones and the app going into the background.
    @MainActor
    static func observe(_ stop: @escaping @MainActor () -> Void) -> [NSObjectProtocol] {
        #if os(iOS)
        let center = NotificationCenter.default
        func on(_ name: Notification.Name, _ applies: @escaping @Sendable (Notification) -> Bool) -> NSObjectProtocol {
            center.addObserver(forName: name, object: nil, queue: .main) { note in
                guard applies(note) else { return }
                MainActor.assumeIsolated { stop() }
            }
        }
        return [
            on(AVAudioSession.interruptionNotification) {
                endsForInterruption(type: $0.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt)
            },
            on(AVAudioSession.routeChangeNotification) {
                endsForRouteChange(reason: $0.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt)
            },
            on(UIApplication.didEnterBackgroundNotification) { _ in true },
        ]
        #else
        return []
        #endif
    }
}
