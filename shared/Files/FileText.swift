#if os(macOS)
import AppKit
#else
import UIKit
#endif

/// What stands beside a line of a file.
enum LineState: UInt8, Sendable { case same, new, changed }

/// A place on a page, by a letter that is there, so that it can be found again after a change.
struct PagePlace: Equatable, Codable, Sendable {
    var letter: Int
    /// How far the letter's line is from the upper edge.
    var offset: Double

    static func scrollOffset(_ y: CGFloat, content: CGFloat, visible: CGFloat, inset: CGFloat) -> CGFloat {
        min(max(y, 0), max(0, content - visible)) - inset
    }
}

/// A page that shows a text. There can be two for one: one beside the conversation and one in a
/// window of its own.
@MainActor protocol FilePageView: AnyObject {
    var selection: NSRange { get set }
    var top: PagePlace { get set }
    /// Colours, numbers or marks are others now.
    func drawAgain()
    func show(_ range: NSRange, isNew: Bool)
}

/// The text of a file while a person works on it: letters, where lines begin, colours, marks,
/// and what can be taken back. Typing goes straight into `storage`, by whatever way. Changes of
/// others come in through `take`.
@MainActor
final class FileText: NSObject, NSTextStorageDelegate {
    let storage: NSTextStorage
    let language: CodeLanguage?
    private(set) var lines: LineStarts
    private(set) var history = EditHistory()
    /// Beside each line: what it is, and whether lines are gone above it.
    private(set) var states: [LineState]
    private(set) var gaps: Set<Int> = []
    private(set) var unseen: [Int]
    private(set) var look: CodeLook

    /// The person changed something: typed, pasted, took back.
    var onEdit: () -> Void = {}
    /// Somebody wants to go to a line and is to say which.
    var onGoToLine: () -> Void = {}

    private enum Writer { case person, others, history }
    private var writer = Writer.person
    /// The text before the edit that is being told of. A text storage only says what is new.
    private let before: NSMutableString
    private var selectionBefore = NSRange()
    private let pages = NSHashTable<AnyObject>.weakObjects()

    // How each line ended, for the colours. Lines in `unread` have to be read again, from the
    // first on, and only as far as somebody looks.
    private var ends: [CodeLanguage.End]
    private var unread: [Int] = [0]
    private static let unknown = CodeLanguage.End.max

    init(_ text: String, language: CodeLanguage?, look: CodeLook) {
        storage = NSTextStorage(string: text, attributes: look.attributes)
        before = NSMutableString(string: text)
        lines = LineStarts(before)
        states = Array(repeating: .same, count: lines.count)
        ends = Array(repeating: Self.unknown, count: lines.count)
        unseen = Unseen.places(in: before, NSRange(location: 0, length: before.length))
        self.language = language
        self.look = look
        super.init()
        storage.delegate = self
    }

    var string: String {
        var string = before as String
        string.makeContiguousUTF8()
        return string
    }

    var length: Int { before.length }
    var letters: NSString { before }

    /// The unit that Tab puts in and ⇧Tab takes away.
    lazy var indent = Indent.of(before, lines, language)

    func add(_ page: FilePageView) { pages.add(page) }
    func remove(_ page: FilePageView) { pages.remove(page) }

    private var shown: [FilePageView] { pages.allObjects.compactMap { $0 as? FilePageView } }

    // MARK: - Colours

    func setLook(_ new: CodeLook) {
        guard new != look else { return }
        let isOtherFont = new.font != look.font || new.pitch != look.pitch
        look = new
        if isOtherFont {
            let all = NSRange(location: 0, length: storage.length)
            storage.beginEditing()
            storage.addAttributes(new.attributes, range: all)
            storage.endEditing()
        }
        shown.forEach { $0.drawAgain() }
    }

    /// The pieces of a line that have a colour, at their places in the whole text.
    func pieces(in line: Int, _ add: (NSRange, CodePart) -> Void) {
        guard let language, line < lines.count else { return }
        read(through: line - 1)
        var end = line > 0 ? ends[line - 1] : 0
        let range = lines.range(of: line)
        withLetters(range) { letters in
            language.read(letters, &end) { add(NSRange(location: range.location + $0.lowerBound, length: $0.count), $1) }
        }
        if ends[line] == Self.unknown || unread.first.map({ $0 <= line }) == true { finish(line, end) }
    }

