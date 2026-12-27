import CoreGraphics
import Foundation

/// What an icon is made of: one thin piece of satin metal with dark glass in its frames, under
/// the lamp of `docs/plan/depth.md`. It is worked out once for each size and colour and kept as
/// a picture, so a long list of icons costs no more than a list of letters.
enum IconBody {
    /// How the piece lies in the light.
    enum Lie: UInt8, Hashable, Sendable {
        /// A hair above the ground.
        case resting
        /// Pushed down to the ground, so its shadow is gone and the light slides off.
        case pressed
        /// Set into a surface. The light falls on the far edge.
        case inset
        /// One even colour, for more contrast.
        case flat
    }

    enum Form: Hashable, Sendable {
        case icon(Icon)
        /// The round body of the main button, as wide as its square.
        case disc
    }

    struct Piece: Hashable, Sendable {
        let form: Form
        /// Pixels of the square it stands in.
        let pixels: Int
        /// Pixels in a point.
        let scale: Int
        let color: UInt32
        let lie: Lie
    }

    /// The free edge around an icon for its shadow, in points.
    static let margin: CGFloat = 2

    /// About as heavy as the letters beside it: 1.5 points at 16, 2 at 24.
    static func line(size: CGFloat, scale: CGFloat) -> CGFloat {
        max(1, ((0.6 + size * 0.055) * scale).rounded())
    }

    // MARK: Kept pictures

    private final class Kept { let image: CGImage; init(_ image: CGImage) { self.image = image } }
    private final class Name: NSObject {
        let piece: Piece
        init(_ piece: Piece) { self.piece = piece }
        override var hash: Int { piece.hashValue }
        override func isEqual(_ other: Any?) -> Bool { (other as? Name)?.piece == piece }
    }
    nonisolated(unsafe) private static let kept: NSCache<Name, Kept> = {
        let cache = NSCache<Name, Kept>()
        cache.countLimit = 800
        return cache
    }()

    static func image(_ icon: Icon, size: CGFloat, scale: CGFloat, color: RGB, lie: Lie = .resting) -> CGImage? {
        image(.icon(icon), size: size, scale: scale, color: color, lie: lie)
    }

    static func image(_ form: Form, size: CGFloat, scale: CGFloat, color: RGB, lie: Lie = .resting) -> CGImage? {
        let whole = max(1, Int(scale.rounded(.up)))
        let piece = Piece(form: form, pixels: max(1, Int((size * CGFloat(whole)).rounded())), scale: whole, color: color.hex, lie: lie)
        let name = Name(piece)
        if let found = kept.object(forKey: name) { return found.image }
        guard let made = make(piece) else { return nil }
        kept.setObject(Kept(made), forKey: name)
        return made
    }

    // MARK: Making one

    static func make(_ piece: Piece) -> CGImage? {
        let scale = CGFloat(piece.scale), size = CGFloat(piece.pixels) / scale
        // The arrow is alone on a filled body and carries a little more.
        let line = piece.form == .icon(.send) ? (line(size: size, scale: scale) * 1.3).rounded() : line(size: size, scale: scale)
        var pen = IconPen(pixels: CGFloat(piece.pixels), line: line)
        if case let .icon(icon) = piece.form { icon.draw(&pen) }

        let room = Int((margin * scale).rounded(.up))
        let side = piece.pixels + 2 * room
        let fine = side > 200 ? 2 : 4
        let n = side * fine
        let body = mask(n, fine: fine, room: room) { context in
            context.setLineWidth(line)
            context.setLineCap(.round)
            context.setLineJoin(.round)
            context.addPath(pen.strokes)
            context.strokePath()
            context.addPath(pen.solids)
            if piece.form == .disc { context.addEllipse(in: CGRect(x: 0, y: 0, width: piece.pixels, height: piece.pixels)) }
            context.fillPath()
        }
        if piece.lie == .flat { return flat(body, side: side, fine: fine, color: RGB(piece.color)) }
        let glass = mask(n, fine: fine, room: room) { context in
            context.addPath(pen.panes)
            context.fillPath()
        }
        return lit(body, glass, side: side, fine: fine, scale: scale, line: line, piece: piece)
    }

