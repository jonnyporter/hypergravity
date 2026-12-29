import Foundation

/// One line that comes in: `{"id": 7, "do": "press", "session": "a", "app": "com.apple.TextEdit", "window": 1, "thing": 4}`.
/// Everything but `id` and `do` depends on what is asked.
public struct Question: Decodable, Sendable {
    public var id: Int
    public var `do`: String
    /// Whose work it is. Every session has its own yes for each app.
    public var session: String?
    /// The name that macOS has for an app, such as `com.apple.TextEdit`.
    public var app: String?
    /// Only needed when an app runs twice.
    public var pid: Int32?
    public var window: Int?
    public var thing: Int?
    /// A place in the window, from its top left, for things that have no words.
    public var at: [Double]?
    /// What was there when it was decided. If it is something else now, nothing happens.
    public var expect: Expected?
    public var text: String?
    public var path: [String]?
    public var option: String?
    public var keys: String?
    /// `append` for write, and `say` for keys and choose: say what it would do, and do nothing.
    public var how: String?
    /// Press twice.
    public var times: Int?
    public var to: Target?
    public var pages: Double?
    public var seconds: Double?
    public var gone: Bool?
    public var file: String?
    public var url: String?
    public var search: String?
    public var ask: String?
    public var on: Bool?
    /// With `watch`: this session takes over the Mac. It works in front of the person, who ends that with the mouse or a key.
    public var front: Bool?
    /// Live uses a separate pointer. Between messages only that pointer and Stop stay on.
    public var live: Bool?
    public var idle: Bool?
    /// Non-strict proactive mode in Slingshot: allows dev/editor/AI apps while keeping password/bank/OS-auth apps closed.
    public var relaxed: Bool?
    /// Includes the last step of an app_do with several steps.
    public var batch: Bool?
    public var handOver: Bool?
    /// The person allowed the clipboard for this.
    public var clipboard: Bool?
    /// More steps follow at once, and the next one looks for itself whether its thing is there. So nobody waits longer than
    /// needed after one that opens nothing, such as writing into a field.
    public var quick: Bool?
    /// The longest side of a picture.
    public var most: Int?
    /// What the badge and the menu say.
    public var words: Words?

    public struct Expected: Decodable, Sendable, Equatable {
        public var role: String?
        public var name: String?
        public var site: String?
        /// The `mark` of the window that a person said yes to.
        public var mark: String?
    }

    public struct Words: Decodable, Sendable, Equatable {
        public var badge: String
        public var stop: String
    }

    /// Another thing, a place, or a word such as `down`.
    public enum Target: Decodable, Sendable, Equatable {
        case thing(Int), place(Double, Double), word(String)

        public init(from decoder: any Decoder) throws {
            let box = try decoder.singleValueContainer()
            if let number = try? box.decode(Int.self) {
                self = .thing(number)
            } else if let place = try? box.decode([Double].self), place.count == 2 {
                self = .place(place[0], place[1])
            } else {
                self = .word(try box.decode(String.self))
            }
        }
    }
}
