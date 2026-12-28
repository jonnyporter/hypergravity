import Foundation
import XCTest

@MainActor
final class SpeakingMacTests: XCTestCase {
    private final class FakeSpeechInput: DictationRecognizing {
        var isListening = false
        var isPreparing = false
        var error: VoiceControlError?
        var onPartial: ((String) -> Void)?
        var onFinal: ((String) -> Void)?
        var onBargeInDetected: (() -> Void)?

        var startCalls: [(origin: ListeningOrigin, locale: Locale, dictionary: DictationDictionary)] = []
        var stopCount = 0
        var cancelCount = 0
        var downloadCalls: [Locale] = []
        var playbackStartedCount = 0
        var playbackStoppedCount = 0

        var startResult = true
        var downloadResult = false
        var onStart: (() async -> Void)?

        func noteSpeechPlaybackStarted() {
            playbackStartedCount += 1
        }

        func noteSpeechPlaybackStopped() {
            playbackStoppedCount += 1
        }

        func startListening(
            origin: ListeningOrigin,
            locale: Locale,
            dictionary: DictationDictionary
        ) async -> Bool {
            startCalls.append((origin, locale, dictionary))
            if let onStart {
                await onStart()
            }
            guard startResult else { return false }
            isPreparing = false
            isListening = true
            return true
        }

        func stopListening() {
            stopCount += 1
            isPreparing = false
            isListening = false
        }

        func cancelListening() {
            cancelCount += 1
            isPreparing = false
            isListening = false
        }

        func downloadLanguagePack(for locale: Locale) async -> Bool {
            downloadCalls.append(locale)
            return downloadResult
        }

        func emitPartial(_ text: String) {
            onPartial?(text)
        }

        func emitFinal(_ text: String) {
            isListening = false
            isPreparing = false
            onFinal?(text)
        }
    }

    private final class FakeAudioRecorder: AudioClipRecording {
        var isRecording = false
        var elapsedSeconds: TimeInterval = 0
        var error: VoiceControlError?
        var onAutoStopped: ((AudioPayload) -> Void)?

        var startCount = 0
        var stopCount = 0
        var cancelCount = 0
        var startResult = true
        var stopPayload: AudioPayload?
        var onStart: (() -> Void)?

        func startRecording() async -> Bool {
            startCount += 1
            onStart?()
            guard startResult else { return false }
            isRecording = true
            return true
        }

        func stopRecording() -> AudioPayload? {
            stopCount += 1
            isRecording = false
            return stopPayload
        }

        func cancelRecording() {
            cancelCount += 1
            isRecording = false
        }
    }

    final class FakeSpeechOutput: SpeechSpeaking {
        var isSpeaking = false
        var isPreparing = false
        var currentText: String?
        var error: VoiceControlError?
        var onFinished: ((Bool) -> Void)?

        var spokenTexts: [String] = []
        var stopCount = 0
        var speakResult = true

        @discardableResult
        func speakAnswer(_ markdown: String, language: String?, onlyHere: Bool) -> Bool {
            speakPlain(SpeechScript.answer(markdown), language: language)
        }

        @discardableResult
        func speakDiff(_ rawDiff: String, language: String?) -> Bool {
            speakPlain(SpeechScript.diff(rawDiff), language: language)
        }

        @discardableResult
        func speakChanges(_ files: [SpeechScript.FileChange], language: String?) -> Bool {
            speakPlain(SpeechScript.changes(files), language: language)
        }

        @discardableResult
        func speakMorningReport(_ report: SpeechScript.MorningReport, language: String?) -> Bool {
            speakPlain(SpeechScript.morningReport(report), language: language)
        }

        @discardableResult
        func speakPlain(_ rawText: String, language: String?) -> Bool {
            _ = language
            guard speakResult else {
                isPreparing = false
                isSpeaking = false
                return false
            }
            currentText = rawText
            spokenTexts.append(rawText)
            isPreparing = false
            isSpeaking = true
            return true
        }

        func stop(immediate: Bool) {
            _ = immediate
            stopCount += 1
            isPreparing = false
            isSpeaking = false
            currentText = nil
        }

        func finishNaturally() {
            isPreparing = false
            isSpeaking = false
            currentText = nil
            onFinished?(true)
        }
    }

