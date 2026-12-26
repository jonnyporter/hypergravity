#if canImport(GhosttyVt)
import SwiftUI

#if os(macOS)
import AppKit

struct VTInput: NSViewRepresentable {
    let display: VTDisplay
    let focus: Int
    let editable: Bool

    func makeNSView(context: Context) -> VTText {
        let view = VTText()
        view.drawsBackground = false
        view.insertionPointColor = .clear
        view.textColor = .clear
        view.isAutomaticQuoteSubstitutionEnabled = false
        view.isAutomaticDashSubstitutionEnabled = false
        view.isAutomaticTextReplacementEnabled = false
        view.isRichText = false
        view.registerForDraggedTypes([.fileURL])
        return view
    }

    func updateNSView(_ view: VTText, context: Context) {
        view.display = display
        if editable && view.focus != focus {
            view.focus = focus
            DispatchQueue.main.async { [weak view] in view?.window?.makeFirstResponder(view) }
        }
    }
}

final class VTText: NSTextView {
    weak var display: VTDisplay?
    var focus: Int?
    private var start = CGPoint.zero
    private var scrolling: CGFloat = 0
    private var tracking: NSTrackingArea?
    private let special: [UInt16: String] = [
        36:"enter", 76:"enter", 48:"tab", 51:"backspace", 53:"escape", 114:"insert", 115:"home",
        116:"pageUp", 117:"delete", 119:"end", 121:"pageDown", 123:"left", 124:"right", 125:"down", 126:"up",
        122:"f1", 120:"f2", 99:"f3", 118:"f4", 96:"f5", 97:"f6", 98:"f7", 100:"f8", 101:"f9", 109:"f10",
        103:"f11", 111:"f12", 105:"f13", 107:"f14", 113:"f15", 106:"f16", 64:"f17", 79:"f18", 80:"f19", 90:"f20"
    ]

    private func mods(_ event: NSEvent) -> UInt16 {
        let f = event.modifierFlags
        return (f.contains(.shift) ? 1 : 0) | (f.contains(.control) ? 2 : 0) | (f.contains(.option) ? 4 : 0)
    }

    override func keyDown(with event: NSEvent) {
        guard display?.editable == true else { return }
        if !hasMarkedText(), let name = special[event.keyCode] {
            display?.key("", special: name, mods: mods(event), repeated: event.isARepeat)
        } else if !hasMarkedText() && (event.modifierFlags.contains(.control) ||
                    (event.modifierFlags.contains(.option) && !(event.characters ?? "").isEmpty)) {
            display?.key(event.charactersIgnoringModifiers ?? "", mods: mods(event), repeated: event.isARepeat)
        } else {
            interpretKeyEvents([event])
        }
    }

    override func keyUp(with event: NSEvent) {
        guard !hasMarkedText(), !event.modifierFlags.contains(.command) else { return }
        let name = special[event.keyCode]
        display?.key(name == nil ? event.charactersIgnoringModifiers ?? "" : "",
                     special: name ?? "", mods: mods(event), release: true)
    }

    override func insertText(_ value: Any, replacementRange: NSRange) {
        let text = (value as? NSAttributedString)?.string ?? value as? String ?? ""
        unmarkText()
        string = ""
        display?.marked = ""
        if !text.isEmpty { display?.key(text) }
    }

