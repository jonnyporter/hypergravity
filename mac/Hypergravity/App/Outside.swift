import AppKit

/// Other apps on this Mac: the Finder, Terminal, the editor for a file.
@MainActor
enum Outside {
    static func showInFinder(_ path: String) {
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
    }

    /// Opens the file with the app that is set for its kind. Programs and scripts that would
    /// run instead of open go to a text editor.
    static func openInEditor(_ path: String) {
        let file = URL(fileURLWithPath: path)
        let workspace = NSWorkspace.shared
        let isProgram = FileManager.default.isExecutableFile(atPath: path) && !DroppedFiles.isFolder(file)
        let runners = ["com.apple.Terminal", "com.googlecode.iterm2"]
        let opener = workspace.urlForApplication(toOpen: file)
        let runs = opener.flatMap { Bundle(url: $0)?.bundleIdentifier }.map(runners.contains) ?? true
        if !isProgram, !runs, let opener {
            workspace.open([file], withApplicationAt: opener, configuration: NSWorkspace.OpenConfiguration())
        } else if let editor = workspace.urlForApplication(withBundleIdentifier: "com.apple.TextEdit") {
            workspace.open([file], withApplicationAt: editor, configuration: NSWorkspace.OpenConfiguration())
        }
    }

    static func openTerminal(in folder: String) {
        guard let terminal = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.Terminal") else { return }
        NSWorkspace.shared.open([URL(fileURLWithPath: folder)], withApplicationAt: terminal, configuration: NSWorkspace.OpenConfiguration())
    }

    static func open(_ page: URL) { NSWorkspace.shared.open(page) }

    /// Opens Privacy & Security -> Files and Folders in System Settings when macOS blocks a folder.
    static func openPrivacyFilesAndFolders() {
        #if !HG_TESTING
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_FilesAndFolders") {
            NSWorkspace.shared.open(url)
        }
        #endif
    }

    /// Where a person lets Hypergravity Hands work in other apps, or see their windows.
    static func openComputerPermission(_ name: String) {
        #if !HG_TESTING
        let pane = name == "screen" ? "Privacy_ScreenCapture" : "Privacy_Accessibility"
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)") {
            NSWorkspace.shared.open(url)
        }
        #endif
    }

    /// Opens Notifications in System Settings when macOS blocks alerts from this app.
    static func openNotificationsSettings() {
        #if !HG_TESTING
        if let url = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension") {
            NSWorkspace.shared.open(url)
        }
        #endif
    }
}
