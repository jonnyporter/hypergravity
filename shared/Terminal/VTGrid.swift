#if canImport(GhosttyVt)
// libghostty-vt 1.1.0, MIT. See mac/licenses/ghostty.txt and vendor/README.md.
import Foundation
import GhosttyVt
#if canImport(GhosttyLink)
import GhosttyLink
#endif

struct VTCell: Equatable, Sendable {
    var text = ""
    var width = 1
    var ink: UInt32 = 0xeceae3
    var paper: UInt32 = 0x0a0a0e
    var flags: UInt16 = 0
    var selected = false
    var underline: UInt32?
}

struct VTFrame: Sendable {
    var lines: [[VTCell]] = []
    var dirty = IndexSet()
    var x = 0, y = 0, cursor = -1
    var blink = false, mouse = false, bracketed = false
    var paper: UInt32 = 0x0a0a0e
    var text: [String] {
        lines.map { line in
            var text = line.map { $0.width > 0 && $0.text.isEmpty ? " " : $0.text }.joined()
            while text.last == " " { text.removeLast() }
            return text
        }
    }
}

private extension GhosttyColorRgb {
    var hex: UInt32 { UInt32(r) << 16 | UInt32(g) << 8 | UInt32(b) }
}

/// Owned by one serial queue. No borrowed cell, selection or byte pointer leaves a call.
final class VTGrid {
    private var terminal: GhosttyTerminal?
    private var render: GhosttyRenderState?
    private var rows: GhosttyRenderStateRowIterator?
    private var cells: GhosttyRenderStateRowCells?
    private var keys: GhosttyKeyEncoder?
    private var mouse: GhosttyMouseEncoder?
    private var search: GhosttySearch?
    private var width: Int
    private var height: Int
    private var frame = VTFrame()

    /// The ground is the app's own, whichever one is chosen.
    func setPaper(_ hex: UInt32) {
        var paper = GhosttyColorRgb(r: UInt8((hex >> 16) & 0xff), g: UInt8((hex >> 8) & 0xff), b: UInt8(hex & 0xff))
        ghostty_terminal_set(terminal, GHOSTTY_TERMINAL_OPT_COLOR_BACKGROUND, &paper)
    }

    init?(_ cols: Int, _ lines: Int) {
        width = cols
        height = lines
        guard (1...512).contains(cols), (1...256).contains(lines),
              ghostty_terminal_new(nil, &terminal, UInt16(cols), UInt16(lines)) == GHOSTTY_SUCCESS,
              ghostty_render_state_new(nil, &render) == GHOSTTY_SUCCESS,
              ghostty_render_state_row_iterator_new(nil, &rows) == GHOSTTY_SUCCESS,
              ghostty_render_state_row_cells_new(nil, &cells) == GHOSTTY_SUCCESS,
              ghostty_key_encoder_new(nil, &keys) == GHOSTTY_SUCCESS,
              ghostty_mouse_encoder_new(nil, &mouse) == GHOSTTY_SUCCESS,
              ghostty_search_new(nil, &search, terminal) == GHOSTTY_SUCCESS else { return nil }
        var cap = 16 * 1024 * 1024
        var disabled: UInt64 = 0
        var clusters = GhosttyTerminalModeConfig(mode: ghostty_mode_new(2027, false), value: true)
        var ink = GhosttyColorRgb(r: 236, g: 234, b: 227)
        var paper = GhosttyColorRgb(r: 10, g: 10, b: 14)
        ghostty_terminal_set(terminal, GHOSTTY_TERMINAL_OPT_SCROLLBACK_MAX_BYTES, &cap)
        ghostty_terminal_set(terminal, GHOSTTY_TERMINAL_OPT_KITTY_IMAGE_STORAGE_LIMIT, &disabled)
        ghostty_terminal_set(terminal, GHOSTTY_TERMINAL_OPT_MODE_DEFAULT, &clusters)
        ghostty_terminal_set(terminal, GHOSTTY_TERMINAL_OPT_COLOR_FOREGROUND, &ink)
        ghostty_terminal_set(terminal, GHOSTTY_TERMINAL_OPT_COLOR_BACKGROUND, &paper)
        // No write-PTY, clipboard, device-report or host I/O callbacks.
    }

