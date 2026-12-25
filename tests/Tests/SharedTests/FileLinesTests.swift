import Foundation
import Testing
@testable import Shared

/// Numbers that look random and are the same in every run.
struct Dice: RandomNumberGenerator {
    private var state: UInt64
    init(_ seed: Int) { state = UInt64(seed) &* 0x9E37_79B9_7F4A_7C15 | 1 }
    mutating func next() -> UInt64 {
        state ^= state << 13
        state ^= state >> 7
        state ^= state << 17
        return state
    }
}

@Suite struct FileLinesTests {
    @Test func linesThatStandAloneLoseTheIndentTheyShare() {
        #expect(Lines.outdented(["    a", "", "      b"]) == ["a", "", "  b"])
        #expect(Lines.outdented(["\ta", "    b"]) == ["\ta", "    b"])
        #expect(Lines.outdented(["  ", ""]) == ["  ", ""])
        #expect(Lines.outdented([]).isEmpty)
    }

    @Test func splittingKeepsEveryLetter() {
        #expect(Lines.split("") == [""])
        #expect(Lines.split("a\n") == ["a", ""])
        #expect(Lines.split("a\r\nb") == ["a\r", "b"])
        #expect(Lines.split("\n\n") == ["", "", ""])
        #expect(Lines.join(Lines.split("ä\n\n🇨🇭\n")) == "ä\n\n🇨🇭\n")
    }

    @Test func twoWaysToWriteALetterAreAChange() {
        #expect(Lines.changes(from: ["caf\u{E9}"], to: ["cafe\u{301}"]).count == 1)
    }

    @Test func onlyWhatDiffersIsAChange() {
        let old = ["a", "b", "c", "d"], new = ["a", "x", "b", "c", "d", ""]
        #expect(Lines.changes(from: old, to: new) == [LineChange(line: 2, count: 0, lines: ["x"]), LineChange(line: 5, count: 0, lines: [""])])
    }

