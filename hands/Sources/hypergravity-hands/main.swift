import AppKit
import HandsKit

// hypergravity-hands [--only <app>] [--with-parent]
// Works in the windows of other apps, for the helper of Hypergravity. One question per line comes in, one answer per
// line goes out, and it ends with its input. `--only` is for tests: nothing but this app exists then. `--with-parent`
// is for tests too: it keeps the permissions of the program that started it.

signal(SIGPIPE, SIG_IGN)
let arguments = CommandLine.arguments

guard Own.mayWork else {
    FileHandle.standardOutput.write(Data("{\"error\":\"Only Hypergravity may start this.\"}\n".utf8))
    exit(1)
}

if !arguments.contains("--with-parent"), !arguments.contains("--again"), !Own.isResponsible {
    Own.startAgain(arguments + ["--again"])
}

let only = arguments.firstIndex(of: "--only").flatMap { $0 + 1 < arguments.count ? arguments[$0 + 1] : nil }

MainActor.assumeIsolated {
    let app = NSApplication.shared
    // No place in the Dock, no menus, never in front.
    app.setActivationPolicy(.accessory)
    let hands = Hands(only: only) { FileHandle.standardOutput.write($0) }
    Thread.detachNewThread {
        while let line = readLine(strippingNewline: true) {
            if !line.isEmpty { hands.take(Data(line.utf8)) }
        }
        exit(0)
    }
    app.run()
}
