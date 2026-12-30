import XCTest
import Foundation
import SwiftUI

@MainActor
final class OfflineDictationTests: XCTestCase {
    func testLocalHintsKeepStopSeparateFromOrdinaryDictation() {
        let names = ["Halox", "Hypergravity", "Duet", "stop"]
        XCTAssertEqual(DictationModel.hints(names, origin: .userSlingshot, language: "en"),
                       ["Hypergravity", "Slingshot", "Halox", "Duet", "Stop"])
        XCTAssertEqual(DictationModel.hints([], origin: .userDictateTap, language: "en"), [])
        XCTAssertFalse(DictationModel.hints([], origin: .userSlingshot, language: "fr").contains("Stop"))
        let long = (1...32).map { String(repeating: "a", count: 46) + String($0) }
        let prompt = DictationModel.hints(long, origin: .userSlingshot, language: "en")
        XCTAssertEqual(prompt.last, "Stop")
        XCTAssertLessThan(prompt.joined(separator: ", ").count, 480)
    }

    func testDownloadHostsAndRedirects() {
        XCTAssertTrue(ModelTransfer.allowed(DictationModel.base.url))
        XCTAssertTrue(ModelTransfer.allowed(URL(string: "https://cas-bridge.xethub.hf.co/files/1")))
        let credentials = "u:p"
        for url in ["http://huggingface.co/a", "https://huggingface.co.bad.example/a", "https://hf.co@localhost/",
                    "https://\(credentials)@hf.co/", "https://hf.co:9443/", "file:///tmp/model"] {
            XCTAssertFalse(ModelTransfer.allowed(URL(string: url)))
        }
    }

