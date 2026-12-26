#if canImport(GhosttyVt)
import Foundation
import Testing
@testable import Shared

struct VTGridTests {
    @Test func screenAndHistory() throws {
        #expect(VTGrid(0, 10) == nil)
        let grid = try #require(VTGrid(40, 4))
        grid.feed(Data("\u{1b}[38;2;10;20;30;1;4:3mA\u{1b}[0m中e\u{301}👩🏽‍💻".utf8))
        let first = grid.snapshot()
        #expect(first.lines[0][0].ink == 0x0a141e)
        #expect(first.lines[0][0].flags & 0x701 == 0x301)
        #expect(first.lines[0][1].width == 2)
        #expect(first.text[0] == "A中e\u{301}👩🏽‍💻")
        #expect(grid.snapshot().dirty.isEmpty)
        grid.feed(Data("\u{1b}[?1049h\u{1b}[Heditor".utf8))
        #expect(grid.snapshot().text[0] == "editor")
        grid.feed(Data("\u{1b}[?1049l".utf8))
        #expect(grid.snapshot().text == first.text)
        grid.resize(50, 6)
        #expect(grid.snapshot().lines.count == 6)
    }

    @Test func inputModesAndPaste() throws {
        let grid = try #require(VTGrid(80, 24))
        #expect(grid.key("", special: "up") == Data("\u{1b}[A".utf8))
        #expect(grid.key("c", mods: 2) == Data([3]))
        #expect(grid.key("", special: "f1") == Data("\u{1b}OP".utf8))
        #expect(grid.paste("ls\npwd") == nil)
        #expect(grid.paste("ls\npwd", confirmed: true) == Data("ls\rpwd".utf8))
        grid.feed(Data("\u{1b}[?2004h\u{1b}[?1h\u{1b}[?1000h\u{1b}[?1006h".utf8))
        #expect(grid.key("", special: "up") == Data("\u{1b}OA".utf8))
        #expect(grid.pointer(x: 1, y: 2, button: 1) == Data("\u{1b}[<0;2;3M".utf8))
        #expect(grid.paste("a\nb") == Data("\u{1b}[200~a\nb\u{1b}[201~".utf8))
        grid.feed(Data("\u{1b}[>1u".utf8))
        #expect(grid.key("c", mods: 2) == Data("\u{1b}[99;5u".utf8))
    }

    @Test func selectionSearchAndTargets() throws {
        let grid = try #require(VTGrid(50, 4))
        grid.feed(Data("alpha beta\r\nalpha gamma\r\n\u{1b}]8;;https://example.org\u{7}other\u{1b}]8;;\u{7}".utf8))
        #expect(grid.select(7, 0, to: 7, 0, clicks: 2) == "beta")
        #expect(grid.select(0, 0, to: 4, 1, block: true) == "alpha\nalpha")
        #expect(grid.find("alpha") == 2)
        #expect(grid.uri(0, 2) == "https://example.org")
        #expect(VTLink.target("src/app.py:12") == .file("src/app.py", 12))
        #expect(VTLink.target("https://example.org/test") != nil)
        for bad in ["../key:1", "/etc/config:5", "https://example.com@other.org", "javascript:alert(1)", "https://ex\u{202e}ample.org"] {
            #expect(VTLink.target(bad) == nil)
        }
    }
}
#endif
