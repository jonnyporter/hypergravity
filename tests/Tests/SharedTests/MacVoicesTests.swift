import AVFAudio
import Foundation
import Testing
@testable import Shared

/// The better voices as both apps use them. Nothing here makes a sound.
@MainActor
struct MacVoicesTests {
    @Test func theFirstPartIsShortAndTheRestIsNot() {
        let sentence = "The importer gave up when a row had two dates."
        let script = "Summary.\nDone. " + Array(repeating: sentence, count: 20).joined(separator: " ") + "\nWant more?"
        let parts = SpeechParts.of(script)
        #expect(parts.first == "Summary. Done. \(sentence)")
        #expect(parts.dropFirst().dropLast(2).allSatisfy { (200...SpeechParts.most).contains($0.count) })
        #expect(parts.last == "Want more?")
        // Only the end of a paragraph has a line break, and nothing is lost.
        #expect(parts[parts.count - 2].hasSuffix("\n"))
        #expect(parts.joined(separator: " ").split(whereSeparator: \.isWhitespace) == script.split(whereSeparator: \.isWhitespace))
    }

    @Test func aTextWithoutAnyEndIsCutBetweenWords() {
        let endless = Array(repeating: "word", count: 2_000).joined(separator: " ")
        let parts = SpeechParts.of(endless)
        #expect(parts.allSatisfy { $0.count <= SpeechParts.longest + 1 && $0.hasPrefix("word") })
        #expect(parts.joined(separator: " ").split(whereSeparator: \.isWhitespace).count == 2_000)
        #expect(SpeechParts.of(String(repeating: "x", count: 4_000)).map(\.count).max()! <= SpeechParts.longest + 1)
        #expect(SpeechParts.of(" \n ").isEmpty)
    }

    @Test func aTextTellsItsLanguage() {
        #expect(SpeechParts.language(of: "The tests pass now, and the importer reads both dates.") == "en")
        #expect(SpeechParts.language(of: "Die Tests laufen jetzt durch, und der Import liest beide Daten.") == "de")
        #expect(SpeechParts.language(of: "完了しました。テストは成功しました。") == "ja")
        #expect(SpeechParts.language(of: "Done.") == nil)
    }

    @Test func theMacReadsPartByPart() async throws {
        let (voices, mac, player, output, own) = try await ready()
        #expect(output.speakPlain("I found the problem in the importer. \(long) The end."))
        #expect(output.isPreparing && !output.isSpeaking)
        try await until { output.currentText == nil }
        #expect(player.played.count == mac.spoken.count && mac.spoken.count > 2)
        #expect(mac.spoken.first == "I found the problem in the importer.")
        #expect(player.played == mac.spoken.map { Data($0.utf8) })
        #expect(own.said.isEmpty && !output.isSpeaking)
        // Never more than two parts ahead of the voice.
        #expect(player.ahead.allSatisfy { $0 <= 3 })
        _ = voices
    }

    @Test func thisDeviceReadsTheRestWhenTheMacCannot() async throws {
        let (voices, mac, player, output, own) = try await ready()
        mac.failsAfter = 1
        output.speakPlain("I found the problem in the importer. \(long)")
        try await until { !own.said.isEmpty }
        #expect(player.played.count == 1)
        #expect(own.said == [long])
        #expect(output.isPreparing || output.isSpeaking)
        output.stop()
        _ = voices
    }

    @Test func withoutBetterVoicesThisDeviceReads() async throws {
        let (voices, mac, _, output, own) = try await ready()
        mac.now.state = .missing
        await voices.look()
        output.speakPlain("Hello there.")
        try await until { !own.said.isEmpty }
        #expect(mac.spoken.isEmpty && voices.isOffering)
        output.stop()
        // They came while nobody looked, for example from the phone.
        mac.now.state = .ready
        output.speakPlain("Hello there again.")
        try await until { !mac.spoken.isEmpty }
        #expect(own.said.count == 1)
        output.stop()
        // The voice of each device was chosen.
        mac.now.voice = ""
        await voices.look()
        output.speakPlain("Hello a third time.")
        try await until { own.said.count == 2 }
        #expect(!voices.isOffering)
        output.stop()
        // Nobody waits for a Mac that is out of reach.
        voices.isReachable = { false }
        let asked = mac.asked
        output.speakPlain("Hello once more.")
        try await until { own.said.count == 3 }
        #expect(mac.asked == asked)
        output.stop()
    }