    private func makeModel(
        input: FakeSpeechInput? = nil,
        recorder: FakeAudioRecorder? = nil,
        output: FakeSpeechOutput? = nil,
        fetchSessionDictionary: @escaping @Sendable (String) async -> DictationDictionary? = { _ in nil },
        fetchProjectDictionary: @escaping @Sendable (String) async -> DictationDictionary? = { _ in nil },
        fetchMorningReport: @escaping @Sendable () async -> SpeechScript.MorningReport? = { nil },
        openSettings: @escaping @MainActor @Sendable (VoiceControlError) -> Void = { _ in },
        now: @escaping @Sendable () -> Date = { Date(timeIntervalSince1970: 1_000) }
    ) -> (VoiceControlsModel, FakeSpeechInput, FakeAudioRecorder, FakeSpeechOutput, MacSpeechPlayback) {
        let speechIn = input ?? FakeSpeechInput()
        let audioRec = recorder ?? FakeAudioRecorder()
        let speechOut = output ?? FakeSpeechOutput()
        let playback = MacSpeechPlayback(output: speechOut)
        let system = MacVoiceSystem(
            fetchSessionDictionary: fetchSessionDictionary,
            fetchProjectDictionary: fetchProjectDictionary,
            fetchMorningReport: fetchMorningReport,
            openSettings: openSettings,
            now: now,
            defaultLocale: { Locale(identifier: "en_US") }
        )
        let model = VoiceControlsModel(
            speechInput: speechIn,
            recorder: audioRec,
            playback: playback,
            system: system
        )
        return (model, speechIn, audioRec, speechOut, playback)
    }

    // MARK: - Dictation, cleanup, undo, and hold vs tap

    func testSlingshotTapAndRepeatsLeaveTheMicAlone() async {
        let (voice, input, _, _, _) = makeModel()
        let hold = SlingshotHold(voice)
        var opens = 0
        let key = HotKey(onRelease: { hold.release() }) {
            opens += 1
            hold.press(ready: { true }, onHold: { XCTFail("Prepared on a tap") }) { _ in XCTFail("Sent on a tap") }
        }
        for released in [false, false, true, true] { key.changed(released: released) }
        await Task.yield()
        XCTAssertEqual(opens, 1)
        XCTAssertTrue(input.startCalls.isEmpty)
    }

    func testSlingshotWaitsForReleaseAndFinalWordsInEitherOrder() async {
        for early in [true, false] {
            let (voice, input, _, _, _) = makeModel()
            let hold = SlingshotHold(voice)
            var sent: [String] = []
            var starts = 0
            hold.press(after: .zero, ready: { true }, onHold: { starts += 1 }) { sent.append($0) }
            for _ in 0..<100 where !voice.isListening { await Task.yield() }
            XCTAssertEqual(starts, 1)
            XCTAssertEqual(input.startCalls.first?.origin, .userDictateHold)
            input.emitPartial("The")
            if early { input.emitFinal("The report.") }
            XCTAssertTrue(sent.isEmpty)
            hold.release()
            if !early {
                XCTAssertEqual(input.stopCount, 1)
                XCTAssertTrue(sent.isEmpty)
                input.emitFinal("The report.")
            }
            hold.release()
            input.emitFinal("Late")
            XCTAssertEqual(sent, ["The report."])
        }
    }

    func testSlingshotCloseSilenceAndFailureNeverSend() async {
        for reason in ["closed", "silent", "failed", "preparing"] {
            let (voice, input, _, _, _) = makeModel()
            let hold = SlingshotHold(voice)
            input.startResult = reason != "failed"
            if reason == "preparing" { input.onStart = { hold.release() } }
            hold.press(after: .zero, ready: { true }) { _ in XCTFail("Sent after " + reason) }
            for _ in 0..<100 where input.startCalls.isEmpty { await Task.yield() }
            XCTAssertEqual(input.startCalls.count, 1)
            let late = input.onFinal
            hold.release()
            if reason == "closed" { hold.cancel() }
            late?(reason == "silent" ? "" : "Late")
            XCTAssertFalse(input.isListening)
        }
    }

    func testSlingshotReadsOnlyOnceAfterSuccessIfChosen() {
        let (_, _, _, output, playback) = makeModel()
        let reader = SlingshotReader()
        let answer = ChatMessage(id: "a", sessionID: "s", role: .assistant, content: "Done.")
        for (enabled, outcome) in [(false, RunOutcome.completed), (true, .stopped), (true, .error)] {
            reader.begin(after: nil)
            reader.ended(outcome, answer: answer, in: "s", enabled: enabled, playback: playback)
        }
        reader.begin(after: "a")
        reader.ended(.completed, answer: answer, in: "s", enabled: true, playback: playback)
        XCTAssertTrue(output.spokenTexts.isEmpty)
        reader.begin(after: nil)
        for _ in 0..<2 {
            reader.ended(.completed, answer: answer, in: "s", enabled: true, playback: playback)
            playback.stop()
        }
        XCTAssertEqual(output.spokenTexts, ["Done."])
    }

