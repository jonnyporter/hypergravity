import AVFAudio
import Foundation
import Speech
import XCTest

@MainActor
final class TestMicrophone: SlingshotInput {
    var isListening = false
    var error: VoiceControlError?
    var onFinal: ((String) -> Void)?
    var onSegment: ((String, Bool) -> Void)?
    var onLevel: ((Float) -> Void)?
    var onConfigurationChange: (() -> Void)?
    var starts = 0
    var finishes = 0
    var canFinalizeSegment = false
    var time = 0.0
    var lastDictionary: DictationDictionary = .empty

    func startListening(origin: ListeningOrigin, locale: Locale, dictionary: DictationDictionary) async -> Bool {
        XCTAssertEqual(origin, .userSlingshot)
        XCTAssertFalse(isListening)
        starts += 1
        lastDictionary = dictionary
        isListening = error == nil
        return isListening
    }

    func cancelListening() { isListening = false }
    func endLiveInput() { cancelListening() }
    func finishSegment() async { finishes += 1 }
    func downloadLanguagePack(for locale: Locale) async -> Bool { false }

    func pause(_ duration: Double, rms: Float = 0.001) {
        time += duration
        onLevel?(rms)
    }

    func ready(_ ear: SlingshotEar) async {
        ear.start()
        for _ in 0..<100 where !ear.isListening { try? await Task.sleep(for: .milliseconds(5)) }
        XCTAssertTrue(ear.isListening)
    }
}

@MainActor
final class SlingshotEarTests: XCTestCase {
    func testARevisedAppNameWinsBeforeSubmissionAndDoesNotRepeat() async {
        let mic = TestMicrophone()
        mic.canFinalizeSegment = true
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var sent: [String] = []
        ear.sent = { sent.append($0) }
        await mic.ready(ear)
        mic.pause(0.2, rms: 0.2)
        mic.onSegment?("Open claw", false)
        mic.pause(0.66)
        XCTAssertTrue(sent.isEmpty)
        await Task.yield()
        mic.onSegment?("Open Claude Duet", true)
        mic.pause(1)
        XCTAssertEqual(sent, ["Open Claude Duet"])
        mic.onSegment?("Close it", false)
        mic.pause(0.68)
        XCTAssertEqual(sent.count, 1)
        mic.pause(0.2)
        mic.onSegment?("Close it.", true)
        mic.pause(1)
        XCTAssertEqual(sent, ["Open Claude Duet", "Close it"])
        ear.stop()
    }

    func testResumedSpeechAndStopDuringFinalization() async {
        let mic = TestMicrophone()
        mic.canFinalizeSegment = true
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var sent: [String] = []
        ear.sent = { sent.append($0) }
        await mic.ready(ear)
        mic.onSegment?("Write a note", false)
        mic.pause(0.68)
        mic.pause(0.05, rms: 0.1)
        mic.onSegment?("Write a note to Sam", true)
        mic.pause(0.1)
        XCTAssertTrue(sent.isEmpty)
        mic.pause(0.6)
        XCTAssertEqual(sent, ["Write a note to Sam"])
        mic.onSegment?("Open Chrome", false)
        mic.pause(0.68)
        let late = mic.onSegment
        ear.stop()
        late?("Open Chrome", true)
        mic.pause(1)
        XCTAssertEqual(sent, ["Write a note to Sam"])
    }

    func testFinalTimeoutDoesNotDispatchTheTailOrEatTheNextCommand() async {
        let mic = TestMicrophone()
        mic.canFinalizeSegment = true
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var sent: [String] = []
        ear.sent = { sent.append($0) }
        await mic.ready(ear)
        mic.onSegment?("Open Duet", false)
        mic.pause(0.66)
        mic.pause(0.2)
        mic.onSegment?("Open Claude Duet.", true)
        mic.pause(1)
        XCTAssertEqual(sent, ["Open Duet"])
        mic.onSegment?("Open Google Chrome", false)
        mic.pause(0.66)
        mic.pause(0.2)
        mic.pause(0.2, rms: 0.2)
        mic.onSegment?("Close it", true)
        mic.pause(0.65)
        XCTAssertEqual(sent, ["Open Duet", "Open Google Chrome", "Close it"])
        ear.stop()
    }

