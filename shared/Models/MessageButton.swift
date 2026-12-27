import Foundation

/// What the one round button of a message box does at the moment. While somebody works and nothing
/// new is written it stops them, so nobody has to look for that elsewhere.
enum MessageButton: Equatable, Sendable {
    case send
    /// Somebody works, so the message waits for its turn.
    case queue
    case stop

    init(row: WorkRow?, hasDraft: Bool, canSteer: Bool = false) {
        if canSteer {
            self = .queue
        } else if !hasDraft, row?.next?.action == .stop {
            self = .stop
        } else {
            self = .send
        }
    }

    var title: String {
        switch self {
        case .send: return Copy.Screen.labelSend
        case .queue: return Copy.Screen.labelQueue
        case .stop: return Copy.Row.stopSpoken
        }
    }
}