    func testLiveSentencesArriveOnceBeforeTheAnswerEnds() {
        let (_, _, _, output, playback) = makeModel()
        let reader = SlingshotReader()
        reader.begin(after: "old")
        var message = ChatMessage(id: "a", sessionID: "s", role: .assistant, content: "Looking")
        func update(_ text: String) {
            message.content = text
            reader.update(message, in: "s", enabled: true, playback: playback)
        }
        update("Looking for the report")
        XCTAssertTrue(output.spokenTexts.isEmpty)
        update("Looking for the report.")
        XCTAssertEqual(output.spokenTexts, ["Looking for the report."])
        update("Looking for the report. It is")
        update("Looking for the report. It is here. All done")
        XCTAssertEqual(output.spokenTexts.count, 1)
        output.finishNaturally()
        XCTAssertEqual(output.spokenTexts.last, "It is here.")
        reader.ended(.completed, answer: message, in: "s", enabled: true, playback: playback)
        output.finishNaturally()
        XCTAssertEqual(output.spokenTexts, ["Looking for the report.", "It is here.", "All done."])
        output.finishNaturally()
        XCTAssertFalse(playback.isActive)
    }

    func testLiveSpeechSkipsStepsCodePathsAndTables() {
        let markdown = """
        I found the notes.
        1. Open Finder.
        - Click Notes.
        * Close it.
        ```swift
        print("Not read.")
        ```
        | File | Result |
        | ---- | ------ |
        | One | Done. |
        /var/example/demo.txt
        They are ready.
        """
        XCTAssertEqual(SpeechScript.liveSentences(markdown, final: true), ["I found the notes.", "They are ready."])
        for fragment in ["`let secret = 42.", "```\nDo not read.", "   3) Choose this.", "In src/file.swift.", "print(value).", "See https://test.example/item."] {
            XCTAssertTrue(SpeechScript.liveSentences(fragment, final: false).isEmpty, fragment)
        }
        XCTAssertEqual(SpeechScript.liveSentences("Ready. More to", final: false), ["Ready."])
    }

    func testMicSilencesTheReaderAndDropsItsEchoEvenAfterStop() async {
        let (_, _, _, output, playback) = makeModel()
        let mic = TestMicrophone()
        let ear = SlingshotEar(input: mic, now: { mic.time })
        let reader = SlingshotReader(now: { mic.time })
        reader.connect(ear)
        await mic.ready(ear)
        var tasks: [String] = []
        ear.sent = { tasks.append($0) }
        reader.begin(after: nil)
        let message = ChatMessage(id: "a", sessionID: "s", role: .assistant, content: "I found it. Here it is.")
        reader.update(message, in: "s", enabled: true, playback: playback)
        XCTAssertTrue(output.isSpeaking)
        mic.onSegment?("I found", false)
        XCTAssertTrue(ear.partial.isEmpty)
        mic.pause(0.01, rms: 0.08)
        XCTAssertTrue(output.isSpeaking, "The reading itself can be that sound.")
        mic.onSegment?("I found it", true)
        mic.pause(0.9)
        XCTAssertTrue(tasks.isEmpty)
        mic.onSegment?("No", false)
        XCTAssertFalse(output.isSpeaking)
        mic.onSegment?("", true)
        XCTAssertTrue(tasks.isEmpty)
        mic.onSegment?("Find another one", true)
        mic.pause(0.8)
        XCTAssertEqual(tasks, ["Find another one"])
        reader.ended(.completed, answer: message, in: "s", enabled: true, playback: playback)
        XCTAssertEqual(output.spokenTexts, ["I found it."])
        mic.pause(2)
        mic.onSegment?("I found it", true)
        mic.pause(0.8)
        XCTAssertEqual(tasks.last, "I found it")
        ear.stop()
    }

    func testAReadingHeardALittleWrongIsNotATask() {
        let (_, _, _, output, playback) = makeModel()
        let reader = SlingshotReader()
        reader.begin(after: nil)
        let answer = ChatMessage(id: "a", sessionID: "s", role: .assistant, content: "I added all three receipts to the travel sheet.")
        reader.update(answer, in: "s", enabled: true, playback: playback)
        XCTAssertTrue(output.isSpeaking)
        XCTAssertTrue(reader.repeats("I had it all three receipts to the travel"))
        XCTAssertTrue(reader.repeats("added all tree receipts to the"))
        for words in ["Now add the hotel", "Delete all three", "Open the travel sheet and make it green", "Send it to me"] {
            XCTAssertFalse(reader.repeats(words), words)
        }
        reader.forget()
    }

