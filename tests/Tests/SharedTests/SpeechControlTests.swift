import AVFAudio
import Foundation
import Testing
@testable import Shared

struct SpeakingProtocolTests {
    @Test func agentModelAcceptsAudioDefaultsFalseAndRoundTrips() throws {
        let legacy = try JSONDecoder().decode(
            AgentInfo.Model.self,
            from: Data(#"{"id":"sonnet","name":"Sonnet","efforts":["low","high"]}"#.utf8)
        )
        #expect(!legacy.acceptsAudio)

        let audioCapable = try JSONDecoder().decode(
            AgentInfo.Model.self,
            from: Data(#"{"id":"voice-1","name":"Voice 1","efforts":[],"accepts_audio":true}"#.utf8)
        )
        #expect(audioCapable.acceptsAudio)
        let roundTripped = try JSONDecoder().decode(AgentInfo.Model.self, from: JSONEncoder().encode(audioCapable))
        #expect(roundTripped == audioCapable)

        let malformed = try Made.decode(AgentInfo.Model.self, [
            "id": "bad",
            "name": "Bad",
            "accepts_audio": "yes",
        ])
        #expect(!malformed.acceptsAudio)

        let agent = AgentInfo(
            id: "codex",
            name: "Codex",
            models: [audioCapable, legacy],
            defaultModel: "voice-1"
        )
        #expect(Worker(agentID: "codex", modelID: "voice-1").acceptsAudio(agents: [agent]))
        #expect(Worker(agentID: "codex", modelID: Worker.anyModel).acceptsAudio(agents: [agent]))
        #expect(!Worker(agentID: "codex", modelID: "sonnet").acceptsAudio(agents: [agent]))
        #expect(!Worker(agentID: Worker.local, modelID: "voice-1").acceptsAudio(agents: [agent]))
        #expect(!Worker(agentID: Worker.phone, modelID: "apple-foundation").acceptsAudio(agents: [agent]))
    }

    @Test func phoneAgentMapsToIPhoneInNameWorkspaceAndOriginLabel() throws {
        #expect(AgentInfo.name(of: "phone", in: []) == "iPhone")

        let imported = try Made.session("s-phone-1", with: [
            "agent_id": "phone",
            "model_id": "apple-foundation",
            "workspace_path": "/Users/sam/.hypergravity/phone-sessions",
            "origin_label": "  Apple\u{2019}s model on iPhone  ",
        ])
        #expect(imported.isImportedPhone)
        #expect(imported.workspaceName == "iPhone")
        #expect(imported.originLabel == "Apple\u{2019}s model on iPhone")

        let roundTripped = try JSONDecoder().decode(SessionSummary.self, from: JSONEncoder().encode(imported))
        #expect(roundTripped.originLabel == "Apple\u{2019}s model on iPhone")
        #expect(roundTripped.workspaceName == "iPhone")

        let legacy = try Made.session("s-legacy")
        #expect(!legacy.isImportedPhone)
        #expect(legacy.originLabel == nil)
        #expect(legacy.workspaceName == "fieldnotes")

        let blankOrigin = try Made.session("s-blank", with: ["agent_id": "phone", "origin_label": "   "])
        #expect(blankOrigin.originLabel == nil)
        #expect(blankOrigin.workspaceName == "iPhone")
    }

    @Test func chatMessageAudioClipsDecodeKindlyAndRoundTrip() throws {
        let legacyJSON = #"{"id":"m1","session_id":"s1","role":"user","content":"Hello"}"#
        let legacy = try JSONDecoder().decode(ChatMessage.self, from: Data(legacyJSON.utf8))
        #expect(legacy.audioClips.isEmpty)

        let withClipJSON = """
        {
          "id": "m2",
          "session_id": "s1",
          "role": "user",
          "content": "",
          "audio_clips": [
            {"id": "c1", "mime": "audio/mp4", "duration_seconds": 12.5, "size_bytes": 48123},
            {"duration_seconds": 3.0}
          ]
        }
        """
        let withClip = try JSONDecoder().decode(ChatMessage.self, from: Data(withClipJSON.utf8))
        #expect(withClip.audioClips == [
            AudioClip(id: "c1", mime: "audio/mp4", durationSeconds: 12.5, sizeBytes: 48_123),
        ])

        let roundTripped = try JSONDecoder().decode(ChatMessage.self, from: JSONEncoder().encode(withClip))
        #expect(roundTripped.audioClips == withClip.audioClips)
    }

