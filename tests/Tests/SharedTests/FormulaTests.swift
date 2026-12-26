import Foundation
import Testing
@testable import Shared

@MainActor
struct FormulaTests {
    @Test func whatIsTooLongOrTooDeepIsNotGivenToTheLibrary() {
        #expect(MathSafety.canDraw(#"\frac{a}{b} + \sqrt{x^2}"#))
        #expect(!MathSafety.canDraw(String(repeating: "x", count: MathSafety.maxBytes + 1)))
        #expect(!MathSafety.canDraw(String(repeating: "{", count: 100)))
        #expect(!MathSafety.canDraw(String(repeating: "\\sqrt", count: 400) + "x"))
        #expect(!MathSafety.canDraw(String(repeating: "\\left(", count: 40)))
        #expect(!MathSafety.fits(CGSize(width: 1_000_000, height: 20)))
    }

    @Test func aGoodFormulaIsDrawnAndABrokenOneIsNot() {
        #expect(MathPicture.of(#"E = mc^2"#, isDisplay: true, fontSize: 15) != nil)
        #expect(MathPicture.of(#"P(n) = a + b \cdot n^2"#, isDisplay: false, fontSize: 15) != nil)
        for broken in [#"\frac{"#, #"\notacommand{x}"#, "}", #"\begin{matrix} 1"#, #"\left("#, #"\kern{9999999pt}x"#] {
            #expect(MathPicture.of(broken, isDisplay: true, fontSize: 15) == nil, "\(broken)")
        }
    }

    /// A crash here ends the whole run, which is the point.
    @Test func nonsenseNeverTakesTheAppDown() {
        let pieces = [
            "x", "1", " ", "{", "}", "^", "_", "&", "\\\\", "\\", "[", "]", "(", ")", "|", ".", "'", "%", "#", "$", "~", "é", "😀",
            "\\frac", "\\sqrt", "\\left", "\\right", "\\middle", "\\begin{matrix}", "\\end{matrix}", "\\begin{cases}", "\\end{cases}",
            "\\begin{aligned}", "\\end{aligned}", "\\begin{array}{cc}", "\\end{array}", "\\over", "\\atop", "\\choose", "\\color{red}",
            "\\textcolor", "\\colorbox", "\\text", "\\mathbb", "\\substack", "\\operatorname", "\\limits", "\\nolimits", "\\hat",
            "\\overline", "\\underbrace", "\\sum", "\\int", "\\kern", "\\raisebox", "\\boxed", "\\not", "\\displaystyle", "\\Huge",
            "\\mathrm", "\\quad", "\\,", "\\!", "\\ce", "\\tag", "\\phantom", "\\rule", "\\hspace", "99999pt", "-", "=",
        ]
        var seed: UInt64 = 42
        func next(_ below: Int) -> Int {
            seed = seed &* 6_364_136_223_846_793_005 &+ 1
            return Int((seed >> 33) % UInt64(below))
        }
        for round in 0..<4_000 {
            let latex = (0..<(1 + next(14))).map { _ in pieces[next(pieces.count)] }.joined()
            _ = MathPicture.of(latex, isDisplay: round % 2 == 0, fontSize: 15)
        }
        // The deepest that is let through.
        _ = MathPicture.of(String(repeating: "\\sqrt", count: MathSafety.maxParts) + "x", isDisplay: true, fontSize: 15)
        _ = MathPicture.of(String(repeating: "x^", count: MathSafety.maxParts) + "x", isDisplay: true, fontSize: 15)
    }
}
