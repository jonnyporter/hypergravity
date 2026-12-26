#if os(macOS)
import AppKit
import SwiftUI

/// A file to type in: line numbers with marks on the left, the text on the right.
struct CodeView: NSViewRepresentable {
    @Environment(\.showLineOrigin) private var showLineOrigin
    let file: FileText
    let look: CodeLook
    var isEditable = true
    var label = ""
    /// Where one was when this text was closed.
    var place: ReadingPlace?
    /// Somebody wants to go there.
    var target: FileTarget?
    /// The person left the text, for another field, page or app.
    var onLeave: () -> Void = {}
    var onClose: (ReadingPlace) -> Void = { _ in }

    func makeNSView(context: Context) -> CodePage {
        let page = CodePage(file, look)
        page.start = place
        return page
    }

    func updateNSView(_ page: CodePage, context: Context) {
        page.text.showLineOrigin = showLineOrigin
        page.text.onLeave = onLeave
        page.text.isEditable = isEditable
        page.text.setAccessibilityLabel(label)
        page.onClose = onClose
        page.setLook(look)
        page.go(to: target)
    }

    static func dismantleNSView(_ page: CodePage, coordinator: ()) { page.close() }
}

/// The numbers beside the text, not above it, so that they stay when one scrolls to the right.
final class CodePage: NSView {
    let text: CodeTextView
    let scroll = NSScrollView()
    private let gutter: CodeGutter

    init(_ file: FileText, _ look: CodeLook) {
        file.setLook(look)
        text = CodeTextView(file)
        gutter = CodeGutter(text)
        super.init(frame: NSRect(x: 0, y: 0, width: 600, height: 400))
        scroll.documentView = text
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.hasHorizontalScroller = !look.wraps
        scroll.autohidesScrollers = true
        scroll.scrollerStyle = .overlay
        scroll.automaticallyAdjustsContentInsets = false
        scroll.contentView.postsBoundsChangedNotifications = true
        addSubview(scroll)
        addSubview(gutter)
        text.gutter = gutter
        NotificationCenter.default.addObserver(self, selector: #selector(scrolled), name: NSView.boundsDidChangeNotification, object: scroll.contentView)
    }

    @available(*, unavailable) required init?(coder: NSCoder) { fatalError("not used") }

    override var isFlipped: Bool { true }

    @objc private func scrolled() { gutter.needsDisplay = true }

    override func layout() {
        super.layout()
        let width = gutter.wantedWidth
        gutter.frame = NSRect(x: 0, y: 0, width: width, height: bounds.height)
        scroll.frame = NSRect(x: width, y: 0, width: bounds.width - width, height: bounds.height)
        text.fit(scroll.contentSize)
        if window != nil, bounds.height > 0 { arrive() }
    }

    // MARK: Where to begin, and where to go

    var start: ReadingPlace?
    var onClose: (ReadingPlace) -> Void = { _ in }
    private var target: FileTarget?
    private var reached: UUID?

    func go(to new: FileTarget?) {
        guard let new, new.id != reached, new.id != target?.id else { return }
        target = new
        needsLayout = true
    }

    /// Only now it is known how much of the text one can see.
    private func arrive() {
        if let start, target?.line == nil, target?.word == nil {
            text.selection = start.selection
            text.top = start.top
        }
        start = nil
        guard let target else { return }
        self.target = nil
        reached = target.id
        if target.line != nil || target.word != nil { text.show(text.file.range(of: target), isNew: true) }
        window?.makeFirstResponder(text)
    }

    func setLook(_ look: CodeLook) {
        guard look != text.file.look || look != text.look else { return }
        text.file.setLook(look)
        text.setLook(look)
        needsLayout = true
    }

    func close() {
        onClose(ReadingPlace(selection: text.selection, top: text.top))
        NotificationCenter.default.removeObserver(self)
        text.close()
    }
}

// MARK: - The text

final class CodeTextView: NSTextView, FilePageView {
    let file: FileText
    private(set) var look: CodeLook
    private let layout: CodeLayout
    private let setter = LineSetter()
    fileprivate weak var gutter: CodeGutter?
    var onLeave: () -> Void = {}

