import AppKit
import HandsKit

// hypergravity-hands [--only <app>] [--with-parent]
// Works in the windows of other apps, for the helper of Hypergravity. One question per line comes in, one answer per
// line goes out, and it ends with its input. `--only` is for tests: nothing but this app exists then. `--with-parent`
// is for tests too: it keeps the permissions of the program that started it.

signal(SIGPIPE, SIG_IGN)
let arguments = CommandLine.arguments

func refuse() -> Never {
    FileHandle.standardOutput.write(Data("{\"error\":\"Only Hypergravity may start this.\"}\n".utf8))
    exit(1)
}

guard Own.mayWork else { refuse() }
let only = arguments.firstIndex(of: "--only").flatMap { $0 + 1 < arguments.count ? arguments[$0 + 1] : nil }

switch Own.start(only: only, withParent: arguments.contains("--with-parent"),
                 again: arguments.contains("--again"), responsible: Own.isResponsible) {
case .refuse: refuse()
case .restart:
    Own.startAgain(arguments + ["--again"])
    refuse()
case .work: break
}

MainActor.assumeIsolated {
    let app = NSApplication.shared
    // No place in the Dock, no menus, never in front.
    app.setActivationPolicy(.accessory)
    let read: @Sendable (Data) -> Void
    let close: @Sendable () -> Void
    if arguments.contains("--screen") {
        guard only == nil, Own.mayShareScreen else { refuse() }
        let owner = ScreenOwner { FileHandle.standardOutput.write($0) }
        read = { owner.take($0) }
        close = { DispatchQueue.main.sync { owner.close() } }
    } else {
        let hands = Hands(only: only) { FileHandle.standardOutput.write($0) }
        read = { hands.take($0) }
        close = {}
    }
    Thread.detachNewThread {
        while let line = readLine(strippingNewline: true) {
            if !line.isEmpty { read(Data(line.utf8)) }
        }
        close()
        exit(0)
    }
    app.run()
}
