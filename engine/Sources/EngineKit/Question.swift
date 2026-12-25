import DeckelCore
import Foundation

/// One line from the helper. What a question needs depends on `do`.
struct Question: Decodable, Sendable {
    var id: Int?
    var `do`: String
    var path: String?
    var paths: [String]?
    var target: String?
    var from: String?
    var tip: String?
    var files: [String]?
    /// A folder or a branch to compare with.
    var other: String?
    var piece: String?
    var check: String?
    var name: String?
    var command: String?
    /// Below the root of the repository.
    var folder: String?
    /// Rules for `sandbox-exec`, with FOLDER for the place where a check may write.
    var sandbox: String?
    /// The mark of the content that a check was asked about.
    var tree: String?
    var state: String?
    var label: String?
    /// Seconds since 1970, for what happened between two moments.
    var since: Double?
    var until: Double?
    var pid: Int32?
    var startedAt: String?
    var force: Bool?
}

/// A sentence for the person.
struct Trouble: LocalizedError {
    var errorDescription: String?
    init(_ words: String) { errorDescription = words }
}

extension Question {
    /// The folder that was asked about, if it is still there.
    func place() throws -> String {
        guard let path, path.hasPrefix("/") else { throw Trouble("This question needs a folder.") }
        return try Self.existing(path)
    }

    static func existing(_ path: String) throws -> String {
        var isDirectory: ObjCBool = false
        guard FileManager.default.fileExists(atPath: path, isDirectory: &isDirectory), isDirectory.boolValue else {
            throw Trouble("The folder is not there any more.")
        }
        return path
    }

    func needed(_ value: String?, _ what: String) throws -> String {
        guard let value, !value.isEmpty else { throw Trouble("This question needs \(what).") }
        return value
    }
}
