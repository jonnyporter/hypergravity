// words: draft
enum ScreenWords {
    static var remote: String { tr("MacCheck.remote", "Remote desktop") }
    static var remoteDetail: String { tr("MacCheck.remoteDetail", "View the screen or control the pointer and keyboard from this phone.") }
    static var direct: String { tr("MacCheck.direct", "Touch") }
    static var trackpad: String { tr("MacCheck.trackpad", "Trackpad") }
    static var padHelp: String { tr("MacCheck.padHelp", "Swipe to aim. Tap to click. Hold for a right-click or drag. Scroll with two fingers.") }
    static var viewOnly: String { tr("MacCheck.viewOnly", "View only. On your computer, open Settings in Hypergravity. Under Connection, choose See and control for this phone.") }
    static var controlReady: String { tr("MacCheck.controlReady", "Use your computer’s pointer and keyboard from this phone. Confirm each time. Tap Stop to disconnect.") }
    static var checking: String { tr("MacCheck.checking", "Checking the computer…") }
    static var preparing: String { tr("MacCheck.preparing", "Setting up…") }
    static var verifying: String { tr("MacCheck.verifying", "Confirm it’s you on this phone.") }
    static var connecting: String { tr("MacCheck.connecting", "Waiting for the computer’s screen…") }
    static var viewing: String { tr("MacCheck.viewing", "View only. Pinch to zoom.") }
    static var takeControl: String { tr("MacCheck.takeControl", "Control screen") }
    static var keyboard: String { tr("MacCheck.keyboard", "Type") }
    static var hideKeyboard: String { tr("MacCheck.hideKeyboard", "Hide keyboard") }
    static var command: String { tr("MacCheck.command", "Cmd") }
    static var shift: String { tr("MacCheck.shift", "Shift") }
    static var nextTap: String { tr("MacCheck.nextTap", "Hold for the next tap.") }
    static var gestures: String { tr("MacCheck.gestures", "Tap or double-tap. Hold to right-click or drag. Swipe to scroll. Pinch to zoom. Cmd and Shift apply to one tap.") }
    static var secure: String { tr("MacCheck.secure", "This field or dialog needs someone at the computer.") }
    static var unresponsive: String { tr("MacCheck.unresponsive", "The app took too long. Check the screen before trying again.") }
    static var permissions: String { tr("MacCheck.permissions", "Check Screen Recording and Accessibility on the computer.") }
    static var view: String { tr("MacCheck.view", "View screen") }
    static var prepare: String { tr("MacCheck.prepare", "Set up viewing") }
    static var setup: String { tr("MacCheck.setup", "Set up this phone first. You’ll choose what it can do on the computer.") }
    static var setupMac: String { tr("MacCheck.setupMac", "On your computer, choose See or See and control in the pairing window or in Settings › Connection. Confirm access there.") }
    static var pairingNote: String { tr("MacCheck.pairingNote", "Choose how this phone can use your screen. You can change this in Settings › Connection.") }
    static var verifyRemote: String { tr("MacCheck.verifyRemote", "Before you leave, turn off Wi-Fi on your phone and try Remote desktop. Keep this computer awake and unlocked.") }
    static var controlAllowed: String { tr("MacCheck.controlAllowed", "Screen Recording and Accessibility are allowed.") }
    static var viewAllowed: String { tr("MacCheck.viewAllowed", "Screen Recording is allowed. This phone can only view.") }
    static var allowHands: String { tr("MacCheck.allowHands", "Allow Hypergravity Hands in System Settings, then return here.") }
    static var relayOnline: String { tr("MacCheck.relayOnline", "Relay connected") }
    static var relayOffline: String { tr("MacCheck.relayOffline", "Relay offline. Check your connection before leaving.") }
    static var phoneIntro: String { tr("MacCheck.phoneIntro", "Set up remote desktop while you’re at your computer. Approve this phone there. You’ll confirm on your phone each time you connect.") }
    static var phoneTest: String { tr("MacCheck.phoneTest", "Test remote desktop") }
    static var phoneNext: String { tr("MacCheck.phoneNext", "Continue setup") }
    static var phoneReady: String { tr("MacCheck.phoneReady", "Your computer allows remote control. Try it over cellular before leaving.") }
    static var phoneFailed: String { tr("MacCheck.phoneFailed", "Couldn’t prepare this phone. Check that you have a passcode and try again.") }
    static var setupPhone: String { tr("MacCheck.preparePhone", "Open Hypergravity on this phone. If setup doesn’t appear, open Remote desktop and tap Set up viewing.") }
    static var untilQuit: String { tr("MacCheck.untilQuit", "Access ends when Hypergravity closes.\nUpdates restart the app. Choose access again here.") }
    static var saved: String { tr("MacCheck.saved", "This computer remembers your choice. You can turn it off here.") }
    static var allowScreen: String { tr("MacCheck.allowScreen", "Allow Screen Recording") }
    static var allowInput: String { tr("MacCheck.allowInput", "Allow Accessibility") }
    static var record: String { tr("MacCheck.record", "Allow screen recording for Hypergravity Hands on your computer.") }
    static var access: String { tr("MacCheck.access", "Allow Accessibility for Hypergravity Hands on the computer to use the keyboard and pointer.") }
    static var settings: String { tr("MacCheck.settings", "Computer screen") }
    static var off: String { tr("MacCheck.off", "Off") }
    static var see: String { tr("MacCheck.see", "See") }
    static var control: String { tr("MacCheck.control", "See and control") }
    static var confirmMac: String { tr("MacCheck.confirmMac", "Allow this phone to use your computer screen.") }
    static var confirmPhone: String { tr("MacCheck.confirmPhone", "See the screen of your computer.") }
    static var confirmControl: String { tr("MacCheck.confirmControl", "Control your computer from this phone.") }
    static var failed: String { tr("MacCheck.failed", "Couldn’t start. Check access in Hypergravity on the computer and try again.") }
    static var changed: String { tr("MacCheck.changed", "Couldn’t change access. Check the pairing and try again.") }
    static var unavailable: String { tr("MacCheck.unavailable", "Can’t check access. Restart Hypergravity on the computer.") }
    static var stopped: String { tr("MacCheck.stopped", "Screen sharing ended.") }
    static var busyScreen: String { tr("MacCheck.busyScreen", "A phone is already viewing this computer.") }
    static var expired: String { tr("MacCheck.expired", "It’s been an hour. Start again?") }
    static var away: String { tr("MacCheck.away", "The phone lost contact with the computer.") }
    static var stop: String { tr("MacCheck.stop", "Stop") }
    static var allow: String { tr("MacCheck.allow", "Allow screen access") }
    static var check: String { tr("MacCheck.check", "Computer check") }
    static var here: String { tr("MacCheck.here", "See what needs you on this computer.") }
    static var locked: String { tr("MacCheck.locked", "This computer is locked. You can’t see its screen or unlock it from here.") }
    static var available: String { tr("MacCheck.available", "You can still read conversations, answer questions and start work.") }
    static var unlocked: String { tr("MacCheck.unlocked", "The computer is unlocked.") }
    static var unknown: String { tr("MacCheck.unknown", "Can’t tell whether the computer is locked. Check again before viewing.") }
    static var question: String { tr("MacCheck.question", "Your computer may be waiting for an answer.") }
    static var battery: String { tr("MacCheck.battery", "Running on battery.") }
    static var shut: String { tr("MacCheck.shut", "The lid is closed.") }
    static var low: String { tr("MacCheck.low", "Disk nearly full. Less than 5 GB left.") }
    static var good: String { tr("MacCheck.good", "Everything else looks good.") }
    static var waiting: String { tr("MacCheck.waiting", "Waiting for you") }
    static var work: String { tr("MacCheck.work", "Open work") }
    static var retry: String { tr("MacCheck.retry", "Check again") }
    static var update: String { tr("MacCheck.update", "Update Hypergravity on the computer to check it here.") }
    static var offline: String { tr("MacCheck.offline", "Can’t reach it. Check that it’s awake and connected.") }
    static var denied: String { tr("MacCheck.denied", "This phone needs full access. Review it on the computer.") }
}