    func testWithdrawnWordsAreRecoverableButNeverBecomeCommands() async {
        let mic = TestMicrophone()
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var sent: [String] = [], drafts: [String] = []
        ear.sent = { sent.append($0) }
        ear.interrupted = { drafts.append($0) }
        await mic.ready(ear)
        mic.onSegment?("Open Chrome", false)
        mic.onSegment?("", false)
        XCTAssertEqual(ear.partial, "Open Chrome")
        mic.onSegment?("Open Calendar", true)
        mic.pause(1)
        XCTAssertEqual(sent, ["Open Calendar"])
        XCTAssertEqual(drafts, [])

        mic.onSegment?("Send the draft", false)
        mic.onSegment?(" ", true)
        mic.pause(2)
        mic.onSegment?("Read the message", false)
        mic.onSegment?("[noise]", false)
        mic.pause(2)
        mic.onSegment?("", true)
        XCTAssertEqual(drafts, ["Send the draft", "Read the message"])
        XCTAssertTrue(ear.partial.isEmpty)
        XCTAssertEqual(sent, ["Open Calendar"])
        mic.onSegment?("Show Downloads", true)
        mic.pause(1)
        XCTAssertEqual(sent, ["Open Calendar", "Show Downloads"])
        ear.stop()
    }

    /// Feed the actual on-device progressive revisions into the ear without
    /// opening a microphone, connecting an agent or controlling the desktop.
    func testOnDeviceSpeechRevisionsWithSyntheticAudio() async throws {
        guard #available(macOS 26, *),
              let root = ProcessInfo.processInfo.environment["HG_SPEECH_FIXTURES"] else {
            throw XCTSkip("Requires macOS 26 and the synthetic speech fixtures.")
        }
        let url = URL(fileURLWithPath: root).appendingPathComponent("holdout/Daniel-1.aiff")
        guard FileManager.default.fileExists(atPath: url.path) else { throw XCTSkip("No synthetic return command") }
        let mic = TestMicrophone()
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var requests: [String] = []
        ear.sent = { requests.append($0) }
        await mic.ready(ear)
        defer { ear.stop() }
        let module = DictationTranscriber(locale: Locale(identifier: "en-US"), preset: .progressiveLongDictation)
        let analyzer = SpeechAnalyzer(modules: [module])
        let context = AnalysisContext()
        context.contextualStrings = [.general: ["Hypergravity", "Slingshot", "Google Chrome", "Claude Duet"]]
        try await analyzer.setContext(context)
        let results = Task {
            for try await result in module.results {
                mic.pause(0.04, rms: 0.1)
                mic.onSegment?(String(result.text.characters), result.isFinal)
            }
        }
        defer { results.cancel() }
        let file = try AVAudioFile(forReading: url)
        if let end = try await analyzer.analyzeSequence(from: file) {
            try await analyzer.finalizeAndFinish(through: end)
        } else {
            await analyzer.cancelAndFinishNow()
        }
        try await results.value
        mic.pause(1)
        XCTAssertEqual(requests.map(SlingshotPause.words), ["go back to hypergravity"])
    }

