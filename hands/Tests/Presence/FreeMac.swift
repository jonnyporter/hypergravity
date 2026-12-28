import CoreGraphics
import Foundation

/// Whether somebody is at this Mac. Windows, menus and clicks of a test have no place on the screen of a person who
/// works, so the test app runs only while nobody does, however it was started. There is no switch for this.
public enum FreeMac {
    /// So many seconds nobody may have touched the keyboard or the pointer.
    public static let wait = 1_200.0
    public static let reason = "Somebody is at this Mac, or was a moment ago. This test shows windows and menus, so it waits for a time when nobody is here."

    /// Seconds since somebody touched them. What one program sends to another does not count, so it asks for every kind
    /// of input by itself: the time of all together also starts again when a test sends keys to its own app.
    public static var idle: Double? {
        // Buttons, movements, keys, the wheel, a pen, and what fingers do on a trackpad. A higher number means all together.
        let kinds = (1...31).compactMap(CGEventType.init(rawValue:))
        // The second one also knows somebody who works here from another computer.
        let times = [CGEventSourceStateID.hidSystemState, .combinedSessionState].flatMap { state in
            kinds.map { CGEventSource.secondsSinceLastEventType(state, eventType: $0) }
        }
        return times.filter { $0 >= 0 }.min()
    }

    /// When nobody can tell, somebody is here.
    public static var isFree: Bool { (idle ?? 0) >= wait }
}
