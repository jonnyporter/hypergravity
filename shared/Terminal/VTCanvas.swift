#if canImport(GhosttyVt)
import CoreText
import Foundation

/// A backing bitmap lives on the parser queue. AppKit and UIKit only present images.
final class VTCanvas {
    let size: CGFloat
    let cell: CGSize
    private let font: CTFont
    private let scale: CGFloat
    private let emoji: CTFont
    private var ascii = [CGGlyph](repeating: 0, count: 128)
    private var context: CGContext?
    private var glyphs: [String: CTLine] = [:]
    private var colors: [UInt32: CGColor] = [:]
    private var lastCursor: Int?
    private var lastColumn = 0, lastStyle = -1
    private var image: CGImage?
    private var lastPaper: UInt32?

    init(size: CGFloat, scale: CGFloat) {
        self.scale = scale
        self.size = size
        emoji = CTFontCreateWithName("AppleColorEmoji" as CFString, size, nil)
        font = CTFontCreateWithName("GeistMono-Regular" as CFString, size, nil)
        cell = CGSize(width: ceil(size * 0.6 * scale) / scale, height: ceil(size * 1.4))
        let codes = (0..<128).map { UniChar($0) }
        CTFontGetGlyphsForCharacters(font, codes, &ascii, codes.count)
    }

    private func color(_ rgb: UInt32) -> CGColor {
        if let value = colors[rgb] { return value }
        let value = CGColor(red: CGFloat(rgb >> 16) / 255, green: CGFloat(rgb >> 8 & 255) / 255,
                            blue: CGFloat(rgb & 255) / 255, alpha: 1)
        if colors.count < 512 { colors[rgb] = value }
        return value
    }

    func draw(_ frame: VTFrame, bounds: CGSize, cursorOn: Bool = true, force: Bool = false) -> CGImage? {
        let w = Int(ceil(bounds.width * scale)), h = Int(ceil(bounds.height * scale))
        guard w > 0, h > 0, w <= 8192, h <= 8192, w * h <= 16_777_216 else { return nil }
        let reset = context?.width != w || context?.height != h
        if reset {
            context = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
            context?.translateBy(x: 0, y: CGFloat(h))
            context?.scaleBy(x: scale, y: -scale)
        }
        guard let ctx = context else { return nil }
        var dirty = frame.dirty
        if reset || force || frame.paper != lastPaper {
            ctx.setFillColor(color(frame.paper))
            ctx.fill(CGRect(origin: .zero, size: bounds))
            dirty = IndexSet(integersIn: frame.lines.indices)
            lastPaper = frame.paper
        }
        let row = frame.cursor >= 0 && cursorOn ? frame.y : nil
        if row != lastCursor || frame.x != lastColumn || frame.cursor != lastStyle {
            if let lastCursor { dirty.insert(lastCursor) }
            if let row { dirty.insert(row) }
            lastCursor = row
            lastColumn = frame.x
            lastStyle = frame.cursor
        }
        if dirty.isEmpty { return image }
        image = nil
        var run = [CGGlyph](), positions = [CGPoint]()
        run.reserveCapacity(512)
        positions.reserveCapacity(512)
        let offset = (CTFontGetAscent(font) - CTFontGetDescent(font)) / 2
        for y in dirty where frame.lines.indices.contains(y) {
            let pos = CGFloat(y) * cell.height
            ctx.setFillColor(color(frame.paper))
            ctx.fill(CGRect(x: 0, y: pos, width: bounds.width, height: cell.height))
            var runInk: UInt32 = 0
            let base = ((pos + cell.height / 2 + offset) * scale).rounded() / scale
            func flush() {
                guard !run.isEmpty else { return }
                ctx.setFillColor(color(runInk))
                ctx.saveGState()
                ctx.scaleBy(x: 1, y: -1)
                ctx.textMatrix = .identity
                CTFontDrawGlyphs(font, run, positions, run.count, ctx)
                ctx.restoreGState()
                run.removeAll(keepingCapacity: true)
                positions.removeAll(keepingCapacity: true)
            }
            for (x, item) in frame.lines[y].enumerated() where item.width > 0 {
                let r = CGRect(x: CGFloat(x) * cell.width, y: pos, width: CGFloat(item.width) * cell.width, height: cell.height)
                let cursor = y == lastCursor && x == frame.x ? frame.cursor : -1
                let fg = cursor == 1 ? frame.paper : item.selected ? 0xffffff : item.ink
                let bg = cursor == 1 ? 0xeceae3 : item.selected ? 0x494993 : item.paper
                if cursor < 0 && bg == frame.paper && item.flags == 0 {
                    if item.text.isEmpty || item.text == " " { continue }
                    if item.text.utf8.count == 1, let byte = item.text.utf8.first, byte < 128 {
                        if runInk != fg { flush() }
                        runInk = fg
                        run.append(ascii[Int(byte)])
                        positions.append(CGPoint(x: r.minX, y: -base))
                        continue
                    }
                }
                flush()
                if bg != frame.paper {
                    ctx.setFillColor(color(bg))
                    ctx.fill(r)
                }
                if item.flags & 32 == 0 {
                    ctx.setFillColor(color(fg))
                    if item.flags & 4 != 0 { ctx.setAlpha(0.58) }
                    if !item.text.isEmpty && item.text != " " && !geometry(item.text, r, ctx) {
                        drawText(item.text, r, flags: item.flags, ctx)
                    }
                    if item.flags >= 64 {
                        if item.flags & 64 != 0 { ctx.fill(CGRect(x: r.minX, y: r.midY, width: r.width, height: 1)) }
                        if item.flags & 128 != 0 { ctx.fill(CGRect(x: r.minX, y: r.minY, width: r.width, height: 1)) }
                        ctx.setFillColor(color(item.underline ?? fg))
                        underline(Int(item.flags >> 8 & 7), r, ctx)
                    }
                    if item.flags & 4 != 0 { ctx.setAlpha(1) }
                }
                ctx.setFillColor(color(0xb3afff))
                switch cursor {
                case 0: ctx.fill(CGRect(x: r.minX, y: r.minY, width: 2, height: r.height))
                case 2: ctx.fill(CGRect(x: r.minX, y: r.maxY - 2, width: r.width, height: 2))
                case 3:
                    ctx.setStrokeColor(color(0xb3afff))
                    ctx.stroke(r.insetBy(dx: 0.5, dy: 0.5), width: 1)
                default: break
                }
            }
            flush()
        }
        image = ctx.makeImage()
        return image
    }