    func testOptInCatalogDownload() async throws {
        guard ProcessInfo.processInfo.environment["HG_SPEECH_NETWORK"] == "1" else { return }
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let progress = expectation(description: "Download progress")
        progress.assertForOverFulfill = false
        let transfer = ModelTransfer(.base) { value in if value > 0 { progress.fulfill() } }
        try await transfer.fetch(into: root)
        await fulfillment(of: [progress], timeout: 2)
        try DictationModel.base.verify(root.appendingPathComponent(DictationModel.base.filename))
        let cancelled = Task { try await transfer.fetch(into: root) }
        cancelled.cancel()
        do {
            try await cancelled.value
            XCTFail("Cancelled download was installed")
        } catch {}
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: root.path), [DictationModel.base.filename])
    }

    func testSettingsLayout() throws {
        guard let path = ProcessInfo.processInfo.environment["HG_SPEECH_PICTURES"] else { return }
        let defaults = try TestDefaults.make(in: self)
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        let app = AppModel(preferences: Preferences(defaults: defaults), login: LoginItem(keeper: keeper))
        for width: CGFloat in [440, 600] {
            let content = DictationSettings().padding(18).frame(width: width).background(HG.background)
                .environment(app).defaultAppStorage(defaults).environment(\.colorScheme, .dark)
            let view = NSHostingView(rootView: content)
            view.appearance = NSAppearance(named: .darkAqua)
            let size = view.fittingSize
            XCTAssertEqual(size.width, width, accuracy: 1)
            view.frame = CGRect(origin: .zero, size: size)
            view.layoutSubtreeIfNeeded()
            let image = try XCTUnwrap(view.bitmapImageRepForCachingDisplay(in: view.bounds))
            view.cacheDisplay(in: view.bounds, to: image)
            let data = try XCTUnwrap(image.representation(using: .png, properties: [:]))
            try data.write(to: URL(fileURLWithPath: path).appendingPathComponent("dictation-\(Int(width)).png"))
        }
    }
    func testModelChoiceIsExplicitAndDoesNotChangeVoiceApprovals() throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        XCTAssertNil(DictationModel.selected(for: .userSlingshot, defaults: defaults))
        defaults.set("small.en", forKey: DictationModel.choiceKey)
        for origin in [ListeningOrigin.userSlingshot, .userDictateHold, .userDictateTap] {
            XCTAssertEqual(DictationModel.selected(for: origin, defaults: defaults), .small)
        }
        XCTAssertNil(DictationModel.selected(for: .userVoiceAnswer, defaults: defaults))
        XCTAssertNil(DictationModel.selected(for: .automatic, defaults: defaults))
        XCTAssertFalse(DictationModel.small.accepts(Locale(identifier: "es-ES")))
        XCTAssertTrue(DictationModel.turbo.accepts(Locale(identifier: "es-ES")))
        XCTAssertTrue(DictationModel.small.accepts(Locale(identifier: "en-GB")))
        XCTAssertFalse(DictationModel.processing(whenReading: false, defaults: defaults))
        let affected = OperatingSystemVersion(majorVersion: 27, minorVersion: 2, patchVersion: 1)
        let other = OperatingSystemVersion(majorVersion: 26, minorVersion: 2, patchVersion: 1)
        XCTAssertFalse(DictationModel.processing(whenReading: true, defaults: defaults, system: affected, builtIn: true))
        XCTAssertTrue(DictationModel.processing(whenReading: true, defaults: defaults, system: affected, builtIn: false))
        XCTAssertTrue(DictationModel.processing(whenReading: true, defaults: defaults, system: other, builtIn: true))
        defaults.set("off", forKey: DictationModel.processingKey)
        XCTAssertFalse(DictationModel.processing(whenReading: true, defaults: defaults, system: other, builtIn: false))
        defaults.set("on", forKey: DictationModel.processingKey)
        XCTAssertTrue(DictationModel.processing(whenReading: true, defaults: defaults, system: affected, builtIn: true))
        XCTAssertTrue(DictationModel.processing(whenReading: false, defaults: defaults))
        defaults.set("en-GB", forKey: DictationModel.languageKey)
        XCTAssertEqual(DictationModel.locale(Locale(identifier: "en-US"), defaults: defaults).identifier, "en-GB")
        XCTAssertEqual(DictationModel.vocabulary("  Halox, ,CLAUDE Duet,halox\nApple "), ["Halox", "CLAUDE Duet", "Apple"])
        XCTAssertEqual(DictationModel.vocabulary((1...45).map { "name-\($0)" }.joined(separator: ",")).count, 32)
    }

    func testQuietSpeechClicksAndPauseBoundaries() throws {
        var phrase = DictationPhrase()
        let silence = [Float](repeating: 0, count: 1600)
        let voice = [Float](repeating: 0.01, count: 1600)
        for _ in 0..<200 { XCTAssertNil(try phrase.append(silence, rms: 0)) }
        XCTAssertNil(try phrase.append(voice, rms: 0.01))
        for _ in 0..<5 { XCTAssertNil(try phrase.append(silence, rms: 0)) }
        for _ in 0..<3 { XCTAssertNil(try phrase.append(voice, rms: 0.01)) }
        for _ in 0..<4 { XCTAssertNil(try phrase.append(silence, rms: 0)) }
        XCTAssertNil(try phrase.append(voice, rms: 0.01))
        for _ in 0..<4 { XCTAssertNil(try phrase.append(silence, rms: 0)) }
        XCTAssertEqual(try phrase.append(silence, rms: 0)?.count, 13 * 1600)
        XCTAssertNil(phrase.finish())
        XCTAssertThrowsError(try phrase.append(voice, rms: .nan))
        XCTAssertThrowsError(try phrase.append(Array(repeating: 0.1, count: 480_000), rms: 0.1))
    }

    func testNoActionTrialStopsAndIgnoresLateRevisions() async {
        let mic = TestMicrophone()
        let trial = DictationTrial(input: mic)
        trial.start(reading: false)
        await mic.ready(trial.ear)
        mic.onSegment?("Go back to Hypergravity", true)
        try? await Task.sleep(for: .milliseconds(410))
        mic.pause(0.4)
        XCTAssertEqual(trial.words, "Go back to Hypergravity")
        XCTAssertTrue(Slingshot.opensMainWindow(trial.words))
        XCTAssertFalse(mic.isListening)
        mic.onSegment?("Open Chrome", true)
        XCTAssertEqual(trial.raw, "Go back to Hypergravity")
        trial.start(reading: true)
        await mic.ready(trial.ear)
        mic.onSegment?("Stop", true)
        XCTAssertFalse(trial.ear.isOn)
        XCTAssertEqual(trial.words, "Stop")
    }

    func testRejectTruncatedModels() throws {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try Data("partial".utf8).write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        for model in DictationModel.allCases {
            XCTAssertThrowsError(try model.verify(file))
            XCTAssertEqual(model.url.host, "huggingface.co")
            XCTAssertEqual(model.digest.count, 64)
        }
    }

    func testRealSpeechEngineWhenFixturesAreProvided() async throws {
        guard let folder = ProcessInfo.processInfo.environment["HG_SPEECH_FIXTURES"] else {
            throw XCTSkip("Supply a local model, helper and synthetic test fixture.")
        }
        let root = URL(fileURLWithPath: folder)
        let file = root.appendingPathComponent(DictationModel.small.filename)
        try DictationModel.small.verify(file)
        let hints = DictationModel.hints(["Chrome", "Claude Duet", "Duet", "Halox", "Codex"], origin: .userSlingshot, language: "en")
        let worker = DictationWorker(executable: root.appendingPathComponent("hypergravity-speech"), file: file,
                                     language: "en", vocabulary: hints)
        defer { worker.close() }
        try await worker.start()
        let silent = try await worker.transcribe([Float](repeating: 0, count: 16000))
        XCTAssertTrue(silent.isEmpty)
        let audio = try Data(contentsOf: root.appendingPathComponent("command.f32")).withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
        let words = try await worker.transcribe(audio)
        XCTAssertEqual(SlingshotPause.words(words), "open hypergravity and then switch to halox")
        let stop = try Data(contentsOf: root.appendingPathComponent("stop.f32")).withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
        let command = try await worker.transcribe(stop)
        XCTAssertTrue(SlingshotPause.isStop(SlingshotPause.words(command), language: "en"))
        worker.close()
        do {
            _ = try await worker.transcribe(audio)
            XCTFail("Cancelled workers must reject more audio")
        } catch {}
    }
}
