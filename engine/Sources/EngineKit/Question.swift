import DeckelCore
import Foundation

/// One line from the helper. What a question needs depends on `do`.
struct Question: Decodable, Sendable {
    var id: Int?
    var `do`: String
    var path: String?
    var paths: [String]?
    /// Those of `paths` that are different since the last time.
    var changed: [String]?
    var target: String?
    var from: String?
    var tip: String?
    var files: [String]?
    var ignored: [String]?
    /// A folder or a branch to compare with.
    var other: String?
    var piece: String?
    var check: String?
    var name: String?
    var command: String?
    /// Below the root of the repository.
    var folder: String?
    /// Rules for `sandbox-exec`. In them, FOLDER is where the files of the check are, and SCRATCH a place for everything else.
    var sandbox: String?
    /// The mark of the content that a check was asked about.
    var tree: String?
    var state: String?
    var label: String?
    /// Scoped undo of a restore: skips requiring every selected path to still exist.
    var isUndo: Bool?
    /// Seconds since 1970, for what happened between two moments.
    var since: Double?
    var until: Double?
    var pid: Int32?
    var startedAt: String?
    var force: Bool?
    /// How long it may take at most. What was found until then is the answer.
    var seconds: Double?
}

/// Something that a person can run into has a word for it, since the helper has the sentences. The others are mistakes of
/// whoever asked.
struct Trouble: LocalizedError {
    enum Why: String, Encodable {
        case noFolder = "no_folder"
        case noCommit = "no_commit"
        case noCheck = "no_check"
        case notOurs = "not_ours"
        case outside
        case notComparable = "not_comparable"
        case notRunning = "not_running"
        case noState = "no_state"
        case treeChanged = "tree_changed"
    }

    var why: Why?
    var errorDescription: String?

    init(_ words: String, _ why: Why? = nil) { (errorDescription, self.why) = (words, why) }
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
            throw Trouble("The folder is not there any more.", .noFolder)
        }
        return path
    }

    func needed(_ value: String?, _ what: String) throws -> String {
        guard let value, !value.isEmpty else { throw Trouble("This question needs \(what).") }
        return value
    }
}
