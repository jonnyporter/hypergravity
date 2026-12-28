import AppKit
import SwiftUI

/// The text of a message. Return sends, Option or Shift with Return starts a new line, and
/// pictures can be pasted.
struct MessageField: NSViewRepresentable {
    @Binding var text: String
    @Binding var height: CGFloat
    var maxHeight: CGFloat = 220
    var style = TypeStyle.macBody
    let label: String
    var hintKey: ((Bool) -> Bool)? = nil
    var recall: ((Bool, Bool) -> Bool)? = nil
    var focusRequest = 0
    var onFocus: (Bool) -> Void = { _ in }
    let onSend: () -> Void
    let onPictures: ([Data]) -> Void
    let onFiles: ([URL]) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> NSScrollView {
        _ = HGFonts.register
        let view = MessageTextView(frame: .zero)
        view.delegate = context.coordinator
        view.isRichText = false
        view.importsGraphics = false
        view.allowsUndo = true
        view.drawsBackground = false
        view.isAutomaticQuoteSubstitutionEnabled = false
        view.isAutomaticDashSubstitutionEnabled = false
        view.isAutomaticTextReplacementEnabled = false
        view.textContainerInset = .zero
        view.textContainer?.lineFragmentPadding = 0
        view.textContainer?.widthTracksTextView = true
        view.isVerticallyResizable = true
        view.autoresizingMask = [.width]
        view.hintKey = { [weak coordinator = context.coordinator] tab in
            coordinator?.parent.hintKey?(tab) ?? false
        }
        view.recall = { [weak coordinator = context.coordinator] older, atStart in
            coordinator?.parent.recall?(older, atStart) ?? false
        }
        view.onFocus = { [weak coordinator = context.coordinator] isTyping in
            // AppKit may move the focus while SwiftUI is drawing.
            DispatchQueue.main.async { coordinator?.parent.onFocus(isTyping) }
        }
        view.onSend = { [weak coordinator = context.coordinator] in coordinator?.parent.onSend() }
        view.onPictures = { [weak coordinator = context.coordinator] in coordinator?.parent.onPictures($0) }
        view.onFiles = { [weak coordinator = context.coordinator] in coordinator?.parent.onFiles($0) }
        view.onLayout = { [weak coordinator = context.coordinator] in coordinator?.measure() }

        let scroll = NSScrollView()
        scroll.documentView = view
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.scrollerStyle = .overlay
        context.coordinator.view = view
        return scroll
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        let coordinator = context.coordinator
        coordinator.parent = self
        guard let view = coordinator.view else { return }
        let paragraph = NSMutableParagraphStyle()
        paragraph.lineSpacing = style.lineSpacing
        let font = NSFont(name: "Geist-Regular", size: style.size) ?? .systemFont(ofSize: style.size)
        view.font = font
        view.defaultParagraphStyle = paragraph
        view.typingAttributes = [.font: font, .foregroundColor: NSColor(HG.ink), .paragraphStyle: paragraph]
        view.textColor = NSColor(HG.ink)
        view.insertionPointColor = NSColor(HG.accent)
        view.selectedTextAttributes = [.backgroundColor: NSColor(HG.accentSoft)]
        view.setAccessibilityLabel(label)
        if view.string != text, !view.hasMarkedText() {
            view.string = text
            view.setSelectedRange(NSRange(location: (text as NSString).length, length: 0))
        }
        coordinator.measure()
        if coordinator.focusRequest != focusRequest {
            coordinator.focusRequest = focusRequest
            DispatchQueue.main.async { view.window?.makeFirstResponder(view) }
        }
    }

    @MainActor
    final class Coordinator: NSObject, NSTextViewDelegate {
        var parent: MessageField
        var focusRequest = -1
        fileprivate weak var view: MessageTextView?

        init(_ parent: MessageField) { self.parent = parent }

        func textDidChange(_ notification: Notification) {
            guard let view else { return }
            parent.text = view.string
            measure()
        }

        func measure() {
            guard let view, let manager = view.layoutManager, let container = view.textContainer else { return }
            manager.ensureLayout(for: container)
            let line = parent.style.size * 1.3
            let wanted = min(max(manager.usedRect(for: container).height, line), parent.maxHeight).rounded(.up)
            guard abs(wanted - parent.height) > 0.5 else { return }
            DispatchQueue.main.async { self.parent.height = wanted }
        }
    }
}

private final class MessageTextView: NSTextView {
    override var needsPanelToBecomeKey: Bool { true }
    var hintKey: ((Bool) -> Bool)?
    var recall: ((Bool, Bool) -> Bool)?
    var onFocus: (Bool) -> Void = { _ in }
    var onSend: () -> Void = {}
    var onPictures: ([Data]) -> Void = { _ in }
    var onFiles: ([URL]) -> Void = { _ in }
    var onLayout: () -> Void = {}

    override func becomeFirstResponder() -> Bool {
        let became = super.becomeFirstResponder()
        if became { onFocus(true) }
        return became
    }

    override func resignFirstResponder() -> Bool {
        let resigned = super.resignFirstResponder()
        if resigned { onFocus(false) }
        return resigned
    }

    // Drops belong to the whole message box, which knows what to do with files.
    override func updateDragTypeRegistration() { unregisterDraggedTypes() }

    override func keyDown(with event: NSEvent) {
        let tab = event.keyCode == 48 && event.modifierFlags.isDisjoint(with: [.command, .option, .shift, .control])
        if string.isEmpty, !hasMarkedText(), hintKey?(tab) == true { return }
        if (event.keyCode == 126 || event.keyCode == 125), !hasMarkedText(),
           event.modifierFlags.isDisjoint(with: [.shift, .option, .control, .command]),
           selectedRange().length == 0, recall?(event.keyCode == 126, selectedRange().location == 0) == true {
            return
        }
        let isReturn = event.keyCode == 36 || event.keyCode == 76
        // While an input method composes, Return belongs to it.
        guard isReturn, !hasMarkedText() else { return super.keyDown(with: event) }
        if event.modifierFlags.isDisjoint(with: [.shift, .option, .control, .command]) {
            onSend()
        } else {
            insertText("\n", replacementRange: selectedRange())
        }
    }

    override func setFrameSize(_ newSize: NSSize) {
        let isWider = newSize.width != frame.width
        super.setFrameSize(newSize)
        if isWider { onLayout() }
    }

    override func validateUserInterfaceItem(_ item: NSValidatedUserInterfaceItem) -> Bool {
        if item.action == #selector(paste(_:)), PastedPictures.areThere(.general) { return true }
        return super.validateUserInterfaceItem(item)
    }

    override func paste(_ sender: Any?) {
        let board = NSPasteboard.general
        let files = board.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL] ?? []
        if !files.isEmpty {
            onFiles(files)
        } else if board.string(forType: .string) == nil, let pictures = PastedPictures.read(board) {
            onPictures(pictures)
        } else {
            pasteAsPlainText(sender)
        }
    }
}

enum PastedPictures {
    private static let types: [NSPasteboard.PasteboardType] = [.png, .tiff, NSPasteboard.PasteboardType("public.jpeg"), NSPasteboard.PasteboardType("public.heic")]

    static func areThere(_ board: NSPasteboard) -> Bool { board.availableType(from: types) != nil }

    static func read(_ board: NSPasteboard) -> [Data]? {
        let found = (board.pasteboardItems ?? []).compactMap { item in
            item.availableType(from: types).flatMap(item.data(forType:))
        }
        return found.isEmpty ? nil : found
    }
}
