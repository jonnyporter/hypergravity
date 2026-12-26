import Foundation
import SwiftUI

#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

/// Configuration passed into any `TerminalRenderer` view.
@MainActor
struct TerminalRendererConfig {
    /// Latest terminal scrollback bytes (UTF-8, may contain ANSI escape sequences).
    var output: Data
    var outputOffset = 0
    /// Identifier of the current tab or buffer; changing it clears selection and re-pins scroll.
    var sessionKey: String
    /// False for persisted history logs, ended shells, or offline read-only views.
    var isEditable: Bool
    /// VoiceOver label for the terminal canvas.
    var accessibilityLabel: String
    /// Increment to request focus on the terminal input view.
    var focusTrigger: Int
    /// Called with raw UTF-8 or escape bytes typed or pasted by the user.
    var onInput: (Data) -> Void
    /// Called when the measured terminal grid `(cols, rows)` changes.
    var onResize: (Int, Int) -> Void
    /// Called when selected plain text changes (`nil` when empty).
    var onSelectionChange: (String?) -> Void

    init(
        output: Data,
        outputOffset: Int = 0,
        sessionKey: String = "",
        isEditable: Bool = true,
        accessibilityLabel: String = Copy.Terminal.title,
        focusTrigger: Int = 0,
        onInput: @escaping (Data) -> Void = { _ in },
        onResize: @escaping (Int, Int) -> Void = { _, _ in },
        onSelectionChange: @escaping (String?) -> Void = { _ in }
    ) {
        self.output = output
        self.outputOffset = outputOffset
        self.sessionKey = sessionKey
        self.isEditable = isEditable
        self.accessibilityLabel = accessibilityLabel
        self.focusTrigger = focusTrigger
        self.onInput = onInput
        self.onResize = onResize
        self.onSelectionChange = onSelectionChange
    }
}

/// SwiftUI view that displays terminal output and forwards input, resize, and selection events.
@MainActor
protocol TerminalRenderer: View {
    init(config: TerminalRendererConfig)
}

/// Factory hook so an external renderer such as `GhosttyView` can be installed at app launch
/// without adding package dependencies to `shared/` or `tests/`.
@MainActor
enum TerminalRendererRegistry {
    typealias Factory = @MainActor (TerminalRendererConfig) -> AnyView

    static let defaultFactory: Factory = { config in
        AnyView(PlainTerminalView(config: config))
    }

    #if canImport(GhosttyVt)
    static var make: Factory = { AnyView(GhosttyView(config: $0)) }
    #else
    static var make: Factory = defaultFactory
    #endif

    static func register<Renderer: TerminalRenderer>(_ type: Renderer.Type) {
        make = { config in AnyView(type.init(config: config)) }
    }

    static func reset() {
        make = defaultFactory
    }
}

/// Hosts the registered terminal renderer (`PlainTerminalView` until replaced at app launch).
struct TerminalEmulatorView: View {
    let config: TerminalRendererConfig

    init(config: TerminalRendererConfig) {
        self.config = config
    }

    init(
        output: Data,
        outputOffset: Int = 0,
        sessionKey: String = "",
        isEditable: Bool = true,
        accessibilityLabel: String = Copy.Terminal.title,
        focusTrigger: Int = 0,
        onInput: @escaping (Data) -> Void = { _ in },
        onResize: @escaping (Int, Int) -> Void = { _, _ in },
        onSelectionChange: @escaping (String?) -> Void = { _ in }
    ) {
        self.config = TerminalRendererConfig(
            output: output,
            outputOffset: outputOffset,
            sessionKey: sessionKey,
            isEditable: isEditable,
            accessibilityLabel: accessibilityLabel,
            focusTrigger: focusTrigger,
            onInput: onInput,
            onResize: onResize,
            onSelectionChange: onSelectionChange
        )
    }

    var body: some View {
        TerminalRendererRegistry.make(config)
    }
}

// MARK: - Shared text, grid, and key helpers

/// Strips ANSI/VT escape sequences and normalizes basic line redraw controls for plain display.
enum TerminalANSI {
    static let maxDisplayBytes = 262_144

    private enum State {
        case ground
        case escape
        case csi
        case osc
        case oscEscape
        case charset
    }

