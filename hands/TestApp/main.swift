import AppKit
import Presence

// HandsTestApp [--corner <0 to 7>] [--regular] [--on-top] [--rows <number>] [--folder <path>]
// An app with every kind of control, for the tests of the hands. It runs only while nobody is at this Mac, and ends when
// somebody comes back. It opens behind all other windows, never comes to the front, makes no sound, and says on its
// output what really happened in it. It ends with its input.

signal(SIGPIPE, SIG_IGN)
let arguments = CommandLine.arguments

guard FreeMac.isFree else {
    Report.did("somebody is here")
    exit(75)
}

func given(_ name: String) -> String? { arguments.firstIndex(of: name).flatMap { $0 + 1 < arguments.count ? arguments[$0 + 1] : nil } }

MainActor.assumeIsolated {
    let app = QuietApplication.shared
    // An app of this kind has no place in the Dock. The tests of menus also try the usual kind.
    app.setActivationPolicy(arguments.contains("--regular") ? .regular : .accessory)
    let test = TestApp(
        corner: given("--corner").flatMap(Int.init) ?? 0, isOnTop: arguments.contains("--on-top"),
        rows: given("--rows").flatMap(Int.init) ?? 500, folder: given("--folder").map { URL(fileURLWithPath: $0) }
    )
    app.delegate = test
    app.mainMenu = test.makeMenu()

    Thread.detachNewThread {
        while let line = readLine() {
            DispatchQueue.main.async { MainActor.assumeIsolated { test.answer(line) } }
        }
        exit(0)
    }
    // Whatever happens to a test, the app does not stay.
    Thread.detachNewThread {
        Thread.sleep(forTimeInterval: 240)
        exit(3)
    }
    // If somebody comes back, or if it is ever in front, it ends at once. Then the person has the screen as they left it.
    Thread.detachNewThread {
        var last = 0.0
        while true {
            guard let idle = FreeMac.idle, idle >= last else { exit(76) }
            last = idle
            // Only the trial of taking over the Mac may bring it to the front.
            if !CommandLine.arguments.contains("--in-front"), NSWorkspace.shared.frontmostApplication?.processIdentifier == getpid() { exit(4) }
            usleep(10_000)
        }
    }
    app.run()
}
