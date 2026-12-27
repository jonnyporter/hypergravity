#if os(iOS)
import SwiftUI
import UIKit

/// A file on the iPhone: line numbers with marks on the left, the text on the right. Long lines go
/// on below, since a phone is too narrow to follow them to the right.
struct CodeView: UIViewRepresentable {
    @Environment(\.showLineOrigin) private var showLineOrigin
    let file: FileText
    let look: CodeLook
    /// A phone is for reading first. The keyboard comes only when somebody wants to type.
    var isEditable = true
    var label = ""
    /// Where one was when this text was closed.
    var place: ReadingPlace?
    /// Somebody wants to go there.
    var target: FileTarget?
    /// The keyboard was put away, or one left the page.
    var onLeave: () -> Void = {}
    var onClose: (ReadingPlace) -> Void = { _ in }

    func makeUIView(context: Context) -> CodeTextView {
        let text = CodeTextView(file, look)
        text.start = place
        return text
    }

    func updateUIView(_ text: CodeTextView, context: Context) {
        text.showLineOrigin = isEditable ? nil : showLineOrigin
        text.onLeave = onLeave
        text.onClose = onClose
        text.accessibilityLabel = label
        text.setLook(look)
        text.go(to: target)
        text.setTyping(isEditable)
    }

    static func dismantleUIView(_ text: CodeTextView, coordinator: ()) { text.close() }
}

final class CodeTextView: UITextView, FilePageView, UITextViewDelegate {
    let file: FileText
    private(set) var look: CodeLook
    private let layout: CodeLayout
    private let gutter = CodeGutter()
    private let keys = KeyRow.Now()
    private let undoing = FileUndo()
    var onLeave: () -> Void = {}
    var onClose: (ReadingPlace) -> Void = { _ in }

    init(_ file: FileText, _ look: CodeLook) {
        self.file = file
        self.look = look
        file.setLook(look)
        layout = CodeLayout(file)
        let container = NSTextContainer(size: CGSize(width: 320, height: CGFloat.greatestFiniteMagnitude))
        container.widthTracksTextView = true
        layout.addTextContainer(container)
        file.storage.addLayoutManager(layout)
        super.init(frame: CGRect(x: 0, y: 0, width: 320, height: 480), textContainer: container)
        addGestureRecognizer(historyPress)
        beOnlyText()
        isEditable = false
        alwaysBounceVertical = true
        keyboardDismissMode = .interactive
        isFindInteractionEnabled = true
        delegate = self
        undoing.text = self
        gutter.text = self
        addSubview(gutter)
        setColors()
        file.add(self)
    }

    @available(*, unavailable) required init?(coder: NSCoder) { fatalError("not used") }

    /// A closed page must not go on laying out the text, which may stay in memory.
    func close() {
        onClose(ReadingPlace(selection: selection, top: top))
        file.composing(false)
        file.remove(self)
        file.storage.removeLayoutManager(layout)
    }

