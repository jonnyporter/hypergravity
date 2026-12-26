import Carbon.HIToolbox
import CoreGraphics
import os

/// One press of a key, such as `cmd+shift+s` or `return`.
struct Key: Equatable {
    var code: CGKeyCode
    var flags: CGEventFlags = []
    /// The letter, for finding the command in the menus that has this key.
    var letter: String?
    /// Shift is there only because this keyboard needs it for the letter, as for the plus.
    var isShiftOfKeyboard = false

    var hasCommand: Bool { flags.contains(.maskCommand) }
    /// Goes somewhere else, and decides nothing.
    var isMove: Bool { letter == nil && !hasCommand && !flags.contains(.maskControl) && Self.moves.contains(Int(code)) }
    var isDelete: Bool { letter == nil && !hasCommand && !flags.contains(.maskControl) && [kVK_Delete, kVK_ForwardDelete].contains(Int(code)) }

    private static let moves: Set = [kVK_Tab, kVK_UpArrow, kVK_DownArrow, kVK_LeftArrow, kVK_RightArrow, kVK_Home, kVK_End, kVK_PageUp, kVK_PageDown]

    /// How menus write a key that has no letter.
    var signs: [String] { Self.signs[Int(code)] ?? [] }

    private static let signs: [Int: [String]] = [
        kVK_Return: ["\r"], kVK_ANSI_KeypadEnter: ["\u{3}", "\r"], kVK_Tab: ["\t"], kVK_Space: [" "], kVK_Escape: ["\u{1b}"],
        kVK_Delete: ["\u{8}", "\u{7f}"], kVK_ForwardDelete: ["\u{7f}", "\u{f728}"], kVK_UpArrow: ["\u{f700}"], kVK_DownArrow: ["\u{f701}"],
        kVK_LeftArrow: ["\u{f702}"], kVK_RightArrow: ["\u{f703}"], kVK_Home: ["\u{f729}"], kVK_End: ["\u{f72b}"],
        kVK_PageUp: ["\u{f72c}"], kVK_PageDown: ["\u{f72d}"], kVK_F1: ["\u{f704}"], kVK_F2: ["\u{f705}"], kVK_F3: ["\u{f706}"],
        kVK_F4: ["\u{f707}"], kVK_F5: ["\u{f708}"], kVK_F6: ["\u{f709}"], kVK_F7: ["\u{f70a}"], kVK_F8: ["\u{f70b}"],
        kVK_F9: ["\u{f70c}"], kVK_F10: ["\u{f70d}"], kVK_F11: ["\u{f70e}"], kVK_F12: ["\u{f70f}"],
    ]
    /// F1 to F12. Their numbers are in no order.
    var isFunction: Bool { letter == nil && Self.functions.contains(Int(code)) }

    private static let functions = Set(named.filter { $0.key.first == "f" && $0.key.count < 4 }.values)

    /// Several presses, with a space between them.
    static func list(_ text: String) throws -> [Key] {
        let words = text.split(separator: " ").map(String.init)
        guard !words.isEmpty, words.count <= 50 else { throw Trouble(.unclear, "Say which keys, for example: cmd+s, or: down down return.") }
        return try words.map(Key.init(name:))
    }

    init(code: CGKeyCode, flags: CGEventFlags = [], letter: String? = nil) {
        self.code = code
        self.flags = flags
        self.letter = letter
    }

    init(name: String) throws {
        var parts = name.lowercased().split(separator: "+", omittingEmptySubsequences: false).map(String.init)
        // The plus key itself.
        if name == "+" || name.hasSuffix("++") { parts = parts.dropLast(2) + ["+"] }
        guard let last = parts.popLast(), !last.isEmpty else { throw Trouble(.unclear, "There is no key \(name).") }
        var flags: CGEventFlags = []
        for part in parts {
            guard let flag = Self.modifiers[part] else { throw Trouble(.unclear, "There is no key \(part).") }
            flags.insert(flag)
        }
        if let code = Self.named[last] {
            self.init(code: CGKeyCode(code), flags: flags)
        } else if last.count == 1 {
            // Without a place for it any other key would be pressed, and with Command that can be the one that quits.
            guard let place = Layout.current.code(of: last) else { throw Trouble(.unclear, "This keyboard has no key \(last).") }
            let isShiftOfKeyboard = place.needsShift && !flags.contains(.maskShift)
            if place.needsShift { flags.insert(.maskShift) }
            self.init(code: place.code, flags: flags, letter: last)
            self.isShiftOfKeyboard = isShiftOfKeyboard
        } else {
            throw Trouble(.unclear, "There is no key \(last).")
        }
    }

