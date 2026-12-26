import AppKit
import Testing
@testable import HandsKit

@Suite struct PictureTests {
    private func picture(_ width: Int = 96, _ height: Int = 96, _ draw: (CGContext) -> Void = { _ in }) -> CGImage {
        let context = CGContext(
            data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue
        )!
        context.setFillColor(CGColor(red: 0.9, green: 0.9, blue: 0.9, alpha: 1))
        context.fill(CGRect(x: 0, y: 0, width: width, height: height))
        context.setFillColor(CGColor(red: 0.2, green: 0.3, blue: 0.8, alpha: 1))
        draw(context)
        return context.makeImage()!
    }

    @Test func findsTheLargestPartWithoutWords() throws {
        let window = CGRect(x: 100, y: 100, width: 600, height: 500)
        let above = CGRect(x: 100, y: 130, width: 600, height: 60), below = CGRect(x: 100, y: 520, width: 300, height: 60)
        let blank = try #require(Blank.largest(in: window, besides: [above, below]))
        #expect(!blank.intersects(above))
        #expect(!blank.intersects(below))
        #expect(blank.width > 580)
        #expect(blank.height > 300)
    }

    @Test func aFullWindowHasNoBlankPart() {
        let window = CGRect(x: 0, y: 0, width: 600, height: 400)
        #expect(Blank.largest(in: window, besides: stride(from: 40.0, to: 400, by: 50).map { CGRect(x: 10, y: $0, width: 560, height: 30) }) == nil)
    }

    @Test func aFlatPartIsNoDrawing() {
        #expect(!Blank.isDrawn(picture()))
        // The edge of a page beside the window behind it.
        #expect(!Blank.isDrawn(picture { $0.fill(CGRect(x: 0, y: 0, width: 96, height: 30)) }))
        #expect(!Blank.isDrawn(picture { $0.fill(CGRect(x: 0, y: 0, width: 96, height: 30)); $0.fill(CGRect(x: 0, y: 0, width: 12, height: 96)) }))
    }

    @Test func squaresAreADrawing() {
        #expect(Blank.isDrawn(picture { for x in [10, 40, 70] { $0.fill(CGRect(x: x, y: 40, width: 12, height: 12)) } }))
    }

    @Test func aCursorIsNoChange() {
        let before = picture(640, 480)
        #expect(!Blank.isDifferent(before, picture(640, 480) { $0.fill(CGRect(x: 10, y: 10, width: 1, height: 14)) }))
        #expect(Blank.isDifferent(before, picture(640, 480) { $0.fill(CGRect(x: 10, y: 10, width: 14, height: 14)) }))
    }

    @Test func passwordsAreBlack() throws {
        // At the top left of the window, 20 points wide, in a picture of double size.
        let data = try Desk.jpeg(picture(200, 200), hiding: [CGRect(x: 10, y: 10, width: 20, height: 10)], scale: 2)
        let image = try #require(NSBitmapImageRep(data: data))
        for (x, y) in [(22, 22), (40, 30), (58, 38)] { #expect(try #require(image.colorAt(x: x, y: y)).brightnessComponent < 0.05) }
        for (x, y) in [(5, 5), (80, 30), (40, 60), (40, 170)] { #expect(try #require(image.colorAt(x: x, y: y)).brightnessComponent > 0.8) }
    }
}