    func testSpeakingOverAQuestionStillAllowsTheResultToBeRead() {
        let (_, _, _, output, playback) = makeModel()
        let reader = SlingshotReader()
        reader.begin(after: nil)
        reader.question("Use Notes? This time only.", in: "s", playback: playback)
        reader.interrupt()
        XCTAssertFalse(output.isSpeaking)
        let answer = ChatMessage(id: "a", sessionID: "s", role: .assistant, content: "Opened Notes.")
        reader.ended(.completed, answer: answer, in: "s", enabled: true, playback: playback)
        XCTAssertEqual(output.spokenTexts, ["Use Notes?", "Opened Notes."])
        output.finishNaturally()
    }

    func testQuestionReplacesPendingSpeechAndDoesNotStartTheMicrophone() {
        let (_, input, _, output, playback) = makeModel()
        let reader = SlingshotReader()
        reader.begin(after: nil)
        let message = ChatMessage(id: "a", sessionID: "s", role: .assistant, content: "Looking now. One moment.")
        reader.update(message, in: "s", enabled: true, playback: playback)
        reader.question("Use Notes?", in: "s", playback: playback)
        output.finishNaturally()
        XCTAssertEqual(output.spokenTexts, ["Looking now.", "Use Notes?"])
        XCTAssertEqual(input.startCalls.count, 0)
    }

    func testShortTapDictationCleansWithDictionaryUndoesAndInterruptsPlayback() async {
        let dictionary = DictationDictionary(
            branch: "hyg/checkout-fix",
            files: ["Checkout.tsx"],
            terms: ["useEffect"]
        )
        var currentTime = Date(timeIntervalSince1970: 1_000)
        let (model, input, _, output, playback) = makeModel(
            fetchSessionDictionary: { _ in dictionary },
            now: { currentTime }
        )

        XCTAssertTrue(playback.toggleAnswer("Reading `const x = 1` in /src/app.ts.", sessionID: "s1"))
        XCTAssertTrue(playback.isActive)
        XCTAssertEqual(input.playbackStartedCount, 1)
        XCTAssertTrue(input.startCalls.isEmpty)

        var draft = "Please check"
        let source = DictationSource.session(
            sessionID: "s1",
            changedPaths: ["src/Checkout.tsx"],
            branch: "hyg/checkout-fix",
            workspaceName: "web-app"
        )

        model.micPressDown(
            source: source,
            currentDraft: { draft },
            onDraftChange: { draft = $0 },
            acceptsAudio: false,
            isImportedPhoneSession: false
        )
        currentTime = currentTime.addingTimeInterval(0.12)
        model.micPressUp(
            source: source,
            currentDraft: { draft },
            onDraftChange: { draft = $0 },
            acceptsAudio: false,
            isImportedPhoneSession: false
        )

        try? await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(input.startCalls.count, 1)
        XCTAssertEqual(input.startCalls[0].origin, .userDictateTap)
        XCTAssertEqual(input.startCalls[0].dictionary, dictionary)
        XCTAssertFalse(playback.isActive)
        XCTAssertGreaterThanOrEqual(output.stopCount, 1)
        XCTAssertTrue(model.isListening)

        input.emitPartial("Um, use effect")
        XCTAssertEqual(model.livePartialTranscript, "Um, use effect")
        XCTAssertEqual(draft, "Please check")

        input.emitFinal("Um, use effect in checkout")
        XCTAssertEqual(draft, "Please check `useEffect` in `Checkout.tsx`")
        XCTAssertTrue(model.livePartialTranscript.isEmpty)
        XCTAssertTrue(model.state.canUndoCleanup)
        XCTAssertEqual(model.state.phase, .idle)

        // Manual edit clears undo receipt so undo never overwrites later typing.
        XCTAssertTrue(model.undoCleanup(currentDraft: draft) { draft = $0 })
        XCTAssertEqual(draft, "Please check Um, use effect in checkout")
        XCTAssertFalse(model.state.canUndoCleanup)

        input.emitFinal("Um, use effect in checkout")
        XCTAssertTrue(model.state.canUndoCleanup)
        model.syncDraftChange(draft + " now")
        XCTAssertFalse(model.state.canUndoCleanup)
    }

