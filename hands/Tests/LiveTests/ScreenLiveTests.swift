import Foundation
import Testing
@testable import HandsKit

/// Opt in only on a test Mac with a non-sensitive desktop. No pixels are saved or sent.
@Suite(.onAFreeMac, .enabled(if: ProcessInfo.processInfo.environment["HANDS_LIVE"] == "1"))
@MainActor struct ScreenLiveTests {
    @Test func markedMainDisplay() async throws {
        let mark = ScreenMark()
        let capture = DisplaySource(hevc: true)
        defer { capture.stop(); mark.hide() }
        try await mark.show(control: false) { capture.stop() }
        try await capture.start()
        try mark.check()
        let frame = try await capture.next(level: 0)
        try mark.check()
        #expect(frame?.first == 1 || frame?.first == 2)
    }
}
