import SwiftUI
#if os(macOS)
import AppKit
typealias PlatformFont = NSFont
typealias PlatformColor = NSColor
#else
import UIKit
typealias PlatformFont = UIFont
typealias PlatformColor = UIColor
#endif

/// How code looks: its font, the height of a line, and a colour for each kind of piece.
struct CodeLook: Equatable {
    let font: PlatformFont
    /// From one line to the next.
    let pitch: CGFloat
    /// The width of a letter. All of them are the same.
    let advance: CGFloat
    /// From the upper edge of a line to where the letters stand.
    let baseline: CGFloat
    /// Whether long lines go on below, as in a text to be read, or to the right, as in code.
    let wraps: Bool
    let ink: PlatformColor
    let muted: PlatformColor
    let dim: PlatformColor
    let accent: PlatformColor
    let selection: PlatformColor
    let new: PlatformColor
    let changed: PlatformColor
    let gone: PlatformColor
    let warning: PlatformColor
    let background: PlatformColor
    private let parts: [PlatformColor]

    static let tab = 4

    init(_ palette: Palette, size: CGFloat, pitch: CGFloat, wraps: Bool) {
        _ = HGFonts.register
        let font = PlatformFont(name: "GeistMono-Regular", size: size) ?? .monospacedSystemFont(ofSize: size, weight: .regular)
        self.font = font
        self.pitch = pitch
        self.wraps = wraps
        advance = ("0" as NSString).size(withAttributes: [.font: font]).width
        baseline = Self.baseline(font, pitch)
        (ink, muted, dim) = (palette.ink.platform, palette.muted.platform, palette.dim.platform)
        (accent, selection) = (palette.accent.platform, palette.accentSoft.platform)
        (new, changed, gone) = (palette.added.sign.platform, palette.accentText.platform, palette.removed.sign.platform)
        (warning, background) = (palette.bad.platform, palette.code.platform)
        let code = palette.codeParts
        parts = CodePart.allCases.map { part in
            switch part {
            case .comment: return code.comment.platform
            case .string: return code.string.platform
            case .keyword: return code.keyword.platform
            case .number: return code.number.platform
            case .key: return code.key.platform
            }
        }
    }

    /// On the Mac code goes on to the right and text to be read goes on below. A phone is too
    /// narrow for the first.
    static func of(_ path: String, _ palette: Palette, _ size: DynamicTypeSize = .large) -> CodeLook {
        #if os(macOS)
        let prose = ["md", "markdown", "txt", "text", "rst"]
        return CodeLook(palette, size: 12.5, pitch: 20, wraps: prose.contains((path as NSString).pathExtension.lowercased()))
        #else
        // Up to twice as large. Beyond that a line has too few letters to read code.
        let traits = UITraitCollection(preferredContentSizeCategory: UIContentSizeCategory(size))
        let scale = min(UIFontMetrics(forTextStyle: .body).scaledValue(for: 100, compatibleWith: traits) / 100, 2)
        return CodeLook(palette, size: 13 * scale, pitch: (21 * scale).rounded(), wraps: true)
        #endif
    }

    func color(_ part: CodePart?) -> PlatformColor { part.map { parts[Int($0.rawValue)] } ?? ink }

    var attributes: [NSAttributedString.Key: Any] {
        let paragraph = NSMutableParagraphStyle()
        paragraph.minimumLineHeight = pitch
        paragraph.maximumLineHeight = pitch
        paragraph.tabStops = []
        paragraph.defaultTabInterval = advance * CGFloat(Self.tab)
        paragraph.lineBreakMode = wraps ? .byWordWrapping : .byClipping
        paragraph.baseWritingDirection = .leftToRight
        return [.font: font, .paragraphStyle: paragraph, .foregroundColor: ink, .ligature: 0, .kern: 0]
    }