    @Test func whatStaysHereAndWhatIsNotEnglishNeverGoesToTheMac() async throws {
        let (voices, mac, _, output, own) = try await ready()
        output.speakAnswer("Hello there.", onlyHere: true)
        #expect(own.said == ["Hello there."])
        output.speakPlain("Die Tests laufen jetzt durch, und der Import liest beide Daten.")
        #expect(own.said.count == 2 && own.languages.last?.hasPrefix("de") == true)
        output.stop()
        #expect(mac.spoken.isEmpty)
        _ = voices
    }

    @Test func aNewReadingEndsTheOneBefore() async throws {
        let (voices, mac, player, output, own) = try await ready()
        player.holds = true
        var ends: [Bool] = []
        output.onFinished = { ends.append($0) }
        output.speakPlain(long)
        try await until { player.played.count == 1 }
        output.speakPlain("Something else now, please.")
        try await until { player.played.count == 2 }
        #expect(player.played.last == Data("Something else now, please.".utf8) && ends.isEmpty)
        output.stop()
        #expect(ends == [false] && !output.isSpeaking && output.currentText == nil)
        try await Task.sleep(for: .milliseconds(50))
        #expect(player.played.count == 2 && own.said.isEmpty)
        _ = (voices, mac)
    }

    @Test func aTapChoosesAndLetsHear() async throws {
        let (voices, mac, player, _, _) = try await ready()
        player.holds = true
        voices.choose("bf_emma")
        #expect(voices.now?.voice == "bf_emma" && voices.sampling == "bf_emma")
        try await until { player.played == [Data("bf_emma".utf8)] }
        voices.choose("am_puck")
        try await until { player.played.count == 2 }
        #expect(voices.sampling == "am_puck")
        player.stop()
        try await until { voices.sampling == nil }
        voices.choose(speed: 1.5)
        try await until { player.speeds.last == 1.5 }
        try await until { mac.now.speed == 1.5 }
        #expect(mac.now.voice == "am_puck")
        voices.choose("")
        #expect(voices.sampling == nil && voices.now?.voice == "")
        try await until { mac.now.voice == "" }
    }

    @Test func twoTapsSettleInOrderDespiteASlowFirstSave() async throws {
        let (voices, mac, _, _, _) = try await ready()
        mac.delayFirstChoice = true
        voices.choose("bf_emma")
        try await until { mac.choosing }
        voices.choose("am_puck")
        await voices.look()
        #expect(voices.now?.voice == "am_puck")
        try await until { !voices.isSaving }
        #expect(voices.now?.voice == "am_puck" && mac.now.voice == "am_puck")
        #expect(mac.now.readingVoice == "Puck")
        mac.now.state = .coming
        #expect(mac.now.readingVoice == Copy.Voices.system)
    }

    @Test func aFailedSampleCanBeTriedAgain() async throws {
        let (voices, mac, _, _, _) = try await ready()
        mac.refusesSample = true
        voices.choose("bf_emma")
        try await until { voices.sampleFailed }
        mac.refusesSample = false
        voices.choose("bf_emma")
        try await until { voices.sampling == nil }
        #expect(!voices.sampleFailed)
    }

    @Test func aRefusalSaysWhyAndShowsWhatIsTrue() async throws {
        let (voices, mac, _, _, _) = try await ready()
        mac.now.state = .missing
        await voices.look()
        mac.refuses = APIError.serverError(statusCode: 507, message: "Not enough room.")
        voices.download()
        try await until { voices.problem != nil }
        #expect(voices.problem == "Not enough room." && voices.now?.state == .missing)
        mac.refuses = nil
        voices.download()
        #expect(voices.problem == nil)
        try await until { voices.now?.state == .coming }
    }

    @Test func anOlderMacKnowsNoVoices() async throws {
        let mac = MadeUpMac()
        mac.refuses = APIError.serverError(statusCode: 404, message: "Not Found")
        let voices = MacVoices(player: SilentPlayer())
        voices.connect(mac)
        #expect(await voices.readsAloud() == false)
        #expect(voices.now == nil && !voices.isOffering)
        #expect(voices.problem == Copy.Voices.update)
        voices.connect(nil)
        await voices.look()
        #expect(voices.problem == Copy.Screen.labelNotConnected)
    }

