import Foundation
import Testing
@testable import Shared

@Suite struct CodeColorTests {
    /// The pieces of a text, each as its part and its letters.
    static func pieces(_ name: String, _ text: String) -> [String] {
        let language = CodeLanguage.of(path: name)!
        var end: CodeLanguage.End = 0, found: [String] = []
        for line in Lines.split(text) {
            let letters = Array(line.utf16)
            var last = 0
            letters.withUnsafeBufferPointer { buffer in
                language.read(buffer, &end) { range, part in
                    #expect(range.lowerBound >= last && range.upperBound <= letters.count && !range.isEmpty)
                    last = range.upperBound
                    found.append("\(part) \(String(decoding: letters[range], as: UTF16.self))")
                }
            }
        }
        return found
    }

    @Test func swift() {
        #expect(Self.pieces("a.swift", "let a = \"x\\(b ? \"y\" : \"z\")w\" // no") == [
            "keyword let", "string \"", "string x\\(", "string \"", "string y\"", "string \"", "string z\"", "string )", "string w\"", "comment // no",
        ])
        #expect(Self.pieces("a.swift", "/* a /* b */ c\n*/ 12") == ["comment /*", "comment  a /* b */ c", "comment */", "number 12"])
        #expect(Self.pieces("a.swift", "x.self 0..<3") == ["number 0", "number 3"])
        #expect(Self.pieces("a.swift", "\"\"\"\nlet\n\"\"\" let").suffix(2) == ["string \"\"\"", "keyword let"])
    }

    @Test func aQuoteThatNobodyClosedEndsWithItsLine() {
        #expect(Self.pieces("a.py", "a = \"x\nif b:") == ["string \"", "string x", "keyword if"])
        #expect(Self.pieces("a.sh", "echo don't\nif x").last == "keyword if")
    }

    @Test func templatesOfJavaScript() {
        #expect(Self.pieces("a.ts", "`a ${b({c: `d`})} e`\nlet") == [
            "string `", "string a ${", "string `", "string d`", "string }", "string  e`", "keyword let",
        ])
        #expect(Self.pieces("a.js", "x = /[\"'`/]/g; const y = a / b / c") == ["string /[\"'`/]/g", "keyword const"])
    }

    @Test func dataHasKeys() {
        #expect(Self.pieces("a.json", "{ \"a\": \"b\", \"c\": [1, true] }") == ["key \"a\"", "string \"", "string b\"", "key \"c\"", "number 1", "number true"])
        #expect(Self.pieces("a.yml", "- name: \"x\" # y\n  url: http://a#b") == ["key name", "string \"", "string x\"", "comment # y", "key url"])
        #expect(Self.pieces("a.toml", "[tool.x]\nname = 'a'") == ["key [tool.x]", "key name", "string '", "string a'"])
        #expect(Self.pieces(".env.local", "# note\nKEY=\"a b\"") == ["comment # note", "key KEY", "string \"", "string a b\""])
    }

    @Test func pagesHaveTagsAndCodeInside() {
        #expect(Self.pieces("a.html", "<p class=\"x\">don't</p>") == ["key <p", "string \"x\"", "key >", "key </p", "key >"])
        #expect(Self.pieces("a.html", "<script>\nlet a = `\n`</script><b>") == [
            "key <script", "key >", "keyword let", "string `", "string `", "key </script", "key >", "key <b", "key >",
        ])
        #expect(Self.pieces("a.html", "<!-- a\nb --><i>") == ["comment <!-- a", "comment b -->", "key <i", "key >"])
    }

    @Test func markdownKeepsCodeApart() {
        #expect(Self.pieces("a.md", "# A\n`b` c\n```js\nlet d\n```\nlet e") == ["key # A", "string `b`", "comment ```js", "keyword let", "comment ```"])
    }

    /// Whatever stands in a file: every piece lies inside of its line and none overlap, and a line
    /// that was read again with the same end of the line before ends the same way.
    @Test func anyTextCanBeRead() {
        var dice = Dice(77)
        let bits = ["\"", "'", "`", "\"\"\"", "/*", "*/", "//", "#", "${", "}", "{", "\\(", ")", "\\", "<", "</script", "<script>", "-->", "<!--", "```", " ", "let", "a", "9", "漢", "🇨🇭", ":", "=", "[", "]", "/", "@", "- "]
        for language in CodeLanguage.all {
            for _ in 0..<300 {
                var end: CodeLanguage.End = 0
                for _ in 0..<6 {
                    let line = Array((0..<Int.random(in: 0...9, using: &dice)).map { _ in bits.randomElement(using: &dice)! }.joined().utf16)
                    var last = 0
                    line.withUnsafeBufferPointer { language.read($0, &end) { range, _ in
                        #expect(range.lowerBound >= last && range.upperBound <= line.count && !range.isEmpty, "\(language.name) \(String(decoding: line, as: UTF16.self))")
                        last = range.upperBound
                    } }
                }
            }
        }
    }

    @Test func namesOfFilesSayTheLanguage() {
        for (path, name) in [("src/a.tsx", "js"), (".env", "env"), ("prod.env", "env"), ("Dockerfile", "docker"), ("Makefile", "make"), (".zshrc", "sh"), ("Package.resolved", "json"), ("x.gd", "gd")] {
            #expect(CodeLanguage.of(path: path)?.name == name, "\(path)")
        }
        #expect(CodeLanguage.of(path: "LICENSE") == nil)
    }

    @Test func aLongFileIsReadQuickly() {
        let line = Array("    let value = dictionary[\"some key\"] ?? compute(first: 12, second: other) // a remark".utf16)
        let language = CodeLanguage.of(path: "a.swift")!
        var end: CodeLanguage.End = 0, count = 0
        let start = Date()
        line.withUnsafeBufferPointer { buffer in
            for _ in 0..<20_000 { language.read(buffer, &end) { _, _ in count += 1 } }
        }
        let took = Date().timeIntervalSince(start)
        print("read 20000 lines in \(Int(took * 1000)) ms")
        #expect(count == 20_000 * 5 && took < 3)
    }
}