    /// Reads what has changed, down to a line.
    ///
    /// - Returns: whether lines below an edit have other colours now, as after `/*`.
    @discardableResult
    func read(through last: Int) -> Bool {
        guard let language else { return false }
        var spreads = false
        while let line = unread.first, line <= last {
            var end = line > 0 ? ends[line - 1] : 0
            withLetters(lines.range(of: line)) { language.read($0, &end) { _, _ in } }
            if finish(line, end) { spreads = true }
        }
        return spreads
    }

    /// A line was read. When it ends as it did before, the ones below it are still right.
    @discardableResult
    private func finish(_ line: Int, _ end: CodeLanguage.End) -> Bool {
        if unread.first == line { unread.removeFirst() }
        guard ends[line] != end else { return false }
        ends[line] = end
        if line + 1 < lines.count, unread.first != line + 1 { unread.insert(line + 1, at: 0) }
        return true
    }

    private var buffer = [unichar](repeating: 0, count: 2048)

    private func withLetters(_ range: NSRange, _ body: (UnsafeBufferPointer<UInt16>) -> Void) {
        // A longer line stays plain, so there is no need to look at it.
        let count = min(range.length, CodeLanguage.longest + 1)
        buffer.withUnsafeMutableBufferPointer { all in
            if count > 0 { before.getCharacters(all.baseAddress!, range: NSRange(location: range.location, length: count)) }
            body(UnsafeBufferPointer(rebasing: all[..<count]))
        }
    }

    // MARK: - Every edit

    /// Where the cursor was, so that taking back puts it there again. Said right before an edit.
    func willEdit(_ selection: NSRange) { selectionBefore = selection }

    nonisolated func textStorage(_ storage: NSTextStorage, willProcessEditing mask: TextEditActions, range: NSRange, changeInLength delta: Int) {
        guard mask.contains(.editedCharacters) else { return }
        MainActor.assumeIsolated {
            // Whatever way letters came in, they look like the others.
            if range.length > 0 { storage.setAttributes(look.attributes, range: range) }
        }
    }

    nonisolated func textStorage(_ storage: NSTextStorage, didProcessEditing mask: TextEditActions, range: NSRange, changeInLength delta: Int) {
        guard mask.contains(.editedCharacters) else { return }
        MainActor.assumeIsolated { edited(NSRange(location: range.location, length: range.length - delta), now: range) }
    }

    private func edited(_ old: NSRange, now: NSRange) {
        let gone = before.substring(with: old), new = storage.mutableString.substring(with: now)
        before.replaceCharacters(in: old, with: new)
        let kept = kept(old, new)
        let changed = lines.replace(old, with: before, at: now)
        followColours(changed.old, changed.count)
        followMarks(changed.old, changed.count, kept)
        lookForUnseen(old, growth: now.length - old.length)
        guard writer == .person else { return }
        if !isEditing { history.add(old, old: gone, new: new, selection: selectionBefore, kind: kind(gone, new)) }
        selectionBefore = NSRange(location: now.upperBound, length: 0)
        isEdited = true
    }

    private func kind(_ old: String, _ new: String) -> EditHistory.Kind {
        if isComposing { return .composing }
        if new.isEmpty { return old.count == 1 ? .deleting : .other }
        let typed = new.first == "\n" ? new.dropFirst() : new[...]
        return typed.count <= 1 || typed.allSatisfy { $0 == " " || $0 == "\t" } ? .typing : .other
    }

    private func followColours(_ old: Range<Int>, _ count: Int) {
        let growth = count - old.count
        // The last of the new lines is taken to end as the last of the old ones did. When that
        // is so, nothing below has to be read.
        let end = ends[old.upperBound - 1]
        ends.replaceSubrange(old, with: repeatElement(Self.unknown, count: count - 1) + [end])
        unread = unread.filter { $0 < old.lowerBound } + Array(old.lowerBound..<old.lowerBound + count)
            + unread.filter { $0 >= old.upperBound }.map { $0 + growth }
    }

