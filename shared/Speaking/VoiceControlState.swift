import Foundation

/// Input mode selected for the shared microphone control.
enum MicMode: String, CaseIterable, Equatable, Sendable {
    case dictate
    case recordAudio = "record_audio"

    var title: String {
        switch self {
        case .dictate: return Copy.Speaking.modeDictate
        case .recordAudio: return Copy.Speaking.modeRecordAudio
        }
    }
}

/// Distinguishes short tap-to-toggle dictation from press-and-hold capture.
enum MicGesture {
    static let holdThreshold: TimeInterval = 0.25

    enum Action: Equatable, Sendable {
        case toggle
        case stopHold
    }

    static func releaseAction(pressDuration: TimeInterval) -> Action {
        pressDuration > holdThreshold ? .stopHold : .toggle
    }
}

/// Why microphone listening is being requested.
/// Barge-in and microphone activation are only permitted for explicit user actions.
enum ListeningOrigin: Equatable, Sendable {
    case userDictateTap
    case userDictateHold
    case userVoiceAnswer
    case userSlingshot
    case automatic

    var isUserInitiated: Bool {
        self != .automatic
    }
}

/// Tracks speaking and listening state so barge-in never fires without explicit user-initiated listening.
struct BargeInGate: Equatable, Sendable {
    private(set) var isSpeaking = false
    private(set) var isListeningUserInitiated = false

    mutating func beginSpeaking() -> Bool {
        isSpeaking = true
        // Starting speech playback must never open the microphone.
        return false
    }

    mutating func stopSpeaking() {
        isSpeaking = false
    }

    /// Starts listening only for explicit user-initiated origins.
    /// Returns `true` when active speech playback should be interrupted immediately.
    mutating func beginListening(origin: ListeningOrigin) -> Bool {
        guard origin.isUserInitiated else { return false }
        isListeningUserInitiated = true
        let shouldInterrupt = isSpeaking
        if shouldInterrupt {
            isSpeaking = false
        }
        return shouldInterrupt
    }

    mutating func stopListening() {
        isListeningUserInitiated = false
    }

    /// Returns `true` only when speech energy should interrupt active TTS during user-initiated listening.
    mutating func speechEnergyDetected() -> Bool {
        guard isListeningUserInitiated && isSpeaking else { return false }
        isSpeaking = false
        return true
    }
}

/// Typed errors shared across dictation, audio clip recording, and read-aloud output.
enum VoiceControlError: Equatable, Sendable {
    enum RecoveryAction: Equatable, Sendable {
        case openSettings
        case downloadLanguage(identifier: String)
        case dismiss
    }

    case microphoneDenied
    case speechPermissionDenied
    case speechUnavailable
    case missingLanguage(name: String, identifier: String)
    case audioUnsupported
    case audioTooLarge
    case audioTooLong
    case messageTooLarge
    case recordingFailed
    case dictationFailed
    case offlineSpeechUnavailable
    case offlinePhraseTooLong
    case offlineSpeechInterrupted
    case noVoiceAvailable

    var message: String {
        switch self {
        case .microphoneDenied: return Copy.Speaking.micDenied
        case .speechPermissionDenied: return Copy.Speaking.speechDenied
        case .speechUnavailable: return Copy.Speaking.micUnavailable
        case let .missingLanguage(name, _): return Copy.Speaking.missingLanguage(name)
        case .audioUnsupported: return Copy.Speaking.audioUnsupported
        case .audioTooLarge: return Copy.Speaking.audioTooLarge
        case .audioTooLong: return Copy.Speaking.audioTooLong
        case .messageTooLarge: return Copy.Speaking.messageTooLarge
        case .recordingFailed: return Copy.Speaking.recordingFailed
        case .dictationFailed: return Copy.Speaking.dictationFailed
        case .offlineSpeechUnavailable:
            return tr("Dictation.unavailable", "Couldn’t load Whisper. Check the language and model in Voice settings, or select Apple.")
        case .offlinePhraseTooLong:
            return tr("Dictation.tooLong", "That phrase was too long. Nothing was sent. Pause between shorter phrases.")
        case .offlineSpeechInterrupted:
            return tr("Dictation.interrupted", "Dictation was interrupted. Nothing was sent. Check your microphone and try again.")
        case .noVoiceAvailable: return Copy.Speaking.noVoiceAvailable
        }
    }

    var recoveryAction: RecoveryAction? {
        switch self {
        case .microphoneDenied, .speechPermissionDenied:
            return .openSettings
        case let .missingLanguage(_, identifier):
            return .downloadLanguage(identifier: identifier)
        case .speechUnavailable, .audioUnsupported, .audioTooLarge, .audioTooLong,
             .messageTooLarge, .recordingFailed, .dictationFailed, .noVoiceAvailable,
             .offlineSpeechUnavailable, .offlinePhraseTooLong, .offlineSpeechInterrupted:
            return .dismiss
        }
    }
}

