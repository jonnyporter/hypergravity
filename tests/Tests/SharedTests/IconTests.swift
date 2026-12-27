import CoreGraphics
import Foundation
import Testing
@testable import Shared

struct IconTests {
    /// How much of each pixel an icon covers, without light and shadow.
    private struct Cover {
        let side: Int
        let room: Int
        let at: [UInt8]

        init(_ icon: Icon, _ size: CGFloat, scale: CGFloat = 2, lie: IconBody.Lie = .flat) throws {
            let image = try #require(IconBody.image(icon, size: size, scale: scale, color: RGB(0xffffff), lie: lie))
            let bytes = try #require(image.dataProvider?.data) as Data
            (side, room) = (image.width, Int(IconBody.margin * scale))
            let (step, row) = (image.bitsPerPixel / 8, image.bytesPerRow)
            at = (0..<image.width * image.width).map { bytes[$0 / image.width * row + $0 % image.width * step + 3] }
        }

        func row(_ y: Int) -> [UInt8] { Array(at[y * side..<(y + 1) * side]) }
        var filled: Double { at.reduce(0) { $0 + Double($1) } / 255 / Double((side - 2 * room) * (side - 2 * room)) }
        var isFreeAround: Bool {
            (0..<side * side).allSatisfy { i in
                let (x, y) = (i % side, i / side)
                return at[i] == 0 || (room..<side - room).contains(x) && (room..<side - room).contains(y)
            }
        }
    }

    private static let sizes: [CGFloat] = [16, 18, 20, 24]

    @Test(arguments: sizes)
    func everyIconStandsInItsSquareAndIsNeitherFaintNorHeavy(size: CGFloat) throws {
        for icon in Icon.allCases {
            let cover = try Cover(icon, size)
            #expect(cover.isFreeAround, "\(icon) leaves its square at \(size)")
            #expect((0.04...0.42).contains(cover.filled), "\(icon) covers \(cover.filled) at \(size)")
        }
    }

    @Test func noTwoIconsLookTheSame() throws {
        var seen: [[UInt8]: Icon] = [:]
        // The page and the thing it does are the same eye.
        for icon in Icon.allCases where icon != .preview {
            let cover = try Cover(icon, 16)
            #expect(seen[cover.at] == nil, "\(icon) looks like \(String(describing: seen[cover.at]))")
            seen[cover.at] = icon
        }
    }

    /// An icon that is the same on both sides stays so on whole pixels, at every size.
    @Test(arguments: [Icon.send, .stop, .dictate, .wave, .new, .close, .more, .up, .down, .share, .download, .pause, .lock, .eye])
    func theSameOnBothSides(icon: Icon) throws {
        for size in Self.sizes {
            for scale in [CGFloat(1), 2, 3] {
                let cover = try Cover(icon, size, scale: scale)
                func lean(_ row: ArraySlice<UInt8>) -> Int { zip(row, row.reversed()).map { abs(Int($0) - Int($1)) }.max() ?? 0 }
                func most(_ part: ([UInt8]) -> ArraySlice<UInt8>) -> Int { (0..<cover.side).map { lean(part(cover.row($0))) }.max() ?? 0 }
                // Lines an odd number of pixels wide stand half a pixel to one side, all of them together.
                let least = min(most { $0[...] }, most { $0.dropFirst() }, most { $0.dropLast() })
                #expect(least <= 40, "\(icon) leans at \(size), \(scale)x")
            }
        }
    }

    /// Straight lines fill whole pixels, so nothing looks soft on any screen.
    @Test func aLineIsSharpAndHasTheSameWeightEverywhere() throws {
        for size in Self.sizes {
            for scale in [CGFloat(1), 2, 3] {
                let line = Int(IconBody.line(size: size, scale: scale))
                for icon in [Icon.new, .stop, .pause, .sidebar, .panel] {
                    let cover = try Cover(icon, size, scale: scale)
                    // Here only upright lines are crossed.
                    let row = cover.row(cover.side / 2 - (icon == .new ? cover.side / 5 : 0))
                    let soft = row.filter { $0 > 12 && $0 < 243 }
                    #expect(soft.isEmpty, "\(icon) is soft at \(size), \(scale)x: \(soft)")
                    if icon == .new { #expect(row.filter { $0 >= 243 }.count == line) }
                }
            }
        }
    }

    @Test func thePictureOfAnIconIsMadeOnce() throws {
        let one = try #require(IconBody.image(.search, size: 18, scale: 2, color: RGB(0x8f8a99)))
        let two = try #require(IconBody.image(.search, size: 18, scale: 2, color: RGB(0x8f8a99)))
        #expect(one === two)
        let other = try #require(IconBody.image(.search, size: 18, scale: 2, color: RGB(0xffffff)))
        #expect(one !== other)
    }

    @Test func theShadowIsGoneWhenItIsPressed() throws {
        let resting = try Cover(.new, 18, lie: .resting), pressed = try Cover(.new, 18, lie: .pressed), flat = try Cover(.new, 18)
        #expect(resting.at.filter { $0 > 0 }.count > flat.at.filter { $0 > 0 }.count)
        #expect(pressed.at == flat.at)
    }
}

struct VoiceLevelTests {
    @Test func aQuietRoomIsNothingAndAVoiceIsHeard() {
        #expect(VoiceLevel.strength(rms: 0) == 0)
        #expect(VoiceLevel.strength(decibels: -70) == 0)
        #expect(VoiceLevel.strength(decibels: -.infinity) == 0)
        #expect(abs(VoiceLevel.strength(decibels: -32) - 0.5) < 0.001)
        #expect(VoiceLevel.strength(rms: 1) == 1)
    }

    @Test func itRisesAtOnceAndFallsSlowly() {
        #expect(VoiceLevel.next(0.1, hearing: 0.8) == 0.8)
        let next = VoiceLevel.next(0.8, hearing: 0)
        #expect(next > 0.4 && next < 0.8)
        #expect((0..<20).reduce(0.8) { value, _ in VoiceLevel.next(value, hearing: 0) } < 0.001)
    }

    /// The microphone speaks up to fifty times a second, the ring hears a dozen of them.
    @Test func fewMomentsAreShownAndTheLoudestIsAmongThem() {
        var gate = VoiceLevel.Gate()
        #expect(gate.pass(0.2, at: 0) == 0.2)
        #expect(gate.pass(0.9, at: 0.02) == nil)
        #expect(gate.pass(0.1, at: 0.04) == nil)
        #expect(gate.pass(0.1, at: 0.09) == 0.9)
        #expect(gate.pass(0.1, at: 0.18) == 0.1)
        var shown = 0
        for step in 0..<50 where gate.pass(0.5, at: 1 + Double(step) * 0.02) != nil { shown += 1 }
        #expect(shown <= 13)
    }
}

struct MessageButtonTests {
    private func row(_ action: Work.Action?) -> WorkRow {
        WorkRow(mark: .working, line: "", next: action.map { .step(Work.Step($0, "")) })
    }

    @Test func itStopsOnlyWhereNothingIsWritten() {
        #expect(MessageButton(row: row(.stop), hasDraft: false) == .stop)
        #expect(MessageButton(row: row(.stop), hasDraft: true) == .send)
        #expect(MessageButton(row: row(.stop), hasDraft: true, canSteer: true) == .queue)
    }

    @Test func otherwiseItSends() {
        #expect(MessageButton(row: nil, hasDraft: false) == .send)
        #expect(MessageButton(row: nil, hasDraft: true) == .send)
        #expect(MessageButton(row: row(nil), hasDraft: false) == .send)
        #expect(MessageButton(row: row(.allow), hasDraft: false) == .send)
    }
}