    @Test func applyingWhatDiffersGivesTheOther() {
        var dice = Dice(7)
        for _ in 0..<3000 {
            let old = Self.text(&dice), new = Bool.random(using: &dice) ? Self.edited(old, &dice) : Self.text(&dice)
            let changes = Lines.changes(from: old, to: new)
            #expect(Lines.applying(changes, to: old) == new)
            for (a, b) in zip(changes, changes.dropFirst()) { #expect(a.line + a.count < b.line) }
            // The same as letters, as a text view takes them.
            let text = NSMutableString(string: Lines.join(old))
            TextChanges(changes, in: text, LineStarts(text)).apply(to: text)
            #expect(text as String == Lines.join(new))
        }
    }

    @Test func aRewrittenLongFileIsStillQuick() {
        let old = (0..<20_000).map { "line \($0 % 700)" }, new = (0..<20_000).map { "other \($0 % 900)" }
        let start = Date()
        #expect(Lines.applying(Lines.changes(from: old, to: new), to: old) == new)
        #expect(Date().timeIntervalSince(start) < 2)
    }

    // MARK: - Where lines begin

    @Test func lineStartsFollowEveryEdit() {
        var dice = Dice(3)
        for _ in 0..<3000 {
            let text = NSMutableString(string: Lines.join(Self.text(&dice)))
            var lines = LineStarts(text)
            for _ in 0..<4 {
                let start = Int.random(in: 0...text.length, using: &dice), end = Int.random(in: start...text.length, using: &dice)
                let new = ["", "x", "\n", "a\nb", "\n\n\n"].randomElement(using: &dice)!
                let before = lines.count
                text.replaceCharacters(in: NSRange(location: start, length: end - start), with: new)
                let changed = lines.replace(NSRange(location: start, length: end - start), with: text, at: NSRange(location: start, length: new.utf16.count))
                #expect(lines == LineStarts(text))
                #expect(before - changed.old.count + changed.count == lines.count)
                let place = Int.random(in: 0...text.length, using: &dice)
                #expect(lines.line(at: place) == text.substring(to: place).utf16.filter { $0 == 10 }.count)
            }
        }
    }

    // MARK: - Bringing two edits together

    @Test func differentLinesComeTogether() {
        let base = (1...9).map { "line \($0)" }
        var mine = base, theirs = base
        mine[7] = "mine"
        theirs.insert(contentsOf: ["new", "newer"], at: 1)
        theirs.remove(at: 5)
        let merge = Merge(base: base, mine: mine, theirs: theirs)
        #expect(merge.isClean)
        #expect(Lines.applying(merge.changes(), to: mine) == ["line 1", "new", "newer", "line 2", "line 3", "line 5", "line 6", "line 7", "mine", "line 9"])
    }

    @Test func linesThatTouchAreOnePlace() {
        let base = ["a", "b", "c", "d"]
        #expect(Merge(base: base, mine: ["a", "B", "c", "d"], theirs: ["a", "b", "C", "d"]).places.count == 1)
        #expect(Merge(base: base, mine: ["A", "b", "c", "d"], theirs: ["a", "b", "C", "d"]).isClean)
        let added = Merge(base: base, mine: ["a", "mine", "b", "c", "d"], theirs: ["a", "theirs", "b", "c", "d"])
        #expect(added.places == [Merge.Place(id: 0, base: 1..<1, mine: 1..<2, theirs: 1..<2)])
        #expect(Lines.applying(added.changes { _ in .theirs }, to: added.mine) == added.theirs)
    }

    @Test func theSameChangeOnBothSidesIsNoClash() {
        let merge = Merge(base: ["a", "b"], mine: ["a", "x"], theirs: ["a", "x"])
        #expect(merge.isClean && merge.changes().isEmpty)
    }

    @Test func aFormatterCounts() {
        let merge = Merge(base: ["f(a,b)", "g"], mine: ["f(a,c)", "g"], theirs: ["f(", "  a, c", ")", "g"])
        #expect(merge.isClean)
        #expect(Lines.applying(merge.changes(), to: merge.mine) == merge.theirs)
    }

    /// Whatever two people do: what one of them put in is there, or it is in a place that asks.
    @Test func nothingIsLostWhenTwoWriteAtOnce() {
        var dice = Dice(23)
        for _ in 0..<6000 {
            let base = Self.text(&dice)
            let mine = Self.edited(base, &dice, sign: "m"), theirs = Self.edited(base, &dice, sign: "t")
            let merge = Merge(base: base, mine: mine, theirs: theirs)
            let asked = Set(merge.places.flatMap { mine[$0.mine] + theirs[$0.theirs] })
            let outcome = Lines.applying(merge.changes(), to: mine)
            for line in Set(mine + theirs).subtracting(base) { #expect(outcome.contains(line) || asked.contains(line)) }
            // It does not matter who is asked first, except for spaces, where the file on the disk
            // is right.
            let other = Merge(base: base, mine: theirs, theirs: mine)
            #expect(other.places.count == merge.places.count)
            #expect(Lines.differOnlyInSpaces(Lines.applying(other.changes { _ in .theirs }, to: theirs), outcome))
        }
    }

    static func text(_ dice: inout Dice) -> [String] {
        (0..<Int.random(in: 1...14, using: &dice)).map { _ in ["", "a", "b", "c", "}", "x \(Int.random(in: 0...9, using: &dice))"].randomElement(using: &dice)! }
    }

    static func edited(_ text: [String], _ dice: inout Dice, sign: String = "n") -> [String] {
        var text = text
        for number in 0..<Int.random(in: 0...3, using: &dice) {
            let at = Int.random(in: 0...text.count, using: &dice), count = min(Int.random(in: 0...2, using: &dice), text.count - at)
            text.replaceSubrange(at..<at + count, with: (0..<Int.random(in: 0...2, using: &dice)).map { "\(sign)\(number)\($0)" })
        }
        return text.isEmpty ? [""] : text
    }
}

@Suite struct TextChangesTests {
    /// Two changes of the same text lead to the same end, whoever goes first.
    @Test func bothWaysLeadToTheSameText() {
        var dice = Dice(5)
        for _ in 0..<30_000 {
            let text = String((0..<Int.random(in: 0...12, using: &dice)).map { _ in "abcdef".randomElement(using: &dice)! })
            let a = Self.changes(in: text, "XYZ", &dice), b = Self.changes(in: text, "123", &dice)
            let one = NSMutableString(string: text), two = NSMutableString(string: text)
            a.apply(to: one)
            b.after(a, isFirst: false).apply(to: one)
            b.apply(to: two)
            a.after(b, isFirst: true).apply(to: two)
            #expect(one == two, "\(text) \(a) \(b)")
            // What was put in is there in any case.
            for change in a.all + b.all { #expect(change.text.isEmpty || one.contains(change.text)) }
        }
    }

    @Test func invertingTakesItBack() {
        var dice = Dice(9)
        for _ in 0..<5000 {
            let text = String((0..<Int.random(in: 0...12, using: &dice)).map { _ in "abcdef".randomElement(using: &dice)! })
            let changes = Self.changes(in: text, "XYZ", &dice), now = NSMutableString(string: text)
            let back = changes.inverted(in: text as NSString)
            changes.apply(to: now)
            back.apply(to: now)
            #expect(now as String == text)
        }
    }

    @Test func theCursorStaysWithItsLetters() {
        let changes = TextChanges([TextChange(range: NSRange(location: 2, length: 0), text: "abc"), TextChange(range: NSRange(location: 10, length: 4), text: "x")])
        #expect(changes.moved(1) == 1)
        #expect(changes.moved(5) == 8)
        #expect(changes.moved(12) == 14)
        #expect(changes.moved(14) == 14)
        #expect(changes.moved(NSRange(location: 2, length: 0)).location == 2)
        #expect(changes.moved(NSRange(location: 0, length: 2)) == NSRange(location: 0, length: 2))
        #expect(changes.moved(NSRange(location: 2, length: 3)) == NSRange(location: 5, length: 3))
    }

    @Test func linesPutInAtTheCursorGoAboveIt() {
        let text = "one\ntwo" as NSString
        let above = TextChanges([LineChange(line: 2, count: 0, lines: ["new"])], in: text, LineStarts(text))
        #expect(above.moved(NSRange(location: 4, length: 0)).location == 8)
        let below = TextChanges([LineChange(line: 3, count: 0, lines: ["new"])], in: text, LineStarts(text))
        #expect(below.moved(NSRange(location: 7, length: 0)).location == 7)
    }

    @Test func onlyWhatDiffersInALineIsTouched() {
        let text = "let a = 1\nlet b = \"👨‍👩‍👧\"" as NSString
        let changes = TextChanges([LineChange(line: 1, count: 2, lines: ["let a = 12", "let b = \"👨‍👩‍👦\""])], in: text, LineStarts(text))
        #expect(changes.all.map(\.text) == ["2", "👨‍👩‍👦"])
        #expect(changes.all[0].range == NSRange(location: 9, length: 0))
    }

    private static func changes(in text: String, _ letters: String, _ dice: inout Dice) -> TextChanges {
        var all: [TextChange] = [], at = 0
        let length = (text as NSString).length
        while at <= length, all.count < 3, Int.random(in: 0...3, using: &dice) > 0 {
            let start = Int.random(in: at...length, using: &dice), end = Int.random(in: start...length, using: &dice)
            all.append(TextChange(range: NSRange(location: start, length: end - start), text: String(letters.prefix(Int.random(in: 0...3, using: &dice)))))
            at = end + Int.random(in: 0...1, using: &dice)
        }
        return TextChanges(all)
    }
}

@Suite struct EditHistoryTests {
    /// Typing, taking out, and changes from outside in any order. Taking everything back leaves
    /// what was there at first and what the others did, letter by letter. Every letter is there
    /// only once, so that none can be mistaken for another one.
    @Test(arguments: 0..<4) func undoTakesOnlyWhatThePersonDid(seed: Int) {
        var dice = Dice(31 + seed)
        for _ in 0..<1500 {
            let first = (0..<Int.random(in: 0...12, using: &dice)).map { unichar(0x4E00 + $0) }
            let text = NSMutableString(string: String(utf16CodeUnits: first, count: first.count))
            var history = EditHistory(), next = (person: 0xAC00, others: 0x3400)
            var expected = Set(first)
            for _ in 0..<Int.random(in: 1...9, using: &dice) {
                let isPerson = Int.random(in: 0...2, using: &dice) > 0
                let start = Int.random(in: 0...text.length, using: &dice)
                let end = min(text.length, start + Int.random(in: 0...3, using: &dice))
                let range = NSRange(location: start, length: end - start), old = text.substring(with: range)
                let letters = (0..<Int.random(in: 0...2, using: &dice)).map { _ -> unichar in
                    if isPerson { next.person += 1; return unichar(next.person) }
                    next.others += 1
                    return unichar(next.others)
                }
                let written = String(utf16CodeUnits: letters, count: letters.count)
                let change = TextChanges([TextChange(range: range, text: written)])
                change.apply(to: text)
                if isPerson {
                    history.add(range, old: old, new: written, selection: range, kind: [.typing, .deleting, .other].randomElement(using: &dice)!, now: 1)
                } else {
                    history.outside(change)
                    expected.subtract(old.utf16)
                    expected.formUnion(letters)
                }
                // Now and then a step back or forth in between.
                if Int.random(in: 0...3, using: &dice) == 0 { Self.step(&history, text, isUndo: true) }
                if Int.random(in: 0...5, using: &dice) == 0 { Self.step(&history, text, isUndo: false) }
            }
            let before = text as String
            var steps = 0
            while Self.step(&history, text, isUndo: true) { steps += 1 }
            #expect(Set((text as String).utf16) == expected)
            #expect((text as String).utf16.filter(first.contains) == first.filter { expected.contains($0) })
            for _ in 0..<steps { Self.step(&history, text, isUndo: false) }
            #expect(text as String == before)
        }
    }

    @discardableResult
    private static func step(_ history: inout EditHistory, _ text: NSMutableString, isUndo: Bool) -> Bool {
        guard let entry = isUndo ? history.takeUndo() : history.takeRedo() else { return false }
        let forth = entry.back.inverted(in: text)
        entry.back.apply(to: text)
        history.took(forth, selection: entry.selection, wasUndo: isUndo)
        return true
    }

    @Test func lettersOfAWordAreOneStep() {
        var history = EditHistory()
        for (index, letter) in "word".enumerated() {
            history.add(NSRange(location: index, length: 0), old: "", new: String(letter), selection: NSRange(location: index, length: 0), kind: .typing, now: 1)
        }
        #expect(history.undo.count == 1)
        #expect(history.undo[0].back.all == [TextChange(range: NSRange(location: 0, length: 4), text: "")])
        history.add(NSRange(location: 4, length: 0), old: "", new: "\n", selection: NSRange(location: 4, length: 0), kind: .typing, now: 1)
        #expect(history.undo.count == 2)
        for (at, letter) in [(4, "\n"), (3, "d"), (2, "r")] {
            history.add(NSRange(location: at, length: 1), old: letter, new: "", selection: NSRange(location: at + 1, length: 0), kind: .deleting, now: 1.5)
        }
        // A line break that was taken out goes together with the letters before it.
        #expect(history.undo.count == 3)
        #expect(history.undo.last?.back.all == [TextChange(range: NSRange(location: 2, length: 0), text: "rd\n")])
    }

    @Test func aComposedWordIsOneStep() {
        var history = EditHistory()
        // k, か, かn, かん, 漢
        for (old, new) in [("", "k"), ("k", "か"), ("か", "かn"), ("かn", "かん"), ("かん", "漢")] {
            history.add(NSRange(location: 3, length: (old as NSString).length), old: old, new: new, selection: NSRange(location: 3, length: 0), kind: .composing)
        }
        #expect(history.undo.count == 1)
        #expect(history.undo[0].back.all == [TextChange(range: NSRange(location: 3, length: 1), text: "")])
        // One that was given up leaves nothing, and is not mixed with the word before it.
        history.pauseHere()
        for (old, new) in [("", "k"), ("k", "")] {
            history.add(NSRange(location: 4, length: (old as NSString).length), old: old, new: new, selection: NSRange(location: 4, length: 0), kind: .composing)
        }
        #expect(history.undo.count == 1)
    }
}
