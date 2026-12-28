import AppKit

/// The app never takes the front from the person, whatever happens in it.
final class QuietApplication: NSApplication {
    // AppKit asks macOS for the front by itself whenever an alert opens as a sheet, and now and then it gets it.
    override func activate() { super.activate() }
    override func activate(ignoringOtherApps flag: Bool) { super.activate(ignoringOtherApps: flag) }

    /// Hears it when somebody asks for more. The new way knows only the names that AppKit has itself.
    @available(macOS, deprecated: 10.10)
    override func accessibilitySetValue(_ value: Any?, forAttribute attribute: NSAccessibility.Attribute) {
        if attribute.rawValue == "AXEnhancedUserInterface" {
            let isOn = (value as? NSNumber)?.boolValue == true
            MainActor.assumeIsolated {
                Shy.isAsked = isOn
                Report.did("asked for more", ["on": isOn])
            }
        }
        super.accessibilitySetValue(value, forAttribute: attribute)
    }
}