    @Test func clientEventOmitsNilAudioAndEnforcesClipAndTwelveMBFrameCaps() throws {
        let plainData = try SessionSocket.encodeValidatedEvent(
            .sendMessage(content: "Hello", images: [])
        )
        let plainObj = try #require(JSONSerialization.jsonObject(with: plainData) as? [String: Any])
        #expect(plainObj["audio"] == nil)

        let validClip = AudioPayload(
            id: "clip-1",
            rawData: Data(repeating: 0x01, count: 128),
            durationSeconds: 4.5
        )
        let audioData = try SessionSocket.encodeValidatedEvent(
            .steer(content: "", mode: .queue, images: [], audio: validClip)
        )
        let audioObj = try #require(JSONSerialization.jsonObject(with: audioData) as? [String: Any])
        let audioDict = try #require(audioObj["audio"] as? [String: Any])
        #expect(audioDict["id"] as? String == "clip-1")
        #expect(audioDict["mime"] as? String == "audio/mp4")
        #expect(audioDict["size_bytes"] as? Int == 128)
        #expect(audioDict["data"] as? String == Data(repeating: 0x01, count: 128).base64EncodedString())

        // A 5 MB raw clip (~6.7 MB base64, under the 12 MB frame cap) must still be rejected from the event alone.
        let fiveMBBase64 = String(repeating: "A", count: ((5 * 1024 * 1024 + 2) / 3) * 4)
        let tooLargeClip = AudioPayload(
            id: "clip-big",
            dataBase64: fiveMBBase64,
            durationSeconds: 10,
            sizeBytes: 5 * 1024 * 1024
        )
        #expect(throws: ClientEventValidationError.audioClipTooLarge) {
            try SessionSocket.encodeValidatedEvent(
                .sendMessage(content: "", images: [], audio: tooLargeClip)
            )
        }
        #expect(throws: ClientEventValidationError.audioClipTooLarge) {
            try SessionSocket.encodeValidatedEvent(
                .steer(content: "", mode: .queue, images: [], audio: tooLargeClip)
            )
        }

        let tooLongBase64Clip = AudioPayload(
            id: "clip-b64",
            dataBase64: String(repeating: "A", count: AudioPayload.maxBase64Bytes + 4),
            durationSeconds: 10,
            sizeBytes: 100
        )
        #expect(throws: ClientEventValidationError.audioClipTooLarge) {
            try SessionSocket.encodeValidatedEvent(
                .sendMessage(content: "", images: [], audio: tooLongBase64Clip)
            )
        }

        let tooLongClip = AudioPayload(
            id: "clip-long",
            dataBase64: "AAAA",
            durationSeconds: 600,
            sizeBytes: 3
        )
        #expect(throws: ClientEventValidationError.audioClipTooLong) {
            try SessionSocket.encodeValidatedEvent(
                .sendMessage(content: "", images: [], audio: tooLongClip)
            )
        }
        #expect(throws: ClientEventValidationError.audioClipTooLong) {
            try SessionSocket.encodeValidatedEvent(
                .steer(content: "", mode: .interrupt, images: [], audio: tooLongClip)
            )
        }

        let nanClip = AudioPayload(
            id: "clip-nan",
            dataBase64: "AAAA",
            durationSeconds: .nan,
            sizeBytes: 3
        )
        #expect(nanClip.exceedsDurationLimit)

        // A valid 4 MB clip fits cleanly under the 12 MB frame cap.
        let maxClip = AudioPayload(
            id: "clip-4mb",
            dataBase64: String(repeating: "A", count: AudioPayload.maxBase64Bytes),
            durationSeconds: AudioPayload.maxDurationSeconds,
            sizeBytes: AudioPayload.maxRawBytes
        )
        let maxClipEncoded = try SessionSocket.encodeValidatedEvent(
            .sendMessage(content: "Listen", images: [], audio: maxClip)
        )
        #expect(maxClipEncoded.count < SessionSocket.maxOutgoingFrameBytes)

        // Adding a large image pushing total serialized JSON past 12 MB must fail.
        let largeImage = String(repeating: "B", count: 7 * 1024 * 1024)
        #expect(throws: ClientEventValidationError.self) {
            try SessionSocket.encodeValidatedEvent(
                .sendMessage(content: "Listen", images: [largeImage], audio: maxClip)
            )
        }

        // Exact boundary check: 12 MB passes, 12 MB + 1 byte fails.
        let overhead = try SessionSocket.encodeValidatedEvent(.sendMessage(content: "", images: [])).count
        let exactContent = String(repeating: "x", count: SessionSocket.maxOutgoingFrameBytes - overhead)
        let exactData = try SessionSocket.encodeValidatedEvent(.sendMessage(content: exactContent, images: []))
        #expect(exactData.count == SessionSocket.maxOutgoingFrameBytes)

        let overByOne = exactContent + "y"
        do {
            _ = try SessionSocket.encodeValidatedEvent(.sendMessage(content: overByOne, images: []))
            Issue.record("expected frameTooLarge at 12 MB + 1 byte")
        } catch ClientEventValidationError.frameTooLarge(let bytes, let limit) {
            #expect(bytes == SessionSocket.maxOutgoingFrameBytes + 1)
            #expect(limit == SessionSocket.maxOutgoingFrameBytes)
        }
    }

    @Test func outgoingEventsPreserveBothAttachmentsAndAudioAndRejectEmpty() throws {
        let clip = AudioPayload(id: "c-both", rawData: Data(repeating: 0x05, count: 32), durationSeconds: 1.5)
        let attachment = MessageAttachment(
            kind: .window,
            title: "Editor",
            source: "window:Xcode",
            text: "let x = 1"
        )

        #expect(SessionSocket.outgoingSendMessageEvent(content: "  ", images: []) == nil)
        #expect(SessionSocket.outgoingSteerEvent(content: "", mode: .queue, images: []) == nil)

        let audioOnlySend = try #require(
            SessionSocket.outgoingSendMessageEvent(content: " ", images: [], attachments: [], audio: clip)
        )
        let audioOnlyObj = try #require(
            JSONSerialization.jsonObject(with: SessionSocket.encodeValidatedEvent(audioOnlySend)) as? [String: Any]
        )
        #expect(audioOnlyObj["type"] as? String == "send_message")
        #expect(audioOnlyObj["audio"] != nil)
        #expect(audioOnlyObj["attachments"] == nil)

        let combinedSteer = try #require(
            SessionSocket.outgoingSteerEvent(
                content: "Check this",
                mode: .interrupt,
                images: ["data:image/png;base64,AA=="],
                attachments: [attachment],
                audio: clip
            )
        )
        let combinedObj = try #require(
            JSONSerialization.jsonObject(with: SessionSocket.encodeValidatedEvent(combinedSteer)) as? [String: Any]
        )
        #expect(combinedObj["type"] as? String == "steer")
        #expect(combinedObj["mode"] as? String == "interrupt")
        #expect(combinedObj["audio"] != nil)
        let encodedAttachments = try #require(combinedObj["attachments"] as? [[String: Any]])
        #expect(encodedAttachments.count == 1)
    }
}