    /// Code is what was typed and nothing else: no curly quotes, no corrections, no guesses.
    private func beOnlyText() {
        autocorrectionType = .no
        autocapitalizationType = .none
        spellCheckingType = .no
        smartQuotesType = .no
        smartDashesType = .no
        smartInsertDeleteType = .no
        inlinePredictionType = .no
        dataDetectorTypes = []
        allowsEditingTextAttributes = false
        if #available(iOS 18, *) {
            writingToolsBehavior = .none
            mathExpressionCompletionType = .no
        }
    }

    // MARK: Look

    func setLook(_ new: CodeLook) {
        guard new != look || new != file.look else { return }
        let kept = top
        look = new
        file.setLook(new)
        setColors()
        top = kept
    }

    private func setColors() {
        backgroundColor = look.background
        tintColor = look.accent
        typingAttributes = look.attributes
        drawAgain()
    }

    func drawAgain() {
        layout.invalidateDisplay(forCharacterRange: NSRange(location: 0, length: file.length))
        gutter.setNeedsDisplay()
        keys.take(file)
        setNeedsLayout()
    }

    // MARK: Reading and typing

    private var isTyping = false

    func setTyping(_ isOn: Bool) {
        guard isOn != isTyping else { return }
        isTyping = isOn
        let kept = top
        if isOn {
            isEditable = true
            top = kept
            // One goes on where one was reading, unless a place was chosen that is in sight.
            if !isInSight(selection.location) { selection = NSRange(location: firstInSight, length: 0) }
            keys.take(file)
            // The page may still be on its way into the window.
            DispatchQueue.main.async { [weak self] in _ = self?.becomeFirstResponder() }
        } else {
            _ = resignFirstResponder()
            isEditable = false
            top = kept
        }
    }

    private var viewport: CGRect { bounds.inset(by: adjustedContentInset) }

    private func isInSight(_ letter: Int) -> Bool {
        let line = lineRect(at: letter).offsetBy(dx: 0, dy: textContainerInset.top)
        return line.minY >= viewport.minY && line.maxY <= viewport.maxY
    }

    private var firstInSight: Int { visibleLines().first { $0.y >= viewport.minY }.map { file.lines.starts[$0.line] } ?? top.letter }

    // MARK: Where one is

    var selection: NSRange {
        get { selectedRange }
        set {
            let start = min(newValue.location, file.length)
            selectedRange = NSRange(location: start, length: min(newValue.length, file.length - start))
        }
    }

    var top: PagePlace {
        get {
            let y = viewport.minY - textContainerInset.top
            guard y > 0, file.length > 0 else { return PagePlace(letter: 0, offset: -y) }
            let glyph = layout.glyphIndex(for: CGPoint(x: 0, y: y), in: textContainer)
            let line = layout.lineFragmentRect(forGlyphAt: glyph, effectiveRange: nil)
            return PagePlace(letter: layout.characterIndexForGlyph(at: glyph), offset: line.minY - y)
        }
        set { scroll(to: lineRect(at: newValue.letter).minY + textContainerInset.top - newValue.offset) }
    }

    private func scroll(to y: CGFloat) {
        layout.ensureLayout(for: textContainer)
        let height = layout.usedRect(for: textContainer).height + textContainerInset.top + textContainerInset.bottom
        contentOffset = CGPoint(
            x: -adjustedContentInset.left,
            y: PagePlace.scrollOffset(y, content: height, visible: viewport.height, inset: adjustedContentInset.top)
        )
    }

    private lazy var historyPress = UILongPressGestureRecognizer(target: self, action: #selector(history(_:)))
    var showLineOrigin: (@MainActor (Int) -> Void)? {
        didSet { historyPress.isEnabled = showLineOrigin != nil }
    }

    @objc private func history(_ gesture: UILongPressGestureRecognizer) {
        guard gesture.state == .began, let showLineOrigin,
              let position = closestPosition(to: gesture.location(in: self)) else { return }
        let letter = offset(from: beginningOfDocument, to: position)
        guard (0...file.length).contains(letter) else { return }
        showLineOrigin(file.lines.line(at: letter) + 1)
    }

    private func lineRect(at letter: Int) -> CGRect {
        guard letter < file.length else {
            layout.ensureLayout(for: textContainer)
            let extra = layout.extraLineFragmentRect
            if extra.height > 0 || file.length == 0 { return extra }
            return layout.lineFragmentRect(forGlyphAt: max(0, layout.numberOfGlyphs - 1), effectiveRange: nil)
        }
        return layout.lineFragmentRect(forGlyphAt: layout.glyphIndexForCharacter(at: letter), effectiveRange: nil)
    }

    /// The lines one sees, each with the place of its upper edge in this view.
    fileprivate func visibleLines() -> [(line: Int, y: CGFloat)] {
        guard file.length > 0 else { return [(0, textContainerInset.top)] }
        let seen = CGRect(x: 0, y: viewport.minY - textContainerInset.top, width: textContainer.size.width, height: viewport.height)
        let glyphs = layout.glyphRange(forBoundingRect: seen, in: textContainer)
        let letters = layout.characterRange(forGlyphRange: glyphs, actualGlyphRange: nil)
        return file.lines.lines(in: letters).compactMap { line in
            let y = lineRect(at: file.lines.starts[line]).minY + textContainerInset.top
            return y < viewport.maxY ? (line, y) : nil
        }
    }

    func show(_ range: NSRange, isNew: Bool) {
        let start = min(range.location, file.length)
        if !isInSight(start) { scroll(to: lineRect(at: start).minY + textContainerInset.top - (viewport.height / 3).rounded()) }
        guard isNew else { return }
        selection = NSRange(location: start, length: 0)
        flash(NSRange(location: start, length: min(range.length, file.length - start)))
    }

    /// Shows for a moment where one has arrived.
    private func flash(_ range: NSRange) {
        guard range.length > 0 else { return }
        let glyphs = layout.glyphRange(forCharacterRange: range, actualCharacterRange: nil)
        let mark = UIView(frame: layout.boundingRect(forGlyphRange: glyphs, in: textContainer).offsetBy(dx: textContainerInset.left, dy: textContainerInset.top))
        mark.backgroundColor = look.accent.withAlphaComponent(0.35)
        mark.layer.cornerRadius = 3
        mark.isUserInteractionEnabled = false
        addSubview(mark)
        UIView.animate(withDuration: 0.6, delay: 1, options: .allowUserInteraction) { mark.alpha = 0 } completion: { _ in mark.removeFromSuperview() }
    }

    // MARK: Where to begin, and where to go

    var start: ReadingPlace?
    private var target: FileTarget?
    private var reached: UUID?

    func go(to new: FileTarget?) {
        guard let new, new.id != reached, new.id != target?.id else { return }
        target = new
        setNeedsLayout()
    }

    private func arrive() {
        if let start, target?.line == nil, target?.word == nil {
            selection = start.selection
            top = start.top
        }
        start = nil
        guard let target else { return }
        self.target = nil
        reached = target.id
        if target.line != nil || target.word != nil { show(file.range(of: target), isNew: true) }
    }

    private var size = CGSize.zero
    private var lastTop: PagePlace?

    override func layoutSubviews() {
        super.layoutSubviews()
        let width = gutter.wantedWidth, isNarrower = size.width > 0 && size.width != viewport.width, isLower = viewport.height < size.height
        size = viewport.size
        if abs(textContainerInset.left - width) > 0.5 || textContainerInset.bottom != 32 {
            textContainerInset = UIEdgeInsets(top: 10, left: width, bottom: 32, right: 8)
            if let lastTop { top = lastTop }
        } else if isNarrower, let lastTop {
            // The phone was turned, and lines go on at other places.
            top = lastTop
        }
        gutter.frame = CGRect(x: viewport.minX, y: bounds.minY, width: width, height: bounds.height)
        bringSubviewToFront(gutter)
        gutter.setNeedsDisplay()
        guard window != nil, bounds.height > 0 else { return }
        arrive()
        // The keyboard came up.
        if isLower || isNarrower, isFirstResponder, !isInSight(selection.location) { scrollRangeToVisible(selection) }
    }

    func scrollViewDidScroll(_ scrollView: UIScrollView) { if size.width == viewport.width { lastTop = top } }

    // MARK: Typing

    func textView(_ textView: UITextView, shouldChangeTextIn range: NSRange, replacementText new: String) -> Bool {
        file.willEdit(selectedRange)
        guard markedTextRange == nil else { return true }
        switch new {
        case "\n": put(file.newLine(at: range), in: range)
        case "\t": tab()
        case "" where range.length == 1 && selectedRange.length == 0:
            guard let step = file.stepBack(at: selectedRange) else { return true }
            put("", in: step)
        default: return true
        }
        return false
    }

    /// Writes as if it had been typed.
    private func put(_ new: String, in range: NSRange) {
        inputDelegate?.textWillChange(self)
        file.willEdit(selectedRange)
        file.storage.replaceCharacters(in: range, with: new)
        selectedRange = NSRange(location: range.location + new.utf16.count, length: 0)
        inputDelegate?.textDidChange(self)
        scrollRangeToVisible(selectedRange)
        didChange()
    }

    private func tab() {
        if let moved = file.indentLines(selectedRange, isBack: false) {
            selection = moved
            didChange()
        } else {
            put(file.tab(at: selectedRange), in: selectedRange)
        }
    }

    func textViewDidChange(_ textView: UITextView) { didChange() }

    private func didChange() {
        written()
        file.didEdit(in: self)
        keys.take(file)
        if let last = visibleLines().last, file.read(through: last.line) { drawAgain() }
        setNeedsLayout()
    }

    func textViewDidChangeSelection(_ textView: UITextView) {
        written()
        gutter.setNeedsDisplay()
    }

    func textViewDidEndEditing(_ textView: UITextView) { onLeave() }

    override func paste(_ sender: Any?) {
        guard isEditable, let new = UIPasteboard.general.string else { return }
        put(Self.plain(new), in: selectedRange)
    }

    /// Other programs end lines in other ways.
    static func plain(_ text: String) -> String { text.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n") }

    // MARK: A word that is being composed

    override func setMarkedText(_ text: String?, selectedRange: NSRange) {
        file.composing(true)
        super.setMarkedText(text, selectedRange: selectedRange)
        written()
    }

    override func unmarkText() {
        super.unmarkText()
        written()
    }

    private func written() { if file.isComposing, markedTextRange == nil { file.composing(false) } }

    // MARK: Taking back

    override var undoManager: UndoManager? { undoing }

    fileprivate func takeBack() { if isEditable { file.undo(in: self); keys.take(file) } }
    fileprivate func takeForward() { if isEditable { file.redo(in: self); keys.take(file) } }

    // MARK: The row above the keyboard

    private lazy var row: UIHostingController<KeyRow> = {
        let row = UIHostingController(rootView: KeyRow(now: keys) { [weak self] key in self?.press(key) })
        row.safeAreaRegions = []
        row.view.frame = CGRect(x: 0, y: 0, width: 320, height: KeyRow.height)
        row.view.autoresizingMask = .flexibleWidth
        return row
    }()

    override var inputAccessoryView: UIView? {
        get { isEditable ? row.view : nil }
        set {}
    }

    private func press(_ key: KeyRow.Key) {
        switch key {
        case .tab: tab()
        case .undo: takeBack()
        case .redo: takeForward()
        case .sign(let sign): if markedTextRange == nil { put(sign, in: selectedRange) }
        case .done: _ = resignFirstResponder()
        }
    }
}

/// Shaking the phone and the gestures of the system ask this one, and it asks the file.
private final class FileUndo: UndoManager {
    weak var text: CodeTextView?

    override init() {
        super.init()
        // What the system notes itself would only know this page, and nothing of what others wrote.
        disableUndoRegistration()
    }

    override var canUndo: Bool { MainActor.assumeIsolated { text.map { $0.isEditable && $0.file.canUndo && !$0.file.isComposing } ?? false } }
    override var canRedo: Bool { MainActor.assumeIsolated { text.map { $0.isEditable && $0.file.canRedo && !$0.file.isComposing } ?? false } }
    override func undo() { MainActor.assumeIsolated { text?.takeBack() } }
    override func redo() { MainActor.assumeIsolated { text?.takeForward() } }
}

/// What is hard to reach on the keyboard of a phone.
struct KeyRow: View {
    enum Key { case tab, undo, redo, done, sign(String) }

    @MainActor @Observable final class Now {
        private(set) var canUndo = false
        private(set) var canRedo = false

        func take(_ file: FileText) {
            if canUndo != file.canUndo { canUndo = file.canUndo }
            if canRedo != file.canRedo { canRedo = file.canRedo }
        }
    }

    static let height: CGFloat = 46
    private static let signs = ["{", "}", "(", ")", "[", "]", "=", "\"", "'", "/", "<", ">", "_", ":", ";", "$", "#", "\\", "|", "&", "*", "+", "-", "!", "@", "%", "`", "~", "^"]

    let now: Now
    let onKey: (Key) -> Void

    var body: some View {
        HStack(spacing: 0) {
            ScrollView(.horizontal) {
                HStack(spacing: 0) {
                    key(Copy.Files.tab, .tab) { Text(Copy.Files.tab).type(.small) }
                    key(Copy.Files.undo, .undo) { TurnSign(isBack: true) }.disabled(!now.canUndo)
                    key(Copy.Files.redo, .redo) { TurnSign(isBack: false) }.disabled(!now.canRedo)
                    ForEach(Self.signs, id: \.self) { sign in key(sign, .sign(sign)) { Text(verbatim: sign).type(Sized.mono) } }
                }
                .padding(.horizontal, 6)
            }
            .scrollIndicators(.hidden)
            key(Copy.Files.done, .done) { Text(Copy.Files.done).type(.smallStrong).foregroundStyle(HG.accentText) }.padding(.horizontal, 6)
        }
        .foregroundStyle(HG.ink)
        .frame(height: Self.height)
        .background(HG.raised)
        .overlay(alignment: .top) { Rule() }
        .dynamicTypeSize(...DynamicTypeSize.xxLarge)
    }

    private func key(_ name: String, _ key: Key, @ViewBuilder label: () -> some View) -> some View {
        Button { onKey(key) } label: { label().padding(.horizontal, 12).frame(minWidth: 44, minHeight: 44).contentShape(Rectangle()) }
            .buttonStyle(.row)
            .accessibilityLabel(name)
    }
}

private struct TurnSign: View {
    let isBack: Bool

    var body: some View {
        Path { path in
            path.move(to: CGPoint(x: 5, y: 0))
            path.addLine(to: CGPoint(x: 0, y: 5))
            path.addLine(to: CGPoint(x: 5, y: 10))
            path.move(to: CGPoint(x: 0, y: 5))
            path.addLine(to: CGPoint(x: 11, y: 5))
            path.addQuadCurve(to: CGPoint(x: 16, y: 10), control: CGPoint(x: 16, y: 5))
            path.addLine(to: CGPoint(x: 16, y: 13))
        }
        .stroke(style: StrokeStyle(lineWidth: 1.5, lineCap: .round, lineJoin: .round))
        .frame(width: 16, height: 13)
        .scaleEffect(x: isBack ? 1 : -1)
    }
}

/// Numbers and marks. They stay at the left edge while the text moves below.
private final class CodeGutter: UIView {
    weak var text: CodeTextView?

    init() {
        super.init(frame: .zero)
        isUserInteractionEnabled = false
        isAccessibilityElement = false
        contentMode = .redraw
    }

    @available(*, unavailable) required init?(coder: NSCoder) { fatalError("not used") }

    private var letter: CGFloat { (text?.look.advance ?? 8) * 0.88 }
    var wantedWidth: CGFloat { (CGFloat(max(2, String(text?.file.lines.count ?? 0).count)) * letter + 24).rounded(.up) }

    override func draw(_ dirty: CGRect) {
        guard let text else { return }
        let look = text.look, file = text.file
        look.background.setFill()
        UIRectFill(bounds)
        let font = look.font.withSize(look.font.pointSize * 0.88)
        let current = text.isEditable ? file.lines.line(at: min(text.selection.location, file.length)) : -1
        for (line, y) in text.visibleLines() {
            let y = y - text.bounds.minY, number = String(line + 1) as NSString
            number.draw(
                at: CGPoint(x: bounds.width - 14 - CGFloat(number.length) * letter, y: y + look.baseline - font.ascender),
                withAttributes: [.font: font, .foregroundColor: line == current ? look.muted : look.dim]
            )
            mark(file.states[line], at: y, look)
            if file.gaps.contains(line) { markGap(at: y, look) }
        }
    }

    /// New lines have a bar, changed ones a dashed one, so that nobody has to tell the colours.
    private func mark(_ state: LineState, at y: CGFloat, _ look: CodeLook) {
        let x = bounds.width - 8
        switch state {
        case .same: return
        case .new:
            look.new.setFill()
            UIRectFill(CGRect(x: x, y: y, width: 3, height: look.pitch))
        case .changed:
            look.changed.setFill()
            for step in 0..<4 { UIRectFill(CGRect(x: x, y: y + (CGFloat(step) + 0.2) * look.pitch / 4, width: 3, height: look.pitch / 4 * 0.6)) }
        }
    }

    /// Lines are gone here: a small arrow between two lines.
    private func markGap(at y: CGFloat, _ look: CodeLook) {
        look.gone.setFill()
        let path = UIBezierPath(), x = bounds.width - 9
        path.move(to: CGPoint(x: x, y: y - 4))
        path.addLine(to: CGPoint(x: x + 6, y: y))
        path.addLine(to: CGPoint(x: x, y: y + 4))
        path.close()
        path.fill()
    }
}
#endif
