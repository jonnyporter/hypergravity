import Foundation

enum VoiceComposerPolicy {
    enum AudioSendPath: Equatable, Sendable {
        case plain
        case withAudio
        case blockedUnsupportedAudio
    }

    enum LocaleRecoveryOption: Equatable, Sendable {
        case downloadLanguage
        case openSettings
    }

    /// Keeps `Record audio` disabled for imported phone sessions and any worker without `accepts_audio`.
    static func canRecordAudio(
        worker: Worker?,
        agents: [AgentInfo],
        models: [ModelInfo] = [],
        isImportedPhoneSession: Bool
    ) -> Bool {
        guard !isImportedPhoneSession, let worker else { return false }
        return worker.acceptsAudio(agents: agents, models: models)
    }

    static func sendPath(hasAudioClip: Bool, acceptsAudio: Bool) -> AudioSendPath {
        guard hasAudioClip else { return .plain }
        return acceptsAudio ? .withAudio : .blockedUnsupportedAudio
    }

    static func canSend(
        draft: String,
        pictureCount: Int,
        pinCount: Int = 0,
        isAddingPictures: Bool,
        hasAudioClip: Bool,
        acceptsAudio: Bool,
        agentID: String
    ) -> Bool {
        let hasWords = !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return !isAddingPictures && canSend(hasTextOrImages: hasWords || pictureCount > 0 || pinCount > 0,
            hasAudioClip: hasAudioClip, acceptsAudio: acceptsAudio, agentID: agentID)
    }

    static func canSend(hasTextOrImages: Bool, hasAudioClip: Bool, acceptsAudio: Bool, agentID: String) -> Bool {
        guard VoiceControlState.canSend(to: agentID) else { return false }
        switch sendPath(hasAudioClip: hasAudioClip, acceptsAudio: acceptsAudio) {
        case .plain: return hasTextOrImages
        case .withAudio: return true
        case .blockedUnsupportedAudio: return false
        }
    }

    static func canUndoCleanup(
        receipt: DictationCleanupReceipt?,
        currentDraft: String
    ) -> Bool {
        guard let receipt, receipt.didChange else { return false }
        return currentDraft == receipt.appliedDraft
    }

    /// Older systems only offer Settings.
    static func missingLocaleActions(supportsInAppDownload: Bool) -> [LocaleRecoveryOption] {
        supportsInAppDownload ? [.downloadLanguage, .openSettings] : [.openSettings]
    }

    static func lastReadableMessage(in messages: [ChatMessage]) -> ChatMessage? {
        messages.last { message in
            message.role == .assistant
                && !message.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }
    }

    static func hasMorningReportContent(_ report: SpeechScript.MorningReport?) -> Bool {
        guard let report else { return false }
        if !report.ready.isEmpty || !report.needsYou.isEmpty || !report.notDone.isEmpty { return true }
        if let reason = report.stopReason, !SpeechScript.answer(reason).isEmpty { return true }
        guard let cost = report.cost else { return false }
        return SpeechScript.spokenCost(cost) != nil
    }
}

/// Single-use handoff for an audio clip recorded in `NewSessionScreen` before opening its `ChatScreen`.
struct VoiceClipHandoff: Equatable, Sendable {
    private(set) var sessionID: String?
    private(set) var clip: AudioPayload?

    mutating func put(_ clip: AudioPayload, for sessionID: String) {
        self.sessionID = sessionID
        self.clip = clip
    }

    mutating func take(for sessionID: String, acceptsAudio: Bool) -> AudioPayload? {
        guard self.sessionID == sessionID, let clip else { return nil }
        self.sessionID = nil
        self.clip = nil
        return acceptsAudio ? clip : nil
    }

    mutating func clear() {
        sessionID = nil
        clip = nil
    }
}
