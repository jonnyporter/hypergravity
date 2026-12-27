/// Snapshot the visible prompts while browsing so incoming messages cannot move the cursor.
struct PromptHistory {
    private var prompts: [String] = []
    private var index = 0

    var original: String? { prompts.first }

    mutating func move(older: Bool, atStart: Bool, draft: String, messages: [ChatMessage]) -> String? {
        if index == 0 {
            guard older, atStart else { return nil }
            let earlier = messages.reversed().compactMap { message -> String? in
                guard message.role == .user || message.role == .steer,
                      message.asked == nil, !message.content.isEmpty else { return nil }
                return message.content
            }
            guard !earlier.isEmpty else { return nil }
            prompts = [draft] + earlier
        } else {
            prompts[index] = draft
        }
        index = older ? min(index + 1, prompts.count - 1) : index - 1
        let result = prompts[index]
        if index == 0 { prompts = [] }
        return result
    }

    /// What stays in the box once `sent` has arrived. Typing goes on while a message is on
    /// its way, and what was sent must not come back with it to be sent a second time.
    mutating func afterSend(_ draft: String, sent: String) -> String {
        if draft == sent { return afterSend() }
        // Only text added after it: "Run" must not eat the start of "Running".
        guard !sent.isEmpty, draft.hasPrefix(sent), draft.dropFirst(sent.count).first?.isWhitespace == true
        else { return draft }
        self = Self()
        return String(draft.dropFirst(sent.count).drop(while: \.isWhitespace))
    }

    mutating func afterSend() -> String {
        let result = original ?? ""
        self = Self()
        return result
    }
}