    // MARK: - Stand-ins

    private let long = String(repeating: "It gave up when a row had two dates, and it told nobody about that. ", count: 14)
        .trimmingCharacters(in: .whitespaces)

    private func ready() async throws -> (MacVoices, MadeUpMac, SilentPlayer, SpeechOutput, OwnVoice) {
        let (mac, player, own) = (MadeUpMac(), SilentPlayer(), OwnVoice())
        player.mac = mac
        let voices = MacVoices(player: player)
        voices.connect(mac)
        await voices.look()
        let output = SpeechOutput(mac: voices, player: player, say: { _, words in
            own.said.append(words.speechString)
            own.languages.append(words.voice?.language ?? "")
        })
        return (voices, mac, player, output, own)
    }

    private func until(_ isTrue: () -> Bool) async throws {
        for _ in 0..<500 {
            if isTrue() { return }
            try await Task.sleep(for: .milliseconds(5))
        }
        Issue.record("It never happened")
    }
}

@MainActor
private final class OwnVoice {
    var said: [String] = []
    var languages: [String] = []
}

@MainActor
private final class SilentPlayer: SoundPlaying {
    weak var mac: MadeUpMac?
    var played: [Data] = []
    var speeds: [Double] = []
    var ahead: [Int] = []
    var holds = false
    private var end: CheckedContinuation<Void, Never>?

    func play(_ sound: Data, speed: Double) async throws {
        played.append(sound)
        speeds.append(speed)
        ahead.append((mac?.spoken.count ?? 0) - played.count + 1)
        if holds { await withCheckedContinuation { end = $0 } } else { try? await Task.sleep(for: .milliseconds(5)) }
    }

    func stop() {
        end?.resume()
        end = nil
    }
}

private final class MadeUpMac: VoicesHelper, @unchecked Sendable {
    var now: VoicesNow
    var spoken: [String] = []
    var asked = 0
    var failsAfter = Int.max
    var refuses: APIError?
    var delayFirstChoice = false
    var choosing = false
    var refusesSample = false

    init() {
        let voice = { (id: String, name: String, english: String, person: String) in
            #"{"id":"\#(id)","name":"\#(name)","english":"\#(english)","person":"\#(person)"}"#
        }
        let all = [voice("af_heart", "Heart", "american", "woman"), voice("am_puck", "Puck", "american", "man"),
                   voice("bf_emma", "Emma", "british", "woman")].joined(separator: ",")
        now = try! JSONDecoder().decode(VoicesNow.self, from: Data(#"""
        {"state":"ready","why":null,"voice":"af_heart","speed":1.0,"progress":0,"line":null,"download_bytes":331293712,
         "kept_bytes":167408264,"voices":[\#(all)]}
        """#.utf8))
    }

    @MainActor private func answer() throws -> VoicesNow {
        asked += 1
        if let refuses { throw refuses }
        return now
    }

    @MainActor func fetchVoices(patience: TimeInterval) async throws -> VoicesNow {
        if case .serverError(404, _) = refuses { throw refuses! }
        asked += 1
        return now
    }

    @MainActor func chooseVoice(_ id: String, speed: Double) async throws -> VoicesNow {
        if delayFirstChoice {
            delayFirstChoice = false
            choosing = true
            try await Task.sleep(for: .milliseconds(60))
        }
        now.voice = id
        now.speed = speed
        return try answer()
    }

    @MainActor func downloadVoices() async throws -> VoicesNow {
        if refuses == nil { now.state = .coming }
        return try answer()
    }

    @MainActor func stopVoiceDownload() async throws -> VoicesNow { try answer() }
    @MainActor func removeVoices() async throws -> VoicesNow { try answer() }
    @MainActor func fetchVoiceSample(_ id: String) async throws -> Data {
        if refusesSample { throw APIError.notConfigured }
        return Data(id.utf8)
    }

    @MainActor func speak(_ text: String, small: Bool, patience: TimeInterval) async throws -> Data {
        asked += 1
        guard spoken.count < failsAfter else { throw APIError.serverError(statusCode: 409, message: "") }
        spoken.append(text)
        return Data(text.utf8)
    }
}
