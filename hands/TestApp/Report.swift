import Foundation

/// Tells the test what really happened, on a way that has nothing to do with what the hands can read.
@MainActor
enum Report {
    static func say(_ what: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: what, options: [.sortedKeys]) else { return }
        FileHandle.standardOutput.write(data + Data("\n".utf8))
    }

    static func did(_ what: String, _ more: [String: Any] = [:]) {
        say(more.merging(["did": what]) { _, new in new })
    }
}