struct SpeakingCallsAndDictionaryTests {
    @Test func contextualStringsRankDeduplicateAndCap() {
        let terms = (0..<600).map { "term_\($0)" }
        let dictionary = DictationDictionary(
            branch: "hyg/checkout-fix",
            files: ["Checkout.tsx", "  ", "checkout.tsx", "Router.swift"],
            terms: ["router.swift", "useEffect"] + terms
        )

        let legacyHints = dictionary.contextualStrings(limit: DictationDictionary.speechRecognizerLimit)
        #expect(legacyHints.count == 100)
        #expect(Array(legacyHints.prefix(4)) == ["Checkout.tsx", "Router.swift", "hyg/checkout-fix", "useEffect"])

        let analyzerHints = dictionary.contextualStrings(limit: DictationDictionary.speechAnalyzerLimit)
        #expect(analyzerHints.count == 500)
    }

    @Test func fallbackDictionarySkipsSecretPathsAndBuildsTerms() {
        let fallback = DictationDictionary.fallback(
            changedPaths: [
                "src/components/Checkout.tsx",
                ".env",
                ".env.local",
                ".env.example",
                "deploy/prod.env",
                "prod.env.sample",
                "env.example",
                ".envrc",
                "config/secrets.yaml",
                "config/secret.json",
                "config/secrets.toml",
                "config/settings.yaml",
                "docs/env.example.md",
                "certs/server.pem",
                "certs/app.jks",
                "vault.kdbx",
                "keys/id_dsa",
                "keys/id_ecdsa",
                "keys/id_ed25519",
                ".netrc",
                ".npmrc",
                ".pypirc",
                ".git-credentials",
                "credentials",
                "server/credentials.json",
                "shared/Speaking/SpeechInput.swift",
            ],
            branch: "hyg/speaking",
            workspaceName: "hypergravity"
        )
        #expect(fallback.files == ["Checkout.tsx", "settings.yaml", "env.example.md", "SpeechInput.swift"])
        #expect(fallback.branch == "hyg/speaking")
        #expect(fallback.terms == ["Checkout", "settings", "env.example", "SpeechInput", "hypergravity"])
    }

    @Test func phoneImportBatchEncodesExactFieldsAndDecodesTombstoneStatus() throws {
        let batch = PhoneImportRequest(sessions: [
            PhoneImportSessionPayload(
                clientSessionID: "c-1",
                title: "Retry summary",
                modelID: "apple-foundation",
                modelLabel: "Apple\u{2019}s model on iPhone",
                createdAt: "2026-12-26T08:00:00Z",
                updatedAt: "2026-12-26T08:02:00Z",
                messages: [
                    PhoneImportMessagePayload(
                        clientMessageID: "m-1",
                        role: .user,
                        content: "Summarize these errors.",
                        createdAt: "2026-12-26T08:00:00Z"
                    ),
                ]
            ),
        ])

        let encoded = try JSONEncoder().encode(batch)
        let root = try #require(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
        #expect(Set(root.keys) == ["sessions"])
        let sessions = try #require(root["sessions"] as? [[String: Any]])
        #expect(sessions.count == 1)
        #expect(Set(sessions[0].keys) == [
            "client_session_id", "title", "model_id", "model_label", "created_at", "updated_at", "messages",
        ])
        let messages = try #require(sessions[0]["messages"] as? [[String: Any]])
        #expect(Set(messages[0].keys) == ["client_message_id", "role", "content", "created_at"])

        let responseJSON = """
        {
          "imported": [
            {"client_session_id": "c-1", "session_id": "s-phone-1", "status": "created", "messages_added": 1},
            {"client_session_id": "c-2", "session_id": null, "status": "deleted", "messages_added": 0},
            {"client_session_id": "c-3", "session_id": "s-phone-3", "status": "existing"},
            {"client_session_id": "c-4", "session_id": "s-phone-4", "status": "updated", "messages_added": 2},
            {"client_session_id": "c-5", "session_id": "s-phone-5", "status": "future_state"},
            {"client_session_id": "c-6", "session_id": "s-phone-6", "status": "conflict", "messages_added": 0}
          ]
        }
        """
        let response = try JSONDecoder().decode(PhoneImportResponse.self, from: Data(responseJSON.utf8))
        #expect(Array(response.imported.prefix(5)).map(\.status) == [.created, .deleted, .existing, .updated, .unknown])
        #expect(response.imported[1].sessionID == nil)
        #expect(response.imported[3].messagesAdded == 2)
        #expect(response.imported.count == 6)
        #expect(response.imported[5].sessionID == "s-phone-6")
    }
}

struct VoiceControlStateTests {
    @Test func holdThresholdSeparatesTapToggleFromHoldRelease() {
        #expect(MicGesture.releaseAction(pressDuration: 0.0) == .toggle)
        #expect(MicGesture.releaseAction(pressDuration: 0.25) == .toggle)
        #expect(MicGesture.releaseAction(pressDuration: 0.251) == .stopHold)
        #expect(MicGesture.releaseAction(pressDuration: 1.2) == .stopHold)
    }