    /// Whether the first and the last line that an edit touches say the same as before: after
    /// Return at the end of a line only the new one is new.
    private func kept(_ old: NSRange, _ new: String) -> (first: Bool, last: Bool) {
        let first = lines.line(at: old.location), last = lines.line(at: old.upperBound)
        let startsAtStart = old.location == lines.starts[first], endsAtStart = old.upperBound == lines.starts[last]
        let isLast = endsAtStart && (new.isEmpty ? startsAtStart : new.hasSuffix("\n"))
        let isFirst = old.location == lines.range(of: first).upperBound && (new.isEmpty || new.hasPrefix("\n"))
        return (isFirst && !(isLast && new.isEmpty), isLast && !(isFirst && !new.isEmpty))
    }

    private func followMarks(_ old: Range<Int>, _ count: Int, _ kept: (first: Bool, last: Bool)) {
        let first = states[old.lowerBound], last = states[old.upperBound - 1], growth = count - old.count
        var now = Array(repeating: LineState.new, count: count)
        if writer == .others { now = Array(repeating: first, count: count) }
        now[0] = kept.first ? first : count == 1 && kept.last ? last : count > 1 && kept.last ? .new : first == .new ? .new : .changed
        if count > 1, kept.last { now[count - 1] = last }
        states.replaceSubrange(old, with: now)
        if !gaps.isEmpty, growth != 0 {
            gaps = Set(gaps.map { $0 >= old.upperBound ? $0 + growth : min($0, old.lowerBound + count - 1) })
        }
        if growth < 0, count == 1, writer != .others { gaps.insert(kept.last ? old.lowerBound : old.lowerBound + 1) }
    }

    /// Characters nobody sees, in the lines that were touched.
    private func lookForUnseen(_ old: NSRange, growth: Int) {
        let start = lines.range(of: lines.line(at: old.location)).location
        let end = lines.range(of: lines.line(at: old.upperBound + growth)).upperBound
        let found = Unseen.places(in: before, NSRange(location: start, length: end - start))
        guard !unseen.isEmpty || !found.isEmpty else { return }
        unseen = unseen.filter { $0 < start } + found + unseen.filter { $0 >= old.upperBound }.map { $0 + growth }.filter { $0 > end }
    }

    /// `edited` has set it, and the page tells it on once the text view is through.
    private var isEdited = false

    /// A text view is done with an edit.
    func didEdit(in page: FilePageView?) {
        guard isEdited else { return }
        isEdited = false
        for other in shown where other !== page { other.drawAgain() }
        onEdit()
    }

    // MARK: - A word that is being composed

    /// While it is, nothing from outside comes in, or the word would fall apart.
    private(set) var isComposing = false
    private var waiting: [() -> Void] = []

    func composing(_ isOn: Bool) {
        guard isOn != isComposing else { return }
        isComposing = isOn
        history.pauseHere()
        guard !isOn else { return }
        let all = waiting
        waiting = []
        all.forEach { $0() }
    }

    /// Runs at once, or as soon as the word is written.
    func whenWritten(_ action: @escaping () -> Void) {
        if isComposing { waiting.append(action) } else { action() }
    }

    // MARK: - Changes of others

    /// More pieces than this go in as one. What was selected keeps its place all the same.
    private static let mostPieces = 200

    /// Puts in what others changed. The first line one sees, the cursor and the selection stay
    /// with their letters, and so does everything that can be taken back.
    func take(_ changes: TextChanges) {
        precondition(!isComposing)
        guard !changes.isEmpty else { return }
        // Each step is moved past each piece, so many of both would take long.
        history.outside(changes.coarser(max(Self.mostPieces, 200_000 / (history.undo.count + history.redo.count + 1)), in: before))
        write(changes, as: .others)
    }

    private func write(_ changes: TextChanges, as writer: Writer) {
        let kept = shown.map { ($0, changes.moved($0.selection), $0.top) }
        self.writer = writer
        for piece in changes.coarser(Self.mostPieces, in: before).all.reversed() { storage.replaceCharacters(in: piece.range, with: piece.text) }
        self.writer = .person
        for (page, selection, top) in kept {
            page.selection = selection
            page.top = PagePlace(letter: changes.moved(top.letter, isEnd: false), offset: top.offset)
            page.drawAgain()
        }
    }

    // MARK: - Taking back

    var canUndo: Bool { !history.undo.isEmpty }
    var canRedo: Bool { !history.redo.isEmpty }

    func undo(in page: FilePageView?) { step(isUndo: true, page) }
    func redo(in page: FilePageView?) { step(isUndo: false, page) }

