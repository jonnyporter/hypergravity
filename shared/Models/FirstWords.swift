import SwiftUI

/// The first message of a conversation on its way to the Mac. It stands where it will stand, at once, so nothing looks lost
/// while the helper needs a moment. The box holds the words until they have arrived and only does not show them twice.
struct FirstWords: Equatable, Sendable {
    let message: ChatMessage
    var isOnItsWay = true

    init(_ text: String, pictures: [String] = [], audio: AudioPayload? = nil) {
        message = ChatMessage(
            id: "first-words", sessionID: "", role: .user, content: text, imageDataURLs: pictures,
            audioClips: audio.map { [AudioClip(id: $0.id, mime: $0.mime, durationSeconds: $0.durationSeconds, sizeBytes: $0.sizeBytes)] } ?? []
        )
    }

    /// What the box shows of what it holds: only what has been typed since.
    func shown(of draft: String) -> String {
        guard isOnItsWay, !message.content.isEmpty, draft.hasPrefix(message.content) else { return draft }
        let since = draft.dropFirst(message.content.count)
        return since.isEmpty || since.first == "\n" ? String(since.dropFirst()) : draft
    }

    /// What it holds once `typed` is what it shows.
    func holding(_ typed: String, instead draft: String) -> String {
        guard shown(of: draft) != draft else { return typed }
        return typed.isEmpty ? message.content : message.content + "\n" + typed
    }

    func shown(of pictures: [String]) -> [String] { isOnItsWay && pictures == message.imageDataURLs ? [] : pictures }
}

extension FirstWords? {
    func inBox(_ draft: Binding<String>) -> Binding<String> {
        guard let words = self else { return draft }
        return Binding { words.shown(of: draft.wrappedValue) } set: { draft.wrappedValue = words.holding($0, instead: draft.wrappedValue) }
    }

    func inBox(_ pictures: Binding<[String]>) -> Binding<[String]> {
        guard let words = self else { return pictures }
        return Binding { words.shown(of: pictures.wrappedValue) } set: {
            // The box tells what it shows. That it shows none for now is no reason to forget them.
            if $0 != words.shown(of: pictures.wrappedValue) { pictures.wrappedValue = $0 }
        }
    }
}