    /// Slices oversized terminal buffers on a UTF-8 lead-byte boundary so multi-byte characters stay intact.
    static func displayData(_ data: Data, maxBytes: Int = maxDisplayBytes) -> Data {
        guard maxBytes > 0 else { return Data() }
        guard data.count > maxBytes else { return data }
        var start = data.endIndex - maxBytes
        while start < data.endIndex, (data[start] & 0xc0) == 0x80 {
            start += 1
        }
        return Data(data[start..<data.endIndex])
    }

    static func strip(_ data: Data, maxBytes: Int? = nil) -> String {
        let slice = maxBytes.map { displayData(data, maxBytes: $0) } ?? data
        return strip(String(decoding: slice, as: UTF8.self))
    }

    static func strip(_ text: String) -> String {
        var state: State = .ground
        var lines = String.UnicodeScalarView()
        var currentLine: [Unicode.Scalar] = []
        var pendingCarriageReturn = false

        func flushLine(addingNewline: Bool) {
            lines.append(contentsOf: currentLine)
            currentLine.removeAll(keepingCapacity: true)
            if addingNewline {
                lines.append("\n")
            }
        }

        func applyPendingCarriageReturn() {
            guard pendingCarriageReturn else { return }
            pendingCarriageReturn = false
            // Replace the whole current line so redraws leave no trailing stale characters.
            currentLine.removeAll(keepingCapacity: true)
        }

        for scalar in text.unicodeScalars {
            let value = scalar.value
            switch state {
            case .ground:
                switch value {
                case 0x1b:
                    state = .escape
                case 0x9b:
                    state = .csi
                case 0x9d:
                    state = .osc
                case 0x0d:
                    pendingCarriageReturn = true
                case 0x0a:
                    pendingCarriageReturn = false
                    flushLine(addingNewline: true)
                case 0x08:
                    if !pendingCarriageReturn, !currentLine.isEmpty {
                        currentLine.removeLast()
                    }
                case 0x09:
                    applyPendingCarriageReturn()
                    currentLine.append(scalar)
                default:
                    guard value >= 0x20, value != 0x7f, !(0x80...0x9f).contains(value) else { continue }
                    applyPendingCarriageReturn()
                    currentLine.append(scalar)
                }

            case .escape:
                switch value {
                case 0x5b: // [
                    state = .csi
                case 0x5d: // ]
                    state = .osc
                case 0x28...0x2f: // Character set designators take one final byte.
                    state = .charset
                case 0x1b:
                    state = .escape
                default:
                    state = .ground
                }

            case .charset:
                state = value == 0x1b ? .escape : .ground

            case .csi:
                if (0x40...0x7e).contains(value) {
                    state = .ground
                } else if value == 0x1b {
                    state = .escape
                }

            case .osc:
                if value == 0x07 || value == 0x9c {
                    state = .ground
                } else if value == 0x1b {
                    state = .oscEscape
                }

            case .oscEscape:
                if value == 0x5c || value == 0x07 { // ST (ESC \) or BEL
                    state = .ground
                } else if value == 0x1b {
                    state = .oscEscape
                } else {
                    state = .osc
                }
            }
        }

        flushLine(addingNewline: false)
        return String(lines)
    }
}

/// Resolves whether a UTF-16 selection still matches the rendered text after an update.
enum TerminalSelection {
    struct Resolution: Equatable, Sendable {
        var range: NSRange
        var cleared: Bool
    }

    static func substring(in text: String?, range: NSRange) -> String? {
        guard range.length > 0, let text else { return nil }
        let ns = text as NSString
        guard range.location >= 0,
              range.location <= ns.length,
              range.length <= ns.length - range.location else {
            return nil
        }
        return ns.substring(with: range)
    }

    static func resolve(
        previousRange: NSRange,
        previousText: String?,
        newText: String,
        sessionChanged: Bool
    ) -> Resolution {
        if sessionChanged {
            return Resolution(range: NSRange(location: 0, length: 0), cleared: true)
        }
        guard previousRange.length > 0 else {
            return Resolution(range: NSRange(location: 0, length: 0), cleared: false)
        }
        guard let previousText,
              !previousText.isEmpty,
              let candidate = substring(in: newText, range: previousRange),
              candidate == previousText else {
            return Resolution(range: NSRange(location: 0, length: 0), cleared: true)
        }
        return Resolution(range: previousRange, cleared: false)
    }
}