    deinit {
        ghostty_search_free(search)
        ghostty_mouse_encoder_free(mouse)
        ghostty_key_encoder_free(keys)
        ghostty_render_state_row_cells_free(cells)
        ghostty_render_state_row_iterator_free(rows)
        ghostty_render_state_free(render)
        ghostty_terminal_free(terminal)
    }

    func resize(_ cols: Int, _ lines: Int) {
        guard (1...512).contains(cols), (1...256).contains(lines),
              cols != width || lines != height,
              ghostty_terminal_resize(terminal, UInt16(cols), UInt16(lines), 8, 18) == GHOSTTY_SUCCESS else { return }
        width = cols
        height = lines
        frame = VTFrame()
    }

    func feed(_ data: Data) {
        data.withUnsafeBytes { raw in
            if let bytes = raw.bindMemory(to: UInt8.self).baseAddress {
                ghostty_terminal_vt_write(terminal, bytes, raw.count)
            }
        }
    }

    func scroll(_ delta: Int?) {
        var move = GhosttyTerminalScrollViewport()
        move.tag = delta == nil ? GHOSTTY_TERMINAL_SCROLL_VIEWPORT_BOTTOM : GHOSTTY_TERMINAL_SCROLL_VIEWPORT_DELTA
        move.value.delta = delta ?? 0
        ghostty_terminal_scroll_viewport(terminal, move)
    }

    private var bracketed: Bool {
        var mode = GhosttyTerminalModeConfig(mode: ghostty_mode_new(2004, false), value: false)
        return ghostty_terminal_get(terminal, GHOSTTY_TERMINAL_DATA_MODE, &mode) == GHOSTTY_SUCCESS && mode.value
    }

    func snapshot() -> VTFrame {
        guard ghostty_render_state_update(render, terminal) == GHOSTTY_SUCCESS,
              ghostty_render_state_get(render, GHOSTTY_RENDER_STATE_DATA_ROW_ITERATOR, &rows) == GHOSTTY_SUCCESS
        else { return frame }
        var cursor = GhosttyRenderStateCursor()
        cursor.size = MemoryLayout.size(ofValue: cursor)
        var ink = GhosttyColorRgb(), paper = GhosttyColorRgb()
        ghostty_render_state_get(render, GHOSTTY_RENDER_STATE_DATA_CURSOR, &cursor)
        ghostty_render_state_get(render, GHOSTTY_RENDER_STATE_DATA_COLOR_FOREGROUND, &ink)
        ghostty_render_state_get(render, GHOSTTY_RENDER_STATE_DATA_COLOR_BACKGROUND, &paper)
        var dirty = GHOSTTY_RENDER_STATE_DIRTY_FALSE
        ghostty_render_state_get(render, GHOSTTY_RENDER_STATE_DATA_DIRTY, &dirty)
        let all = frame.lines.count != height || dirty == GHOSTTY_RENDER_STATE_DIRTY_FULL
        if frame.lines.count != height { frame.lines = Array(repeating: [], count: height) }
        frame.dirty = []
        frame.paper = paper.hex
        frame.x = Int(cursor.viewport_x)
        frame.y = Int(cursor.viewport_y)
        frame.cursor = cursor.visible && cursor.viewport_has_value ? Int(cursor.visual_style.rawValue) : -1
        frame.blink = cursor.blinking
        frame.bracketed = bracketed
        ghostty_terminal_get(terminal, GHOSTTY_TERMINAL_DATA_MOUSE_TRACKING, &frame.mouse)
        var buffer = [UInt8](repeating: 0, count: 256)
        var y = 0
        while y < height && ghostty_render_state_row_iterator_next(rows) {
            defer { y += 1 }
            var changed = all
            if !all { ghostty_render_state_row_get(rows, GHOSTTY_RENDER_STATE_ROW_DATA_DIRTY, &changed) }
            guard changed, ghostty_render_state_row_get(rows, GHOSTTY_RENDER_STATE_ROW_DATA_CELLS, &cells) == GHOSTTY_SUCCESS else { continue }
            var line = [VTCell]()
            line.reserveCapacity(width)
            buffer.withUnsafeMutableBufferPointer { bytes in
                var buf = GhosttyBuffer(ptr: bytes.baseAddress, cap: bytes.count, len: 0)
                while ghostty_render_state_row_cells_next(cells) {
                    var cell = VTCell()
                    var raw: GhosttyCell = 0
                    var wide = GHOSTTY_CELL_WIDE_NARROW
                    ghostty_render_state_row_cells_get(cells, GHOSTTY_RENDER_STATE_ROW_CELLS_DATA_RAW, &raw)
                    ghostty_cell_get(raw, GHOSTTY_CELL_DATA_WIDE, &wide)
                    cell.width = wide == GHOSTTY_CELL_WIDE_WIDE ? 2 : wide == GHOSTTY_CELL_WIDE_NARROW ? 1 : 0
                    if ghostty_render_state_row_cells_get(cells, GHOSTTY_RENDER_STATE_ROW_CELLS_DATA_GRAPHEMES_UTF8, &buf) == GHOSTTY_SUCCESS {
                        cell.text = String(decoding: bytes.prefix(buf.len), as: UTF8.self)
                    }
                    var style = GhosttyStyle()
                    var fg = ink, bg = paper
                    ghostty_render_state_row_cells_get(cells, GHOSTTY_RENDER_STATE_ROW_CELLS_DATA_STYLE, &style)
                    ghostty_render_state_row_cells_get(cells, GHOSTTY_RENDER_STATE_ROW_CELLS_DATA_FG_COLOR, &fg)
                    ghostty_render_state_row_cells_get(cells, GHOSTTY_RENDER_STATE_ROW_CELLS_DATA_BG_COLOR, &bg)
                    ghostty_render_state_row_cells_get(cells, GHOSTTY_RENDER_STATE_ROW_CELLS_DATA_SELECTED, &cell.selected)
                    cell.flags = style.flags
                    if style.underline_color.tag == 2 { cell.underline = style.underline_color.value.rgb.hex }
                    if style.flags & 16 != 0 { swap(&fg, &bg) }
                    cell.ink = fg.hex
                    cell.paper = bg.hex
                    line.append(cell)
                }
            }
            if line != frame.lines[y] {
                frame.lines[y] = line
                frame.dirty.insert(y)
            }
        }
        ghostty_render_state_clean(render)
        return frame
    }