    private func drawText(_ text: String, _ rect: CGRect, flags: UInt16, _ ctx: CGContext) {
        let line: CTLine
        if let known = glyphs[text] { line = known }
        else {
            let isEmoji = text.unicodeScalars.contains { $0.properties.isEmojiPresentation || $0.value == 0xfe0f }
            let attrs: [NSAttributedString.Key: Any] = [
                NSAttributedString.Key(kCTFontAttributeName as String): isEmoji ? emoji : font,
                NSAttributedString.Key(kCTForegroundColorFromContextAttributeName as String): true
            ]
            line = CTLineCreateWithAttributedString(NSAttributedString(string: text, attributes: attrs))
            if glyphs.count < 2048 { glyphs[text] = line }
        }
        let italic = flags & 2 != 0
        let factor = min(1, rect.width / max(1, CGFloat(CTLineGetTypographicBounds(line, nil, nil, nil))))
        ctx.textMatrix = CGAffineTransform(a: factor, b: 0, c: italic ? 0.18 : 0, d: -1, tx: 0, ty: 0)
        let base = rect.midY + (CTFontGetAscent(font) - CTFontGetDescent(font)) / 2
        ctx.textPosition = CGPoint(x: rect.minX, y: (base * scale).rounded() / scale)
        CTLineDraw(line, ctx)
        if flags & 1 != 0 {
            ctx.textPosition = CGPoint(x: rect.minX + 1 / scale, y: (base * scale).rounded() / scale)
            CTLineDraw(line, ctx)
        }
    }

    private func underline(_ kind: Int, _ r: CGRect, _ ctx: CGContext) {
        guard kind != 0 else { return }
        let y = r.maxY - 2
        if kind < 3 {
            ctx.fill(CGRect(x: r.minX, y: y, width: r.width, height: 1))
            if kind == 2 { ctx.fill(CGRect(x: r.minX, y: y - 2, width: r.width, height: 1)) }
        } else {
            for x in stride(from: r.minX, to: r.maxX, by: 1) {
                if kind == 4 && Int(x) % 2 != 0 || kind == 5 && Int(x) % 6 >= 4 { continue }
                let dy = kind == 3 ? sin(x * .pi / 3) : 0
                ctx.fill(CGRect(x: x, y: y + dy, width: 1, height: 1))
            }
        }
    }

    private func geometry(_ text: String, _ r: CGRect, _ ctx: CGContext) -> Bool {
        guard let u = text.unicodeScalars.first?.value, (0x2500...0x259f).contains(u) else { return false }
        if (0x2581...0x2588).contains(u) {
            let h = r.height * CGFloat(u - 0x2580) / 8
            ctx.fill(CGRect(x: r.minX, y: r.maxY - h, width: r.width, height: h))
            return true
        }
        if (0x2589...0x258f).contains(u) {
            ctx.fill(CGRect(x: r.minX, y: r.minY, width: r.width * CGFloat(0x2590 - u) / 8, height: r.height))
            return true
        }
        if u == 0x2580 || u == 0x2590 {
            ctx.fill(r.divided(atDistance: u == 0x2580 ? r.height / 2 : r.width / 2,
                               from: u == 0x2580 ? .minYEdge : .maxXEdge).slice)
            return true
        }
        let left = "─━┐┘┤┬┴┼╮╯┓┛┫┳┻╋".contains(text)
        let right = "─━┌└├┬┴┼╭╰┏┗┣┳┻╋".contains(text)
        let up = "│┃└┘├┤┴┼╰╯┗┛┣┫┻╋".contains(text)
        let down = "│┃┌┐├┤┬┼╭╮┏┓┣┫┳╋".contains(text)
        let t: CGFloat = "━┃┏┓┗┛┣┫┳┻╋".contains(text) ? 2 : 1
        let x = (r.midX * scale).rounded() / scale, y = r.midY
        if left || right {
            ctx.fill(CGRect(x: left ? r.minX : x - t / 2, y: y - t / 2,
                            width: left && right ? r.width : r.width / 2 + t / 2, height: t))
        }
        if up || down {
            ctx.fill(CGRect(x: x - t / 2, y: up ? r.minY : y - t / 2, width: t,
                            height: up && down ? r.height : r.height / 2 + t / 2))
        }
        return left || right || up || down
    }
}
#endif