    func testPressAndHoldStartsHoldDictationAndStopsOnRelease() async {
        let (model, input, _, _, _) = makeModel()
        var draft = ""

        model.micPressDown(
            source: .project(path: "/repo", workspaceName: "harbor-api"),
            currentDraft: { draft },
            onDraftChange: { draft = $0 },
            acceptsAudio: false,
            isImportedPhoneSession: false
        )
        try? await Task.sleep(for: .milliseconds(320))
        XCTAssertEqual(input.startCalls.count, 1)
        XCTAssertEqual(input.startCalls[0].origin, .userDictateHold)
        XCTAssertTrue(model.isHolding)

        model.micPressUp(
            source: .project(path: "/repo", workspaceName: "harbor-api"),
            currentDraft: { draft },
            onDraftChange: { draft = $0 },
            acceptsAudio: false,
            isImportedPhoneSession: false
        )
        XCTAssertEqual(input.stopCount, 1)
        XCTAssertFalse(model.isHolding)
    }

    func testCancelAllDuringAsyncDictationStartCancelsLateMicrophoneStart() async {
        let input = FakeSpeechInput()
        let (model, _, _, _, _) = makeModel(input: input)
        var draft = ""

        input.onStart = {
            model.cancelAll()
        }

        let started = await model.startDictation(
            origin: .userDictateTap,
            source: nil,
            currentDraft: { draft },
            onDraftChange: { draft = $0 }
        )
        XCTAssertFalse(started)
        XCTAssertEqual(input.cancelCount, 1)
        XCTAssertFalse(model.isListening)
        XCTAssertEqual(model.state.phase, .idle)
    }

    // MARK: - Dictionary loading and older-helper fallback

    func testDictionaryFallsBackWithoutSecretPathsWhenHelperReturnsNil() async {
        let (model, _, _, _, _) = makeModel(
            fetchSessionDictionary: { _ in nil },
            fetchProjectDictionary: { _ in nil }
        )

        await model.loadDictionary(
            for: .session(
                sessionID: "s-old",
                changedPaths: ["src/Checkout.tsx", ".env", ".env.example", "certs/server.pem", "src/Cart.ts"],
                branch: "hyg/cart",
                workspaceName: "web-app"
            )
        )
        XCTAssertTrue(model.isUsingFallbackDictionary)
        XCTAssertEqual(model.dictionary.files, ["Checkout.tsx", "Cart.ts"])
        XCTAssertEqual(model.dictionary.branch, "hyg/cart")
        XCTAssertTrue(model.dictionary.terms.contains("Checkout"))
        XCTAssertTrue(model.dictionary.terms.contains("web-app"))

        await model.loadDictionary(for: .project(path: "/work/harbor-api", workspaceName: "harbor-api"))
        XCTAssertTrue(model.isUsingFallbackDictionary)
        XCTAssertEqual(model.dictionary.files, [])
        XCTAssertEqual(model.dictionary.terms, ["harbor-api"])
    }

    // MARK: - Audio recording guards (a8-1b absent) and phone session block

    func testAudioRecordingDisabledWithoutBackendSupportAndOnPhoneSessions() async {
        let (model, _, recorder, _, _) = makeModel()

        // Default when a8-1b is absent (`acceptsAudio == false`).
        XCTAssertFalse(model.setMode(.recordAudio, acceptsAudio: false, isImportedPhoneSession: false))
        XCTAssertEqual(model.state.mode, .dictate)
        XCTAssertEqual(model.state.error, .audioUnsupported)
        let startedWithoutAudio = await model.startRecording(acceptsAudio: false, isImportedPhoneSession: false)
        XCTAssertFalse(startedWithoutAudio)
        XCTAssertEqual(recorder.startCount, 0)

        // Imported "phone" session blocks recording and sending even if a model accepts audio.
        XCTAssertFalse(model.setMode(.recordAudio, acceptsAudio: true, isImportedPhoneSession: true))
        XCTAssertFalse(model.canSend(hasTextOrImages: true, isConnected: true, agentID: Worker.phone, acceptsAudio: true))
        XCTAssertEqual(
            model.sendRefusalMessage(content: "Hello", images: [], agentID: Worker.phone, acceptsAudio: true),
            Copy.Speaking.importedPhoneNote
        )

        // When audio support is present on a regular session, recording attaches and validates caps.
        XCTAssertTrue(model.setMode(.recordAudio, acceptsAudio: true, isImportedPhoneSession: false))
        let clip = AudioPayload(id: "c1", rawData: Data(repeating: 0x05, count: 128), durationSeconds: 3.0)
        recorder.stopPayload = clip
        let started = await model.startRecording(acceptsAudio: true, isImportedPhoneSession: false)
        XCTAssertTrue(started)
        XCTAssertTrue(model.isRecording)
        model.stopRecording(acceptsAudio: true)
        XCTAssertEqual(model.state.attachedClip, clip)
        XCTAssertTrue(model.canSend(hasTextOrImages: false, isConnected: true, agentID: "codex", acceptsAudio: true))
        XCTAssertNil(model.sendRefusalMessage(content: "", images: [], agentID: "codex", acceptsAudio: true))

        // Switching to a non-audio model keeps the clip visible for removal and blocks send.
        model.syncCapabilities(acceptsAudio: false, isImportedPhoneSession: false)
        XCTAssertEqual(model.state.mode, .dictate)
        XCTAssertEqual(model.state.attachedClip, clip)
        XCTAssertFalse(model.canSend(hasTextOrImages: true, isConnected: true, agentID: "codex", acceptsAudio: false))
        XCTAssertEqual(
            model.sendRefusalMessage(content: "Listen", images: [], agentID: "codex", acceptsAudio: false),
            Copy.Speaking.audioUnsupported
        )

        model.removeClip()
        XCTAssertNil(model.state.attachedClip)
        XCTAssertTrue(model.canSend(hasTextOrImages: true, isConnected: true, agentID: "codex", acceptsAudio: false))
    }