    func key(_ text: String, special: String = "", mods: UInt16 = 0, release: Bool = false, repeatKey: Bool = false) -> Data {
        let names = ["up": GHOSTTY_KEY_ARROW_UP, "down": GHOSTTY_KEY_ARROW_DOWN, "left": GHOSTTY_KEY_ARROW_LEFT,
                     "right": GHOSTTY_KEY_ARROW_RIGHT, "home": GHOSTTY_KEY_HOME, "end": GHOSTTY_KEY_END,
                     "pageUp": GHOSTTY_KEY_PAGE_UP, "pageDown": GHOSTTY_KEY_PAGE_DOWN, "enter": GHOSTTY_KEY_ENTER,
                     "tab": GHOSTTY_KEY_TAB, "backspace": GHOSTTY_KEY_BACKSPACE, "delete": GHOSTTY_KEY_DELETE,
                     "escape": GHOSTTY_KEY_ESCAPE, "insert": GHOSTTY_KEY_INSERT, " ": GHOSTTY_KEY_SPACE]
        var code = names[special] ?? names[text] ?? GHOSTTY_KEY_UNIDENTIFIED
        let scalar = text.lowercased().unicodeScalars.first?.value ?? 0
        if special.hasPrefix("f"), let n = UInt32(special.dropFirst()), (1...24).contains(n) {
            code = GhosttyKey(rawValue: GHOSTTY_KEY_F1.rawValue + n - 1)
        } else if (97...122).contains(scalar) {
            code = GhosttyKey(rawValue: GHOSTTY_KEY_A.rawValue + scalar - 97)
        } else if (48...57).contains(scalar) {
            code = GhosttyKey(rawValue: GHOSTTY_KEY_DIGIT_0.rawValue + scalar - 48)
        }
        var event: GhosttyKeyEvent?
        guard ghostty_key_event_new(nil, &event) == GHOSTTY_SUCCESS else { return Data() }
        defer { ghostty_key_event_free(event) }
        ghostty_key_encoder_set_from_terminal(keys, terminal)
        var alt = GHOSTTY_OPTION_AS_ALT_TRUE
        ghostty_key_encoder_set(keys, GHOSTTY_KEY_ENCODER_OPT_MACOS_OPTION_AS_ALT, &alt)
        ghostty_key_event_set_key(event, code)
        ghostty_key_event_set_action(event, release ? GHOSTTY_KEY_ACTION_RELEASE : repeatKey ? GHOSTTY_KEY_ACTION_REPEAT : GHOSTTY_KEY_ACTION_PRESS)
        ghostty_key_event_set_mods(event, mods)
        ghostty_key_event_set_unshifted_codepoint(event, scalar)
        return Array(text.utf8).withUnsafeBufferPointer { input in
            ghostty_key_event_set_utf8(event, GhosttyString(ptr: input.baseAddress, len: input.count))
            defer { ghostty_key_event_set_utf8(event, GhosttyString()) }
            var bytes = [UInt8](repeating: 0, count: input.count + 128)
            var n = 0
            guard ghostty_key_encoder_encode(keys, event, &bytes, bytes.count, &n) == GHOSTTY_SUCCESS else { return Data() }
            return Data(bytes.prefix(n))
        }
    }