    private func step(isUndo: Bool, _ page: FilePageView?) {
        guard !isComposing, let entry = isUndo ? history.takeUndo() : history.takeRedo() else { return }
        history.took(entry.back.inverted(in: before), selection: entry.selection, wasUndo: isUndo)
        write(entry.back, as: .history)
        if let page, let last = entry.back.all.last {
            let growth = entry.back.all.dropLast().reduce(0) { $0 + $1.growth }
            let end = NSRange(location: last.range.location + growth + last.length, length: 0)
            page.selection = isUndo && entry.selection.upperBound <= length ? entry.selection : end
            page.show(page.selection, isNew: false)
        }
        onEdit()
    }

    /// The history of a text that was closed, for the same text.
    func setHistory(_ new: EditHistory) { history = new }

    // MARK: - Several edits as one

    private var isEditing = false

    /// All that `body` changes in the text is one step to take back.
    func edit(_ selection: NSRange, _ body: () -> Void) {
        let old = before.copy() as! NSString
        isEditing = true
        storage.beginEditing()
        body()
        storage.endEditing()
        isEditing = false
        guard let step = TextChanges.difference(NSRange(location: 0, length: old.length), before as String, in: old) else { return }
        history.add(step.range, old: old.substring(with: step.range), new: step.text, selection: selection, kind: .other)
    }

    /// Other lines, as one step that can be taken back. Only what differs is touched.
    func replaceAll(with new: [String]) {
        let changes = TextChanges(Lines.changes(from: Lines.split(string), to: new), in: before, lines)
        guard let first = changes.all.first else { return }
        edit(NSRange(location: first.range.location, length: 0)) {
            for change in changes.all.reversed() { storage.replaceCharacters(in: change.range, with: change.text) }
        }
        isEdited = false
        shown.forEach { $0.drawAgain() }
    }

    /// Waits while a word is being composed.
    func written() async {
        while isComposing { await withCheckedContinuation { waiting in whenWritten { waiting.resume() } } }
    }

    // MARK: - Marks

    /// The marks of the helper, for the text as it is now.
    func setMarks(_ marks: [LineMark]) {
        var new = Array(repeating: LineState.same, count: lines.count), open: Set<Int> = []
        for mark in marks {
            let first = min(max(mark.line - 1, 0), lines.count)
            if mark.kind == .gone {
                open.insert(first)
            } else {
                for line in first..<min(first + max(mark.count, 0), lines.count) { new[line] = mark.kind == .new ? .new : .changed }
            }
        }
        guard new != states || open != gaps else { return }
        (states, gaps) = (new, open)
        shown.forEach { $0.drawAgain() }
    }

    func drawAgain() { shown.forEach { $0.drawAgain() } }
}

#if os(macOS)
typealias TextEditActions = NSTextStorageEditActions
#else
typealias TextEditActions = NSTextStorage.EditActions
#endif

// MARK: - Tabs or spaces

/// What one step to the right is in this file.
struct Indent: Equatable, Sendable {
    /// 0 for a tab.
    var spaces: Int

    var text: String { spaces == 0 ? "\t" : String(repeating: " ", count: spaces) }

    /// As the file has it. A file without any gets what is usual in its language.
    static func of(_ text: NSString, _ lines: LineStarts, _ language: CodeLanguage?) -> Indent {
        var tabs = 0, steps = [Int](repeating: 0, count: 9), last = 0
        for line in 0..<min(lines.count, 2000) {
            let range = lines.range(of: line)
            var width = 0
            while width < range.length, text.character(at: range.location + width) == 32 { width += 1 }
            guard width < range.length else { continue }
            if text.character(at: range.location + width) == 9 {
                tabs += 1
                continue
            }
            // Half a step or less are the lines of a comment.
            let step = abs(width - last)
            if step > 1, step <= 8 { steps[step] += 1 }
            last = width
        }
        let spaces = steps.reduce(0, +)
        if tabs > 0 || spaces > 0 {
            return tabs >= spaces ? Indent(spaces: 0) : Indent(spaces: steps.indices.max { (steps[$0], $1) < (steps[$1], $0) } ?? 4)
        }
        switch language?.name {
        case "go", "make", "gd": return Indent(spaces: 0)
        case "js", "json", "yaml", "html", "css", "rb", "md", "docker", "hcl", "lua": return Indent(spaces: 2)
        default: return Indent(spaces: 4)
        }
    }
}