enum MicPhase: Equatable, Sendable {
    case idle
    case preparing(String)
    case listening(holdTriggered: Bool, dictionaryActive: Bool)
    case recording(startedAt: Date, durationSeconds: Double)
    case reading
    case failed(VoiceControlError)

    var statusText: String? {
        switch self {
        case .idle:
            return nil
        case let .preparing(text):
            return text
        case let .listening(holdTriggered, dictionaryActive):
            if holdTriggered { return Copy.Speaking.releaseHint }
            return dictionaryActive ? Copy.Speaking.listeningWithDictionary : Copy.Speaking.listening
        case let .recording(_, durationSeconds):
            return "\(Copy.Speaking.recordingAudio), \(VoiceControlState.formattedDuration(durationSeconds))"
        case .reading:
            return Copy.Speaking.readingAloud
        case let .failed(error):
            return error.message
        }
    }
}

/// Tracks active audio owners so stopping one component never deactivates another's shared session.
struct AudioSessionArbitrator: Equatable, Sendable {
    enum Owner: Hashable, Sendable {
        case speechInput
        case speechOutput
        case audioRecorder
    }

    enum DeactivationAction: Equatable, Sendable {
        case none
        case switchToPlayback
        case deactivate
    }

    private(set) var activeOwners: Set<Owner> = []

    var needsCaptureCategory: Bool {
        activeOwners.contains(.speechInput) || activeOwners.contains(.audioRecorder)
    }

    var isActive: Bool { !activeOwners.isEmpty }

    /// True when no other capture owner is active, so setting category/mode will not clobber it.
    func shouldConfigureCaptureCategory(for owner: Owner) -> Bool {
        let others = activeOwners.subtracting([owner])
        return !others.contains(.speechInput) && !others.contains(.audioRecorder)
    }

    /// Marks `owner` active and returns `true` when the shared session should use play-and-record.
    mutating func acquire(_ owner: Owner) -> Bool {
        activeOwners.insert(owner)
        return needsCaptureCategory
    }

    /// Removes `owner` and returns `true` only when no other owner still holds the session.
    mutating func release(_ owner: Owner) -> Bool {
        activeOwners.remove(owner)
        return activeOwners.isEmpty
    }

    /// Removes `owner` and reports whether to leave the session, switch back to playback, or deactivate.
    mutating func releaseAction(for owner: Owner) -> DeactivationAction {
        let hadCapture = needsCaptureCategory
        activeOwners.remove(owner)
        if activeOwners.isEmpty {
            return .deactivate
        }
        if hadCapture && !needsCaptureCategory {
            return .switchToPlayback
        }
        return .none
    }
}

/// Accumulates finalized `SpeechAnalyzer` segments alongside the current volatile segment.
struct SpeechTranscriptAccumulator: Equatable, Sendable {
    private var finalizedSegments: [String] = []
    private var volatileSegment = ""

    mutating func reset() {
        finalizedSegments.removeAll()
        volatileSegment = ""
    }

    mutating func record(segment: String, isFinal: Bool) {
        let trimmed = segment.trimmingCharacters(in: .whitespacesAndNewlines)
        if isFinal {
            if !trimmed.isEmpty {
                finalizedSegments.append(trimmed)
            }
            volatileSegment = ""
        } else {
            volatileSegment = trimmed
        }
    }

    func transcript(for origin: ListeningOrigin) -> String {
        if origin == .userVoiceAnswer && !volatileSegment.isEmpty { return "" }
        return combined
    }

    var combined: String {
        var parts = finalizedSegments
        if !volatileSegment.isEmpty {
            parts.append(volatileSegment)
        }
        return parts.joined(separator: " ")
    }
}

/// Captures the exact raw dictation transcript so `Undo cleanup` restores it without loss.
struct DictationCleanupReceipt: Equatable, Sendable {
    let rawTranscript: String
    let cleanedTranscript: String
    let previousDraft: String
    let appliedDraft: String

    var didChange: Bool { cleanedTranscript != rawTranscript }
}

/// Pure decision model for Mac and iPhone voice controls, shared without any view dependency.
struct VoiceControlState: Equatable, Sendable {
    var mode: MicMode = .dictate
    var phase: MicPhase = .idle
    var attachedClip: AudioPayload?
    var lastCleanup: DictationCleanupReceipt?
    var bargeInGate = BargeInGate()

    var canUndoCleanup: Bool { lastCleanup?.didChange == true }

    var error: VoiceControlError? {
        if case let .failed(err) = phase { return err }
        return nil
    }

    static func canRecordAudio(acceptsAudio: Bool, isImportedPhoneSession: Bool) -> Bool {
        acceptsAudio && !isImportedPhoneSession
    }