    init(_ file: FileText) {
        self.file = file
        look = file.look
        layout = CodeLayout(file)
        setter.look = look
        layout.typesetter = setter
        let container = NSTextContainer(size: NSSize(width: Self.wide, height: Self.wide))
        container.widthTracksTextView = false
        layout.addTextContainer(container)
        super.init(frame: NSRect(x: 0, y: 0, width: 600, height: 400), textContainer: container)
        textContainerInset = NSSize(width: 4, height: 8)
        minSize = .zero
        maxSize = NSSize(width: Self.wide, height: Self.wide)
        beOnlyText()
        setLook(look)
        // All lines get their place now. The view takes its size only once, not after each piece.
        isHorizontallyResizable = false
        isVerticallyResizable = false
        file.storage.addLayoutManager(layout)
        if !look.wraps { layout.ensureLayout(for: container) }
        isHorizontallyResizable = !look.wraps
        isVerticallyResizable = true
        layout.measureLastLine()
        // A scroll view that makes it larger later also moves it.
        sizeToFit()
        setFrameOrigin(.zero)
        file.add(self)
    }

    @available(*, unavailable) override init(frame: NSRect, textContainer: NSTextContainer?) { fatalError("not used") }
    @available(*, unavailable) required init?(coder: NSCoder) { fatalError("not used") }

    private static let wide: CGFloat = 1e7

    /// A closed page must not go on laying out the text, which may stay in memory.
    func close() {
        file.composing(false)
        file.remove(self)
        file.storage.removeLayoutManager(layout)
    }

    /// Code is what was typed and nothing else: no curly quotes, no corrections, no guesses.
    private func beOnlyText() {
        isRichText = false
        importsGraphics = false
        allowsUndo = false
        usesFontPanel = false
        usesRuler = false
        usesInspectorBar = false
        isAutomaticQuoteSubstitutionEnabled = false
        isAutomaticDashSubstitutionEnabled = false
        isAutomaticTextReplacementEnabled = false
        isAutomaticSpellingCorrectionEnabled = false
        isAutomaticLinkDetectionEnabled = false
        isAutomaticDataDetectionEnabled = false
        isAutomaticTextCompletionEnabled = false
        isContinuousSpellCheckingEnabled = false
        isGrammarCheckingEnabled = false
        smartInsertDeleteEnabled = false
        enabledTextCheckingTypes = 0
        inlinePredictionType = .no
        if #available(macOS 15, *) {
            writingToolsBehavior = .none
            mathExpressionCompletionType = .no
        }
        usesFindBar = true
        isIncrementalSearchingEnabled = true
        displaysLinkToolTips = false
        usesAdaptiveColorMappingForDarkAppearance = false
    }

    func setLook(_ new: CodeLook) {
        look = new
        setter.look = new
        font = new.font
        typingAttributes = new.attributes
        backgroundColor = new.background
        insertionPointColor = new.accent
        selectedTextAttributes = [.backgroundColor: new.selection]
        isHorizontallyResizable = !new.wraps
        textContainer?.widthTracksTextView = new.wraps
        if !new.wraps { textContainer?.size.width = Self.wide }
        drawAgain()
    }

    /// At least as large as what one sees, so that a click below the last line counts.
    fileprivate func fit(_ size: NSSize) {
        minSize = size
        if look.wraps { setFrameSize(NSSize(width: size.width, height: max(frame.height, size.height))) } else { sizeToFit() }
    }

    // MARK: Where one is

    var selection: NSRange {
        get { selectedRange() }
        set {
            let start = min(newValue.location, file.length)
            setSelectedRange(NSRange(location: start, length: min(newValue.length, file.length - start)))
        }
    }

    private var clip: NSClipView? { enclosingScrollView?.contentView }

