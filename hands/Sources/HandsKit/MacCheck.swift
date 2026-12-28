import AppKit
import IOKit.ps

/// No window contents, process names or typed characters leave the Mac.
struct MacCheck: Encodable {
    var locked: Bool?
    var battery: Bool?
    var lidClosed: Bool?
    var question: Bool?
    var recording: Bool
    var accessibility: Bool

    enum CodingKeys: String, CodingKey {
        case locked, battery, lidClosed = "lid_closed", question, recording, accessibility
    }

    static func lockState(_ facts: [String: Any]?, front: String?) -> Bool? {
        guard let facts else { return nil }
        if front == "com.apple.loginwindow" { return true }
        if let value = facts["CGSSessionScreenIsLocked"] {
            guard let locked = value as? Bool else { return nil }
            if locked { return true }
        }
        guard let console = facts[kCGSessionOnConsoleKey as String] as? Bool,
              let loggedIn = facts[kCGSessionLoginDoneKey as String] as? Bool,
              let user = facts[kCGSessionUserIDKey as String] as? UInt32 else { return nil }
        guard console, loggedIn, user == getuid() else { return true }
        return front?.isEmpty == false ? false : nil
    }

    static var isLocked: Bool? {
        lockState(CGSessionCopyCurrentDictionary() as? [String: Any],
                  front: NSWorkspace.shared.frontmostApplication?.bundleIdentifier)
    }

    static let prompts: Set<String> = ["com.apple.SecurityAgent", "com.apple.UserNotificationCenter",
                                       "com.apple.CoreServicesUIAgent", "com.apple.LocalAuthentication.UIAgent",
                                       "com.apple.TCCUIService"]

    @MainActor static func read() -> Self {
        let snapshot = IOPSCopyPowerSourcesInfo()?.takeRetainedValue()
        let power = snapshot.flatMap { IOPSGetProvidingPowerSourceType($0)?.takeUnretainedValue() as String? }
        let domain = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("IOPMrootDomain"))
        var lid: Bool?
        if domain != 0 {
            defer { IOObjectRelease(domain) }
            lid = IORegistryEntryCreateCFProperty(domain, "AppleClamshellState" as CFString, nil, 0)?.takeRetainedValue() as? Bool
        }
        let locked = isLocked
        let front = NSWorkspace.shared.frontmostApplication?.bundleIdentifier
        return Self(locked: locked, battery: power.map { $0 == kIOPMBatteryPowerKey }, lidClosed: lid,
                    question: locked == false ? front.map(prompts.contains) : nil,
                    recording: CGPreflightScreenCaptureAccess(), accessibility: AXIsProcessTrusted())
    }
}
