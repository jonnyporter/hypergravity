import AppKit
import SwiftUI
import UpdateKit

/// Ask before starting the helper, so the two copies never start it together.
@MainActor
enum FirstInstall {
    static let asked = "AskedToInstallInApplications"

    static var plan: Applications? {
        let bundle = Bundle.main
        guard let info = bundle.infoDictionary,
              let keys = info["HGUpdateKeys"] as? [String: String],
              let number = info["HGUpdateNumber"] as? Int, number > 0,
              let address = info["HGUpdateURL"] as? String, UpdateRelease.secureURL(address) != nil,
              ["active", "spare"].allSatisfy({ Data(base64Encoded: keys[$0] ?? "")?.count == 32 }) else {
            return nil
        }
        return Applications(source: bundle.bundleURL, system: URL(filePath: "/Applications"),
                            personal: FileManager.default.homeDirectoryForCurrentUser.appending(path: "Applications"))
    }

    static func confirm(_ plan: Applications, defaults: UserDefaults, installed: Bool = false,
                        present: (Sure) async throws -> Bool) async -> Bool {
        guard !defaults.bool(forKey: asked) else { return false }
        let location = PathWords.short(plan.destination.path)
        let proposal = installed
            ? Sure(title: Copy.Install.present, action: Copy.Install.open,
                   facts: [location, Copy.Install.then], undo: Copy.Install.unchanged,
                   reversible: false, destructive: false)
            : Sure(title: Copy.Install.question, action: Copy.Install.install,
                   facts: [location, Copy.Install.then],
                   undo: Copy.Install.original, reversible: false, destructive: false)
        defaults.set(true, forKey: asked)
        return (try? await present(proposal)) == true
    }

    static func offer(_ plan: Applications) async -> Bool {
        guard let window = NSApp.keyWindow ?? NSApp.mainWindow, window.isVisible,
              let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String else { return false }
        do {
            let (identity, status) = try await Task.detached {
                let identity = try InstallIdentity.running()
                return (identity, plan.status(running: build, verifiedBuild: identity.verifiedBuild))
            }.value
            if status == .older || status == .occupied {
                UserDefaults.standard.set(true, forKey: asked)
                showProblem(in: window, older: status == .older)
                return false
            }
            let installed = status == .installed
            let accepted = await confirm(plan, defaults: .standard, installed: installed) {
                try await SurePrompt($0).ask() != nil
            }
            guard accepted else { return false }
            let progress = NSWindow(contentViewController: NSHostingController(rootView:
                HStack {
                    ProgressView().controlSize(.small)
                    Text(installed ? Copy.Install.opening : Copy.Install.installing)
                }.padding(24)
            ))
            progress.styleMask = [.titled, .fullSizeContentView]
            progress.titlebarAppearsTransparent = true
            progress.isReleasedWhenClosed = false
            window.beginSheet(progress, completionHandler: nil)
            defer { window.endSheet(progress) }
            let destination = try await Task.detached {
                if installed {
                    guard plan.status(running: build, verifiedBuild: identity.verifiedBuild) == .installed else {
                        throw Applications.Problem.changed
                    }
                    return plan.destination
                }
                return try plan.install(verify: identity.verify)
            }.value
            try Task.checkCancellation()
            let config = NSWorkspace.OpenConfiguration()
            config.createsNewApplicationInstance = true
            config.promptsUserIfNeeded = false
            let running = try await NSWorkspace.shared.openApplication(at: destination, configuration: config)
            guard !running.isTerminated, running.processIdentifier != getpid(),
                  running.bundleURL?.resolvingSymlinksInPath().path == destination.resolvingSymlinksInPath().path else {
                throw Applications.Problem.changed
            }
            return true
        } catch {
            showProblem(in: window, older: false)
            return false
        }
    }

    private static func showProblem(in window: NSWindow, older: Bool) {
        let alert = NSAlert()
        alert.messageText = older ? Copy.Install.older : Copy.Install.failed
        alert.informativeText = older ? Copy.Install.drag : Copy.Install.manual
        alert.beginSheetModal(for: window, completionHandler: nil)
    }
}

struct InstallSettings: View {
    @AppStorage(FirstInstall.asked) private var asked = false

    var body: some View {
        if FirstInstall.plan != nil {
            HStack {
                MacRowText(title: Copy.Install.updates, note: asked ? Copy.Install.need : Copy.Install.next)
                Spacer()
                if asked {
                    Button(Copy.Install.again) { asked = false }
                        .buttonStyle(.macPill(isFilled: false, height: 28))
                }
            }
            .frame(minHeight: 50)
            .overlay(alignment: .top) { Rule() }
        }
    }
}