    @Test func bargeInIsStrictlyGatedOnExplicitUserInitiatedListening() {
        var gate = BargeInGate()

        // Speaking never opens the microphone or enables barge-in by itself.
        let openedMicOnSpeak = gate.beginSpeaking()
        #expect(!openedMicOnSpeak)
        #expect(gate.isSpeaking)
        #expect(!gate.isListeningUserInitiated)
        let energyInterruptedWhileNotListening = gate.speechEnergyDetected()
        #expect(!energyInterruptedWhileNotListening)

        // Automatic listening requests are rejected and cannot interrupt speech.
        #expect(!VoiceControlState.mayOpenMicrophone(origin: .automatic, isReadingAloud: true))
        #expect(!VoiceControlState.shouldInterruptSpeechOnListeningStart(origin: .automatic))
        #expect(!SpeechInput.canStartListening(origin: .automatic))
        let interruptedByAuto = gate.beginListening(origin: .automatic)
        #expect(!interruptedByAuto)
        #expect(gate.isSpeaking)
        #expect(!gate.isListeningUserInitiated)
        let energyInterruptedAfterAuto = gate.speechEnergyDetected()
        #expect(!energyInterruptedAfterAuto)

        // Explicit user-initiated actions stop active playback immediately.
        for origin in [ListeningOrigin.userDictateTap, .userDictateHold, .userVoiceAnswer] {
            var localGate = BargeInGate()
            _ = localGate.beginSpeaking()
            #expect(VoiceControlState.mayOpenMicrophone(origin: origin, isReadingAloud: true))
            #expect(VoiceControlState.shouldInterruptSpeechOnListeningStart(origin: origin))
            #expect(SpeechInput.canStartListening(origin: origin))
            let interruptedByUser = localGate.beginListening(origin: origin)
            #expect(interruptedByUser)
            #expect(!localGate.isSpeaking)
            #expect(localGate.isListeningUserInitiated)
            localGate.stopListening()
            #expect(!localGate.isListeningUserInitiated)
        }
    }

    @Test func missingOnDeviceLanguageReportsErrorWithoutRemoteFallback() {
        let locale = Locale(identifier: "en_GB")
        #expect(SpeechInput.onDeviceConfigurationError(supportsOnDevice: true, locale: locale) == nil)

        let err = SpeechInput.onDeviceConfigurationError(supportsOnDevice: false, locale: locale)
        guard case let .missingLanguage(name, identifier) = err else {
            Issue.record("expected missingLanguage error")
            return
        }
        #expect(!name.isEmpty)
        #expect(identifier == "en_GB")
        #expect(err?.recoveryAction == .downloadLanguage(identifier: "en_GB"))
    }

    @Test func dictationCleanupFormatsDraftAndUndoRestoresRawTranscript() {
        let dictionary = DictationDictionary(
            branch: "hyg/checkout-fix",
            files: ["Checkout.tsx"],
            terms: ["useEffect"]
        )
        var state = VoiceControlState()
        let updated = state.applyDictationTranscript(
            "Um, use effect in checkout",
            baseDraft: "Please check",
            dictionary: dictionary
        )
        #expect(updated == "Please check `useEffect` in `Checkout.tsx`")
        #expect(state.canUndoCleanup)

        // Modified drafts do not overwrite user edits on undo.
        let skippedUndo = state.undoLastCleanup(currentDraft: "Completely replaced")
        #expect(skippedUndo == nil)
        #expect(state.canUndoCleanup)

        let restored = state.undoLastCleanup(currentDraft: updated)
        #expect(restored == "Please check Um, use effect in checkout")
        #expect(!state.canUndoCleanup)

        let unchanged = state.applyDictationTranscript(
            "Fix this test",
            baseDraft: "",
            dictionary: .empty
        )
        #expect(unchanged == "Fix this test")
        #expect(!state.canUndoCleanup)
    }

    @Test func audioRecordingModeAndPhoneSessionsAreGatedProperly() {
        var state = VoiceControlState()
        let allowedWithoutAudio = state.setMode(.recordAudio, acceptsAudio: false, isImportedPhoneSession: false)
        #expect(!allowedWithoutAudio)
        #expect(state.mode == .dictate)
        #expect(state.error == .audioUnsupported)

        let allowedOnPhoneImport = state.setMode(.recordAudio, acceptsAudio: true, isImportedPhoneSession: true)
        #expect(!allowedOnPhoneImport)
        #expect(state.mode == .dictate)
        #expect(state.error == .audioUnsupported)

        let allowedWithAudio = state.setMode(.recordAudio, acceptsAudio: true, isImportedPhoneSession: false)
        #expect(allowedWithAudio)
        #expect(state.mode == .recordAudio)
        #expect(state.error == nil)

        let clip = AudioPayload(id: "c1", rawData: Data(repeating: 1, count: 64), durationSeconds: 2.0)
        let attached = state.attachClip(clip, acceptsAudio: true)
        #expect(attached)
        #expect(!state.isAttachedClipUnsupported(acceptsAudio: true))

        // Switching to a non-audio model reverts mode to dictate while keeping the clip visible for removal.
        state.syncCapabilities(acceptsAudio: false, isImportedPhoneSession: false)
        #expect(state.mode == .dictate)
        #expect(state.attachedClip != nil)
        #expect(state.isAttachedClipUnsupported(acceptsAudio: false))
        #expect(state.validateBeforeSend(content: "", images: [], acceptsAudio: false) == .audioUnsupported)

        state.removeClip()
        #expect(state.attachedClip == nil)

        #expect(!VoiceControlState.canSend(to: "phone"))
        #expect(VoiceControlState.sendBlockMessage(for: "phone") == Copy.Speaking.importedPhoneNote)
        #expect(VoiceControlState.canSend(to: "claude"))
        #expect(VoiceControlState.sendBlockMessage(for: "claude") == nil)
    }

