import AppKit

/// LM Studio, which runs the models. It is an app of its own and stays one.
enum LMStudio {
    static let downloadPage = URL(string: "https://lmstudio.ai/download")!
    private static let bundleID = "ai.elementlabs.lmstudio"

    /// Tests set HYPERGRAVITY_LM_STUDIO_APP to a path, or to "none".
    static var app: URL? {
        if let path = ProcessInfo.processInfo.environment["HYPERGRAVITY_LM_STUDIO_APP"] {
            return path == "none" ? nil : URL(fileURLWithPath: path)
        }
        return NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundleID)
    }

    @MainActor
    static func open() {
        guard let app else {
            NSWorkspace.shared.open(downloadPage)
            return
        }
        NSWorkspace.shared.openApplication(at: app, configuration: NSWorkspace.OpenConfiguration())
    }
}

/// What stands between the person and an answer, seen from the models' side.
enum ModelServer: Equatable, Sendable {
    /// Nothing was asked yet.
    case unknown
    case notInstalled
    /// Installed, but its server does not answer.
    case closed
    /// The address in the settings points to another machine, and that does not answer.
    case farAway(String)
    /// It answers, but there is no model on the disk.
    case noModels
    case noneLoaded
    case ready

    static func read(status: ServerStatus?, models: [ModelInfo], address: String?, isInstalled: Bool) -> ModelServer {
        guard let status else { return .unknown }
        if status.lmStudioOnline {
            if !status.loadedModels.isEmpty || models.contains(where: \.loaded) { return .ready }
            return models.isEmpty ? .noModels : .noneLoaded
        }
        if let address, let host = URL(string: address)?.host(), !ConnectionConfig.isLoopbackHost(host) {
            return .farAway(host)
        }
        return isInstalled ? .closed : .notInstalled
    }
}