    private static func mask(_ n: Int, fine: Int, room: Int, _ draw: (CGContext) -> Void) -> [Float] {
        var bytes = [UInt8](repeating: 0, count: n * n)
        bytes.withUnsafeMutableBytes { raw in
            guard let context = CGContext(data: raw.baseAddress, width: n, height: n, bitsPerComponent: 8, bytesPerRow: n,
                                          space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return }
            context.translateBy(x: 0, y: CGFloat(n))
            context.scaleBy(x: CGFloat(fine), y: -CGFloat(fine))
            context.translateBy(x: CGFloat(room), y: CGFloat(room))
            context.setFillColor(gray: 1, alpha: 1)
            context.setStrokeColor(gray: 1, alpha: 1)
            draw(context)
        }
        return bytes.map { Float($0) / 255 }
    }

    /// A box blur twice over, in both directions: the slope of the edge.
    private static func soft(_ values: [Float], _ n: Int, radius: Int) -> [Float] {
        guard radius > 0 else { return values }
        var from = values, to = [Float](repeating: 0, count: n * n)
        let width = Float(2 * radius + 1)
        for _ in 0..<2 {
            for across in [true, false] {
                let step = across ? 1 : n, row = across ? n : 1
                from.withUnsafeBufferPointer { a in
                    to.withUnsafeMutableBufferPointer { b in
                        for line in 0..<n {
                            let start = line * row
                            var sum: Float = 0
                            for i in 0..<min(radius, n) { sum += a[start + i * step] }
                            for i in 0..<n {
                                if i + radius < n { sum += a[start + (i + radius) * step] }
                                if i - radius - 1 >= 0 { sum -= a[start + (i - radius - 1) * step] }
                                b[start + i * step] = sum / width
                            }
                        }
                    }
                }
                swap(&from, &to)
            }
        }
        return from
    }