    var top: PagePlace {
        get {
            guard let clip, file.length > 0, let container = textContainer else { return PagePlace(letter: 0, offset: 0) }
            let y = clip.bounds.minY - textContainerOrigin.y
            guard y > 0 else { return PagePlace(letter: 0, offset: -y) }
            let glyph = layout.glyphIndex(for: NSPoint(x: 0, y: y), in: container)
            let line = layout.lineFragmentRect(forGlyphAt: glyph, effectiveRange: nil)
            return PagePlace(letter: layout.characterIndexForGlyph(at: glyph), offset: line.minY - y)
        }
        set {
            guard let clip else { return }
            let y = lineRect(at: newValue.letter).minY + textContainerOrigin.y - newValue.offset
            sizeToFit()
            scroll(to: y, in: clip)
        }
    }

    private func scroll(to y: CGFloat, in clip: NSClipView) {
        let most = max(0, frame.height - clip.bounds.height)
        clip.scroll(to: NSPoint(x: clip.bounds.minX, y: min(max(y, 0), most)))
        enclosingScrollView?.reflectScrolledClipView(clip)
    }

    private func lineRect(at letter: Int) -> NSRect {
        guard letter < file.length else {
            if let container = textContainer { layout.ensureLayout(for: container) }
            let extra = layout.extraLineFragmentRect
            if extra.height > 0 || file.length == 0 { return extra }
            return layout.lineFragmentRect(forGlyphAt: max(0, layout.numberOfGlyphs - 1), effectiveRange: nil)
        }
        return layout.lineFragmentRect(forGlyphAt: layout.glyphIndexForCharacter(at: letter), effectiveRange: nil)
    }

    /// The lines one sees, each with the place of its upper edge in this view.
    fileprivate func visibleLines() -> [(line: Int, y: CGFloat)] {
        guard let clip, let container = textContainer else { return [] }
        let seen = clip.documentVisibleRect.offsetBy(dx: -textContainerOrigin.x, dy: -textContainerOrigin.y)
        guard file.length > 0 else { return [(0, textContainerOrigin.y)] }
        let glyphs = layout.glyphRange(forBoundingRect: NSRect(x: 0, y: seen.minY, width: 1, height: seen.height), in: container)
        let letters = layout.characterRange(forGlyphRange: glyphs, actualGlyphRange: nil)
        return file.lines.lines(in: letters).compactMap { line in
            let y = lineRect(at: file.lines.starts[line]).minY + textContainerOrigin.y
            return y < clip.documentVisibleRect.maxY ? (line, y) : nil
        }
    }

    func show(_ range: NSRange, isNew: Bool) {
        guard let clip else { return }
        let range = NSRange(location: min(range.location, file.length), length: min(range.length, file.length - min(range.location, file.length)))
        let line = lineRect(at: range.location).offsetBy(dx: 0, dy: textContainerOrigin.y)
        if line.minY < clip.bounds.minY || line.maxY > clip.bounds.maxY {
            sizeToFit()
            scroll(to: line.minY - (clip.bounds.height / 3).rounded(), in: clip)
        }
        scrollRangeToVisible(NSRange(location: range.location, length: 0))
        guard isNew else { return }
        selection = NSRange(location: range.location, length: 0)
        if range.length > 0 { showFindIndicator(for: range) }
    }

    func drawAgain() {
        needsDisplay = true
        gutter?.needsDisplay = true
        superview?.superview?.superview?.needsLayout = true
    }

    // MARK: Typing

    override func shouldChangeText(in range: NSRange, replacementString text: String?) -> Bool {
        file.willEdit(selectedRange())
        return super.shouldChangeText(in: range, replacementString: text)
    }

    override func didChangeText() {
        super.didChangeText()
        file.didEdit(in: self)
        gutter?.needsDisplay = true
        if gutter?.isTooNarrow == true { superview?.superview?.superview?.needsLayout = true }
        if let last = visibleLines().last, file.read(through: last.line) { needsDisplay = true }
    }

    override func insertTab(_ sender: Any?) {
        if let moved = file.indentLines(selectedRange(), isBack: false) {
            selection = moved
            didChangeText()
        } else {
            insertText(file.tab(at: selectedRange()), replacementRange: selectedRange())
        }
    }

    override func insertBacktab(_ sender: Any?) {
        guard let moved = file.indentLines(selectedRange(), isBack: true) else { return }
        selection = moved
        didChangeText()
    }

