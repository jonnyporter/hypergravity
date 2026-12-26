import Foundation
import IOKit

/// Whether somebody is at this Mac. Windows, menus and clicks of a test have no place on the screen of a person who
/// works, so the test app runs only while nobody does, however it was started. There is no switch for this.
public enum FreeMac {
    /// So many seconds nobody may have touched the keyboard or the pointer.
    public static let wait = 1_200.0
    public static let reason = "Somebody is at this Mac, or was a moment ago. This test shows windows and menus, so it waits for a time when nobody is here."

    /// Seconds since somebody touched them. What one program sends to another does not count.
    public static var idle: Double? {
        let system = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("IOHIDSystem"))
        guard system != 0 else { return nil }
        defer { IOObjectRelease(system) }
        let time = IORegistryEntryCreateCFProperty(system, "HIDIdleTime" as CFString, nil, 0)?.takeRetainedValue() as? NSNumber
        return time.map { $0.doubleValue / 1_000_000_000 }
    }

    /// When nobody can tell, somebody is here.
    public static var isFree: Bool { (idle ?? 0) >= wait }
}