struct TerminalGridSize: Equatable, Sendable {
    var cols: Int
    var rows: Int
}

/// Computes terminal character grid dimensions from view bounds and monospace cell metrics.
enum TerminalGrid {
    static let defaultCols = 80
    static let defaultRows = 24
    static let minCols = 20
    static let minRows = 4

    static func measure(
        width: CGFloat,
        height: CGFloat,
        cellWidth: CGFloat,
        lineHeight: CGFloat,
        horizontalInset: CGFloat = 20,
        verticalInset: CGFloat = 16
    ) -> TerminalGridSize {
        guard width.isFinite, height.isFinite,
              cellWidth > 0, lineHeight > 0 else {
            return TerminalGridSize(cols: defaultCols, rows: defaultRows)
        }
        let usableWidth = max(0, width - horizontalInset)
        let usableHeight = max(0, height - verticalInset)
        let cols = max(minCols, Int(floor(usableWidth / cellWidth)))
        let rows = max(minRows, Int(floor(usableHeight / lineHeight)))
        return TerminalGridSize(cols: cols, rows: rows)
    }
}

/// Encodes hardware and software keyboard events into raw PTY bytes.
enum TerminalKeyEncoder {
    static func encodeMacKey(
        keyCode: UInt16,
        characters: String?,
        charactersIgnoringModifiers: String?,
        control: Bool,
        option: Bool,
        shift: Bool,
        command: Bool
    ) -> Data? {
        guard !command else { return nil }
        switch keyCode {
        case 36, 76: // Return, keypad Enter
            return Data([0x0d])
        case 51: // Delete / Backspace
            return option ? Data([0x1b, 0x7f]) : Data([0x7f])
        case 117: // Forward Delete
            return Data("\u{1b}[3~".utf8)
        case 48: // Tab
            if shift { return Data("\u{1b}[Z".utf8) }
            return option ? Data([0x1b, 0x09]) : Data([0x09])
        case 53: // Escape
            return Data([0x1b])
        case 126: // Up
            return Data("\u{1b}[A".utf8)
        case 125: // Down
            return Data("\u{1b}[B".utf8)
        case 124: // Right
            return Data("\u{1b}[C".utf8)
        case 123: // Left
            return Data("\u{1b}[D".utf8)
        case 115: // Home
            return Data("\u{1b}[H".utf8)
        case 119: // End
            return Data("\u{1b}[F".utf8)
        case 116: // Page Up
            return Data("\u{1b}[5~".utf8)
        case 121: // Page Down
            return Data("\u{1b}[6~".utf8)
        default:
            break
        }
        if control {
            let source = charactersIgnoringModifiers ?? characters ?? ""
            // Let Control-backtick continue up the responder chain to toggle the drawer.
            guard let first = source.first, first != "`", let byte = controlByte(for: first) else {
                return nil
            }
            return option ? Data([0x1b, byte]) : Data([byte])
        }
        if option,
           let raw = charactersIgnoringModifiers,
           raw.utf8.count == 1,
           let ascii = raw.utf8.first,
           (0x21...0x7e).contains(ascii) {
            return Data([0x1b, ascii])
        }
        guard let characters, !characters.isEmpty else { return nil }
        return Data(characters.utf8)
    }

    static func encodeSoftwareInput(_ text: String) -> Data {
        guard !text.isEmpty else { return Data() }
        let normalized = text
            .replacingOccurrences(of: "\r\n", with: "\r")
            .replacingOccurrences(of: "\n", with: "\r")
        return Data(normalized.utf8)
    }

    static func encodePaste(_ text: String) -> Data {
        encodeSoftwareInput(text)
    }

    private static func controlByte(for character: Character) -> UInt8? {
        guard let ascii = character.asciiValue else { return nil }
        switch ascii {
        case UInt8(ascii: "a")...UInt8(ascii: "z"), UInt8(ascii: "A")...UInt8(ascii: "Z"):
            return ascii & 0x1f
        case UInt8(ascii: "@"), UInt8(ascii: " "):
            return 0x00
        case UInt8(ascii: "["):
            return 0x1b
        case UInt8(ascii: "\\"):
            return 0x1c
        case UInt8(ascii: "]"):
            return 0x1d
        case UInt8(ascii: "^"):
            return 0x1e
        case UInt8(ascii: "_"), UInt8(ascii: "/"):
            return 0x1f
        case UInt8(ascii: "?"):
            return 0x7f
        default:
            return nil
        }
    }
}