    override func setMarkedText(_ value: Any, selectedRange: NSRange, replacementRange: NSRange) {
        super.setMarkedText(value, selectedRange: selectedRange, replacementRange: replacementRange)
        display?.marked = string
    }

    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        guard window?.firstResponder === self, event.modifierFlags.contains(.command), let display else { return false }
        switch event.charactersIgnoringModifiers?.lowercased() {
        case "c": copy(nil)
        case "v": paste(nil)
        case "k": display.clear()
        case "f": display.finding = true
        case "+", "=": display.font = min(32, display.font + 1)
        case "-": display.font = max(8, display.font - 1)
        default: return false
        }
        return true
    }

    override func copy(_ sender: Any?) {
        guard let text = display?.selection else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }

    override func paste(_ sender: Any?) {
        if let text = NSPasteboard.general.string(forType: .string) { display?.paste(text) }
    }

    override func validateUserInterfaceItem(_ item: NSValidatedUserInterfaceItem) -> Bool {
        if item.action == #selector(copy(_:)) { return display?.selection != nil }
        if item.action == #selector(paste(_:)) { return display?.editable == true }
        return super.validateUserInterfaceItem(item)
    }

    override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation {
        display?.editable == true ? .copy : []
    }

    override func performDragOperation(_ sender: NSDraggingInfo) -> Bool {
        guard let paths = sender.draggingPasteboard.readObjects(forClasses: [NSURL.self],
            options: [.urlReadingFileURLsOnly: true]) as? [URL], !paths.isEmpty else { return false }
        display?.paste(paths.map { "'" + $0.path.replacingOccurrences(of: "'", with: "'\\''") + "'" }.joined(separator: " "))
        return true
    }

    private func position(_ event: NSEvent) -> CGPoint { convert(event.locationInWindow, from: nil) }
    private func reports(_ event: NSEvent) -> Bool {
        display?.mouse == true && display?.editable == true && !event.modifierFlags.contains(.shift)
    }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let tracking { removeTrackingArea(tracking) }
        let next = NSTrackingArea(rect: .zero, options: [.inVisibleRect, .mouseMoved, .activeInKeyWindow], owner: self)
        addTrackingArea(next)
        tracking = next
    }

    override func mouseDown(with event: NSEvent) {
        window?.makeFirstResponder(self)
        start = position(event)
        if event.modifierFlags.contains(.command) { display?.open(start) }
        else if reports(event) { display?.point(start, button: 1, mods: mods(event)) }
        else if event.clickCount > 1 { display?.select(start, start, clicks: event.clickCount) }
        else { display?.clearSelection() }
    }

    override func mouseDragged(with event: NSEvent) {
        if reports(event) { display?.point(position(event), button: 1, motion: true, mods: mods(event)) }
        else { display?.select(start, position(event), block: event.modifierFlags.contains(.option)) }
    }

    override func mouseUp(with event: NSEvent) {
        if reports(event) { display?.point(position(event), button: 1, up: true, mods: mods(event)) }
    }

    override func mouseMoved(with event: NSEvent) {
        if reports(event) { display?.point(position(event), button: 0, motion: true, mods: mods(event)) }
    }

    override func rightMouseDown(with event: NSEvent) {
        if reports(event) { display?.point(position(event), button: 2, mods: mods(event)) }
        else { super.rightMouseDown(with: event) }
    }

    override func rightMouseUp(with event: NSEvent) {
        if reports(event) { display?.point(position(event), button: 2, up: true, mods: mods(event)) }
    }

    override func scrollWheel(with event: NSEvent) {
        scrolling -= event.scrollingDeltaY / (event.hasPreciseScrollingDeltas ? display?.cell.height ?? 18 : 1)
        let amount = Int(scrolling)
        scrolling -= CGFloat(amount)
        guard amount != 0 else { return }
        if reports(event) {
            for _ in 0..<min(abs(amount), 16) { display?.point(position(event), button: amount < 0 ? 4 : 5) }
        } else { display?.scroll(amount) }
    }
}
#elseif os(iOS)
import UIKit

struct VTInput: UIViewRepresentable {
    let display: VTDisplay
    let focus: Int
    let editable: Bool

    func makeUIView(context: Context) -> VTMobile { VTMobile() }
    func updateUIView(_ view: VTMobile, context: Context) {
        view.display = display
        if editable && focus != view.focus {
            view.focus = focus
            DispatchQueue.main.async { [weak view] in view?.becomeFirstResponder() }
        } else if !editable { view.resignFirstResponder() }
    }
}

