import AppKit
import SwiftUI
import UpdateKit

@MainActor
enum FirstInstall {
    static func confirm(_ offer: Applications.Offer, destination: URL, first: Bool, asked: Bool,
                        remember: () async throws -> Void,
                        present: (Sure) async throws -> Bool) async throws -> Bool {
        if first {
            guard !asked else { return false }
            try await remember()
        }
        let yes = try await present(Copy.Updates.install(offer, location: PathWords.short(destination.path)))
        return yes && offer != .older && offer != .foreign
    }

    static func prepare(_ plan: Applications, choice: Applications.Offer, session: UpdateSession,
                        first: Bool) async throws -> InstalledCopy {
        let progress = NSWindow(contentViewController: NSHostingController(rootView:
            InstallProgress(installing: choice == .install)
        ))
        progress.styleMask = [.titled, .fullSizeContentView]
        progress.titlebarAppearsTransparent = true
        progress.isReleasedWhenClosed = false
        let parent = first ? nil : NSApp.keyWindow ?? NSApp.mainWindow
        if let parent {
            parent.beginSheet(progress, completionHandler: nil)
        } else {
            progress.center()
            progress.makeKeyAndOrderFront(nil)
        }
        defer {
            if let parent { parent.endSheet(progress) }
            else { progress.close() }
        }
        let copy = try await Task.detached { try session.installInApplications(plan, choice: choice) }.value
        try Task.checkCancellation()
        return copy
    }
}

struct InstallProgress: View {
    let installing: Bool

    var body: some View {
        HStack {
            ProgressView().controlSize(.small)
            Text(installing ? Copy.Updates.installing : Copy.Updates.opening)
        }.padding(24)
    }
}
