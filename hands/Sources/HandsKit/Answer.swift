import Foundation

/// What a step did, and how the window looks after it.
struct StepAnswer: Codable {
    /// action, value, text, keys, click, drag, wheel, menu, open or nothing
    var how: String
    var changed: Bool
    /// The window as it is now. If a window came up that has to be answered first, it is that one.
    var state: WindowState?
    var notes: [Note] = []
    /// What the keys stand for.
    var means: Meaning?
    var choices: [Choice]?
    /// The step was interrupted when it had begun already. Nobody knows how much of it was done, so it must not simply be
    /// done again. An error means that nothing was done.
    var cut: Cut?

    /// `secret`: the next field was one for a password, so the rest was not typed.
    enum Cut: String, Codable { case person, locked, stopped, secret }

    /// Things worth knowing that can't be seen in the window.
    enum Note: String, Codable {
        /// The app came to the front by itself. The person has theirs back.
        case cameToFront = "came_to_front"
        /// Its window came up over the others for a moment.
        case raised
        /// The app made something else of what was written.
        case changedByApp = "changed_by_app"
        /// The command was switched off, so probably nothing happened.
        case disabled
        case windowClosed = "window_closed"
        case appClosed = "app_closed"
        /// The app took the drag as a drag of files or rows, and it may have ended somewhere else.
        case systemDrag = "system_drag"
        /// No word changed, but the picture did.
        case looksDifferent = "looks_different"
        /// The text was not found, or was still there, when the time was over.
        case timeOver = "time_over"
    }
}

/// What pressing keys stands for, so that somebody can decide about it before.
struct Meaning: Codable, Equatable {
    /// button, menu, text, move or unknown
    var what: String
    var thing: Int?
    var name: String?
    var path: [String]?
    /// The command takes from the clipboard or puts something there.
    var clipboard: Bool?
}

/// One entry of a menu.
struct Choice: Codable, Equatable {
    var title: String
    var keys: String?
    /// disabled, on, more (it has entries of its own)
    var states: [String]
}

struct TextAnswer: Codable {
    var text: String
    var length: Int
}

struct FoundAnswer: Codable {
    var things: [Thing]
    var isComplete: Bool
    enum CodingKeys: String, CodingKey { case things, isComplete = "is_complete" }
}

struct PictureAnswer: Codable {
    /// A JPEG in base64.
    var picture: String
    /// Its width and height, and how many of its points are one point of the window.
    var size: [Int]
    var scale: Double
    /// How many passwords, and pages that don't say what is in them, were blacked out.
    var hidden: Int
    /// The mark of the window that the picture shows.
    var mark: String
}

struct PermissionsAnswer: Codable {
    var accessibility: Bool
    var screen: Bool
    /// Whether the permissions belong to this program, and not to the one that started it.
    var isOwn: Bool
    var system: String
    enum CodingKeys: String, CodingKey { case accessibility, screen, isOwn = "is_own", system }
}

struct AppsAnswer: Codable { var apps: [AppInfo] }
struct DoneAnswer: Codable { var done = true }

/// Writes lines, one at a time, from any thread.
final class Voice: @unchecked Sendable {
    private let lock = NSLock()
    private let write: @Sendable (Data) -> Void

    init(write: @escaping @Sendable (Data) -> Void) { self.write = write }

    private struct Good<Answer: Encodable>: Encodable { var id: Int; var ok: Answer }
    private struct Bad: Encodable { var id: Int; var error: Trouble }

    func answer(_ id: Int, _ result: Result<any Encodable, any Error>) {
        switch result {
        case .success(let answer): say(good(id, answer))
        case .failure(let error): say(Bad(id: id, error: error as? Trouble ?? Trouble(.notPossible, error.localizedDescription)))
        }
    }

    private func good(_ id: Int, _ answer: some Encodable) -> any Encodable { Good(id: id, ok: answer) }

    func say(_ what: any Encodable) {
        let coder = JSONEncoder()
        coder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        guard let data = try? coder.encode(what) else { return }
        lock.lock()
        defer { lock.unlock() }
        write(data + Data([10]))
    }
}

extension Watch.Event: Encodable {
    private enum Key: String, CodingKey { case event, by, session, sessions, app, window }

    func encode(to encoder: any Encoder) throws {
        var box = encoder.container(keyedBy: Key.self)
        switch self {
        case .stopped(let by, let sessions):
            try box.encode("stopped", forKey: .event)
            try box.encode(by, forKey: .by)
            try box.encode(sessions, forKey: .sessions)
        case .person(let session, let app, let window):
            try box.encode("person", forKey: .event)
            try box.encode(session, forKey: .session)
            try box.encode(app, forKey: .app)
            try box.encode(window, forKey: .window)
        case .cameToFront(let app):
            try box.encode("came_to_front", forKey: .event)
            try box.encode(app, forKey: .app)
        case .locked: try box.encode("locked", forKey: .event)
        case .unlocked: try box.encode("unlocked", forKey: .event)
        }
    }
}