    func testMicrophoneInterruptionsOfferDraftsWithoutReplayingOldInput() async {
        let mic = TestMicrophone()
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var drafts: [String] = []
        ear.interrupted = { drafts.append($0) }
        ear.sent = { XCTFail("Unexpected request \($0)") }
        await mic.ready(ear)
        let stale = mic.onSegment
        mic.onSegment?("Look at", false)
        mic.onConfigurationChange?()
        await mic.ready(ear)
        stale?("Look at my email", true)
        mic.onSegment?("Open the file", false)
        mic.time += 4
        ear.checkInput()
        await mic.ready(ear)
        mic.pause(2)
        mic.onSegment?("Final command", false)
        mic.onSegment?(" ", false)
        mic.onConfigurationChange?()
        await mic.ready(ear)
        mic.pause(2)
        XCTAssertEqual(drafts, ["Look at", "Open the file", "Final command"])
        mic.onSegment?("Do not keep", false)
        ear.stop()
        XCTAssertEqual(drafts.count, 3)
    }

    func testTwoQuietCommandsWithTheSameFirstWordAfterFinalTimeout() async {
        let mic = TestMicrophone()
        mic.canFinalizeSegment = true
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var sent: [String] = []
        ear.sent = { sent.append($0) }
        await mic.ready(ear)
        mic.onSegment?("Open Notes", false)
        mic.pause(0.67)
        mic.pause(0.21)
        mic.onSegment?("Open Calendar", true)
        mic.pause(1)
        XCTAssertEqual(sent, ["Open Notes", "Open Calendar"])
        ear.stop()
    }

    func testOnlyFinishedViewportCorrectionsAndPairsTakeTheShortPause() {
        for phrase in [
            "Scroll down 2 pages.", "Scroll half a page down", "Scroll down two pages, no, up a little.",
            "Scroll down, I mean up.", "Zoom in, actually out.", "Scroll to the top then down half a page",
            "Scroll down and then zoom in."
        ] {
            XCTAssertEqual(SlingshotPause.decide(phrase, pause: 0.4, rms: 0, language: "en", wordsPause: 0.26), .send, phrase)
            XCTAssertEqual(SlingshotPause.decide(phrase, pause: 0.22, rms: 0, language: "en", final: true, wordsPause: 0.05), .send, phrase)
            XCTAssertEqual(SlingshotPause.decide(phrase, pause: 0.4, rms: 0, language: "en", wordsPause: 0.1), .listening, phrase)
        }
        for phrase in [
            "Up a little", "Actually, up.", "Scroll down, up", "Turn it up", "Scroll down, no, undo",
            "Scroll down and send", "Type scroll down then zoom in", "Zoom in then out?",
            "Open Mail and scroll up", "Scroll down 4 pages", "Scroll up, no, down,",
            "Scroll down then scroll up then zoom in", "Scroll up; zoom in", "Scroll up, then cancel"
        ] {
            XCTAssertEqual(SlingshotPause.decide(phrase, pause: 0.4, rms: 0, language: "en", wordsPause: 0.26), .listening, phrase)
        }
        for phrase in ["Scroll down, no", "Scroll down. I mean", "Zoom out, I meant", "Scroll up then"] {
            XCTAssertEqual(SlingshotPause.decide(phrase, pause: 1, rms: 0, language: "en", final: true, wordsPause: 1), .listening, phrase)
        }
    }

    func testSpokenRepairSendsOneCorrectedRequestEvenAfterLateFinal() async {
        let mic = TestMicrophone()
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var sent: [String] = []
        ear.sent = { sent.append($0) }
        await mic.ready(ear)
        mic.onSegment?("Scroll down two pages", false)
        mic.pause(0.3)
        mic.onSegment?("Scroll down two pages, no", false)
        mic.pause(0.8)
        XCTAssertTrue(sent.isEmpty)
        mic.pause(0.1, rms: 0.1)
        let corrected = "Scroll down two pages, no, up a little."
        mic.onSegment?(corrected, false)
        mic.pause(0.41)
        XCTAssertEqual(sent, [corrected])
        mic.onSegment?(corrected, true)
        mic.pause(2)
        XCTAssertEqual(sent, [corrected])
        ear.stop()
    }

