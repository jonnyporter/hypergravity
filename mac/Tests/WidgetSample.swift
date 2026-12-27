import SwiftUI
import XCTest

struct WidgetSample: View {
    let palette = Palette()

    var body: some View {
        VStack(spacing: 20) {
            ForEach([CGFloat(11), 14, 15], id: \.self) { side in
                HStack(spacing: 19) {
                    ForEach([LiveState.Phase.working, .needsYou, .ready, .idle], id: \.self) { phase in
                        LiveMark(phase: phase, size: side, palette: palette).frame(width: 16)
                    }
                    LiveMark(phase: .idle, failed: true, size: side, palette: palette).frame(width: 16)
                    LiveMark(phase: .working, isStale: true, size: side, palette: palette).frame(width: 16)
                }
            }
        }
    }

    static func checkStills() throws {
        for scale in [CGFloat(1), 2, 3] {
            let still = LiveMark(phase: .working, size: 11, palette: Palette())
            let image = try XCTUnwrap(still.bitmap(at: scale))
            XCTAssertEqual(image.width, Int(scale * 11))
            let app = MarkBody(kind: .working, size: 11, palette: Palette())
            let renderer = ImageRenderer(content: app.environment(\.displayScale, scale).environment(\.colorScheme, .dark))
            renderer.scale = scale
            let side = Int(11 * scale)
            let context = try XCTUnwrap(CGContext(data: nil, width: side, height: side, bitsPerComponent: 8,
                bytesPerRow: 4 * side, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
            context.scaleBy(x: scale, y: scale)
            renderer.render(rasterizationScale: scale) { _, draw in draw(context) }
            let reference = try XCTUnwrap(context.makeImage())
            let waiting = LiveMark(phase: .needsYou, size: 11, palette: Palette())
            let ball = NSBitmapImageRep(cgImage: try XCTUnwrap(waiting.bitmap(at: scale)))
            let center = try XCTUnwrap(ball.colorAt(x: side / 2, y: side / 2)?.usingColorSpace(.sRGB))
            XCTAssertGreaterThan(center.blueComponent - center.redComponent, 0.25)
            let pixels = NSBitmapImageRep(cgImage: image)
            let expected = NSBitmapImageRep(cgImage: reference)
            for x in 0..<image.width {
                for y in 0..<image.height {
                    XCTAssertEqual(pixels.colorAt(x: x, y: y), expected.colorAt(x: x, y: y))
                }
            }
        }
    }
}