// MARK: - Plain-text stand-in renderer

/// Monospace, scrollable, selectable, ANSI-stripped stand-in used when `Ghostty` is not installed.
struct PlainTerminalView: TerminalRenderer {
    let config: TerminalRendererConfig

    @Bindable private var colors = ColorStore.shared

    init(config: TerminalRendererConfig) {
        self.config = config
    }

    var body: some View {
        #if os(macOS)
        PlainTerminalMacRepresentable(config: config, palette: colors.palette)
        #elseif os(iOS)
        PlainTerminalUIRepresentable(config: config, palette: colors.palette)
        #endif
    }
}

#if os(macOS)
private struct PlainTerminalMacRepresentable: NSViewRepresentable {
    let config: TerminalRendererConfig
    let palette: Palette

    func makeNSView(context: Context) -> PlainTerminalMacContainer {
        PlainTerminalMacContainer(config: config, palette: palette)
    }

    func updateNSView(_ view: PlainTerminalMacContainer, context: Context) {
        view.update(config: config, palette: palette)
    }
}

@MainActor
private final class PlainTerminalMacContainer: NSView {
    private let scrollView = NSScrollView()
    private let textView = PlainTerminalTextView()
    private var lastSessionKey = ""
    private var lastOutput = Data()
    private var lastPalette: Palette?
    private var lastFocusTrigger = 0
    private var lastReportedGrid: TerminalGridSize?
    private var needsScrollToBottom = false
    private var wasEditable = false
    private var isUpdatingText = false
    private var currentFont: NSFont
    private var onResize: (Int, Int) -> Void = { _, _ in }
    private var onSelectionChange: (String?) -> Void = { _ in }

    init(config: TerminalRendererConfig, palette: Palette) {
        _ = HGFonts.register
        currentFont = NSFont(name: "GeistMono-Regular", size: 12.5)
            ?? NSFont.monospacedSystemFont(ofSize: 12.5, weight: .regular)
        super.init(frame: .zero)
        configureViews(palette: palette)
        lastFocusTrigger = config.focusTrigger
        update(config: config, palette: palette)
    }

    @available(*, unavailable) required init?(coder: NSCoder) { fatalError("not used") }