    func testOnlyCompleteViewportCommandsTakeTheShortPause() {
        for phrase in ["Scroll down", "Zoom in.", "Page up", "Scroll to the top"] {
            XCTAssertEqual(SlingshotPause.decide(phrase, pause: 0.4, rms: 0, language: "en", wordsPause: 0.26), .send)
            XCTAssertEqual(SlingshotPause.decide(phrase, pause: 0.22, rms: 0, language: "en", final: true, wordsPause: 0.05), .send)
            XCTAssertEqual(SlingshotPause.decide(phrase, pause: 0.4, rms: 0.04, language: "en", wordsPause: 0.26), .listening)
            XCTAssertEqual(SlingshotPause.decide(phrase, pause: 0.4, rms: 0, language: "en", wordsPause: 0.1), .listening)
        }
        for phrase in ["Scroll up,", "Scroll up and", "Open Mail", "Send that", "Undo", "Yes"] {
            XCTAssertEqual(SlingshotPause.decide(phrase, pause: 0.4, rms: 0, language: "en", wordsPause: 0.26), .listening)
        }
    }

    func testEndOfSpeech() {
        let table: [(String, Double, Float, SlingshotPause)] = [
            ("", 20, 0, .ignore), ("   ", 3, 0, .ignore), ("...", 2, 0, .ignore),
            ("♪", 9, 0.09, .ignore), ("[noise]", 2, 0, .ignore), ("(cough)", 2, 0, .ignore),
            ("[Music playing]", 1, 0, .ignore), ("uh", 2, 0, .ignore), ("Um, hmm", 2, 0, .ignore),
            ("Open Notes.", 0.69, 0, .listening), ("Open Notes.", 0.7, 0.001, .send),
            ("Open Notes", 0.7, 0, .send), ("Where is it?", 0.71, 0.008, .send),
            ("Open Notes", 3, 0.1, .listening), ("Open Notes", 0.9, 0.018, .listening),
            ("Scroll up", 0.8, 0, .send), ("Go back", 0.7, 0, .send),
            ("Down", 0.7, 0, .send), ("Tomorrow", 0.7, 0, .send),
            ("Open Notes and", 1.49, 0, .listening), ("Open Notes and", 1.5, 0, .send),
            ("Open Notes AND.", 1, 0, .listening), ("And then", 1.2, 0, .listening),
            ("And then", 1.51, 0, .send), ("put it in the", 1.49, 0, .listening),
            ("put it in the", 1.5, 0.1, .listening), ("put it in the", 1.5, 0, .send),
            ("put it into", 1.45, 0, .listening), ("call my", 1, 0, .listening),
            ("This one,", 1.49, 0, .listening), ("This one, ", 1.5, 0, .send),
            ("This one…", 1, 0, .listening), ("I think...", 1.1, 0, .listening),
            ("Include:", 1.2, 0, .listening), ("Find a", 1, 0, .listening),
            ("select 2", 0.7, 0, .send), ("12", 0.7, 0, .send), ("0", 0.7, 0, .send),
            ("12.4", 0.7, 0, .send), ("3:15", 0.8, 0, .send), ("$1,500", 0.8, 0, .send),
            ("Call Marina", 0.8, 0, .send), ("Alex Chen", 0.8, 0, .send),
            ("Anne-Marie", 0.8, 0, .send), ("O’Connor", 0.8, 0, .send),
            ("No, actually", 1, 0, .listening), ("No, actually blue", 0.7, 0, .send),
            ("green, um", 1, 0, .listening), ("green, um, no, red.", 0.7, 0, .send),
            ("No, wait, make it blue.", 0.7, 0, .send), ("Wait for it", 1, 0, .send),
            ("Stop recording", 1, 0, .send), ("Cancel tomorrow's meeting", 1, 0, .send),
            ("Stop", 0, 0.1, .listening), ("Stop.", 0.16, 0, .stop), (" WAIT ", 0.3, 0, .stop),
            ("cancel", 0.2, 0, .stop), ("Stopwatch", 1, 0, .send),
            ("Look. Then", 0.9, 0, .listening), ("Look. Then press it.", 0.71, 0, .send),
            ("Open it. Scroll.", 0.6, 0, .listening), ("Open it. Scroll.", 1, 0, .send),
            ("Yes", 0.7, 0, .send), ("No", 0.7, 0, .send)
        ]
        XCTAssertGreaterThanOrEqual(table.count, 60)
        for (text, time, rms, expected) in table {
            XCTAssertEqual(SlingshotPause.decide(text, pause: time, rms: rms, language: "en"), expected, text)
        }
    }