    func testDismissalDuringPermissionCannotLeaveRecorderRunning() async {
        let (model, _, recorder, _, _) = makeModel()
        recorder.onStart = { [weak model] in
            XCTAssertTrue(model?.isPreparing == true)
            model?.detach()
        }
        let started = await model.startRecording(acceptsAudio: true, isImportedPhoneSession: false)
        XCTAssertFalse(started)
        XCTAssertFalse(recorder.isRecording)
        XCTAssertFalse(model.isBusy)
        XCTAssertNil(model.state.attachedClip)
    }

    func testCoveringTheComposerStopsCaptureWithoutDiscardingTheDraft() async {
        let window = WindowModel()
        let (model, input, recorder, _, _) = makeModel()
        window.setVoiceVisible(model, true)
        await model.startRecording(acceptsAudio: true, isImportedPhoneSession: false)
        XCTAssertTrue(recorder.isRecording)
        window.setVoiceVisible(model, false)
        XCTAssertFalse(recorder.isRecording)
        XCTAssertNil(window.visibleVoice)
        XCTAssertNil(model.state.attachedClip)

        let clip = AudioPayload(id: "saved", rawData: Data([1]), durationSeconds: 1)
        model.state.attachedClip = clip
        window.setVoiceVisible(model, true)
        var draft = "Typed"
        await model.startDictation(origin: .userDictateTap, source: nil,
                                   currentDraft: { draft }, onDraftChange: { draft = $0 })
        XCTAssertTrue(input.isListening)
        let late = input.onFinal
        window.setVoiceVisible(model, false)
        late?("ignored")
        XCTAssertFalse(input.isListening)
        XCTAssertEqual(draft, "Typed")
        XCTAssertEqual(model.state.attachedClip, clip)
    }

    func testSilentStopAndLateWordsAfterCancellationLeaveDraftAlone() async {
        let (model, input, _, _, playback) = makeModel()
        var draft = "Typed"
        await model.startDictation(origin: .userDictateTap, source: nil,
                                   currentDraft: { draft }, onDraftChange: { draft = $0 })
        XCTAssertFalse(playback.toggleAnswer("Hello", sessionID: "s"))
        XCTAssertFalse(model.canSend(hasTextOrImages: true, isConnected: true, agentID: "codex", acceptsAudio: false))
        model.stopDictation()
        input.emitFinal("")
        XCTAssertFalse(model.isBusy)
        let late = input.onFinal
        model.cancelAll()
        late?("ignored")
        XCTAssertEqual(draft, "Typed")
    }

    func testLosingAudioSupportCancelsCaptureAndRejectsItsCompletion() async {
        let (model, _, recorder, _, _) = makeModel()
        await model.startRecording(acceptsAudio: true, isImportedPhoneSession: false)
        model.syncCapabilities(acceptsAudio: false, isImportedPhoneSession: false)
        recorder.onAutoStopped?(.init(id: "old", rawData: Data([1]), durationSeconds: 1))
        XCTAssertFalse(recorder.isRecording)
        XCTAssertFalse(model.isBusy)
        XCTAssertNil(model.state.attachedClip)
    }