    func paste(_ text: String, confirmed: Bool = false) -> Data? {
        let bracket = bracketed
        guard text.utf8.count <= 1_048_576 else { return nil }
        var input = text.utf8CString
        return input.withUnsafeMutableBufferPointer { ptr in
            let n = ptr.count - 1
            guard confirmed || bracket || ghostty_paste_is_safe(ptr.baseAddress, n) else { return nil }
            var out = [UInt8](repeating: 0, count: n + 16)
            var count = 0
            guard ghostty_paste_encode(ptr.baseAddress, n, bracket, &out, out.count, &count) == GHOSTTY_SUCCESS else { return nil }
            return Data(out.prefix(count))
        }
    }

    func pointer(x: Int, y: Int, button: Int, motion: Bool = false, up: Bool = false, mods: UInt16 = 0) -> Data {
        var event: GhosttyMouseEvent?
        guard ghostty_mouse_event_new(nil, &event) == GHOSTTY_SUCCESS else { return Data() }
        defer { ghostty_mouse_event_free(event) }
        ghostty_mouse_encoder_set_from_terminal(mouse, terminal)
        var size = GhosttyMouseEncoderSize()
        size.size = MemoryLayout.size(ofValue: size)
        size.cell_width = 8
        size.cell_height = 18
        size.screen_width = UInt32(width * 8)
        size.screen_height = UInt32(height * 18)
        ghostty_mouse_encoder_set(mouse, GHOSTTY_MOUSE_ENCODER_OPT_SIZE, &size)
        var pressed = motion && button != 0
        ghostty_mouse_encoder_set(mouse, GHOSTTY_MOUSE_ENCODER_OPT_ANY_BUTTON_PRESSED, &pressed)
        ghostty_mouse_event_set_action(event, motion ? GHOSTTY_MOUSE_ACTION_MOTION : up ? GHOSTTY_MOUSE_ACTION_RELEASE : GHOSTTY_MOUSE_ACTION_PRESS)
        let buttons = [GHOSTTY_MOUSE_BUTTON_LEFT, GHOSTTY_MOUSE_BUTTON_RIGHT, GHOSTTY_MOUSE_BUTTON_MIDDLE,
                       GHOSTTY_MOUSE_BUTTON_FOUR, GHOSTTY_MOUSE_BUTTON_FIVE]
        if (1...5).contains(button) { ghostty_mouse_event_set_button(event, buttons[button - 1]) }
        ghostty_mouse_event_set_position(event, GhosttyMousePosition(x: Float(x * 8 + 4), y: Float(y * 18 + 9)))
        ghostty_mouse_event_set_mods(event, mods)
        var out = [UInt8](repeating: 0, count: 128)
        var count = 0
        guard ghostty_mouse_encoder_encode(mouse, event, &out, out.count, &count) == GHOSTTY_SUCCESS else { return Data() }
        return Data(out.prefix(count))
    }