    func testLanguages() {
        XCTAssertEqual(Set(AppLanguage.tags), Set(Copy.Slingshot.spoken.keys))
        for (tag, list) in Copy.Slingshot.spoken {
            XCTAssertGreaterThanOrEqual(list.stop.count, 3)
            for word in list.stop {
                XCTAssertEqual(SlingshotPause.decide(word + ".", pause: 0, rms: 0.2, language: tag, final: true), .stop, tag)
            }
        }
        let unfinished = ["de": "Öffne die", "es": "Abre el", "fr": "Cherche dans", "ja": "これを",
                          "ko": "사진을", "pl": "Idź do", "pt-BR": "Abra a", "ru": "Найди в", "sv": "Gå till", "zh": "找到然后"]
        for (tag, words) in unfinished {
            XCTAssertEqual(SlingshotPause.decide(words, pause: 0.8, rms: 0, language: tag), .listening, words)
            XCTAssertEqual(SlingshotPause.decide(words, pause: 1.5, rms: 0, language: tag), .send, words)
        }
    }

    func testTwoTurnsAndLateFinalOnOneMicrophone() async {
        let mic = TestMicrophone()
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var sent: [String] = []
        var stopped = 0
        ear.sent = { sent.append($0) }
        ear.stopped = { end in XCTAssertTrue(end); stopped += 1 }
        await mic.ready(ear)
        mic.onSegment?("Make it", false)
        XCTAssertEqual(ear.partial, "Make it")
        mic.pause(0.5)
        mic.onSegment?("Make it green", false)
        mic.pause(0.65, rms: 0.2)
        mic.pause(0.4)
        XCTAssertTrue(sent.isEmpty)
        mic.onSegment?("Make it green.", false)
        mic.pause(0.31)
        XCTAssertEqual(sent, ["Make it green."])
        mic.onSegment?("Make it green.", true)
        mic.pause(2)
        mic.onSegment?("Now", true)
        mic.onSegment?("try red", false)
        mic.onSegment?("try blue", true)
        mic.pause(0.71)
        XCTAssertEqual(sent, ["Make it green.", "Now try blue"])
        mic.onSegment?("Stop.", true)
        XCTAssertEqual(stopped, 1)
        XCTAssertTrue(ear.isListening)
        let late = mic.onSegment
        ear.stop()
        late?("Cancel", true)
        XCTAssertEqual(stopped, 1)
        XCTAssertFalse(mic.isListening)
        XCTAssertEqual(mic.starts, 1)
    }

    /// Music, a fan or a video in the room: the level never falls, only the words stand still.
    func testARoomThatIsNeverQuietStillSendsAndStops() async {
        let mic = TestMicrophone()
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var sent: [String] = [], stopped = 0, talks = 0
        ear.sent = { sent.append($0) }
        ear.stopped = { _ in stopped += 1 }
        ear.talks = { talks += 1 }
        await mic.ready(ear)
        for _ in 0..<40 { mic.pause(0.1, rms: 0.09) }
        XCTAssertEqual(talks, 0)
        for words in ["Open", "Open my", "Open my calendar"] {
            mic.onSegment?(words, false)
            for _ in 0..<9 { mic.pause(0.1, rms: 0.09) }
            XCTAssertTrue(sent.isEmpty, words)
        }
        XCTAssertEqual(talks, 3)
        for _ in 0..<10 { mic.pause(0.1, rms: 0.09) }
        XCTAssertEqual(sent, ["Open my calendar"])
        mic.onSegment?("Open my calendar", true)
        mic.onSegment?("Write to", false)
        for _ in 0..<24 { mic.pause(0.1, rms: 0.09) }
        XCTAssertEqual(sent.count, 1)
        for _ in 0..<4 { mic.pause(0.1, rms: 0.09) }
        XCTAssertEqual(sent, ["Open my calendar", "Write to"])
        mic.onSegment?("Write to", true)
        mic.onSegment?("Stop", false)
        for _ in 0..<6 { mic.pause(0.1, rms: 0.09) }
        XCTAssertEqual(stopped, 1)
        XCTAssertEqual(sent.count, 2)
        ear.stop()
    }