final class VTMobile: UIView, UIKeyInput {
    weak var display: VTDisplay?
    var focus: Int?
    private var font: CGFloat = 13
    private var origin = CGPoint.zero
    override var canBecomeFirstResponder: Bool { true }
    var hasText: Bool { true }
    var autocorrectionType: UITextAutocorrectionType = .no
    var autocapitalizationType: UITextAutocapitalizationType = .none
    var smartQuotesType: UITextSmartQuotesType = .no
    var smartDashesType: UITextSmartDashesType = .no

    override init(frame: CGRect) {
        super.init(frame: frame)
        addGestureRecognizer(UITapGestureRecognizer(target: self, action: #selector(tap)))
        addGestureRecognizer(UIPinchGestureRecognizer(target: self, action: #selector(zoom)))
        addGestureRecognizer(UIPanGestureRecognizer(target: self, action: #selector(pan)))
        addGestureRecognizer(UILongPressGestureRecognizer(target: self, action: #selector(hold)))
        addInteraction(UIEditMenuInteraction(delegate: self))
    }

    required init?(coder: NSCoder) { nil }

    func insertText(_ text: String) {
        if text == "\n" { display?.key("", special: "enter") }
        else if text.count > 1 { display?.paste(text) }
        else { display?.key(text) }
    }

    func deleteBackward() { display?.key("", special: "backspace") }

    override func pressesBegan(_ presses: Set<UIPress>, with event: UIPressesEvent?) {
        let codes = [79:"right", 80:"left", 81:"down", 82:"up", 41:"escape", 43:"tab",
                     74:"home", 77:"end", 75:"pageUp", 78:"pageDown", 76:"delete"]
        guard let key = presses.first?.key, !key.modifierFlags.contains(.command) else {
            super.pressesBegan(presses, with: event)
            return
        }
        let flags = key.modifierFlags
        let mods: UInt16 = (flags.contains(.shift) ? 1 : 0) | (flags.contains(.control) ? 2 : 0) | (flags.contains(.alternate) ? 4 : 0)
        let code = key.keyCode.rawValue
        if let name = codes[code] { display?.key("", special: name, mods: mods) }
        else if (58...69).contains(code) { display?.key("", special: "f\(code - 57)", mods: mods) }
        else if mods & 6 != 0 { display?.key(key.charactersIgnoringModifiers, mods: mods) }
        else { super.pressesBegan(presses, with: event) }
    }

    @objc private func tap() { if display?.editable == true { becomeFirstResponder() } }
    @objc private func zoom(_ g: UIPinchGestureRecognizer) {
        if g.state == .began { font = display?.font ?? 13 }
        display?.font = min(32, max(8, (font * g.scale).rounded()))
    }
    @objc private func pan(_ g: UIPanGestureRecognizer) {
        let n = Int(g.translation(in: self).y / (display?.cell.height ?? 18))
        if n != 0 { display?.scroll(-n); g.setTranslation(.zero, in: self) }
    }
    @objc private func hold(_ g: UILongPressGestureRecognizer) {
        let p = g.location(in: self)
        if g.state == .began { origin = p; display?.select(p, p, clicks: 2) }
        if g.state == .changed { display?.select(origin, p) }
        if g.state == .ended {
            becomeFirstResponder()
            let menu = interactions.compactMap { $0 as? UIEditMenuInteraction }.first
            menu?.presentEditMenu(with: UIEditMenuConfiguration(identifier: nil, sourcePoint: p))
        }
    }
    override func copy(_ sender: Any?) { if let text = display?.selection { UIPasteboard.general.string = text } }
    override func paste(_ sender: Any?) { if let text = UIPasteboard.general.string { display?.paste(text) } }
    override func canPerformAction(_ action: Selector, withSender sender: Any?) -> Bool {
        if action == #selector(copy(_:)) { return display?.selection != nil }
        return action == #selector(paste(_:)) && display?.editable == true
    }
}
extension VTMobile: UIEditMenuInteractionDelegate {}
#endif
#endif