    private func ref(_ x: Int, _ y: Int) -> GhosttyGridRef? {
        guard (0..<width).contains(x), (0..<height).contains(y) else { return nil }
        var point = GhosttyPoint()
        point.tag = GHOSTTY_POINT_TAG_VIEWPORT
        point.value.coordinate = GhosttyPointCoordinate(x: UInt16(x), y: UInt32(y))
        var value = GhosttyGridRef()
        return ghostty_terminal_grid_ref(terminal, point, &value) == GHOSTTY_SUCCESS ? value : nil
    }

    func uri(_ x: Int, _ y: Int) -> String? {
        guard var value = ref(x, y) else { return nil }
        var out = [UInt8](repeating: 0, count: 4096)
        var size = 0
        guard ghostty_grid_ref_hyperlink_uri(&value, &out, out.count, &size) == GHOSTTY_SUCCESS else { return nil }
        return String(bytes: out.prefix(size), encoding: .utf8)
    }

    func clearSelection() { ghostty_terminal_set(terminal, GHOSTTY_TERMINAL_OPT_SELECTION, nil) }

    func select(_ x: Int, _ y: Int, to col: Int, _ row: Int, clicks: Int = 1, block: Bool = false) -> String? {
        guard let first = ref(x, y), let last = ref(col, row) else { return nil }
        var range = GhosttySelection(start: first, end: last, rectangle: block)
        if clicks == 2 {
            var opt = GhosttyTerminalSelectWordOptions()
            opt.size = MemoryLayout.size(ofValue: opt)
            opt.ref = first
            guard ghostty_terminal_select_word(terminal, &opt, &range) == GHOSTTY_SUCCESS else { return nil }
        } else if clicks >= 3 {
            var opt = GhosttyTerminalSelectLineOptions()
            opt.size = MemoryLayout.size(ofValue: opt)
            opt.ref = first
            guard ghostty_terminal_select_line(terminal, &opt, &range) == GHOSTTY_SUCCESS else { return nil }
        }
        guard ghostty_terminal_set(terminal, GHOSTTY_TERMINAL_OPT_SELECTION, &range) == GHOSTTY_SUCCESS else { return nil }
        var formatter: GhosttyFormatter?
        guard ghostty_formatter_terminal_new(nil, &formatter, terminal) == GHOSTTY_SUCCESS else { return nil }
        defer { ghostty_formatter_free(formatter) }
        guard ghostty_formatter_set(formatter, GHOSTTY_FORMATTER_OPT_SELECTION, &range) == GHOSTTY_SUCCESS else { return nil }
        var unwrap = !block
        ghostty_formatter_set(formatter, GHOSTTY_FORMATTER_OPT_UNWRAP, &unwrap)
        var out = [UInt8](repeating: 0, count: 262144)
        var written = 0
        guard ghostty_formatter_format_buf(formatter, &out, out.count, &written) == GHOSTTY_SUCCESS else { return nil }
        return String(decoding: out.prefix(written), as: UTF8.self)
    }

    func find(_ query: String) -> Int {
        clearSelection()
        guard !query.isEmpty, query.utf8.count <= 1024 else { return 0 }
        let set = Array(query.utf8).withUnsafeBufferPointer { bytes in
            var needle = GhosttyString(ptr: bytes.baseAddress, len: bytes.count)
            return ghostty_search_set(search, GHOSTTY_SEARCH_OPT_NEEDLE, &needle)
        }
        var count = 0
        guard set == GHOSTTY_SUCCESS, ghostty_search_run(search) == GHOSTTY_SUCCESS else { return 0 }
        ghostty_search_get(search, GHOSTTY_SEARCH_DATA_TOTAL_MATCHES, &count)
        var range = GhosttySelection()
        if count > 0, ghostty_search_select_next(search) == GHOSTTY_SUCCESS,
           ghostty_search_get(search, GHOSTTY_SEARCH_DATA_SELECTED_MATCH, &range) == GHOSTTY_SUCCESS {
            ghostty_terminal_set(terminal, GHOSTTY_TERMINAL_OPT_SELECTION, &range)
        }
        return count
    }
}
#endif