    static func canSend(to agentID: String) -> Bool {
        agentID != Worker.phone
    }

    static func sendBlockMessage(for agentID: String) -> String? {
        agentID == Worker.phone ? Copy.Speaking.importedPhoneNote : nil
    }

    static func shouldInterruptSpeechOnListeningStart(origin: ListeningOrigin) -> Bool {
        origin.isUserInitiated
    }

    static func mayOpenMicrophone(origin: ListeningOrigin, isReadingAloud: Bool) -> Bool {
        _ = isReadingAloud
        return origin.isUserInitiated
    }

    static func formattedDuration(_ seconds: Double) -> String {
        let clamped = seconds.isFinite ? max(0, Int(min(seconds, AudioPayload.maxDurationSeconds).rounded(.down))) : 0
        let minutes = clamped / 60
        let remainder = clamped % 60
        return String(format: "%d:%02d", minutes, remainder)
    }

    @discardableResult
    mutating func setMode(
        _ newMode: MicMode,
        acceptsAudio: Bool,
        isImportedPhoneSession: Bool
    ) -> Bool {
        if newMode == .recordAudio,
           !Self.canRecordAudio(acceptsAudio: acceptsAudio, isImportedPhoneSession: isImportedPhoneSession) {
            mode = .dictate
            phase = .failed(.audioUnsupported)
            return false
        }
        mode = newMode
        if case .failed = phase {
            phase = .idle
        }
        return true
    }

    mutating func syncCapabilities(acceptsAudio: Bool, isImportedPhoneSession: Bool) {
        if mode == .recordAudio,
           !Self.canRecordAudio(acceptsAudio: acceptsAudio, isImportedPhoneSession: isImportedPhoneSession) {
            mode = .dictate
        }
    }

    func isAttachedClipUnsupported(acceptsAudio: Bool) -> Bool {
        attachedClip != nil && !acceptsAudio
    }

    /// Cleans a finalized transcript with `DictationCleaner`, appends it to `baseDraft`,
    /// and saves the raw transcript for `Undo cleanup`. Never triggers sending.
    mutating func applyDictationTranscript(
        _ rawTranscript: String,
        baseDraft: String,
        dictionary: DictationDictionary
    ) -> String {
        let cleanup = DictationCleaner.clean(rawTranscript, dictionary: dictionary)
        let applied = Self.joining(base: baseDraft, addition: cleanup.cleaned)
        if !rawTranscript.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            lastCleanup = DictationCleanupReceipt(
                rawTranscript: cleanup.raw,
                cleanedTranscript: cleanup.cleaned,
                previousDraft: baseDraft,
                appliedDraft: applied
            )
        }
        return applied
    }

    /// Restores the exact raw transcript before filler stripping and dictionary formatting.
    mutating func undoLastCleanup(currentDraft: String) -> String? {
        guard let receipt = lastCleanup,
              receipt.didChange,
              currentDraft == receipt.appliedDraft else {
            return nil
        }
        lastCleanup = nil
        return Self.joining(base: receipt.previousDraft, addition: receipt.rawTranscript)
    }

    mutating func clearCleanupUndo() {
        lastCleanup = nil
    }

    @discardableResult
    mutating func attachClip(_ clip: AudioPayload, acceptsAudio: Bool) -> Bool {
        guard acceptsAudio else {
            phase = .failed(.audioUnsupported)
            return false
        }
        if clip.exceedsSizeLimit {
            phase = .failed(.audioTooLarge)
            return false
        }
        if clip.exceedsDurationLimit {
            phase = .failed(.audioTooLong)
            return false
        }
        attachedClip = clip
        phase = .idle
        return true
    }

    mutating func removeClip() {
        attachedClip = nil
        if case .failed = phase {
            phase = .idle
        }
    }

    func validateBeforeSend(
        content: String,
        images: [String],
        acceptsAudio: Bool
    ) -> VoiceControlError? {
        if attachedClip != nil && !acceptsAudio {
            return .audioUnsupported
        }
        do {
            _ = try SessionSocket.encodeValidatedEvent(
                .sendMessage(content: content, images: images, audio: attachedClip)
            )
            return nil
        } catch let error as ClientEventValidationError {
            switch error {
            case .audioClipTooLarge: return .audioTooLarge
            case .audioClipTooLong: return .audioTooLong
            case .frameTooLarge: return .messageTooLarge
            }
        } catch {
            return .recordingFailed
        }
    }

    mutating func clearError() {
        if case .failed = phase {
            phase = .idle
        }
    }

    private static func joining(base: String, addition: String) -> String {
        guard !addition.isEmpty else { return base }
        guard !base.isEmpty else { return addition }
        if base.last?.isWhitespace == true {
            return base + addition
        }
        return base + " " + addition
    }
}