extension FileText {
    /// Tab: with several lines selected they all move, else the unit goes in at the cursor.
    /// - Returns: what has to be typed instead, if anything.
    func indentLines(_ selection: NSRange, isBack: Bool) -> NSRange? {
        let touched = selectedLines(selection)
        guard isBack || touched.count > 1 else { return nil }
        var moved = selection
        edit(selection) {
            for line in touched.reversed() {
                let range = lines.range(of: line)
                if isBack {
                    let count = leadingUnit(range)
                    guard count > 0 else { continue }
                    storage.replaceCharacters(in: NSRange(location: range.location, length: count), with: "")
                    let fromStart = max(0, min(count, moved.location - range.location))
                    let inside = max(0, min(range.location + count, moved.upperBound) - max(range.location, moved.location))
                    moved = NSRange(location: moved.location - fromStart, length: moved.length - inside)
                } else if range.length > 0 {
                    storage.replaceCharacters(in: NSRange(location: range.location, length: 0), with: indent.text)
                    let count = indent.text.utf16.count
                    moved = range.location < moved.location || (range.location == moved.location && line != touched.first)
                        ? NSRange(location: moved.location + count, length: moved.length) : NSRange(location: moved.location, length: moved.length + count)
                }
            }
        }
        return moved
    }

    private func leadingUnit(_ range: NSRange) -> Int {
        guard range.length > 0 else { return 0 }
        if letters.character(at: range.location) == 9 { return 1 }
        let most = min(range.length, indent.spaces == 0 ? 4 : indent.spaces)
        return (0..<most).first { letters.character(at: range.location + $0) != 32 } ?? most
    }

    /// A selection that ends at the very start of a line does not mean that line.
    private func selectedLines(_ selection: NSRange) -> ClosedRange<Int> {
        let all = lines.lines(in: selection)
        return selection.length > 0 && all.count > 1 && lines.starts[all.upperBound] == selection.upperBound ? all.lowerBound...all.upperBound - 1 : all
    }

    /// A new line begins under the first letter of the one before.
    func newLine(at selection: NSRange) -> String {
        let start = lines.range(of: lines.line(at: selection.location)).location
        var end = start
        while end < selection.location, letters.character(at: end) == 32 || letters.character(at: end) == 9 { end += 1 }
        return "\n" + letters.substring(with: NSRange(location: start, length: end - start))
    }

    /// Backspace in the spaces before a line takes one step, as Tab has put it in.
    func stepBack(at selection: NSRange) -> NSRange? {
        guard selection.length == 0, indent.spaces > 1 else { return nil }
        let start = lines.range(of: lines.line(at: selection.location)).location, column = selection.location - start
        guard column > 1, (start..<selection.location).allSatisfy({ letters.character(at: $0) == 32 }) else { return nil }
        let count = (column - 1) % indent.spaces + 1
        return count > 1 ? NSRange(location: selection.location - count, length: count) : nil
    }

    /// From the cursor to the next step.
    func tab(at selection: NSRange) -> String {
        guard indent.spaces > 0 else { return "\t" }
        let column = selection.location - lines.range(of: lines.line(at: selection.location)).location
        return String(repeating: " ", count: indent.spaces - column % indent.spaces)
    }

    /// The longest line, as far as anybody wants to see it.
    func columns(most: Int) -> Int {
        var longest = 0
        for line in 0..<lines.count where longest < most { longest = max(longest, lines.range(of: line).length) }
        return min(longest, most)
    }

    /// The letters that somebody wants to see: some of a line, or all of it without its indent.
    func range(of target: FileTarget) -> NSRange {
        if target.line == nil, let word = target.word {
            let found = letters.range(of: word)
            if found.length > 0 { return found }
        }
        let line = lines.range(of: min(max((target.line ?? 1) - 1, 0), lines.count - 1))
        if let word = target.word {
            let found = letters.range(of: word, range: line)
            if found.length > 0 { return found }
        }
        if target.length > 0 || target.column > 1 {
            let start = min(max(target.column - 1, 0), line.length)
            return NSRange(location: line.location + start, length: min(target.length, line.length - start))
        }
        var start = line.location
        while start < line.upperBound, [9, 32].contains(letters.character(at: start)) { start += 1 }
        return NSRange(location: start, length: line.upperBound - start)
    }
}
