import Foundation

extension FileManager {
    // Foundation may return the login user's folder even when the helper has a private TMPDIR.
    package var gitScratch: URL {
        if let path = ProcessInfo.processInfo.environment["TMPDIR"], path.hasPrefix("/") {
            return URL(fileURLWithPath: path, isDirectory: true)
        }
        return temporaryDirectory
    }
}