    @Test func audioRecorderSettingsAndPayloadLimits() throws {
        #expect(AudioRecorder.recordingSettings[AVFormatIDKey] as? Int == Int(kAudioFormatMPEG4AAC))
        #expect(AudioRecorder.recordingSettings[AVSampleRateKey] as? Int == 16_000)
        #expect(AudioRecorder.recordingSettings[AVNumberOfChannelsKey] as? Int == 1)
        #expect(AudioRecorder.maxRawBytes == 4 * 1024 * 1024)
        #expect(AudioRecorder.maxDurationSeconds == 300)
        #expect(AudioRecorder.autoStopSizeThresholdBytes == AudioRecorder.maxRawBytes - 64 * 1024)
        #expect(AudioRecorder.clampedAutoStopDuration(300.12) == 300)
        #expect(AudioRecorder.clampedAutoStopDuration(299.5) == 299.5)
        #expect(AudioRecorder.clampedAutoStopDuration(.infinity) == 300)
        #expect(AudioRecorder.clampedAutoStopDuration(-2) == 0)
        #expect(VoiceControlState.formattedDuration(0) == "0:00")
        #expect(VoiceControlState.formattedDuration(65.9) == "1:05")
        #expect(VoiceControlState.formattedDuration(300) == "5:00")

        let tempURL = FileManager.default.temporaryDirectory
            .appendingPathComponent("hg-audio-test-\(UUID().uuidString.lowercased()).m4a")
        defer { AudioRecorder.deleteFileIfPresent(tempURL) }

        // Start empty and prime NSURL's cached fileSize before appending bytes.
        try Data().write(to: tempURL)
        let cachedSize = try tempURL.resourceValues(forKeys: [.fileSizeKey]).fileSize
        #expect(cachedSize == 0)
        try Data(repeating: 0x02, count: 256).write(to: tempURL)
        #expect(AudioRecorder.currentFileSize(at: tempURL) == 256)

        let payload = try AudioRecorder.buildPayload(fromFileAt: tempURL, durationSeconds: 3.5, id: "t-clip")
        #expect(payload.id == "t-clip")
        #expect(payload.mime == "audio/mp4")
        #expect(payload.sizeBytes == 256)
        #expect(payload.durationSeconds == 3.5)

        #expect(throws: ClientEventValidationError.audioClipTooLong) {
            try AudioRecorder.buildPayload(fromFileAt: tempURL, durationSeconds: 300.02)
        }
        let clampedAtCap = try AudioRecorder.buildPayload(
            fromFileAt: tempURL,
            durationSeconds: AudioRecorder.clampedAutoStopDuration(300.02),
            id: "t-cap"
        )
        #expect(clampedAtCap.durationSeconds == 300)
    }

    @Test func emptyFinalCallbackPreservesNonEmptyPartialTranscript() {
        #expect(
            SpeechInput.resolvedFinalTranscript(callbackText: "", partialTranscript: "fix the login bug")
                == "fix the login bug"
        )
        #expect(
            SpeechInput.resolvedFinalTranscript(callbackText: "   ", partialTranscript: "fix the login bug")
                == "fix the login bug"
        )
        #expect(
            SpeechInput.resolvedFinalTranscript(callbackText: "fix the login bug.", partialTranscript: "fix the login")
                == "fix the login bug."
        )
        #expect(SpeechInput.resolvedFinalTranscript(callbackText: "", partialTranscript: "") == "")
    }

    @Test func speechPlaybackTrackerIsolatesSupersededTokensAndDefersWordStop() {
        var tracker = SpeechPlaybackTracker()
        let first = tracker.begin()
        #expect(tracker.matches(first))

        // Word-boundary stop keeps the active token until delegate completion arrives.
        let wordStop = tracker.beginStop(immediate: false, synthesizerAcceptedWordStop: true)
        #expect(!wordStop.shouldDeactivateNow)
        #expect(wordStop.stoppedToken == nil)
        #expect(tracker.isStoppingAtWord)
        #expect(tracker.matches(first))

        let wordFinish = tracker.finish(token: first, finishedNaturally: true)
        #expect(wordFinish.matched)
        #expect(!wordFinish.reportedFinished)
        #expect(tracker.activeToken == nil)

        // Superseding utterance ignores late callbacks from the prior token.
        let second = tracker.begin()
        let third = tracker.begin()
        #expect(second != third)
        #expect(!tracker.matches(second))
        #expect(tracker.matches(third))
        let staleEnd = tracker.finish(token: second, finishedNaturally: false)
        #expect(!staleEnd.matched)
        #expect(tracker.matches(third))

        // Rejected word stop or immediate stop releases immediately.
        let fallbackStop = tracker.beginStop(immediate: false, synthesizerAcceptedWordStop: false)
        #expect(fallbackStop.shouldDeactivateNow)
        #expect(fallbackStop.stoppedToken == third)
    }

    @Test func onlyEditableDraftsCanRecoverPartialSpeech() {
        for origin in [ListeningOrigin.userDictateTap, .userDictateHold, .userVoiceAnswer] {
            let partial = SpeechInput.resolvedFinalTranscript(callbackText: "", partialTranscript: "yes", origin: origin)
            #expect(partial == (origin == .userVoiceAnswer ? "" : "yes"))
        }
        #expect(SpeechInput.resolvedFinalTranscript(callbackText: "yes", partialTranscript: "yes",
                                                     origin: .userVoiceAnswer, failed: true).isEmpty)
        #expect(SpeechInput.resolvedFinalTranscript(callbackText: "no", partialTranscript: "yes",
                                                     origin: .userVoiceAnswer) == "no")
        var segments = SpeechTranscriptAccumulator()
        segments.record(segment: "yes", isFinal: true)
        segments.record(segment: "wait", isFinal: false)
        #expect(segments.transcript(for: .userVoiceAnswer).isEmpty)
        #expect(segments.transcript(for: .userDictateTap) == "yes wait")
        segments.record(segment: "wait", isFinal: true)
        #expect(segments.transcript(for: .userVoiceAnswer) == "yes wait")
    }

    @Test func transcriptAccumulatorKeepsAllFinalizedSegmentsAndVolatileTail() {
        var accumulator = SpeechTranscriptAccumulator()
        accumulator.record(segment: "Fix the", isFinal: false)
        #expect(accumulator.combined == "Fix the")

        accumulator.record(segment: "Fix the checkout bug.", isFinal: true)
        #expect(accumulator.combined == "Fix the checkout bug.")

        accumulator.record(segment: "Then run", isFinal: false)
        #expect(accumulator.combined == "Fix the checkout bug. Then run")

        accumulator.record(segment: "Then run pytest.", isFinal: true)
        #expect(accumulator.combined == "Fix the checkout bug. Then run pytest.")

        accumulator.record(segment: "   ", isFinal: true)
        #expect(accumulator.combined == "Fix the checkout bug. Then run pytest.")

        accumulator.reset()
        #expect(accumulator.combined == "")
    }

    @Test func audioSessionArbitratorKeepsSharedSessionActiveUntilLastOwnerReleases() {
        var arbitrator = AudioSessionArbitrator()

        let captureOnOutput = arbitrator.acquire(.speechOutput)
        #expect(!captureOnOutput)
        #expect(arbitrator.isActive)

        let captureOnInput = arbitrator.acquire(.speechInput)
        #expect(captureOnInput)
        #expect(arbitrator.needsCaptureCategory)

        // Stopping speech output during barge-in must not deactivate the session while listening.
        let deactivateOnOutputRelease = arbitrator.release(.speechOutput)
        #expect(!deactivateOnOutputRelease)
        #expect(arbitrator.needsCaptureCategory)

        // Re-acquiring playback while listening keeps capture category intact.
        let stillNeedsCapture = arbitrator.acquire(.speechOutput)
        #expect(stillNeedsCapture)

        let deactivateOnInputRelease = arbitrator.release(.speechInput)
        #expect(!deactivateOnInputRelease)
        #expect(!arbitrator.needsCaptureCategory)

        let deactivateOnFinalRelease = arbitrator.release(.speechOutput)
        #expect(deactivateOnFinalRelease)
        #expect(!arbitrator.isActive)

        // Capture mode is only configured when no other capture owner is active.
        #expect(arbitrator.shouldConfigureCaptureCategory(for: .speechInput))
        _ = arbitrator.acquire(.speechOutput)
        #expect(arbitrator.shouldConfigureCaptureCategory(for: .speechInput))
        _ = arbitrator.acquire(.speechInput)
        #expect(!arbitrator.shouldConfigureCaptureCategory(for: .audioRecorder))
        _ = arbitrator.acquire(.audioRecorder)
        #expect(!arbitrator.shouldConfigureCaptureCategory(for: .speechInput))
        #expect(arbitrator.releaseAction(for: .speechInput) == .none)
        #expect(arbitrator.releaseAction(for: .audioRecorder) == .switchToPlayback)
        #expect(arbitrator.releaseAction(for: .speechOutput) == .deactivate)
    }
    @Test func pinsCanGoAloneButNeverDropAnUnsupportedClip() {
        for hasClip in [false, true] {
            let allowed = VoiceComposerPolicy.canSend(
                draft: "", pictureCount: 0, pinCount: 1, isAddingPictures: false, hasAudioClip: hasClip,
                acceptsAudio: false, agentID: "local"
            )
            #expect(allowed == !hasClip)
        }
    }

    @Test func localAudioRequiresAnExplicitCapabilityOnTheSelectedModel() {
        let voice = ModelInfo(id: "speech", displayName: "Speech", acceptsAudio: true)
        let text = ModelInfo(id: "text", displayName: "Text")
        let models = [text, voice]
        #expect(VoiceComposerPolicy.canRecordAudio(worker: Worker(modelID: "speech"), agents: [], models: models, isImportedPhoneSession: false))
        #expect(!VoiceComposerPolicy.canRecordAudio(worker: Worker(modelID: "text"), agents: [], models: models, isImportedPhoneSession: false))
        #expect(!VoiceComposerPolicy.canRecordAudio(worker: Worker(modelID: "speech"), agents: [], models: models, isImportedPhoneSession: true))
    }

    @Test func voiceComposerPolicyGuardsAudioWithoutBackendSupportAndBlocksPhoneSends() throws {
        // Older helpers omitting `accepts_audio` (state before a8-1b) keep audio recording disabled.
        let legacyModel = try JSONDecoder().decode(
            AgentInfo.Model.self,
            from: Data(#"{"id":"sonnet","name":"Sonnet"}"#.utf8)
        )
        let audioModel = AgentInfo.Model(id: "voice-1", name: "Voice 1", acceptsAudio: true)
        let agent = AgentInfo(id: "claude", name: "Claude Code", models: [legacyModel, audioModel], defaultModel: "sonnet")

        #expect(!VoiceComposerPolicy.canRecordAudio(worker: nil, agents: [agent], isImportedPhoneSession: false))
        #expect(!VoiceComposerPolicy.canRecordAudio(worker: Worker(modelID: "local-1"), agents: [agent], isImportedPhoneSession: false))
        #expect(!VoiceComposerPolicy.canRecordAudio(worker: Worker(agentID: "claude", modelID: "sonnet"), agents: [agent], isImportedPhoneSession: false))
        #expect(!VoiceComposerPolicy.canRecordAudio(worker: Worker(agentID: "claude", modelID: "voice-1"), agents: [agent], isImportedPhoneSession: true))
        #expect(!VoiceComposerPolicy.canRecordAudio(worker: Worker(agentID: "phone", modelID: "apple-foundation"), agents: [agent], isImportedPhoneSession: false))
        #expect(VoiceComposerPolicy.canRecordAudio(worker: Worker(agentID: "claude", modelID: "voice-1"), agents: [agent], isImportedPhoneSession: false))

        #expect(VoiceComposerPolicy.sendPath(hasAudioClip: false, acceptsAudio: false) == .plain)
        #expect(VoiceComposerPolicy.sendPath(hasAudioClip: true, acceptsAudio: false) == .blockedUnsupportedAudio)
        #expect(VoiceComposerPolicy.sendPath(hasAudioClip: true, acceptsAudio: true) == .withAudio)

        #expect(!VoiceComposerPolicy.canSend(draft: "Hi", pictureCount: 1, isAddingPictures: false, hasAudioClip: true, acceptsAudio: true, agentID: "phone"))
        #expect(!VoiceComposerPolicy.canSend(draft: "Hi", pictureCount: 0, isAddingPictures: false, hasAudioClip: true, acceptsAudio: false, agentID: "claude"))
        #expect(!VoiceComposerPolicy.canSend(draft: "", pictureCount: 0, isAddingPictures: true, hasAudioClip: true, acceptsAudio: true, agentID: "claude"))
        #expect(VoiceComposerPolicy.canSend(draft: "", pictureCount: 0, isAddingPictures: false, hasAudioClip: true, acceptsAudio: true, agentID: "claude"))
        #expect(VoiceComposerPolicy.canSend(draft: "Hi", pictureCount: 0, isAddingPictures: false, hasAudioClip: false, acceptsAudio: false, agentID: "claude"))
        #expect(!VoiceComposerPolicy.canSend(draft: "   ", pictureCount: 0, isAddingPictures: false, hasAudioClip: false, acceptsAudio: false, agentID: "claude"))
    }

    @Test func voiceComposerRecoveryReadAloudAndHandoffDecisions() {
        #expect(VoiceComposerPolicy.missingLocaleActions(supportsInAppDownload: true) == [.downloadLanguage, .openSettings])
        #expect(VoiceComposerPolicy.missingLocaleActions(supportsInAppDownload: false) == [.openSettings])

        let changed = DictationCleanupReceipt(
            rawTranscript: "um fix it",
            cleanedTranscript: "fix it",
            previousDraft: "Hey",
            appliedDraft: "Hey fix it"
        )
        #expect(VoiceComposerPolicy.canUndoCleanup(receipt: changed, currentDraft: "Hey fix it"))
        #expect(!VoiceComposerPolicy.canUndoCleanup(receipt: changed, currentDraft: "Hey fix it now"))
        let unchanged = DictationCleanupReceipt(
            rawTranscript: "Fix it",
            cleanedTranscript: "Fix it",
            previousDraft: "",
            appliedDraft: "Fix it"
        )
        #expect(!VoiceComposerPolicy.canUndoCleanup(receipt: unchanged, currentDraft: "Fix it"))

        let messages = [
            ChatMessage(id: "u1", sessionID: "s1", role: .user, content: "Check this"),
            ChatMessage(id: "a1", sessionID: "s1", role: .assistant, content: "First answer."),
            ChatMessage(id: "a2", sessionID: "s1", role: .assistant, content: "   "),
            ChatMessage(id: "t1", sessionID: "s1", role: .tool, content: "tool output"),
        ]
        #expect(VoiceComposerPolicy.lastReadableMessage(in: messages)?.id == "a1")
        #expect(VoiceComposerPolicy.lastReadableMessage(in: [messages[0], messages[2]]) == nil)

        let reports: [(SpeechScript.MorningReport?, Bool)] = [
            (nil, false),
            (.init(), false),
            (.init(stopReason: "   "), false),
            (.init(cost: .init()), false),
            (.init(cost: .init(durationSeconds: 1e100)), false),
            (.init(cost: .init(durationSeconds: 1)), true),
            (.init(stopReason: "Disk low"), true),
            (.init(ready: [.init(title: "Fix bug")]), true),
            (.init(cost: .init(localTasks: 1)), true),
        ]
        for (report, expected) in reports {
            let readable = VoiceComposerPolicy.hasMorningReportContent(report)
            #expect(readable == expected, "Report \(String(describing: report))")
        }

        var handoff = VoiceClipHandoff()
        let clip = AudioPayload(id: "h1", rawData: Data(repeating: 7, count: 32), durationSeconds: 1.5)
        handoff.put(clip, for: "s-new")
        #expect(handoff.take(for: "s-other", acceptsAudio: true) == nil)
        #expect(handoff.take(for: "s-new", acceptsAudio: true) == clip)
        #expect(handoff.take(for: "s-new", acceptsAudio: true) == nil)

        handoff.put(clip, for: "s-no-audio")
        #expect(handoff.take(for: "s-no-audio", acceptsAudio: false) == nil)
        #expect(handoff.take(for: "s-no-audio", acceptsAudio: true) == nil)
    }
}

