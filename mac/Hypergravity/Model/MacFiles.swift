import Foundation

extension OpenFiles {
    /// The files of this Mac, over the same connection as everything else.
    static func onMac(_ client: APIClient) -> OpenFiles {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
        let drafts = support.map { FileDrafts(folder: $0.appending(path: "Hypergravity/Drafts")) }
        let look: (FileKey) -> CodeLook = { CodeLook.of($0.path, ColorStore.shared.palette) }
        #if HG_TESTING
        if ProcessInfo.processInfo.environment["HYPERGRAVITY_MADE_UP_FILES"] != nil {
            return OpenFiles(MadeUpFiles.example, MadeUpEnv.example, drafts: drafts, look: look)
        }
        #endif
        let calls = FilesCalls(client)
        return OpenFiles(calls, calls, drafts: drafts, look: look)
    }
}
