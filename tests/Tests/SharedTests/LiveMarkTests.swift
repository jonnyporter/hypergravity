import Testing
@testable import Shared

@MainActor struct LiveMarkTests {
    @Test func sameShapeAsInTheApp() {
        let colors = Palette()
        #expect(LiveMark(phase: .working, palette: colors).kind == .working)
        #expect(LiveMark(phase: .needsYou, palette: colors).kind == .waiting)
        #expect(LiveMark(phase: .ready, palette: colors).kind == .ready)
        #expect(LiveMark(phase: .idle, palette: colors).kind == .done)
        #expect(LiveMark(phase: .idle, failed: true, palette: colors).kind == .failed)
        #expect(LiveMark(phase: .working, isStale: true, palette: colors).kind == .unfinished)
        #expect(LiveMark(phase: .idle, isStale: true, failed: true, palette: colors).kind == .unfinished)
    }
}