struct SpeakingCopyTests {
    @Test func speakingDecisionsAndPhoneLocalCopyFollowVoiceRules() {
        #expect(Copy.Decisions.summary(1, seconds: 20) == "1 decision, under a minute")
        #expect(Copy.Decisions.summary(3, seconds: 55) == "3 decisions, about a minute")
        #expect(Copy.Decisions.summary(5, seconds: 180) == "5 decisions, about 3 minutes")
        #expect(Copy.Decisions.index(1, of: 3) == "1 of 3")
        #expect(Copy.PhoneLocal.copyBanner(1) == "1 iPhone conversation ready to copy to your computer")
        #expect(Copy.PhoneLocal.copyBanner(2) == "2 iPhone conversations ready to copy to your computer")
        #expect(Copy.PhoneLocal.copying(2) == "Copying 2 conversations")
        #expect(
            Copy.Decisions.voiceReadBack(action: "Merge", title: "Rate limits", effect: "into main")
                == "Merge Rate limits into main. Say yes again to confirm, or no to cancel."
        )

        let samples: [String] = [
            Copy.Speaking.dictate,
            Copy.Speaking.holdHint,
            Copy.Speaking.modeDictate,
            Copy.Speaking.modeRecordAudio,
            Copy.Speaking.listening,
            Copy.Speaking.listeningWithDictionary,
            Copy.Speaking.listeningForAnswer,
            Copy.Speaking.confirming,
            Copy.Speaking.preparingSpeech,
            Copy.Speaking.preparingVoice,
            Copy.Speaking.recordingAudio,
            Copy.Speaking.stop,
            Copy.Speaking.releaseHint,
            Copy.Speaking.audioClipNote,
            Copy.Speaking.audioTooLarge,
            Copy.Speaking.audioTooLong,
            Copy.Speaking.messageTooLarge,
            Copy.Speaking.audioUnsupported,
            Copy.Speaking.missingLanguage("English (UK)"),
            Copy.Speaking.downloadLanguage,
            Copy.Speaking.openSettings,
            Copy.Speaking.undoCleanup,
            Copy.Speaking.micPermissionNote,
            Copy.Speaking.micDenied,
            Copy.Speaking.speechDenied,
            Copy.Speaking.micUnavailable,
            Copy.Speaking.recordingFailed,
            Copy.Speaking.dictationFailed,
            Copy.Speaking.noVoiceAvailable,
            Copy.Speaking.readAloud,
            Copy.Speaking.readSummary,
            Copy.Speaking.stopReading,
            Copy.Speaking.readingAloud,
            Copy.Speaking.importedPhoneNote,
            Copy.Speaking.removeClip,
            Copy.Speaking.removeClipHint,
            Copy.Speaking.nothingToRead,
            Copy.Speaking.readAloudHint,
            Copy.Speaking.readSummaryHint,
            Copy.Speaking.micMode,
            Copy.Speaking.firstMessage,
            Copy.Speaking.morningReport,
            Copy.Decisions.heading,
            Copy.Decisions.empty,
            Copy.Decisions.checking,
            Copy.Decisions.summary(3, seconds: 55),
            Copy.Decisions.index(1, of: 3),
            Copy.Decisions.upNext,
            Copy.Decisions.andMore(192),
            Copy.Decisions.review,
            Copy.Decisions.later,
            Copy.Decisions.putAside,
            Copy.Decisions.openSession,
            Copy.Decisions.voiceAnswer,
            Copy.Decisions.mustReadAtStake,
            Copy.Decisions.mustReadDiff,
            Copy.Decisions.mustReadSecret,
            Copy.Decisions.mustReadLost,
            Copy.Decisions.voiceFallback,
            Copy.Decisions.voiceAtStake,
            Copy.Decisions.voiceReadBack(action: "Merge", title: "Rate limits", effect: "into main"),
            Copy.Decisions.staleError,
            Copy.Decisions.headphonesHint,
            Copy.PhoneLocal.entry,
            Copy.PhoneLocal.empty,
            Copy.PhoneLocal.appleModelName,
            Copy.PhoneLocal.appleModelLimit,
            Copy.PhoneLocal.appleModelUnavailable,
            Copy.PhoneLocal.keyNote,
            Copy.PhoneLocal.urlError,
            Copy.PhoneLocal.copyBanner(2),
            Copy.PhoneLocal.copyButton,
            Copy.PhoneLocal.copying(2),
            Copy.PhoneLocal.autoCopy,
            Copy.PhoneLocal.waitingForUpdatedMac,
            Copy.PhoneLocal.olderMacCopyError,
        ]

        let bannedWords = [
            "on-device", "worker", "chat", "thread", "job", "llm", "context", "token",
            "quota", "conflict", "worktree", "helper", "server", "syncing", "land",
            "rebase", "diff", "repo", "workspace", "picture", "please", "oops", "successfully",
        ]

        for text in samples {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("--"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.contains("\u{00B7}"))
            #expect(!text.contains("|"))
            let words = text.lowercased().split { !$0.isLetter && $0 != "-" }.map(String.init)
            for banned in bannedWords {
                #expect(!words.contains(banned), "Found banned word '\(banned)' in '\(text)'")
            }
        }
    }
}

struct AudioStopsTests {
    @Test func testACallAndPulledHeadphonesEndItAndNothingElseDoes() {
        #expect(AudioStops.endsForInterruption(type: 1))
        #expect(!AudioStops.endsForInterruption(type: 0))
        #expect(!AudioStops.endsForInterruption(type: nil))
        #expect(AudioStops.endsForRouteChange(reason: 2))
        // A category change, as listening itself makes, ends nothing.
        #expect(!AudioStops.endsForRouteChange(reason: 3))
        #expect(!AudioStops.endsForRouteChange(reason: nil))
    }
}