    /// Where the text system puts the letters in a line of this height.
    private static func baseline(_ font: PlatformFont, _ pitch: CGFloat) -> CGFloat {
        let paragraph = NSMutableParagraphStyle()
        (paragraph.minimumLineHeight, paragraph.maximumLineHeight) = (pitch, pitch)
        let storage = NSTextStorage(string: "x", attributes: [.font: font, .paragraphStyle: paragraph])
        let layout = NSLayoutManager(), container = NSTextContainer(size: CGSize(width: 1000, height: 1000))
        storage.addLayoutManager(layout)
        layout.addTextContainer(container)
        layout.ensureLayout(for: container)
        return layout.location(forGlyphAt: 0).y
    }
}

extension RGB {
    var platform: PlatformColor { PlatformColor(red: red, green: green, blue: blue, alpha: 1) }
}

// MARK: - Drawing

/// Gives each piece of code its colour while it is drawn. Nothing about colours is stored in the
/// text, so nothing of it can be out of date.
final class CodeLayout: NSLayoutManager, NSLayoutManagerDelegate {
    private weak var file: FileText?
    private var color: PlatformColor?

    @MainActor init(_ file: FileText) {
        self.file = file
        super.init()
        delegate = self
        allowsNonContiguousLayout = false
        usesFontLeading = false
    }

    @available(*, unavailable) required init?(coder: NSCoder) { fatalError("not used") }

    /// While its view does not resize, the empty line after the last break counts as wide as there
    /// is room. This measures it again.
    func measureLastLine() {
        guard let container = textContainers.first, extraLineFragmentRect.height > 0 else { return }
        setExtraLineFragmentRect(extraLineFragmentRect, usedRect: extraLineFragmentUsedRect, textContainer: container)
    }

    override func drawGlyphs(forGlyphRange glyphs: NSRange, at origin: CGPoint) {
        guard glyphs.length > 0, let file else { return super.drawGlyphs(forGlyphRange: glyphs, at: origin) }
        MainActor.assumeIsolated {
            let letters = characterRange(forGlyphRange: glyphs, actualGlyphRange: nil)
            let isPlain = letters.length == glyphs.length
            for line in file.lines.lines(in: letters) {
                let range = NSIntersectionRange(file.lines.range(of: line), letters)
                guard range.length > 0 else { continue }
                var at = range.location
                @MainActor func draw(to end: Int, _ part: CodePart?) {
                    let end = min(end, range.upperBound)
                    guard end > at else { return }
                    let piece = NSRange(location: at, length: end - at)
                    color = file.look.color(part)
                    super.drawGlyphs(
                        forGlyphRange: isPlain ? NSRange(location: piece.location - letters.location + glyphs.location, length: piece.length)
                            : glyphRange(forCharacterRange: piece, actualCharacterRange: nil),
                        at: origin
                    )
                    at = end
                }
                var last: (end: Int, part: CodePart?)?
                file.pieces(in: line) { piece, part in
                    if let open = last, open.part != part || piece.location > open.end { draw(to: open.end, open.part) }
                    if piece.location > (last?.end ?? range.location) { draw(to: piece.location, nil) }
                    last = (piece.upperBound, part)
                }
                if let last { draw(to: last.end, last.part) }
                draw(to: range.upperBound, nil)
            }
            color = nil
            markUnseen(in: letters, at: origin, file)
        }
    }

    override func showCGGlyphs(
        _ glyphs: UnsafePointer<CGGlyph>, positions: UnsafePointer<CGPoint>, count: Int, font: PlatformFont, textMatrix: CGAffineTransform,
        attributes: [NSAttributedString.Key: Any] = [:], in context: CGContext
    ) {
        if let color { context.setFillColor(color.cgColor) }
        super.showCGGlyphs(glyphs, positions: positions, count: count, font: font, textMatrix: textMatrix, attributes: attributes, in: context)
    }

    // MARK: Characters nobody sees

    @MainActor private func markUnseen(in letters: NSRange, at origin: CGPoint, _ file: FileText) {
        guard !file.unseen.isEmpty, let container = textContainers.first else { return }
        for place in file.unseen where NSLocationInRange(place, letters) {
            let rect = boundingRect(forGlyphRange: glyphRange(forCharacterRange: NSRange(location: place, length: 1), actualCharacterRange: nil), in: container)
            let mark = CGRect(x: rect.minX + origin.x + 1, y: rect.minY + origin.y + 4, width: max(rect.width, file.look.advance) - 2, height: rect.height - 8)
            file.look.warning.setStroke()
            let path = BezierPath(roundedRect: mark.insetBy(dx: 0.5, dy: 0.5), radius: 2)
            path.lineWidth = 1
            path.stroke()
        }
    }

