import Foundation

/// Why something was not done. The helper goes by `why`, the text is for the record.
public struct Trouble: Error, Codable, Sendable, Equatable {
    public enum Why: String, Codable, Sendable {
        /// macOS has not allowed it yet.
        case noPermission = "no_permission"
        /// The screen is locked, or another person is signed in.
        case locked
        /// Somebody ended the work. It goes on only after `go_on`.
        case stopped
        /// The person works in this window right now.
        case person
        /// No yes was given for this app.
        case notAllowed = "not_allowed"
        /// This app or this part of it is never offered.
        case never
        case noApp = "no_app"
        case noWindow = "no_window"
        /// The thing with this number is not there any more.
        case gone
        /// The thing is there, but it is not what it was when somebody decided about it.
        case changed
        /// A password or the like. The person fills it in.
        case secret
        /// The thing cannot do this.
        case notPossible = "not_possible"
        /// The app does not answer.
        case busy
        /// A password is being typed somewhere, so macOS keeps all keys to itself.
        case secureInput = "secure_input"
        /// The question makes no sense.
        case unclear
    }

    public var why: Why
    public var text: String

    public init(_ why: Why, _ text: String) {
        self.why = why
        self.text = text
    }
}