    func testOnlyTheCleanedChannelOfManyIsHeard() throws {
        let layout = try XCTUnwrap(AVAudioChannelLayout(layoutTag: kAudioChannelLayoutTag_DiscreteInOrder | 5))
        let many = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 48_000, interleaved: false, channelLayout: layout)
        let one = try XCTUnwrap(SpeechInput.voiceChannel(of: many))
        let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: many, frameCapacity: 480))
        buffer.frameLength = 480
        for channel in 0..<5 { for frame in 0..<480 { buffer.floatChannelData?[channel][frame] = channel == 0 ? 0.25 : -0.9 } }
        let voice = try XCTUnwrap(SpeechInput.firstChannel(of: buffer, as: one))
        XCTAssertEqual(voice.format.channelCount, 1)
        XCTAssertEqual(voice.frameLength, 480)
        XCTAssertTrue((0..<480).allSatisfy { voice.floatChannelData?[0][$0] == 0.25 })
        XCTAssertNil(SpeechInput.voiceChannel(of: one))
    }

    func testDeviceChangeStalledInputAndRecognizerEnd() async {
        let mic = TestMicrophone()
        let ear = SlingshotEar(input: mic, now: { mic.time })
        await mic.ready(ear)
        let late = mic.onSegment
        mic.onSegment?("unfinished", false)
        mic.onConfigurationChange?()
        await mic.ready(ear)
        late?("stale", true)
        XCTAssertTrue(ear.partial.isEmpty)
        mic.time += 4
        ear.checkInput()
        await mic.ready(ear)
        mic.onSegment?("legacy final", true)
        mic.isListening = false
        ear.checkInput()
        await mic.ready(ear)
        XCTAssertEqual(ear.partial, "legacy final")
        XCTAssertEqual(mic.starts, 4)
        mic.onConfigurationChange?()
        ear.stop()
        try? await Task.sleep(for: .milliseconds(180))
        XCTAssertEqual(mic.starts, 4)
    }

    func testLegacyFinalRearmsBeforeTheWatchdogAndSendsOnlyOnce() async {
        let mic = TestMicrophone()
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var words: [String] = []
        ear.sent = { words.append($0) }
        await mic.ready(ear)
        mic.onSegment?("Go home", true)
        mic.onFinal?("Go home")
        mic.isListening = false
        for _ in 0..<100 where mic.starts < 2 { try? await Task.sleep(for: .milliseconds(5)) }
        XCTAssertEqual(mic.starts, 2)
        mic.pause(0.8)
        mic.pause(2)
        XCTAssertEqual(words, ["Go home"])
        ear.stop()
    }

    func testHoursOfSimulatedInputAndOversizeUtterance() async {
        let mic = TestMicrophone()
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var sent = 0
        ear.sent = { XCTAssertEqual($0, "Turn \(sent)"); sent += 1 }
        await mic.ready(ear)
        for i in 0..<4_000 {
            mic.pause(2)
            mic.onSegment?("Turn \(i)", true)
            mic.pause(0.8)
            XCTAssertTrue(ear.partial.isEmpty)
        }
        mic.onSegment?(String(repeating: "a", count: 17_000), true)
        XCTAssertEqual(ear.error, .messageTooLarge)
        mic.pause(2)
        XCTAssertEqual(sent, 4_000)
        XCTAssertEqual(mic.starts, 1)
        ear.stop()
    }

    func testDenialDoesNotReopenTheMicrophone() async {
        for problem in [VoiceControlError.microphoneDenied, .speechPermissionDenied] {
            let mic = TestMicrophone()
            mic.error = problem
            let ear = SlingshotEar(input: mic)
            ear.start()
            for _ in 0..<100 where ear.error == nil { await Task.yield() }
            XCTAssertEqual(ear.error, problem)
            XCTAssertFalse(ear.isOn)
            ear.checkInput()
            XCTAssertEqual(mic.starts, 1)
        }
    }

    func testDelayedASRDoesNotDoubleCountSilenceAndFinalSendsEarly() async {
        let mic = TestMicrophone()
        let ear = SlingshotEar(input: mic, now: { mic.time })
        var sent: [String] = []
        ear.sent = { sent.append($0) }
        await mic.ready(ear)

        // Voice ends at t = 1.0, delayed ASR text arrives at t = 1.4.
        mic.pause(1.0, rms: 0.1)
        mic.pause(0.4, rms: 0.001)
        mic.onSegment?("Open Notes", false)
        // At t = 1.60: voicePause = 0.60, wordsPause = 0.20 -> not yet.
        mic.pause(0.20, rms: 0.001)
        XCTAssertTrue(sent.isEmpty)
        // At t = 1.66: voicePause = 0.66 >= 0.65 and wordsPause = 0.26 >= 0.25 -> sends without waiting another 0.7s.
        mic.pause(0.06, rms: 0.001)
        XCTAssertEqual(sent, ["Open Notes"])
        mic.onSegment?("Open Notes", true)

        // Final segment sends after 0.35s quiet, while respecting unfinished clauses.
        mic.pause(0.5, rms: 0.1)
        mic.pause(0.36, rms: 0.001)
        mic.onSegment?("Open Mail and", true)
        XCTAssertEqual(sent.count, 1)
        mic.pause(1.15, rms: 0.001)
        XCTAssertEqual(sent, ["Open Notes", "Open Mail and"])

        mic.pause(0.5, rms: 0.1)
        mic.pause(0.36, rms: 0.001)
        mic.onSegment?("Close tab", true)
        XCTAssertEqual(sent, ["Open Notes", "Open Mail and", "Close tab"])
        ear.stop()
    }

    func testSlingshotEarPassesContextualDictionaryCleansFillersAndHandlesCompoundRevisions() async {
        let mic = TestMicrophone()
        let ear = SlingshotEar(input: mic, now: { mic.time })
        ear.dictionaryProvider = { DictationDictionary(terms: ["Hypergravity", "Claude Duet"]) }
        var sent: [String] = []
        ear.sent = { sent.append($0) }
        await mic.ready(ear)

        XCTAssertEqual(mic.lastDictionary.terms, ["Hypergravity", "Claude Duet"])

        // Trailing command verb waits longer instead of cutting the user off mid-sentence.
        XCTAssertEqual(SlingshotPause.decide("Open", pause: 0.9, rms: 0, language: "en"), .listening)
        XCTAssertEqual(SlingshotPause.decide("Open", pause: 1.5, rms: 0, language: "en"), .send)

        // Spoken fillers and stutters are cleaned before sending.
        mic.onSegment?("Um, open open hyper gravity", false)
        mic.pause(0.8)
        XCTAssertEqual(sent, ["Open hyper gravity"])

        // Recognizer merges earlier "hyper gravity" into "Hypergravity" when revising segment.
        mic.onSegment?("Um, open open Hypergravity check status", false)
        XCTAssertEqual(ear.partial, "check status")
        mic.pause(0.8)
        XCTAssertEqual(sent, ["Open hyper gravity", "check status"])
        ear.stop()
    }
}