    private func isUnseen(_ place: Int) -> Bool {
        MainActor.assumeIsolated {
            guard let all = file?.unseen, !all.isEmpty else { return false }
            var (low, high) = (0, all.count)
            while low < high {
                let middle = (low + high) / 2
                if all[middle] < place { low = middle + 1 } else { high = middle }
            }
            return low < all.count && all[low] == place
        }
    }

    func layoutManager(
        _ manager: NSLayoutManager, shouldGenerateGlyphs glyphs: UnsafePointer<CGGlyph>, properties: UnsafePointer<NSLayoutManager.GlyphProperty>,
        characterIndexes places: UnsafePointer<Int>, font: PlatformFont, forGlyphRange range: NSRange
    ) -> Int {
        guard MainActor.assumeIsolated({ file?.unseen.isEmpty == false }) else { return 0 }
        var own = Array(UnsafeBufferPointer(start: properties, count: range.length)), isAny = false
        for index in 0..<range.length where isUnseen(places[index]) {
            own[index] = .controlCharacter
            isAny = true
        }
        guard isAny else { return 0 }
        setGlyphs(glyphs, properties: own, characterIndexes: places, font: font, forGlyphRange: range)
        return range.length
    }

    func layoutManager(
        _ manager: NSLayoutManager, shouldUse action: NSLayoutManager.ControlCharacterAction, forControlCharacterAt place: Int
    ) -> NSLayoutManager.ControlCharacterAction { isUnseen(place) ? .whitespace : action }

    func layoutManager(
        _ manager: NSLayoutManager, boundingBoxForControlGlyphAt glyph: Int, for container: NSTextContainer, proposedLineFragment line: CGRect,
        glyphPosition position: CGPoint, characterIndex place: Int
    ) -> CGRect {
        CGRect(x: position.x, y: 0, width: MainActor.assumeIsolated { file?.look.advance ?? 8 }, height: line.height)
    }
}

#if os(macOS)
/// Puts lines of plain letters in place without asking the text system about each one, which is
/// three times as fast. So all lines of a long file have their place as soon as it is open, and
/// neither the scroll bar nor "Go to line" ever has to guess. Everything else goes the usual way.
final class LineSetter: NSATSTypesetter {
    var look: CodeLook?
    private var letters = [unichar](repeating: 0, count: 1024)