    private func configureViews(palette: Palette) {
        scrollView.documentView = textView
        scrollView.hasVerticalScroller = true
        scrollView.hasHorizontalScroller = false
        scrollView.autohidesScrollers = true
        scrollView.scrollerStyle = .overlay
        scrollView.drawsBackground = true
        scrollView.automaticallyAdjustsContentInsets = false
        addSubview(scrollView)

        textView.isEditable = false
        textView.isSelectable = true
        textView.isRichText = false
        textView.importsGraphics = false
        textView.allowsUndo = false
        textView.usesFontPanel = false
        textView.usesRuler = false
        textView.isAutomaticQuoteSubstitutionEnabled = false
        textView.isAutomaticDashSubstitutionEnabled = false
        textView.isAutomaticTextReplacementEnabled = false
        textView.isAutomaticSpellingCorrectionEnabled = false
        textView.isAutomaticLinkDetectionEnabled = false
        textView.isAutomaticDataDetectionEnabled = false
        textView.isAutomaticTextCompletionEnabled = false
        textView.isContinuousSpellCheckingEnabled = false
        textView.isGrammarCheckingEnabled = false
        textView.smartInsertDeleteEnabled = false
        textView.enabledTextCheckingTypes = 0
        textView.inlinePredictionType = .no
        if #available(macOS 15, *) {
            textView.writingToolsBehavior = .none
            textView.mathExpressionCompletionType = .no
        }
        textView.textContainerInset = NSSize(width: 10, height: 8)
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.autoresizingMask = [.width]
        textView.textContainer?.widthTracksTextView = true
        textView.font = currentFont
        textView.onSelectionChange = { [weak self] selected in
            guard let self, !self.isUpdatingText else { return }
            self.onSelectionChange(selected)
        }
        applyPalette(palette)
    }

    override func layout() {
        super.layout()
        scrollView.frame = bounds
        scrollView.tile()
        let contentSize = scrollView.contentSize
        textView.minSize = contentSize
        if textView.frame.width != contentSize.width {
            textView.setFrameSize(NSSize(width: contentSize.width, height: max(textView.frame.height, contentSize.height)))
        }
        if needsScrollToBottom, bounds.width > 0, bounds.height > 0 {
            needsScrollToBottom = false
            scrollToBottom()
        }
        reportGridIfNeeded()
    }

    func update(config: TerminalRendererConfig, palette: Palette) {
        onResize = config.onResize
        onSelectionChange = config.onSelectionChange
        let becameEditable = !wasEditable && config.isEditable
        wasEditable = config.isEditable
        textView.acceptsInput = config.isEditable
        textView.onInput = config.onInput
        textView.setAccessibilityLabel(config.accessibilityLabel)

        let paletteChanged = lastPalette != palette
        if paletteChanged {
            applyPalette(palette)
        }

        let sessionChanged = config.sessionKey != lastSessionKey
        let outputChanged = config.output != lastOutput
        if sessionChanged || outputChanged || paletteChanged {
            let shouldFollow = sessionChanged || needsScrollToBottom || isPinnedToBottom
            lastSessionKey = config.sessionKey
            lastOutput = config.output
            let plain = TerminalANSI.strip(config.output, maxBytes: TerminalANSI.maxDisplayBytes)
            let attrs: [NSAttributedString.Key: Any] = [
                .font: currentFont,
                .foregroundColor: Self.nsColor(palette.ink),
            ]
            let previousSelection = textView.selectedRange()
            let previousSelectedText = sessionChanged
                ? nil
                : TerminalSelection.substring(in: textView.textStorage?.string, range: previousSelection)
            isUpdatingText = true
            textView.textStorage?.setAttributedString(NSAttributedString(string: plain, attributes: attrs))
            let resolution = TerminalSelection.resolve(
                previousRange: previousSelection,
                previousText: previousSelectedText,
                newText: plain,
                sessionChanged: sessionChanged
            )
            textView.setSelectedRange(resolution.range)
            isUpdatingText = false
            if resolution.cleared {
                DispatchQueue.main.async { [weak self] in
                    self?.onSelectionChange(nil)
                }
            }
            if shouldFollow {
                scrollToBottom()
            }
        }

        if sessionChanged || becameEditable {
            lastReportedGrid = nil
            if config.isEditable {
                reportGridIfNeeded()
            }
        }

        if config.focusTrigger != lastFocusTrigger {
            lastFocusTrigger = config.focusTrigger
            if config.isEditable {
                DispatchQueue.main.async { [weak self] in
                    guard let self, self.textView.acceptsInput else { return }
                    self.window?.makeFirstResponder(self.textView)
                }
            }
        }
    }

    private func applyPalette(_ palette: Palette) {
        lastPalette = palette
        let back = Self.nsColor(palette.code)
        scrollView.backgroundColor = back
        textView.backgroundColor = back
        textView.insertionPointColor = Self.nsColor(palette.accent)
        textView.selectedTextAttributes = [.backgroundColor: Self.nsColor(palette.accentSoft)]
    }

    private var isPinnedToBottom: Bool {
        let visibleMaxY = scrollView.contentView.bounds.maxY
        return textView.bounds.height - visibleMaxY <= 24
    }

    private func scrollToBottom() {
        guard bounds.width > 0, bounds.height > 0, scrollView.contentView.bounds.height > 0 else {
            needsScrollToBottom = true
            return
        }
        if let container = textView.textContainer {
            textView.layoutManager?.ensureLayout(for: container)
        }
        let docHeight = textView.layoutManager.flatMap { layout -> CGFloat? in
            guard let container = textView.textContainer else { return nil }
            return layout.usedRect(for: container).height + textView.textContainerInset.height * 2
        } ?? textView.bounds.height
        let targetHeight = max(scrollView.contentSize.height, docHeight)
        if textView.frame.height != targetHeight {
            textView.setFrameSize(NSSize(width: textView.frame.width, height: targetHeight))
        }
        let maxOffset = max(0, targetHeight - scrollView.contentView.bounds.height)
        scrollView.contentView.scroll(to: NSPoint(x: 0, y: maxOffset))
        scrollView.reflectScrolledClipView(scrollView.contentView)
    }

    private func reportGridIfNeeded() {
        guard bounds.width > 0, bounds.height > 0 else { return }
        let sample = ("M" as NSString).size(withAttributes: [.font: currentFont])
        let cellWidth = max(1, sample.width)
        let lineHeight = max(1, ceil(currentFont.ascender - currentFont.descender + currentFont.leading))
        let grid = TerminalGrid.measure(
            width: scrollView.contentSize.width,
            height: scrollView.contentSize.height,
            cellWidth: cellWidth,
            lineHeight: lineHeight
        )
        guard grid != lastReportedGrid else { return }
        lastReportedGrid = grid
        DispatchQueue.main.async { [weak self] in
            self?.onResize(grid.cols, grid.rows)
        }
    }

    private static func nsColor(_ rgb: RGB) -> NSColor {
        NSColor(srgbRed: rgb.red, green: rgb.green, blue: rgb.blue, alpha: 1)
    }
}