    private static let modifiers: [String: CGEventFlags] = [
        "cmd": .maskCommand, "command": .maskCommand, "meta": .maskCommand, "shift": .maskShift, "alt": .maskAlternate,
        "option": .maskAlternate, "opt": .maskAlternate, "ctrl": .maskControl, "control": .maskControl,
    ]

    private static let named: [String: Int] = [
        "return": kVK_Return, "enter": kVK_Return, "tab": kVK_Tab, "space": kVK_Space, "escape": kVK_Escape, "esc": kVK_Escape,
        "delete": kVK_Delete, "backspace": kVK_Delete, "forwarddelete": kVK_ForwardDelete, "up": kVK_UpArrow, "down": kVK_DownArrow,
        "left": kVK_LeftArrow, "right": kVK_RightArrow, "home": kVK_Home, "end": kVK_End, "pageup": kVK_PageUp,
        "pagedown": kVK_PageDown, "f1": kVK_F1, "f2": kVK_F2, "f3": kVK_F3, "f4": kVK_F4, "f5": kVK_F5, "f6": kVK_F6,
        "f7": kVK_F7, "f8": kVK_F8, "f9": kVK_F9, "f10": kVK_F10, "f11": kVK_F11, "f12": kVK_F12,
    ]
}

/// Where the letters are on the keyboard that is in use. On a German one Z and Y have changed places.
struct Layout: Sendable {
    private var codes: [String: (code: CGKeyCode, needsShift: Bool)] = [:]

    func code(of letter: String) -> (code: CGKeyCode, needsShift: Bool)? { codes[letter] }

    /// macOS wants these questions on the main thread. It is asked when the program starts, and when the person takes
    /// another keyboard.
    static var current: Layout {
        get { shared.withLock { $0 } }
        set { shared.withLock { $0 = newValue } }
    }
    private static let shared = OSAllocatedUnfairLock(initialState: Layout())

    /// The keyboard in use. Where it has no Latin letters, macOS takes those for command keys from another one.
    @MainActor
    static func read() -> Layout {
        var layout = Layout()
        for source in [TISCopyCurrentKeyboardLayoutInputSource(), TISCopyCurrentASCIICapableKeyboardLayoutInputSource()] {
            if let source { layout.add(source.takeRetainedValue()) }
        }
        return layout
    }

    @MainActor
    mutating func add(_ source: TISInputSource) {
        guard let property = TISGetInputSourceProperty(source, kTISPropertyUnicodeKeyLayoutData) else { return }
        let data = Unmanaged<CFData>.fromOpaque(property).takeUnretainedValue() as Data
        data.withUnsafeBytes { bytes in
            guard let keys = bytes.bindMemory(to: UCKeyboardLayout.self).baseAddress else { return }
            for shift in [false, true] {
                for code in 0..<CGKeyCode(51) {
                    var dead: UInt32 = 0, length = 0, letters = [UniChar](repeating: 0, count: 4)
                    let state = shift ? UInt32(shiftKey >> 8) & 0xFF : 0
                    let result = UCKeyTranslate(
                        keys, code, UInt16(kUCKeyActionDisplay), state, UInt32(LMGetKbdType()),
                        OptionBits(kUCKeyTranslateNoDeadKeysBit), &dead, letters.count, &length, &letters
                    )
                    guard result == noErr, length > 0 else { continue }
                    let letter = String(utf16CodeUnits: letters, count: length).lowercased()
                    if codes[letter] == nil { codes[letter] = (code, shift) }
                }
            }
        }
    }
}