    override func layoutParagraph(at origin: NSPointPointer) -> Int {
        let glyphs = paragraphGlyphRange, end = paragraphSeparatorGlyphRange, range = paragraphCharacterRange
        // The empty line after the last break is no line of the text, and the system has its own place for it.
        guard let look, range.length + end.length > 0, glyphs.length == range.length, let storage = layoutManager?.textStorage, let width = currentTextContainer?.size.width else {
            return super.layoutParagraph(at: origin)
        }
        if letters.count < range.length { letters = [unichar](repeating: 0, count: range.length * 2) }
        storage.mutableString.getCharacters(&letters, range: range)
        var column = 0, isPlain = true
        for index in 0..<range.length {
            let letter = letters[index]
            if letter == 9 { column = (column / CodeLook.tab + 1) * CodeLook.tab } else { column += 1 }
            guard (32...126).contains(letter) || letter == 9 else {
                isPlain = false
                break
            }
        }
        if !isPlain {
            guard letters[..<range.length].contains(where: Unseen.turnsAround) else { return super.layoutParagraph(at: origin) }
            return layInOrder(range, glyphs, end, storage, look, width, origin)
        }
        let padding = lineFragmentPadding, right = padding + CGFloat(column) * look.advance
        guard right + padding <= width else { return super.layoutParagraph(at: origin) }

        let all = NSUnionRange(glyphs, end)
        beginLine(withGlyphAt: all.location)
        setLineFragmentRect(
            NSRect(x: 0, y: origin.pointee.y, width: width, height: look.pitch), forGlyphRange: all,
            usedRect: NSRect(x: 0, y: origin.pointee.y, width: right + padding, height: look.pitch), baselineOffset: look.baseline
        )
        func put(_ from: Int, _ to: Int, at column: Int, isShown: Bool) {
            guard to > from else { return }
            let part = NSRange(location: glyphs.location + from, length: to - from)
            setLocation(NSPoint(x: padding + CGFloat(column) * look.advance, y: 0), withAdvancements: nil, forStartOfGlyphRange: part)
            if !isShown { setNotShownAttribute(true, forGlyphRange: part) }
        }
        var (from, start, now) = (0, 0, 0)
        for index in 0..<range.length {
            guard letters[index] == 9 else { now += 1; continue }
            put(from, index, at: start, isShown: true)
            put(index, index + 1, at: now, isShown: false)
            now = (now / CodeLook.tab + 1) * CodeLook.tab
            (from, start) = (index + 1, now)
        }
        put(from, range.length, at: start, isShown: true)
        if end.length > 0 {
            setLocation(NSPoint(x: right, y: 0), withAdvancements: nil, forStartOfGlyphRange: end)
            setNotShownAttribute(true, forGlyphRange: end)
        }
        endLine(withGlyphRange: all)
        origin.pointee.y += look.pitch
        return NSMaxRange(all)
    }

    /// A line with a character that turns the text around. Its letters stand in the order of the
    /// file all the same, because that is the order in which they count.
    private func layInOrder(
        _ range: NSRange, _ glyphs: NSRange, _ end: NSRange, _ storage: NSTextStorage, _ look: CodeLook, _ width: CGFloat, _ origin: NSPointPointer
    ) -> Int {
        guard let layoutManager else { return super.layoutParagraph(at: origin) }
        var x = lineFragmentPadding, places: [CGFloat] = []
        for index in 0..<range.length {
            places.append(x)
            let letter = letters[index]
            if (0xDC00...0xDFFF).contains(letter) { continue }
            let font = storage.attribute(.font, at: range.location + index, effectiveRange: nil) as? NSFont ?? look.font
            let own = font.advancement(forCGGlyph: layoutManager.cgGlyph(at: glyphs.location + index)).width
            x += letter == 9 ? look.advance * CGFloat(CodeLook.tab) : Unseen.turnsAround(letter) || own <= 0 ? look.advance : own
        }
        let all = NSUnionRange(glyphs, end)
        beginLine(withGlyphAt: all.location)
        setLineFragmentRect(
            NSRect(x: 0, y: origin.pointee.y, width: max(width, x), height: look.pitch), forGlyphRange: all,
            usedRect: NSRect(x: 0, y: origin.pointee.y, width: x + lineFragmentPadding, height: look.pitch), baselineOffset: look.baseline
        )
        for (index, x) in places.enumerated() {
            let part = NSRange(location: glyphs.location + index, length: 1)
            setLocation(NSPoint(x: x, y: 0), withAdvancements: nil, forStartOfGlyphRange: part)
            if letters[index] < 32 || Unseen.turnsAround(letters[index]) { setNotShownAttribute(true, forGlyphRange: part) }
        }
        if end.length > 0 {
            setLocation(NSPoint(x: x, y: 0), withAdvancements: nil, forStartOfGlyphRange: end)
            setNotShownAttribute(true, forGlyphRange: end)
        }
        endLine(withGlyphRange: all)
        origin.pointee.y += look.pitch
        return NSMaxRange(all)
    }
}

private typealias BezierPath = NSBezierPath
extension NSBezierPath {
    convenience init(roundedRect rect: CGRect, radius: CGFloat) { self.init(roundedRect: rect, xRadius: radius, yRadius: radius) }
}
#else
private typealias BezierPath = UIBezierPath
extension UIBezierPath {
    convenience init(roundedRect rect: CGRect, radius: CGFloat) { self.init(roundedRect: rect, cornerRadius: radius) }
}
#endif