private final class PlainTerminalTextView: NSTextView {
    var acceptsInput = true
    var onInput: (Data) -> Void = { _ in }
    var onSelectionChange: (String?) -> Void = { _ in }

    override func keyDown(with event: NSEvent) {
        guard acceptsInput else {
            super.keyDown(with: event)
            return
        }
        let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        if let bytes = TerminalKeyEncoder.encodeMacKey(
            keyCode: event.keyCode,
            characters: event.characters,
            charactersIgnoringModifiers: event.charactersIgnoringModifiers,
            control: flags.contains(.control),
            option: flags.contains(.option),
            shift: flags.contains(.shift),
            command: flags.contains(.command)
        ) {
            onInput(bytes)
            return
        }
        super.keyDown(with: event)
    }

    override func paste(_ sender: Any?) {
        guard acceptsInput, let text = NSPasteboard.general.string(forType: .string) else { return }
        let bytes = TerminalKeyEncoder.encodePaste(text)
        if !bytes.isEmpty {
            onInput(bytes)
        }
    }

    override func validateUserInterfaceItem(_ item: NSValidatedUserInterfaceItem) -> Bool {
        switch item.action {
        case #selector(paste(_:)):
            return acceptsInput && (NSPasteboard.general.string(forType: .string)?.isEmpty == false)
        case #selector(copy(_:)):
            return selectedRange().length > 0
        case #selector(selectAll(_:)):
            return textStorage.map { $0.length > 0 } ?? false
        default:
            return super.validateUserInterfaceItem(item)
        }
    }

    override func setSelectedRanges(_ ranges: [NSValue], affinity: NSSelectionAffinity, stillSelecting: Bool) {
        super.setSelectedRanges(ranges, affinity: affinity, stillSelecting: stillSelecting)
        let selected = selectedRange()
        guard selected.length > 0, let storage = textStorage else {
            onSelectionChange(nil)
            return
        }
        let text = (storage.string as NSString).substring(with: selected)
        onSelectionChange(text.isEmpty ? nil : text)
    }

