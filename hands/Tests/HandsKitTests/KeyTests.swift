import Carbon.HIToolbox
import Testing
@testable import HandsKit

@MainActor @Suite struct KeyTests {
    init() { Layout.current = .read() }

    @Test func readsKeys() throws {
        let save = try Key(name: "cmd+shift+s")
        #expect(save.flags == [.maskCommand, .maskShift])
        #expect(save.letter == "s")
        #expect(save.hasCommand)
        let enter = try Key(name: "Return")
        #expect(enter.code == CGKeyCode(kVK_Return))
        #expect(enter.letter == nil)
        #expect(try Key.list("down  down return").map(\.code) == [kVK_DownArrow, kVK_DownArrow, kVK_Return].map(CGKeyCode.init))
    }

    @Test func thePlusKeyIsAKey() throws {
        #expect(try Key(name: "cmd++").letter == "+")
        #expect(try Key(name: "+").letter == "+")
    }

    @Test func functionKeysAreInNoOrder() throws {
        for number in 1...12 { #expect(try Key(name: "f\(number)").isFunction) }
        #expect(try !Key(name: "f").isFunction)
        #expect(try !Key(name: "forwarddelete").isFunction)
        #expect(try !Key(name: "return").isFunction)
    }

    @Test(arguments: ["", "cmd+", "hyper+s", "nothing", "cmd+nothing"]) func refuses(_ name: String) {
        #expect(throws: Trouble.self) { try Key.list(name) }
    }

    @Test func knowsTheKeyboardInUse() {
        #expect(Layout.current.code(of: "a") != nil)
        #expect(Layout.current.code(of: "7") != nil)
        #expect(Layout.current.code(of: "a")?.needsShift == false)
    }

    private func layout(_ name: String) throws -> Layout {
        let wanted = [kTISPropertyInputSourceID as String: "com.apple.keylayout.\(name)"] as CFDictionary
        let list = TISCreateInputSourceList(wanted, true)?.takeRetainedValue() as? [AnyObject]
        var layout = Layout()
        layout.add(try #require(list?.first) as! TISInputSource)
        return layout
    }

    /// The place of a letter is another one on many keyboards. On a French one the key that is A here is Q.
    @Test func lettersAreWhereThisKeyboardHasThem() throws {
        #expect(try layout("French").code(of: "a")?.code == CGKeyCode(kVK_ANSI_Q))
        #expect(try layout("German").code(of: "z")?.code == CGKeyCode(kVK_ANSI_Y))
        #expect(try layout("Russian").code(of: "s") == nil)
    }

    @Test func aLetterThatTheKeyboardDoesNotHaveIsNoKey() {
        #expect(throws: Trouble.self) { try Key(name: "cmd+я") }
    }

    @Test func knowsWhatOnlyMoves() throws {
        for name in ["down", "tab", "shift+tab", "option+left", "pagedown", "end"] { #expect(try Key(name: name).isMove) }
        for name in ["d", "f5", "return", "cmd+down", "ctrl+a", "delete", "space", "escape"] { #expect(try !Key(name: name).isMove) }
    }
}
