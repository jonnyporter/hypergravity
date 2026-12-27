import SwiftUI
import XCTest

struct MarkSample: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 24) {
                OrbitRing(size: 12, dotSize: 3.5, lineWidth: 1.2)
                OrbitRing(size: 16, dotSize: 4.5, lineWidth: 1.3)
                OrbitRing(size: 18, dotSize: 5)
                OrbitRing()
                OrbitRing(size: 34, dotSize: 9)
                OrbitRing(size: 44, dotSize: 12, lineWidth: 2)
            }
            .frame(maxWidth: .infinity)
            HStack(spacing: 0) {
                forGround(HG.background).environment(\.colorScheme, .dark)
                forGround(Color(white: 0.92)).environment(\.colorScheme, .light)
            }
            ForEach([CGFloat(12), 16, 20], id: \.self) { side in
                HStack(spacing: 21) {
                    ForEach([StatusMark.Kind.working, .waiting, .ready, .done, .failed, .arrived, .unfinished], id: \.self) { kind in
                        StatusMark(kind: kind, size: side).frame(width: 20, height: 20)
                    }
                }
                .saturation(side == 16 ? 0 : 1)
            }
            Divider()
            ForEach([StatusMark.Kind.working, .waiting, .ready, .done, .failed], id: \.self) { kind in
                HStack(spacing: 12) {
                    StatusMark(kind: kind, size: 13)
                    Text(kind.spoken).foregroundStyle(HG.ink).type(.macRow)
                }
            }
        }
        .padding(.horizontal, 24)
    }

    private func forGround(_ color: Color) -> some View {
        HStack(spacing: 14) {
            OrbitRing(size: 12, dotSize: 3.5, lineWidth: 1.2)
            StatusMark(kind: .working, size: 12)
            OrbitRing(size: 18, dotSize: 5)
            StatusMark(kind: .working, size: 18)
        }
        .frame(maxWidth: .infinity, minHeight: 34)
        .background(color)
    }
}

extension MarkSample {
    /// Compare silhouettes with no hue, no shading and no label.
    static func checkShapes() throws {
        for scale in 1...3 {
            let front = try hotPixels(at: 0, scale: scale)
            XCTAssertGreaterThan(front, 3 * scale * scale)
            XCTAssertLessThan(try hotPixels(at: 1.5, scale: scale), front / 3)
            var masks: [Set<Int>] = []
            for kind in [MarkBody.Kind.working, .waiting, .ready, .done, .failed] {
                let mark = MarkBody(kind: kind, size: 12, palette: Palette()).environment(\.displayScale, CGFloat(scale))
                let renderer = ImageRenderer(content: mark)
                renderer.scale = CGFloat(scale)
                let image = try XCTUnwrap(renderer.cgImage)
                let rep = NSBitmapImageRep(cgImage: image)
                XCTAssertEqual(image.width, 12 * scale)
                var mask = Set<Int>()
                for y in 0..<image.height {
                    for x in 0..<image.width where (rep.colorAt(x: x, y: y)?.alphaComponent ?? 0) > 0.35 {
                        mask.insert(y * image.width + x)
                    }
                }
                XCTAssertGreaterThan(mask.count, 10 * scale * scale)
                for other in masks {
                    XCTAssertGreaterThan(mask.symmetricDifference(other).count, 10 * scale * scale)
                }
                masks.append(mask)
            }
        }
    }

    private static func hotPixels(at time: Double, scale: Int) throws -> Int {
        let mark = MarkBody(kind: .working, size: 12, palette: Palette(),
                            time: Date(timeIntervalSinceReferenceDate: time),
                            spinner: .init(diameter: 3.5, width: 1.2, color: .gray))
        let renderer = ImageRenderer(content: mark.environment(\.displayScale, CGFloat(scale)))
        renderer.scale = CGFloat(scale)
        let rep = NSBitmapImageRep(cgImage: try XCTUnwrap(renderer.cgImage))
        if time == 1.5 {
            let center = try XCTUnwrap(rep.colorAt(x: 6 * scale, y: 6 * scale)?.usingColorSpace(.sRGB))
            XCTAssertLessThan(center.redComponent, 0.13)
            XCTAssertGreaterThan(center.alphaComponent, 0.98)
        }
        var count = 0
        for y in 0..<rep.pixelsHigh {
            for x in 0..<rep.pixelsWide {
                guard let color = rep.colorAt(x: x, y: y)?.usingColorSpace(.sRGB) else { continue }
                if (color.redComponent - color.blueComponent) * color.alphaComponent > 0.3 { count += 1 }
            }
        }
        return count
    }
}
