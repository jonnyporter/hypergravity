import Foundation
import IOKit.pwr_mgt

/// Keeps the Mac from going to sleep by itself while a session works. The screen may still
/// go dark.
@MainActor
final class KeepAwake {
    private var assertion: IOPMAssertionID?

    var isHeld: Bool { assertion != nil }

    func update(_ shouldHold: Bool) {
        if shouldHold, assertion == nil {
            var id = IOPMAssertionID(0)
            let result = IOPMAssertionCreateWithName(
                kIOPMAssertionTypePreventUserIdleSystemSleep as CFString,
                IOPMAssertionLevel(kIOPMAssertionLevelOn),
                "Hypergravity is working" as CFString,
                &id
            )
            if result == kIOReturnSuccess { assertion = id }
        } else if !shouldHold, let held = assertion {
            IOPMAssertionRelease(held)
            assertion = nil
        }
    }
}
