import Foundation

/// Media commands forwarded from `MPRemoteCommandCenter` on iPhone.
enum HeadphoneCommand: String, CaseIterable, Equatable, Sendable {
    case play
    case pause
    case togglePlayPause = "toggle_play_pause"
    case nextTrack = "next_track"
    case previousTrack = "previous_track"
    case stop
    case like
    case dislike
    case bookmark
}

/// Queue operations permitted from headphones. Intentionally excludes any approval, denial, or
/// answer case so headphone taps can never act on a decision.
enum HeadphoneAction: Equatable, Sendable {
    case toggleReadAloud
    case startReadAloud
    case stopReadAloud
    case putAside
    case goBack
    case ignore

    static func resolve(
        _ command: HeadphoneCommand,
        isQueueOpen: Bool,
        isSpeaking: Bool = false
    ) -> HeadphoneAction {
        guard isQueueOpen else { return .ignore }
        switch command {
        case .play:
            return isSpeaking ? .stopReadAloud : .startReadAloud
        case .pause, .stop:
            return isSpeaking ? .stopReadAloud : .ignore
        case .togglePlayPause:
            return .toggleReadAloud
        case .nextTrack:
            return .putAside
        case .previousTrack:
            return .goBack
        case .like, .dislike, .bookmark:
            return .ignore
        }
    }

    @discardableResult
    static func apply(
        _ command: HeadphoneCommand,
        to queue: inout DecisionQueue,
        isQueueOpen: Bool,
        isSpeaking: Bool = false
    ) -> HeadphoneAction {
        guard isQueueOpen, !queue.isEmpty else { return .ignore }
        let action = resolve(command, isQueueOpen: isQueueOpen, isSpeaking: isSpeaking)
        switch action {
        case .putAside:
            queue.putAside()
        case .goBack:
            queue.goBack()
        case .toggleReadAloud, .startReadAloud, .stopReadAloud, .ignore:
            break
        }
        return action
    }
}
