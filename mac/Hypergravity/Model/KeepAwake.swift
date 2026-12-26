import Foundation
import IOKit.pwr_mgt
import IOKit.ps
import notify

/// Keeps the Mac from going to sleep by itself while a session works. The screen may still
/// go dark.
@MainActor
final class KeepAwake {
    private var assertion: IOPMAssertionID?

    private let onAC: () -> Bool
    private var active = false
    private var shift: NightShiftState?
    private var nightRequested = false
    private var notification: Int32 = -1

    init(onAC: (() -> Bool)? = nil) {
        self.onAC = onAC ?? {
            guard let snapshot = IOPSCopyPowerSourcesInfo()?.takeRetainedValue(),
                  let source = IOPSGetProvidingPowerSourceType(snapshot)?.takeUnretainedValue() else { return false }
            return source as String == kIOPMACPowerKey
        }
        if onAC == nil {
            notify_register_dispatch(kIOPSNotifyPowerSource, &notification, .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.powerChanged() }
            }
        }
    }

    deinit {
        if notification >= 0 { notify_cancel(notification) }
        if let assertion { IOPMAssertionRelease(assertion) }
    }

    var isHeld: Bool { assertion != nil }

    func update(_ active: Bool, night: NightOverviewResponse? = nil) {
        self.active = active
        shift = night?.shift?.state
        nightRequested = night?.nightKeepAwake == true
        powerChanged()
    }

    func powerChanged() {
        let shouldHold = NightPowerPolicy.shouldHoldAwake(
            isOnACPower: onAC(), hasActiveWork: active, nightKeepAwake: nightRequested, shiftState: shift
        )
        if shouldHold, assertion == nil {
            var id = IOPMAssertionID(0)
            let result = IOPMAssertionCreateWithName(
                kIOPMAssertionTypePreventUserIdleSystemSleep as CFString,
                IOPMAssertionLevel(kIOPMAssertionLevelOn),
                Copy.Validation.hypergravityIsWorking as CFString,
                &id
            )
            if result == kIOReturnSuccess { assertion = id }
        } else if !shouldHold, let held = assertion {
            IOPMAssertionRelease(held)
            assertion = nil
        }
    }
}
