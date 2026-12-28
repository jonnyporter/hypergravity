// words: draft
enum ScreenWords {
    static var checking: String { tr("MacCheck.checking", "Checking the Mac…") }
    static var preparing: String { tr("MacCheck.preparing", "Setting up…") }
    static var verifying: String { tr("MacCheck.verifying", "Confirm it’s you on this phone.") }
    static var connecting: String { tr("MacCheck.connecting", "Waiting for the Mac’s screen…") }
    static var viewing: String { tr("MacCheck.viewing", "View only. Pinch to zoom.") }
    static var takeControl: String { tr("MacCheck.takeControl", "Control screen") }
    static var keyboard: String { tr("MacCheck.keyboard", "Type") }
    static var hideKeyboard: String { tr("MacCheck.hideKeyboard", "Hide keyboard") }
    static var command: String { tr("MacCheck.command", "Cmd") }
    static var shift: String { tr("MacCheck.shift", "Shift") }
    static var nextTap: String { tr("MacCheck.nextTap", "Hold for the next tap.") }
    static var gestures: String { tr("MacCheck.gestures", "Tap or double-tap. Hold to right-click or drag. Swipe to scroll. Pinch to zoom. Cmd and Shift apply to one tap.") }
    static var secure: String { tr("MacCheck.secure", "This field or dialog needs someone at the Mac.") }
    static var unresponsive: String { tr("MacCheck.unresponsive", "The app took too long. Check the screen before trying again.") }
    static var permissions: String { tr("MacCheck.permissions", "Check Screen Recording and Accessibility on the Mac.") }
    static var view: String { tr("MacCheck.view", "View screen") }
    static var prepare: String { tr("MacCheck.prepare", "Set up viewing") }
    static var setup: String { tr("MacCheck.setup", "Set up this phone first. You’ll choose what it can do on the Mac.") }
    static var setupMac: String { tr("MacCheck.setupMac", "Open Hypergravity on the Mac. In Settings, open Connection. Choose screen access for this phone.") }
    static var setupPhone: String { tr("MacCheck.setupPhone", "On this phone, open Mac check and tap Set up viewing.") }
    static var untilQuit: String { tr("MacCheck.untilQuit", "Access ends when Hypergravity closes.\nUpdates restart the app. Choose access again here.") }
    static var saved: String { tr("MacCheck.saved", "This Mac remembers your choice. You can turn it off here.") }
    static var allowScreen: String { tr("MacCheck.allowScreen", "Allow Screen Recording") }
    static var allowInput: String { tr("MacCheck.allowInput", "Allow Accessibility") }
    static var record: String { tr("MacCheck.record", "Allow Screen Recording for Hypergravity Hands on the Mac. macOS may ask again each month.") }
    static var access: String { tr("MacCheck.access", "Allow Accessibility for Hypergravity Hands on the Mac to use the keyboard and pointer.") }
    static var settings: String { tr("MacCheck.settings", "Mac screen") }
    static var off: String { tr("MacCheck.off", "Off") }
    static var see: String { tr("MacCheck.see", "See") }
    static var control: String { tr("MacCheck.control", "See and control") }
    static var confirmMac: String { tr("MacCheck.confirmMac", "Allow this phone to use your Mac screen.") }
    static var confirmPhone: String { tr("MacCheck.confirmPhone", "See the screen of your Mac.") }
    static var confirmControl: String { tr("MacCheck.confirmControl", "Control your Mac from this phone.") }
    static var failed: String { tr("MacCheck.failed", "Couldn’t start. Check access in Hypergravity on the Mac and try again.") }
    static var changed: String { tr("MacCheck.changed", "Couldn’t change access. Check the pairing and try again.") }
    static var unavailable: String { tr("MacCheck.unavailable", "Can’t check access. Restart Hypergravity on the Mac.") }
    static var stopped: String { tr("MacCheck.stopped", "Screen sharing ended.") }
    static var busyScreen: String { tr("MacCheck.busyScreen", "A phone is already viewing this Mac.") }
    static var expired: String { tr("MacCheck.expired", "It’s been an hour. Start again?") }
    static var away: String { tr("MacCheck.away", "The phone lost contact with the Mac.") }
    static var stop: String { tr("MacCheck.stop", "Stop") }
    static var allow: String { tr("MacCheck.allow", "Allow screen access") }
    static var check: String { tr("MacCheck.check", "Mac check") }
    static var here: String { tr("MacCheck.here", "See what needs you on this Mac.") }
    static var locked: String { tr("MacCheck.locked", "This Mac is locked. You can’t see its screen or unlock it from here.") }
    static var available: String { tr("MacCheck.available", "You can still read conversations, answer questions and start work.") }
    static var unlocked: String { tr("MacCheck.unlocked", "The Mac is unlocked.") }
    static var unknown: String { tr("MacCheck.unknown", "Can’t tell whether the Mac is locked. Check again before viewing.") }
    static var question: String { tr("MacCheck.question", "macOS may be waiting for an answer.") }
    static var battery: String { tr("MacCheck.battery", "Running on battery.") }
    static var shut: String { tr("MacCheck.shut", "The lid is closed.") }
    static var low: String { tr("MacCheck.low", "Disk nearly full. Less than 5 GB left.") }
    static var good: String { tr("MacCheck.good", "Everything else looks good.") }
    static var waiting: String { tr("MacCheck.waiting", "Waiting for you") }
    static var work: String { tr("MacCheck.work", "Open work") }
    static var retry: String { tr("MacCheck.retry", "Check again") }
    static var update: String { tr("MacCheck.update", "Update Hypergravity on the Mac to check it here.") }
    static var offline: String { tr("MacCheck.offline", "Can’t reach the Mac. Check that it’s awake and connected.") }
    static var denied: String { tr("MacCheck.denied", "This phone needs full access. Review it on the Mac.") }
}