    override func menu(for event: NSEvent) -> NSMenu? {
        let menu = NSMenu()
        menu.addItem(withTitle: Copy.Files.copy, action: #selector(copy(_:)), keyEquivalent: "")
        if acceptsInput {
            menu.addItem(withTitle: Copy.Files.paste, action: #selector(paste(_:)), keyEquivalent: "")
        }
        menu.addItem(withTitle: Copy.Files.selectAll, action: #selector(selectAll(_:)), keyEquivalent: "")
        return menu
    }
}

#elseif os(iOS)
private struct PlainTerminalUIRepresentable: UIViewRepresentable {
    let config: TerminalRendererConfig
    let palette: Palette

    func makeUIView(context: Context) -> PlainTerminalUIContainer {
        PlainTerminalUIContainer(config: config, palette: palette)
    }

    func updateUIView(_ view: PlainTerminalUIContainer, context: Context) {
        view.update(config: config, palette: palette)
    }
}

@MainActor
private final class PlainTerminalUIContainer: UIView, UITextViewDelegate, UIGestureRecognizerDelegate {
    private let textView = UITextView()
    private let keyInput = TerminalKeyInputView()
    private var currentFont: UIFont
    private var lastSessionKey = ""
    private var lastOutput = Data()
    private var lastPalette: Palette?
    private var lastFocusTrigger = 0
    private var lastReportedGrid: TerminalGridSize?
    private var needsScrollToBottom = false
    private var wasEditable = false
    private var isUpdatingText = false
    private var isInputEnabled = true
    private var onResize: (Int, Int) -> Void = { _, _ in }
    private var onSelectionChange: (String?) -> Void = { _ in }

    init(config: TerminalRendererConfig, palette: Palette) {
        _ = HGFonts.register
        let base = UIFont(name: "GeistMono-Regular", size: 13)
            ?? UIFont.monospacedSystemFont(ofSize: 13, weight: .regular)
        currentFont = UIFontMetrics(forTextStyle: .footnote).scaledFont(for: base)
        super.init(frame: .zero)
        configureViews(palette: palette)
        lastFocusTrigger = config.focusTrigger
        update(config: config, palette: palette)
    }

    @available(*, unavailable) required init?(coder: NSCoder) { fatalError("not used") }

    private func configureViews(palette: Palette) {
        textView.isEditable = false
        textView.isSelectable = true
        textView.alwaysBounceVertical = true
        textView.keyboardDismissMode = .interactive
        textView.adjustsFontForContentSizeCategory = true
        textView.font = currentFont
        textView.textContainerInset = UIEdgeInsets(top: 10, left: 10, bottom: 10, right: 10)
        textView.delegate = self
        let tap = UITapGestureRecognizer(target: self, action: #selector(handleCanvasTap))
        tap.cancelsTouchesInView = false
        tap.delegate = self
        textView.addGestureRecognizer(tap)
        addSubview(textView)

        keyInput.frame = .zero
        addSubview(keyInput)
        applyPalette(palette)
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        textView.frame = bounds
        if needsScrollToBottom, bounds.width > 0, bounds.height > 0 {
            needsScrollToBottom = false
            scrollToBottom()
        }
        reportGridIfNeeded()
    }

    func gestureRecognizer(
        _ gestureRecognizer: UIGestureRecognizer,
        shouldRecognizeSimultaneouslyWith otherGestureRecognizer: UIGestureRecognizer
    ) -> Bool {
        true
    }

    @objc private func handleCanvasTap() {
        guard isInputEnabled, textView.selectedRange.length == 0 else { return }
        _ = keyInput.becomeFirstResponder()
    }

    func update(config: TerminalRendererConfig, palette: Palette) {
        onResize = config.onResize
        onSelectionChange = config.onSelectionChange
        let becameEditable = !wasEditable && config.isEditable
        wasEditable = config.isEditable
        isInputEnabled = config.isEditable
        keyInput.isInputEnabled = config.isEditable
        keyInput.onInput = config.onInput
        textView.accessibilityLabel = config.accessibilityLabel

        if !config.isEditable, keyInput.isFirstResponder {
            keyInput.resignFirstResponder()
        }

        let paletteChanged = lastPalette != palette
        if paletteChanged {
            applyPalette(palette)
        }

        let sessionChanged = config.sessionKey != lastSessionKey
        let outputChanged = config.output != lastOutput
        if sessionChanged || outputChanged || paletteChanged {
            let shouldFollow = sessionChanged || needsScrollToBottom || isPinnedToBottom
            lastSessionKey = config.sessionKey
            lastOutput = config.output
            let plain = TerminalANSI.strip(config.output, maxBytes: TerminalANSI.maxDisplayBytes)
            let previousSelection = textView.selectedRange
            let previousSelectedText = sessionChanged
                ? nil
                : TerminalSelection.substring(in: textView.text, range: previousSelection)
            isUpdatingText = true
            textView.attributedText = NSAttributedString(
                string: plain,
                attributes: [
                    .font: currentFont,
                    .foregroundColor: Self.uiColor(palette.ink),
                ]
            )
            let resolution = TerminalSelection.resolve(
                previousRange: previousSelection,
                previousText: previousSelectedText,
                newText: plain,
                sessionChanged: sessionChanged
            )
            textView.selectedRange = resolution.range
            isUpdatingText = false
            if resolution.cleared {
                DispatchQueue.main.async { [weak self] in
                    self?.onSelectionChange(nil)
                }
            }
            if shouldFollow {
                scrollToBottom()
            }
        }

        if sessionChanged || becameEditable {
            lastReportedGrid = nil
            if config.isEditable {
                reportGridIfNeeded()
            }
        }

        if config.focusTrigger != lastFocusTrigger {
            lastFocusTrigger = config.focusTrigger
            if config.isEditable {
                DispatchQueue.main.async { [weak self] in
                    guard let self, self.isInputEnabled else { return }
                    _ = self.keyInput.becomeFirstResponder()
                }
            }
        }
    }

    func textViewDidChangeSelection(_ textView: UITextView) {
        guard !isUpdatingText else { return }
        let selected = textView.selectedRange
        guard selected.length > 0, let raw = textView.text else {
            onSelectionChange(nil)
            return
        }
        let text = (raw as NSString).substring(with: selected)
        onSelectionChange(text.isEmpty ? nil : text)
    }

    private func applyPalette(_ palette: Palette) {
        lastPalette = palette
        let back = Self.uiColor(palette.code)
        backgroundColor = back
        textView.backgroundColor = back
        textView.tintColor = Self.uiColor(palette.accent)
    }

    private var isPinnedToBottom: Bool {
        let visibleMaxY = textView.contentOffset.y + textView.bounds.height
        return textView.contentSize.height - visibleMaxY <= 24
    }

    private func scrollToBottom() {
        guard bounds.width > 0, bounds.height > 0, textView.bounds.height > 0 else {
            needsScrollToBottom = true
            return
        }
        textView.layoutManager.ensureLayout(for: textView.textContainer)
        let usedHeight = textView.layoutManager.usedRect(for: textView.textContainer).height
            + textView.textContainerInset.top
            + textView.textContainerInset.bottom
        let contentHeight = max(textView.contentSize.height, usedHeight)
        let maxOffset = max(
            -textView.adjustedContentInset.top,
            contentHeight - textView.bounds.height + textView.adjustedContentInset.bottom
        )
        textView.setContentOffset(CGPoint(x: 0, y: maxOffset), animated: false)
    }

    private func reportGridIfNeeded() {
        guard bounds.width > 0, bounds.height > 0 else { return }
        let sample = ("M" as NSString).size(withAttributes: [.font: currentFont])
        let cellWidth = max(1, sample.width)
        let lineHeight = max(1, ceil(currentFont.lineHeight))
        let grid = TerminalGrid.measure(
            width: bounds.width,
            height: bounds.height,
            cellWidth: cellWidth,
            lineHeight: lineHeight
        )
        guard grid != lastReportedGrid else { return }
        lastReportedGrid = grid
        DispatchQueue.main.async { [weak self] in
            self?.onResize(grid.cols, grid.rows)
        }
    }

    private static func uiColor(_ rgb: RGB) -> UIColor {
        UIColor(red: rgb.red, green: rgb.green, blue: rgb.blue, alpha: 1)
    }
}

/// Hidden `UIKeyInput` sink so the plain-text viewer can stay read-only and selectable while the
/// iPhone software keyboard forwards typed bytes directly to the PTY.
private final class TerminalKeyInputView: UIView, UIKeyInput {
    var isInputEnabled = true
    var onInput: (Data) -> Void = { _ in }

    var autocorrectionType: UITextAutocorrectionType = .no
    var autocapitalizationType: UITextAutocapitalizationType = .none
    var spellCheckingType: UITextSpellCheckingType = .no
    var smartQuotesType: UITextSmartQuotesType = .no
    var smartDashesType: UITextSmartDashesType = .no
    var smartInsertDeleteType: UITextSmartInsertDeleteType = .no
    var inlinePredictionType: UITextInlinePredictionType = .no
    var keyboardType: UIKeyboardType = .asciiCapable
    var keyboardAppearance: UIKeyboardAppearance = .dark

    override var canBecomeFirstResponder: Bool { isInputEnabled }
    var hasText: Bool { true }

    func insertText(_ text: String) {
        guard isInputEnabled else { return }
        let bytes = TerminalKeyEncoder.encodeSoftwareInput(text)
        if !bytes.isEmpty {
            onInput(bytes)
        }
    }

    func deleteBackward() {
        guard isInputEnabled else { return }
        onInput(Data([0x7f]))
    }
}
#endif
