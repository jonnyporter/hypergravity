#if os(macOS)
import AppKit
import Testing
@testable import Shared

/// The real text view in a window that nobody sees.
@MainActor
final class Editor {
    let file: FileText
    let page: CodePage
    let window: NSWindow
    var view: CodeTextView { page.text }

    init(_ text: String, path: String = "a.swift", wraps: Bool = false, size: NSSize = NSSize(width: 700, height: 600)) {
        Self.prepare
        file = FileText(text, language: .of(path: path), look: Self.look(wraps))
        page = CodePage(file, Self.look(wraps))
        window = NSWindow(contentRect: NSRect(origin: .zero, size: size), styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = page
        page.layoutSubtreeIfNeeded()
        window.makeFirstResponder(view)
    }

    /// What the text looks like, letter by letter.
    func picture() -> Data {
        let area = view.visibleRect
        let picture = view.bitmapImageRepForCachingDisplay(in: area)!
        memset(picture.bitmapData!, 0, picture.bytesPerRow * picture.pixelsHigh)
        view.cacheDisplay(in: area, to: picture)
        return Data(bytes: picture.bitmapData!, count: picture.bytesPerRow * picture.pixelsHigh)
    }

    static func look(_ wraps: Bool) -> CodeLook { CodeLook(Palette(), size: 12.5, pitch: 20, wraps: wraps) }

    static let prepare: Void = {
        NSApplication.shared.setActivationPolicy(.prohibited)
        let fonts = URL(fileURLWithPath: #filePath).resolvingSymlinksInPath().appending(path: "../../../../shared/Fonts/GeistMono-Regular.ttf").standardized
        CTFontManagerRegisterFontsForURL(fonts as CFURL, .process, nil)
    }()

    private static let nowhere = NSRange(location: NSNotFound, length: 0)

    /// Letter by letter, as the keyboard does it.
    func type(_ text: String) {
        for letter in text {
            switch letter {
            case "\n": view.doCommand(by: #selector(NSTextView.insertNewline(_:)))
            case "\t": view.doCommand(by: #selector(NSTextView.insertTab(_:)))
            default: view.insertText(String(letter), replacementRange: Self.nowhere)
            }
        }
    }

    func press(_ command: Selector) { view.doCommand(by: command) }

    /// A part of a word in an input method, underlined and not yet sure.
    func compose(_ text: String) {
        view.setMarkedText(text, selectedRange: NSRange(location: text.utf16.count, length: 0), replacementRange: Self.nowhere)
    }

    func put(_ line: Int, _ column: Int = 0) { view.selection = NSRange(location: file.lines.starts[line - 1] + column, length: 0) }

    /// Another program changes the file.
    func outside(_ changes: [LineChange]) {
        file.whenWritten { [file] in file.take(TextChanges(changes, in: file.letters, file.lines)) }
    }

    var text: String { file.string }
    var lines: [String] { Lines.split(text) }

    /// The line at the upper edge and how far it is cut off.
    var top: (line: Int, offset: Double) {
        let top = view.top
        return (file.lines.line(at: top.letter) + 1, top.offset)
    }

    func scroll(to line: Int, _ rest: CGFloat = 0) {
        page.layoutSubtreeIfNeeded()
        view.top = PagePlace(letter: file.lines.starts[line - 1], offset: -rest)
    }

    /// Draws all of it, as the screen would.
    @discardableResult
    func draw() -> NSBitmapImageRep {
        page.layoutSubtreeIfNeeded()
        let picture = page.bitmapImageRepForCachingDisplay(in: page.bounds)!
        page.cacheDisplay(in: page.bounds, to: picture)
        return picture
    }

    /// The colours of the letters of a line, in words.
    func parts(_ line: Int) -> [String] {
        var found: [String] = []
        file.pieces(in: line - 1) { range, part in found.append("\(part) \(self.file.letters.substring(with: range))") }
        return found
    }
}

@MainActor
@Suite(.serialized) struct EditorTests {
    // MARK: - The cases that break editors

    /// We put plain lines in place ourselves, because that is faster. Nobody may see a difference.
    @Test(arguments: [false, true])
    func linesStandWhereTheSystemPutsThem(wraps: Bool) {
        var random = Dice(7)
        let pieces = ["let", " ", "\t", "x = 1", "    ", "// zw\u{f6}lf", "\"a\"", "}", "\u{4e00}", "a.b(c)", "", "\t\t", "~", "word word word word word word word word word word"]
        for round in 0..<40 {
            let lines = (0..<12).map { _ in (0..<Int.random(in: 0...6, using: &random)).map { _ in pieces.randomElement(using: &random)! }.joined() }
            let editor = Editor(lines.joined(separator: "\n") + (round % 2 == 0 ? "\n" : ""), path: "a.txt", wraps: wraps)
            let layout = editor.view.layoutManager!, text = editor.text as NSString
            // The break of an empty line is not seen, and it stands elsewhere.
            let all = (0..<layout.numberOfGlyphs).filter { text.character(at: layout.characterIndexForGlyph(at: $0)) != 10 }
            func places() -> [CGPoint] {
                all.map { glyph in
                    let (line, at) = (layout.lineFragmentRect(forGlyphAt: glyph, effectiveRange: nil), layout.location(forGlyphAt: glyph))
                    return CGPoint(x: ((line.minX + at.x) * 100).rounded() / 100, y: line.minY + at.y)
                }
            }
            let (ours, picture) = (places(), editor.picture())
            layout.typesetter = NSATSTypesetter()
            layout.invalidateLayout(forCharacterRange: NSRange(location: 0, length: editor.file.length), actualCharacterRange: nil)
            layout.ensureLayout(for: editor.view.textContainer!)
            #expect(ours == places(), "round \(round)")
            #expect(picture == editor.picture(), "round \(round)")
        }
    }

    /// The first line stands at the top, and its number beside it, however long the text is.
    @Test(arguments: [0, 1, 17, 28, 400], ["", "\n"])
    func aTextBeginsAtItsFirstLine(lines: Int, end: String) {
        let editor = Editor((0..<lines).map { "line \($0)" }.joined(separator: "\n") + end)
        editor.page.layoutSubtreeIfNeeded()
        #expect(editor.page.text.frame.origin == .zero)
        #expect(editor.page.scroll.contentView.bounds.origin == .zero)
        // So that a click below the last line puts the cursor there.
        #expect(editor.page.text.frame.height > editor.page.scroll.contentView.bounds.height - 20)
        editor.type("x\n")
        editor.page.layoutSubtreeIfNeeded()
        #expect(editor.page.text.frame.origin == .zero)
        #expect(editor.page.scroll.contentView.bounds.origin == .zero)
    }

    /// Else one could scroll far to the right where there is nothing.
    @Test(arguments: ["one\ntwo", "one\ntwo\n", "one\n\ntwo", "", "one\nzwölf", "one\u{202E}two\n"])
    func theViewIsNoWiderThanItsLines(text: String) {
        let editor = Editor(text)
        editor.page.layoutSubtreeIfNeeded()
        let layout = editor.page.text.layoutManager!
        #expect(editor.page.text.frame.width <= 700, "used \(layout.usedRect(for: editor.page.text.textContainer!)), extra \(layout.extraLineFragmentUsedRect)")
        editor.type("x")
        editor.page.layoutSubtreeIfNeeded()
        #expect(editor.page.text.frame.width <= 700)
    }

    @Test func composingWhileAnAgentWritesAbove() {
        let editor = Editor("one\ntwo\nthree\n")
        editor.put(3, 5)
        editor.compose("k")
        editor.compose("か")
        editor.outside([LineChange(line: 1, count: 0, lines: ["agent"])])
        editor.compose("かn")
        // The word is not torn apart, and the other line waits.
        #expect(editor.text == "one\ntwo\nthreeかn\n")
        #expect(editor.view.hasMarkedText())
        editor.compose("かん")
        editor.view.insertText("漢", replacementRange: NSRange(location: NSNotFound, length: 0))
        #expect(editor.text == "agent\none\ntwo\nthree漢\n")
        editor.type("!")
        #expect(editor.lines[3] == "three漢!")
        editor.view.undo(nil)
        editor.view.undo(nil)
        #expect(editor.text == "agent\none\ntwo\nthree\n")
    }

    @Test func aWordThatWasGivenUpLeavesNothingToTakeBack() {
        let editor = Editor("a\n")
        editor.put(1, 1)
        editor.compose("k")
        editor.compose("")
        #expect(editor.text == "a\n" && !editor.file.isComposing && !editor.file.canUndo)
    }

    @Test func undoAfterAChangeFromOutside() {
        let editor = Editor("one\ntwo\nthree\nfour\n")
        editor.put(3, 5)
        editor.type(" mine")
        editor.outside([LineChange(line: 1, count: 1, lines: ["ONE", "and more"]), LineChange(line: 4, count: 1, lines: ["FOUR"])])
        #expect(editor.text == "ONE\nand more\ntwo\nthree mine\nFOUR\n")
        editor.type("!")
        editor.view.undo(nil)
        editor.view.undo(nil)
        #expect(editor.text == "ONE\nand more\ntwo\nthree\nFOUR\n")
        #expect(editor.view.selection == NSRange(location: 22, length: 0))
        editor.view.redo(nil)
        editor.view.redo(nil)
        #expect(editor.text == "ONE\nand more\ntwo\nthree mine!\nFOUR\n")
        #expect(!editor.file.canRedo)
    }

    @Test func theFirstLineAndTheCursorStay() {
        for wraps in [false, true] {
            let editor = Editor((1...3000).map { "line \($0) with some more words behind it, enough to go on below when the page is narrow" }.joined(separator: "\n"), wraps: wraps)
            editor.scroll(to: 1500, 7)
            editor.put(1510, 4)
            editor.view.selection.length = 6
            let before = editor.top, selected = editor.file.letters.substring(with: editor.view.selection)
            #expect(before.line == 1500 && abs(before.offset + 7) < 0.6)
            editor.outside([
                LineChange(line: 3, count: 2, lines: []), LineChange(line: 700, count: 0, lines: ["a", "b", "c"]),
                LineChange(line: 1512, count: 1, lines: ["x"]), LineChange(line: 2900, count: 50, lines: []),
            ])
            let after = editor.top
            #expect(after.line == 1501 && abs(after.offset - before.offset) < 0.6, "\(before) \(after)")
            #expect(editor.file.letters.substring(with: editor.view.selection) == selected)
        }
    }

    @Test func aSlashAndAStarInTheFirstLineOfALongFile() {
        let editor = Editor((1...20_000).map { "let a\($0) = \"text\"" }.joined(separator: "\n"))
        editor.scroll(to: 10_000)
        editor.draw()
        #expect(editor.parts(10_001).first == "keyword let")
        editor.put(1)
        editor.type("/")
        let took = Self.milliseconds { editor.type("*") }
        #expect(editor.parts(10) == ["comment let a10 = \"text\""])
        let drawn = Self.milliseconds { editor.draw() }
        #expect(editor.parts(10_001) == ["comment let a10001 = \"text\""])
        #expect(editor.parts(20_000) == ["comment let a20000 = \"text\""])
        editor.press(#selector(NSTextView.deleteBackward(_:)))
        #expect(editor.parts(20_000).first == "keyword let")
        print("typing /* before 20000 lines: \(took) ms, drawn in \(drawn) ms")
    }

    @Test func emojiMadeOfSeveralCharacters() {
        let editor = Editor("a👨‍👩‍👧‍👦b\n")
        editor.put(1, 1)
        editor.press(#selector(NSTextView.moveRight(_:)))
        #expect(editor.view.selection.location == 12)
        editor.press(#selector(NSTextView.deleteBackward(_:)))
        #expect(editor.text == "ab\n")
        editor.view.undo(nil)
        #expect(editor.text == "a👨‍👩‍👧‍👦b\n")
        #expect(editor.file.unseen.isEmpty)
        // Another one from the same family, from outside.
        editor.outside([LineChange(line: 1, count: 1, lines: ["a👨‍👩‍👧b"])])
        #expect(editor.text == "a👨‍👩‍👧b\n")
        editor.type("🇨🇭e\u{301}")
        editor.view.undo(nil)
        #expect(editor.text == "a👨‍👩‍👧b\n")
    }

    // MARK: - Typing

    @Test func aNewLineKeepsTheIndent() {
        let editor = Editor("func a() {\n    b()\n}\n")
        editor.put(2, 7)
        editor.type("\nc()\n")
        #expect(editor.text == "func a() {\n    b()\n    c()\n    \n}\n")
        editor.press(#selector(NSTextView.deleteBackward(_:)))
        #expect(editor.lines[3] == "")
        editor.type("\t")
        #expect(editor.lines[3] == "    ")
    }

    @Test func severalLinesMoveAsOneStep() {
        let editor = Editor("a {\n\tb\n\n\tc\n}\n")
        #expect(editor.file.indent == Indent(spaces: 0))
        editor.view.selection = NSRange(location: 5, length: 5)
        let selected = editor.file.letters.substring(with: editor.view.selection)
        editor.press(#selector(NSTextView.insertTab(_:)))
        #expect(editor.text == "a {\n\t\tb\n\n\t\tc\n}\n")
        #expect(editor.file.letters.substring(with: editor.view.selection).replacingOccurrences(of: "\t", with: "") == selected.replacingOccurrences(of: "\t", with: ""))
        editor.press(#selector(NSTextView.insertBacktab(_:)))
        editor.press(#selector(NSTextView.insertBacktab(_:)))
        #expect(editor.text == "a {\nb\n\nc\n}\n")
        editor.view.undo(nil)
        editor.view.undo(nil)
        editor.view.undo(nil)
        #expect(editor.text == "a {\n\tb\n\n\tc\n}\n")
        #expect(editor.view.selection == NSRange(location: 5, length: 5))
    }

    @Test func nothingIsCorrected() {
        let editor = Editor("")
        editor.type("\"teh\" -- it's... (c) 1/2")
        #expect(editor.text == "\"teh\" -- it's... (c) 1/2")
        editor.press(#selector(NSTextView.insertLineBreak(_:)))
        #expect(editor.text.hasSuffix("\n") && !editor.text.contains("\u{2028}"))
    }

    @Test func pastedTextIsPlainAndHasTheSameLineEnds() {
        let editor = Editor("a\n"), board = NSPasteboard.withUniqueName()
        defer { board.releaseGlobally() }
        board.clearContents()
        board.setString("x\r\ny\rz", forType: .string)
        editor.put(1, 1)
        #expect(editor.view.readSelection(from: board, type: .string))
        #expect(editor.text == "ax\ny\nz\n")
        editor.view.undo(nil)
        #expect(editor.text == "a\n")
    }

    @Test func marksFollowWhatIsTyped() {
        let editor = Editor("a\nb\nc\nd\n")
        editor.put(2, 1)
        editor.type("\n")
        #expect(editor.file.states == [.same, .same, .new, .same, .same, .same])
        editor.type("x")
        #expect(editor.file.states[2] == .new)
        editor.put(1, 0)
        editor.type("\n")
        #expect(editor.file.states.prefix(3) == [.new, .same, .same])
        editor.put(6, 1)
        editor.type("!")
        #expect(editor.lines[5] == "d!" && editor.file.states[5] == .changed)
        // A whole line goes.
        editor.view.selection = editor.file.lines.range(of: 1..<2)
        editor.press(#selector(NSTextView.deleteBackward(_:)))
        #expect(editor.file.gaps == [1] && editor.file.states[1] == .same)
        editor.file.setMarks([LineMark(line: 1, count: 2, kind: .new), LineMark(line: 4, count: 0, kind: .gone, lines: 2)])
        #expect(editor.file.states.prefix(3) == [.new, .new, .same] && editor.file.gaps == [3])
    }

    @Test func charactersNobodySeesAreShown() {
        let editor = Editor("if a {\u{202E} } // x\u{2066}\nlet b = \"\u{200B}\"\n👨‍👩‍👧 🏴󠁧󠁢󠁥󠁮󠁧󠁿 می‌خواهم\n")
        #expect(editor.file.unseen.map { editor.file.lines.line(at: $0) } == [0, 0, 1])
        // Letters stand in the order of the file, whatever such a character says.
        let layout = editor.view.layoutManager!
        editor.draw()
        let places = (0..<14).map { layout.location(forGlyphAt: layout.glyphIndexForCharacter(at: $0)).x }
        #expect(places == places.sorted() && Set(places).count == places.count)
        editor.put(2, 0)
        editor.type("\u{200B}")
        #expect(editor.file.unseen.count == 4)
        editor.put(1, 0)
        editor.type("x")
        #expect(editor.file.unseen.first == 7)
        editor.view.selection = NSRange(location: 0, length: editor.file.length)
        editor.type("y")
        #expect(editor.file.unseen.isEmpty && editor.text == "y")
    }

    /// Whatever happens in whatever order: the text view, the text we keep beside it, the lines
    /// and the colours always say the same.
    @Test(arguments: 0..<3) func nothingEverDisagrees(seed: Int) {
        var dice = Dice(400 + seed)
        let bits = ["a", "\n", "\t", "/*", "*/", "\"", "漢", "👨‍👩‍👧", "\u{200B}", "let ", "  "]
        for _ in 0..<40 {
            let editor = Editor((0..<Int.random(in: 0...12, using: &dice)).map { _ in bits.randomElement(using: &dice)! }.joined(), wraps: Bool.random(using: &dice))
            for _ in 0..<25 {
                let length = editor.file.length, start = Int.random(in: 0...length, using: &dice)
                editor.view.selection = editor.file.letters.rangeOfComposedCharacterSequences(for: NSRange(location: start, length: min(length - start, Int.random(in: 0...4, using: &dice))))
                switch Int.random(in: 0...9, using: &dice) {
                case 0: editor.view.undo(nil)
                case 1: editor.view.redo(nil)
                case 2: editor.press(#selector(NSTextView.deleteBackward(_:)))
                case 3: editor.press(#selector(NSTextView.insertBacktab(_:)))
                case 4: editor.compose(bits.randomElement(using: &dice)!)
                case 5:
                    let line = Int.random(in: 1...editor.file.lines.count, using: &dice)
                    editor.outside([LineChange(line: line, count: Int.random(in: 0...1, using: &dice), lines: ["o\(line)"])])
                default: editor.type(bits.randomElement(using: &dice)!)
                }
                if Bool.random(using: &dice) { editor.draw() }
                let text = editor.view.string as NSString
                #expect(editor.file.letters == text)
                #expect(editor.file.lines == LineStarts(text))
                #expect(editor.file.states.count == editor.file.lines.count)
                #expect(editor.file.unseen == Unseen.places(in: text, NSRange(location: 0, length: text.length)))
                let fresh = FileText(text as String, language: editor.file.language, look: editor.file.look)
                for line in 0..<editor.file.lines.count {
                    var one: [NSRange] = [], two: [NSRange] = []
                    editor.file.pieces(in: line) { range, _ in one.append(range) }
                    fresh.pieces(in: line) { range, _ in two.append(range) }
                    #expect(one == two)
                }
            }
            if editor.view.hasMarkedText() { editor.view.unmarkText() }
            let last = editor.text
            var steps = 0
            while editor.file.canUndo, steps < 100 { editor.view.undo(nil); steps += 1 }
            for _ in 0..<steps { editor.view.redo(nil) }
            #expect(editor.text == last)
        }
    }

    // MARK: - Speed

    static func milliseconds(_ body: () -> Void) -> Double {
        let start = DispatchTime.now().uptimeNanoseconds
        body()
        return (Double(DispatchTime.now().uptimeNanoseconds - start) / 10_000).rounded() / 100
    }

    static let long = (1...20_000).map { "    let value\($0) = dictionary[\"some key\"] ?? compute(first: 12, second: other) // a remark" }.joined(separator: "\n")

    @Test func aLongFileOpensAtOnceAndKeepsUp() {
        var editor: Editor!
        let opened = Self.milliseconds {
            editor = Editor(Self.long)
            editor.draw()
        }
        let jumped = Self.milliseconds {
            editor.view.show(NSRange(location: editor.file.lines.starts[19_499], length: 0), isNew: false)
            editor.draw()
        }
        #expect((19_485...19_500).contains(editor.top.line))
        var report = "\(editor.file.length) letters open in \(opened) ms, line 19500 in \(jumped) ms;"
        for line in [1, 10_000, 19_500] {
            editor.scroll(to: line)
            editor.put(line, 10)
            editor.draw()
            var typed: [Double] = [], drawn: [Double] = []
            for _ in 0..<30 {
                typed.append(Self.milliseconds { editor.type("x") })
                drawn.append(Self.milliseconds { editor.view.displayIfNeeded(); editor.draw() })
            }
            let enter = Self.milliseconds { editor.type("\n") }
            report += " line \(line): letter \(typed.sorted()[15]) (most \(typed.max()!)), drawing the whole page \(drawn.sorted()[15]), Return \(enter);"
        }
        print(report)
        #expect(opened < 3000)
    }

    @Test func aLineOf50KB() {
        let editor = Editor("first\n" + String(repeating: "abc def, ", count: 5700) + "\nlast")
        editor.put(2, 20_000)
        editor.view.show(editor.view.selection, isNew: false)
        editor.draw()
        let typed = (0..<10).map { _ in Self.milliseconds { editor.type("x") } }
        editor.view.undo(nil)
        #expect(editor.lines[1].utf16.count == 51_300 && editor.lines[2] == "last")
        print("a letter in a line of 50 KB: \(typed.sorted()[5]) ms")
        let wrapped = Editor("first\n" + String(repeating: "abc def, ", count: 5700) + "\nlast", path: "a.md", wraps: true)
        wrapped.put(2, 20_000)
        wrapped.draw()
        print("the same where lines go on below: \((0..<10).map { _ in Self.milliseconds { wrapped.type("x") } }.sorted()[5]) ms")
    }

    /// Our own way to place lines puts every letter where the text system would have put it.
    @Test func quickLinesStandWhereTheyShould() {
        var dice = Dice(12)
        for wraps in [false, true] {
            for _ in 0..<150 {
                let text = (0..<Int.random(in: 1...10, using: &dice)).map { _ in
                    String((0..<Int.random(in: 0...70, using: &dice)).map { _ in "ab \t{}()é漢=>fi".randomElement(using: &dice)! })
                }.joined(separator: "\n")
                let editor = Editor(text, wraps: wraps, size: NSSize(width: 420, height: 300)), own = editor.view.layoutManager!
                own.ensureLayout(for: editor.view.textContainer!)
                let storage = NSTextStorage(string: text, attributes: editor.file.look.attributes), system = NSLayoutManager()
                storage.addLayoutManager(system)
                let container = NSTextContainer(size: NSSize(width: editor.view.textContainer!.size.width, height: 1e7))
                system.addTextContainer(container)
                system.ensureLayout(for: container)
                system.usesFontLeading = false
                for glyph in 0..<system.numberOfGlyphs {
                    let range = NSRange(location: glyph, length: 1)
                    let a = own.boundingRect(forGlyphRange: range, in: editor.view.textContainer!), b = system.boundingRect(forGlyphRange: range, in: container)
                    #expect(abs(a.minX - b.minX) < 0.02 && abs(a.minY - b.minY) < 0.02 && abs(a.width - b.width) < 0.02 && a.height == b.height, "\(glyph) of \(text.debugDescription): \(a) \(b)")
                }
            }
        }
    }
}
#endif