    var showLineOrigin: (@MainActor (Int) -> Void)?

    override func mouseDown(with event: NSEvent) {
        if event.modifierFlags.contains(.option), let showLineOrigin {
            let point = convert(event.locationInWindow, from: nil)
            let letter = characterIndexForInsertion(at: point)
            guard letter <= file.length else { return }
            showLineOrigin(file.lines.line(at: letter) + 1)
            return
        }
        super.mouseDown(with: event)
    }

    override func insertNewline(_ sender: Any?) { insertText(file.newLine(at: selectedRange()), replacementRange: selectedRange()) }
    // These would put in a character that only looks like a line break.
    override func insertLineBreak(_ sender: Any?) { insertNewline(sender) }
    override func insertParagraphSeparator(_ sender: Any?) { insertNewline(sender) }
    override func insertNewlineIgnoringFieldEditor(_ sender: Any?) { insertNewline(sender) }

    override func deleteBackward(_ sender: Any?) {
        if !hasMarkedText(), let range = file.stepBack(at: selectedRange()) {
            insertText("", replacementRange: range)
        } else {
            super.deleteBackward(sender)
        }
    }

    // Escape and F5 would offer words from a dictionary.
    override func complete(_ sender: Any?) {}
    override func cancelOperation(_ sender: Any?) { nextResponder?.tryToPerform(#selector(cancelOperation(_:)), with: sender) }

    // MARK: A word that is being composed

    override func setMarkedText(_ string: Any, selectedRange: NSRange, replacementRange: NSRange) {
        file.composing(true)
        super.setMarkedText(string, selectedRange: selectedRange, replacementRange: replacementRange)
        written()
    }

    override func unmarkText() {
        super.unmarkText()
        written()
    }

    override func insertText(_ string: Any, replacementRange: NSRange) {
        super.insertText(string, replacementRange: replacementRange)
        written()
    }

    private func written() { if file.isComposing, !hasMarkedText() { file.composing(false) } }

    // MARK: Taking back

    /// Everything saves by itself. Who presses the keys anyway has it saved at once.
    @objc func saveDocument(_ sender: Any?) { onLeave() }
    @objc func goToLine(_ sender: Any?) { file.onGoToLine() }

    @objc func undo(_ sender: Any?) { if isEditable { file.undo(in: self) } }
    @objc func redo(_ sender: Any?) { if isEditable { file.redo(in: self) } }

    override func validateUserInterfaceItem(_ item: NSValidatedUserInterfaceItem) -> Bool {
        switch item.action {
        case #selector(undo(_:)): return isEditable && file.canUndo && !file.isComposing
        case #selector(redo(_:)): return isEditable && file.canRedo && !file.isComposing
        default: return super.validateUserInterfaceItem(item)
        }
    }

    // MARK: Pasting

    override var readablePasteboardTypes: [NSPasteboard.PasteboardType] { [.string] }
    override var acceptableDragTypes: [NSPasteboard.PasteboardType] { [.string] }

    override func readSelection(from board: NSPasteboard, type: NSPasteboard.PasteboardType) -> Bool {
        guard let text = board.string(forType: .string) else { return false }
        insertText(Self.plain(text), replacementRange: rangeForUserTextChange)
        return true
    }

    /// Other programs end lines in other ways.
    static func plain(_ text: String) -> String {
        text.contains("\r") || text.contains("\r\n") ? text.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n") : text
    }

    // MARK: Coming and going

    override func resignFirstResponder() -> Bool {
        let leaves = super.resignFirstResponder()
        if leaves { onLeave() }
        return leaves
    }

    override func setSelectedRanges(_ ranges: [NSValue], affinity: NSSelectionAffinity, stillSelecting: Bool) {
        super.setSelectedRanges(ranges, affinity: affinity, stillSelecting: stillSelecting)
        gutter?.needsDisplay = true
    }

    override func setFrameSize(_ size: NSSize) {
        super.setFrameSize(size)
        gutter?.needsDisplay = true
    }

    override func menu(for event: NSEvent) -> NSMenu? {
        let menu = NSMenu()
        for (title, action) in [
            (Copy.Files.cut, #selector(cut(_:))), (Copy.Files.copy, #selector(copy(_:))), (Copy.Files.paste, #selector(paste(_:))),
            (Copy.Files.selectAll, #selector(selectAll(_:))),
        ] {
            menu.addItem(withTitle: title, action: action, keyEquivalent: "")
        }
        return menu
    }
}

// MARK: - Numbers and marks

final class CodeGutter: NSView {
    private unowned let text: CodeTextView

    init(_ text: CodeTextView) {
        self.text = text
        super.init(frame: .zero)
        // The text itself says which line one is in.
        setAccessibilityElement(false)
    }

    @available(*, unavailable) required init?(coder: NSCoder) { fatalError("not used") }

    override var isFlipped: Bool { true }

    private var digits: Int { max(3, String(text.file.lines.count).count) }
    private var letter: CGFloat { text.look.advance * 0.92 }
    var wantedWidth: CGFloat { (CGFloat(digits) * letter + 14 + 12).rounded(.up) }
    var isTooNarrow: Bool { wantedWidth > frame.width + 0.5 }

    override func draw(_ dirty: NSRect) {
        let look = text.look, file = text.file
        look.background.setFill()
        bounds.fill()
        let font = NSFont(descriptor: look.font.fontDescriptor, size: look.font.pointSize * 0.92) ?? look.font
        let current = file.lines.line(at: min(text.selectedRange().location, file.length))
        let right = bounds.width - 14
        for (line, y) in text.visibleLines() {
            let y = convert(NSPoint(x: 0, y: y), from: text).y
            let number = String(line + 1) as NSString
            number.draw(
                at: NSPoint(x: right - CGFloat(number.length) * letter, y: y + look.baseline - font.ascender),
                withAttributes: [.font: font, .foregroundColor: line == current ? look.muted : look.dim]
            )
            draw(file.states[line], at: y, look)
            if file.gaps.contains(line) { drawGap(at: y, look) }
            if line == file.lines.count - 1, file.gaps.contains(line + 1) { drawGap(at: y + look.pitch, look) }
        }
    }

    /// New lines have a bar, changed ones a dashed one, so that nobody has to tell the colours.
    private func draw(_ state: LineState, at y: CGFloat, _ look: CodeLook) {
        let x = bounds.width - 7
        switch state {
        case .same: return
        case .new:
            look.new.setFill()
            NSRect(x: x, y: y, width: 3, height: look.pitch).fill()
        case .changed:
            look.changed.setFill()
            for step in 0..<4 { NSRect(x: x, y: y + (CGFloat(step) + 0.2) * look.pitch / 4, width: 3, height: look.pitch / 4 * 0.6).fill() }
        }
    }

    /// Lines are gone here: a small arrow between two lines.
    private func drawGap(at y: CGFloat, _ look: CodeLook) {
        look.gone.setFill()
        let path = NSBezierPath(), x = bounds.width - 8
        path.move(to: NSPoint(x: x, y: y - 4))
        path.line(to: NSPoint(x: x + 6, y: y))
        path.line(to: NSPoint(x: x, y: y + 4))
        path.close()
        path.fill()
    }

    /// A click on a number takes the line.
    override func mouseDown(with event: NSEvent) { select(with: event, from: nil) }

    override func mouseDragged(with event: NSEvent) { select(with: event, from: start) }

    private var start: Int?

    private func select(with event: NSEvent, from first: Int?) {
        let y = convert(event.locationInWindow, from: nil).y
        let lines = text.visibleLines().map { ($0.line, convert(NSPoint(x: 0, y: $0.y), from: text).y) }
        guard let line = lines.last(where: { $0.1 <= y })?.0 ?? lines.first?.0 else { return }
        if event.modifierFlags.contains(.option), let showLineOrigin = text.showLineOrigin {
            if event.type == .leftMouseDown { showLineOrigin(line + 1) }
            return
        }
        if first == nil { start = line }
        let from = min(first ?? line, line), to = max(first ?? line, line)
        text.selection = text.file.lines.range(of: from..<to + 1)
        window?.makeFirstResponder(text)
    }
}
#endif
