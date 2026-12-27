import Foundation
import simd
import Testing
@testable import Shared

struct HolePhotographTests {
    @Test func itIsARingThatIsBrighterAtTheBottom() {
        let middle = HolePhotograph.light(at: .zero), bottom = HolePhotograph.light(at: SIMD2(0, 1)), top = HolePhotograph.light(at: SIMD2(0, -1))
        #expect(bottom > 0.9 && bottom <= 1.001)
        #expect(top > 0.25 && top < 0.6 * bottom)
        #expect(middle < 0.4 * bottom)
        #expect(HolePhotograph.light(at: SIMD2(3.3, 0)) < 0.01)
    }

    /// The person chose the hole's colour, and it stays that colour out of focus.
    @Test func itHasTheColourOfTheHole() {
        let warm = HolePhotograph.color(1, kelvin: Palette.warmest), blue = HolePhotograph.color(1, kelvin: Palette.bluest)
        #expect(warm.x > warm.y && warm.y > warm.z && warm.z > 0.6 * warm.x)
        // Measured where the hole of the first page was drawn out of focus.
        let ring = HolePhotograph.color(0.3, kelvin: Palette.warmest)
        #expect(abs(ring.y / ring.x - 0.77) < 0.06 && abs(ring.z / ring.x - 0.49) < 0.1, "\(ring)")
        #expect(blue.z > blue.x)
        let faint = HolePhotograph.color(0.2, kelvin: Palette.warmest)
        #expect(faint.x > 1.5 * faint.z && faint.x < 0.4 * warm.x)
    }

    @Test func everyWordCanBeReadOnIt() {
        for blueness in [0.0, 0.3, 0.7, 1.0] {
            var settings = ColorSettings.original
            settings.holeBlueness = blueness
            let palette = Palette(settings), rest = HolePhotograph.rest(palette)
            #expect(rest > 0.02 && rest < 0.3, "\(rest)")
            for part in stride(from: 0.0, through: 1, by: 0.1) {
                let ground = HolePhotograph.over(palette.background, HolePhotograph.color(part * rest, kelvin: palette.kelvin))
                for text in [palette.ink, palette.muted, palette.dim] { #expect(text.contrast(with: ground) >= 4.5) }
            }
        }
    }

    @Test func nothingIsLeftOfItAtTheEdge() throws {
        let picture = try #require(HolePhotograph.picture(kelvin: Palette.warmest, across: 96))
        let bytes = try #require(picture.dataProvider?.data as Data?)
        func alpha(_ x: Int, _ y: Int) -> UInt8 { bytes[(y * 96 + x) * 4 + 3] }
        for i in 0..<96 { #expect(alpha(i, 0) == 0 && alpha(i, 95) == 0 && alpha(0, i) == 0 && alpha(95, i) == 0) }
        #expect(alpha(48, 62) > 200)
        #expect(alpha(48, 48) < alpha(48, 62))
    }
}