    private static func open(_ v: Double) -> Float { Float(v <= 0.04045 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4)) }
    private static func shut(_ v: Float) -> Float { v <= 0.0031308 ? v * 12.92 : 1.055 * pow(v, 1 / 2.4) - 0.055 }

    private static func lit(_ body: [Float], _ glass: [Float], side: Int, fine: Int, scale: CGFloat, line: CGFloat, piece: Piece) -> CGImage? {
        let n = side * fine
        // The piece is slightly round, and its edge is broken by a fine bevel.
        let round = Slope(soft(body, n, radius: wide(0.42 * line, fine)), n, radius: wide(0.42 * line, fine))
        let edge = Slope(soft(body, n, radius: wide(max(0.55, 0.13 * line), fine)), n, radius: wide(max(0.55, 0.13 * line), fine))
        var look = Look(piece.lie)
        // A large face carries less of a gradient than a thin line.
        if piece.form == .disc { look.sheen *= 0.45 }
        // The glass lies lower than its frame. Light that enters above on the left leaves below on the right.
        let pane = Slope(soft(glass, n, radius: wide(0.75 * line, fine)), n, radius: wide(0.75 * line, fine))

        let fall = CGFloat(fine) * scale
        let dropX = Int((0.35 * fall).rounded()), dropY = Int((0.80 * fall).rounded())
        let lipX = Int((0.35 * CGFloat(fine)).rounded()), lipY = Int((0.9 * CGFloat(fine)).rounded())
        let shade = look.shadow > 0 ? soft(body, n, radius: max(1, Int((0.45 * fall).rounded()))) : []

        let color = RGB(piece.color)
        let base = SIMD3<Float>(open(color.red), open(color.green), open(color.blue))
        let white = SIMD3<Float>(repeating: 1)
        var sum = [SIMD4<Float>](repeating: .zero, count: side * side)

        for y in 0..<n {
            for x in 0..<n {
                let i = y * n + x
                let c = body[i], g = glass[i]
                var pixel = SIMD4<Float>.zero
                // 0 at the upper left corner, 1 at the lower right one.
                let along = (0.4 * Float(x) + 0.6 * Float(y)) / Float(n)
                if g > 0 {
                    let a = g * (0.17 - 0.15 * along + 0.10 * max(0, -pane.at(x, y)))
                    pixel = SIMD4(repeating: max(0, a))
                }
                if look.lip > 0, x >= lipX, y >= lipY {
                    // The far edge of the cut catches the light.
                    pixel += SIMD4(repeating: body[(y - lipY) * n + x - lipX] * look.lip * (1 - pixel.w))
                }
                if look.shadow > 0, x >= dropX, y >= dropY {
                    let s = shade[(y - dropY) * n + x - dropX] * look.shadow
                    if s > 0 {
                        pixel *= 1 - s
                        pixel.w += s
                    }
                }
                if c > 0 {
                    var tone = base * (1 + look.sheen * (0.5 - along) * 2)
                    let turn = round.at(x, y) * look.turn
                    tone *= turn > 0 ? 1 + 0.42 * turn : 1 + 0.72 * turn
                    let bevel = edge.at(x, y) * look.turn
                    if bevel > 0 {
                        tone += (white - tone) * look.shine * bevel * bevel
                    } else {
                        tone *= 1 - look.shine * 0.55 * bevel * bevel
                    }
                    let shown = SIMD3(shut(min(1, max(0, tone.x))), shut(min(1, max(0, tone.y))), shut(min(1, max(0, tone.z))))
                    pixel *= 1 - c
                    pixel += SIMD4(shown * c, c)
                }
                sum[(y / fine) * side + x / fine] += pixel
            }
        }
        return picture(sum, side: side, parts: Float(fine * fine))
    }

    private static func wide(_ pixels: CGFloat, _ fine: Int) -> Int { max(1, Int((pixels * CGFloat(fine) / 2).rounded())) }

    private struct Look {
        /// How far the tone falls from the upper left to the lower right.
        var sheen: Float = 0.42
        /// 1 rises towards the person, -1 is cut in.
        var turn: Float = 1
        var shine: Float = 0.85
        var shadow: Float = 0.45
        var lip: Float = 0

        init(_ lie: Lie) {
            switch lie {
            case .resting: break
            case .pressed: (sheen, shine, shadow) = (0.16, 0.30, 0)
            case .inset: (sheen, turn, shine, shadow, lip) = (0, -1, 0.10, 0, 0.34)
            case .flat: (sheen, turn, shine, shadow) = (0, 0, 0, 0)
            }
        }
    }

    /// How much a surface leans towards the lamp: 1 at an edge that faces it, -1 at one that turns away.
    private struct Slope {
        let height: [Float]
        let n: Int
        let reach: Float

        init(_ height: [Float], _ n: Int, radius: Int) {
            self.height = height
            self.n = n
            reach = Float(2 * radius + 1) * 0.5
        }

        func at(_ x: Int, _ y: Int) -> Float {
            guard x > 0, y > 0, x < n - 1, y < n - 1 else { return 0 }
            let i = y * n + x
            let across = height[i + 1] - height[i - 1], down = height[i + n] - height[i - n]
            return min(1, max(-1, (across * 0.62 + down * 0.78) * reach))
        }
    }

    private static func flat(_ body: [Float], side: Int, fine: Int, color: RGB) -> CGImage? {
        let n = side * fine
        var sum = [SIMD4<Float>](repeating: .zero, count: side * side)
        let tone = SIMD4(Float(color.red), Float(color.green), Float(color.blue), 1)
        for y in 0..<n { for x in 0..<n { sum[(y / fine) * side + x / fine] += tone * body[y * n + x] } }
        return picture(sum, side: side, parts: Float(fine * fine))
    }

    private static func picture(_ sum: [SIMD4<Float>], side: Int, parts: Float) -> CGImage? {
        var bytes = [UInt8](repeating: 0, count: side * side * 4)
        for (index, value) in sum.enumerated() {
            let v = value / parts
            let a = min(1, max(0, v.w))
            for part in 0..<3 { bytes[index * 4 + part] = UInt8((min(a, max(0, v[part])) * 255).rounded()) }
            bytes[index * 4 + 3] = UInt8((a * 255).rounded())
        }
        guard let space = CGColorSpace(name: CGColorSpace.sRGB), let provider = CGDataProvider(data: Data(bytes) as CFData) else { return nil }
        return CGImage(width: side, height: side, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: side * 4, space: space,
                       bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue), provider: provider,
                       decode: nil, shouldInterpolate: true, intent: .defaultIntent)
    }
}