    func testFailedSendRetainsBothAudioAndPreviewPins() async {
        let client = APIClient(config: ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:9", token: "test"))
        let chat = Conversation(id: "s", client: client, startedAt: nil)
        let clip = AudioPayload(id: "clip", rawData: Data([1]), durationSeconds: 1)
        let pin = PreviewPin(id: "pin_1", kind: .dom, label: "Save")
        chat.voice.state.attachedClip = clip
        XCTAssertTrue(chat.hasDraft)
        chat.addPin(pin)
        await chat.send(audio: clip)
        XCTAssertEqual(chat.pins, [pin])
        XCTAssertEqual(chat.voice.state.attachedClip, clip)
        XCTAssertFalse(chat.sendingDraft)
    }

    func testAnAudioQueueEntryCannotBeCancelledForAResendWithoutTheBytes() throws {
        let data = Data(#"{"id":"q","audio_clips":[{"id":"clip","duration_seconds":3}]}"#.utf8)
        let queued = try JSONDecoder().decode(QueuedSteer.self, from: data)
        XCTAssertFalse(queued.canResend)
        XCTAssertEqual(queued.audioClips.first?.durationSeconds, 3)
        XCTAssertTrue(QueuedSteer(id: "old", content: "Text").canResend)
    }

    func testOnlyAnAdvertisedLocalModelAcceptsAudio() throws {
        let worker = Worker(modelID: "voice")
        let info = try JSONDecoder().decode(ModelInfo.self, from: Data(#"{"id":"voice","accepts_audio":true}"#.utf8))
        XCTAssertTrue(worker.acceptsAudio(agents: [], models: [info]))
        let old = try JSONDecoder().decode(ModelInfo.self, from: Data(#"{"id":"voice"}"#.utf8))
        XCTAssertFalse(worker.acceptsAudio(agents: [], models: [old]))
        XCTAssertFalse(Worker(modelID: "other").acceptsAudio(agents: [], models: [info]))
    }

    // MARK: - Error recovery

    func testMissingLanguageAndPermissionErrorsOfferRecoveryWithoutRemoteFallback() async {
        @MainActor final class ErrorLog { var items: [VoiceControlError] = [] }
        let openedErrors = ErrorLog()
        let (model, input, _, _, _) = makeModel(openSettings: { openedErrors.items.append($0) })
        var draft = "Keep this"

        input.startResult = false
        input.error = .missingLanguage(name: "English (UK)", identifier: "en_GB")
        let started = await model.startDictation(
            origin: .userDictateTap,
            source: nil,
            currentDraft: { draft },
            onDraftChange: { draft = $0 }
        )
        XCTAssertFalse(started)
        XCTAssertEqual(draft, "Keep this")
        XCTAssertEqual(model.state.error, .missingLanguage(name: "English (UK)", identifier: "en_GB"))

        // Pre-OS 26 download returns false and opens Settings without remote fallback.
        input.error = nil
        input.downloadResult = false
        let downloaded = await model.downloadMissingLanguage()
        XCTAssertFalse(downloaded)
        XCTAssertEqual(input.downloadCalls, [Locale(identifier: "en_GB")])
        XCTAssertEqual(openedErrors.items, [.missingLanguage(name: "English (UK)", identifier: "en_GB")])

        // Successful download clears the error.
        input.downloadResult = true
        let downloadedRetry = await model.downloadMissingLanguage()
        XCTAssertTrue(downloadedRetry)
        XCTAssertNil(model.state.error)

        // Microphone denial triggers Open Settings.
        model.state.phase = .failed(.microphoneDenied)
        model.openRecoverySettings()
        XCTAssertEqual(openedErrors.items.last, .microphoneDenied)
    }

    // MARK: - Read aloud, /read provider, Changes summary, and morning report hook

    func testReadAloudAnswerChangesSummaryAndMorningReport() async {
        let output = FakeSpeechOutput()
        let playback = MacSpeechPlayback(output: output)

        let messages = [
            ChatMessage(id: "m1", sessionID: "s1", role: .user, content: "Explain"),
            ChatMessage(id: "m2", sessionID: "s1", role: .assistant, content: "Updated `a = 1` in src/app.ts.\n```swift\nlet x = 2\n```"),
            ChatMessage(id: "m3", sessionID: "s1", role: .assistant, content: "   "),
        ]
        XCTAssertEqual(
            VoiceControlsModel.lastAssistantAnswer(in: messages),
            "Updated `a = 1` in src/app.ts.\n```swift\nlet x = 2\n```"
        )

        let token1 = playback.registerAnswerProvider(sessionID: "s1") {
            VoiceControlsModel.lastAssistantAnswer(in: messages)
        }
        XCTAssertTrue(playback.readLastAnswer(for: "s1"))
        XCTAssertEqual(playback.activeTarget, .answer(sessionID: "s1"))
        XCTAssertFalse(output.spokenTexts.last?.contains("```") ?? true)
        XCTAssertFalse(output.spokenTexts.last?.contains("src/app.ts") ?? true)

        // Second registration cannot be cleared by stale unregister token.
        let token2 = playback.registerAnswerProvider(sessionID: "s1") { "Latest answer." }
        playback.unregisterAnswerProvider(sessionID: "s1", token: token1)
        playback.stop()
        XCTAssertTrue(playback.readLastAnswer(for: "s1"))
        XCTAssertEqual(output.spokenTexts.last, "Latest answer.")
        playback.unregisterAnswerProvider(sessionID: "s1", token: token2)

        // ChangesPage Read summary helper.
        let changes = WorkspaceChangesResponse(
            isGitRepo: true,
            branch: "main",
            files: [
                ChangedFileItem(path: "src/Checkout.tsx", status: "M", diff: "@@ -1,1 +1,3 @@\n-a\n+b\n+c\n+d\n"),
                ChangedFileItem(path: "src/Cart.ts", status: "M", diff: "@@ -1,1 +1,1 @@\n-a\n+b\n"),
            ]
        )
        let summaryFiles = VoiceControlsModel.fileChanges(from: changes)
        XCTAssertEqual(summaryFiles, [
            SpeechScript.FileChange(path: "src/Checkout.tsx", added: 3, removed: 1),
            SpeechScript.FileChange(path: "src/Cart.ts", added: 1, removed: 1),
        ])
        XCTAssertTrue(playback.toggleChanges(files: summaryFiles, sessionID: "s1"))
        XCTAssertEqual(output.spokenTexts.last, "Two files changed. The biggest is Checkout.")

        // No voice available clears target and surfaces error.
        output.speakResult = false
        output.error = .noVoiceAvailable
        XCTAssertFalse(playback.toggleAnswer("Hello", sessionID: "s2"))
        XCTAssertNil(playback.activeTarget)
        XCTAssertEqual(playback.error, .noVoiceAvailable)

        // Morning report stays hidden on 404/nil and plays when present.
        output.speakResult = true
        output.error = nil
        let morning = MorningReportAudioModel(playback: playback)
        await morning.load { nil }
        XCTAssertTrue(morning.hasChecked)
        XCTAssertFalse(morning.canReadAloud)
        XCTAssertFalse(morning.toggleReadAloud())

        morning.setInjectedReport(.init())
        XCTAssertFalse(VoiceComposerPolicy.hasMorningReportContent(.init()))
        XCTAssertFalse(morning.canReadAloud)
        XCTAssertFalse(morning.toggleReadAloud())

        let report = SpeechScript.MorningReport(
            ready: [.init(title: "Retry backoff", proof: "12 passed")],
            cost: .init(durationSeconds: 300, localTasks: 1)
        )
        await morning.load { report }
        XCTAssertTrue(morning.canReadAloud)
        XCTAssertTrue(morning.toggleReadAloud())
        XCTAssertTrue(morning.isReading)
        output.finishNaturally()
        XCTAssertFalse(morning.isReading)
    }

    // MARK: - Entitlements, Info.plist, project.yml, and make-app.sh

    func testSigningFilesAndPlistDeclareAudioEntitlementAndUsageDescriptions() throws {
        let macDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()

        let entitlementsURL = macDir.appendingPathComponent("Hypergravity/Hypergravity.entitlements")
        let entitlementsData = try Data(contentsOf: entitlementsURL)
        let entitlements = try XCTUnwrap(
            PropertyListSerialization.propertyList(from: entitlementsData, format: nil) as? [String: Any]
        )
        XCTAssertEqual(entitlements["com.apple.security.device.audio-input"] as? Bool, true)

        let plistURL = macDir.appendingPathComponent("Hypergravity/Info.plist")
        let plistData = try Data(contentsOf: plistURL)
        let plist = try XCTUnwrap(
            PropertyListSerialization.propertyList(from: plistData, format: nil) as? [String: Any]
        )
        XCTAssertFalse((plist["NSMicrophoneUsageDescription"] as? String ?? "").isEmpty)
        XCTAssertFalse((plist["NSSpeechRecognitionUsageDescription"] as? String ?? "").isEmpty)

        let projectYML = try String(contentsOf: macDir.appendingPathComponent("project.yml"), encoding: .utf8)
        XCTAssertTrue(projectYML.contains("CODE_SIGN_ENTITLEMENTS: Hypergravity/Hypergravity.entitlements"))
        XCTAssertTrue(projectYML.contains("NSMicrophoneUsageDescription:"))
        XCTAssertTrue(projectYML.contains("NSSpeechRecognitionUsageDescription:"))
        XCTAssertTrue(projectYML.contains("Hypergravity.entitlements"))

        let makeApp = try String(contentsOf: macDir.appendingPathComponent("make-app.sh"), encoding: .utf8)
        XCTAssertTrue(makeApp.contains(#""${sign[@]}" --entitlements "$MAC/Hypergravity/Hypergravity.entitlements" "$NEW""#))
    }
}
