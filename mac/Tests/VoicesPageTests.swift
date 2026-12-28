import SwiftUI
import XCTest


/// The page for voices in every state. With HG_VOICE_PICTURES it is also drawn into that folder, without a window.
@MainActor
final class VoicesPageTests: XCTestCase {
    private final class MadeUp: VoicesHelper, @unchecked Sendable {
        let now: VoicesNow
        var chosenVoices: [(String, Double)] = []
        var sampledVoices: [String] = []
        init(_ now: VoicesNow) { self.now = now }
        func fetchVoices(patience: TimeInterval) async throws -> VoicesNow { now }
        func chooseVoice(_ id: String, speed: Double) async throws -> VoicesNow {
            chosenVoices.append((id, speed))
            return now
        }
        func downloadVoices() async throws -> VoicesNow { now }
        func stopVoiceDownload() async throws -> VoicesNow { now }
        func removeVoices() async throws -> VoicesNow { now }
        func fetchVoiceSample(_ id: String) async throws -> Data {
            sampledVoices.append(id)
            return Data()
        }
        func speak(_ text: String, small: Bool, patience: TimeInterval) async throws -> Data { Data() }
    }

    private func now(_ state: String, voice: String = "af_heart", more: String = "") throws -> VoicesNow {
        let all = [("af_heart", "Heart", "american", "woman"), ("af_bella", "Bella", "american", "woman"),
                   ("af_nova", "Nova", "american", "woman"), ("am_michael", "Michael", "american", "man"),
                   ("am_fenrir", "Fenrir", "american", "man"), ("am_puck", "Puck", "american", "man"),
                   ("bf_emma", "Emma", "british", "woman"), ("bm_george", "George", "british", "man")]
            .map { #"{"id":"\#($0.0)","name":"\#($0.1)","english":"\#($0.2)","person":"\#($0.3)"}"# }.joined(separator: ",")
        return try JSONDecoder().decode(VoicesNow.self, from: Data(#"""
        {"state":"\#(state)","voice":"\#(voice)","speed":1.0,"progress":0.42,"download_bytes":331293712,"kept_bytes":167408264,
         "voices":[\#(all)]\#(more)}
        """#.utf8))
    }

    func testUnavailableStateKeepsSavedVoice() async throws {
        let helper = MadeUp(try now("unavailable", voice: "af_heart", more: #","why":"This copy of Hypergravity can’t run these voices.""#))
        let voices = MacVoices()
        voices.connect(helper)
        await voices.look()

        voices.choose("")
        voices.choose(speed: 1.2)
        try await Task.sleep(for: .milliseconds(50))

        XCTAssertEqual(helper.chosenVoices.count, 1)
        XCTAssertEqual(helper.chosenVoices.first?.0, "af_heart")
        XCTAssertEqual(helper.chosenVoices.first?.1, 1.2)
        XCTAssertTrue(helper.sampledVoices.isEmpty)
    }

    func testEveryStateHasOneThingToDo() async throws {
        let states: [(String, VoicesNow)] = [
            ("ready", try now("ready")),
            ("missing", try now("none")),
            ("failed", try now("none", more: #","why":"The download is damaged. Get the voices again.""#)),
            ("coming", try now("coming", more: #","line":"Downloading, 139 MB of 331 MB""#)),
            ("own", try now("ready", voice: "")),
            ("unavailable", try now("unavailable", more: #","why":"These voices need macOS 15 or later.""#)),
        ]
        for (name, state) in states {
            let voices = MacVoices()
            voices.connect(MadeUp(state))
            await voices.look()
            XCTAssertEqual(voices.now, state)
            for phone in [true, false] {
                try drawPage("voices-" + name, phone: phone) {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 0) {
                            VoicesPage(voices: voices)
                            VoicesFoot(voices: voices).padding(.top, 26)
                        }.padding(20)
                    }
                    .frame(width: phone ? nil : 563, height: phone ? nil : 560)
                    .background(HG.background)
                }
            }
            for (width, height) in [(560, 560), (393, 760)] {
                let page = VStack(alignment: .leading, spacing: 0) {
                    VoicesPage(voices: voices)
                    VoicesFoot(voices: voices).padding(.top, 26)
                    Spacer(minLength: 0)
                }
                let host = NSHostingView(rootView: page.padding(24).frame(width: CGFloat(width), height: CGFloat(height))
                    .background(HG.background).environment(\.colorScheme, .dark).environment(\.displayScale, 2))
                host.appearance = NSAppearance(named: .darkAqua)
                host.frame = NSRect(x: 0, y: 0, width: width, height: height)
                host.layoutSubtreeIfNeeded()
                XCTAssertLessThanOrEqual(host.fittingSize.width, CGFloat(width) + 1, name)
                guard let folder = ProcessInfo.processInfo.environment["HG_VOICE_PICTURES"] else { continue }
                let picture = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: width * 2, pixelsHigh: height * 2,
                    bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                    bytesPerRow: 0, bitsPerPixel: 0))
                picture.size = host.bounds.size
                host.cacheDisplay(in: host.bounds, to: picture)
                try XCTUnwrap(picture.representation(using: .png, properties: [:]))
                    .write(to: URL(fileURLWithPath: folder).appendingPathComponent("\(name)-\(width).png"))
            }
        }
    }
}
