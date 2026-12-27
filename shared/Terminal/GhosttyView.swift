#if canImport(GhosttyVt)
import SwiftUI

enum VTLink: Equatable {
    case web(URL)
    case file(String, Int)

    static func target(_ value: String) -> VTLink? {
        guard !value.isEmpty, value.utf8.count <= 4096, value.unicodeScalars.allSatisfy({
            !CharacterSet.controlCharacters.contains($0) && !$0.properties.isWhitespace &&
            $0.properties.generalCategory != .format
        }) else { return nil }
        if let u = URL(string: value), ["http", "https"].contains(u.scheme?.lowercased() ?? ""),
           u.user == nil, u.password == nil, u.host?.isEmpty == false {
            return .web(u)
        }
        let parts = value.split(separator: ":", omittingEmptySubsequences: false)
        guard parts.count == 2, let n = Int(parts[1]), (1...10_000_000).contains(n),
              !parts[0].isEmpty, !parts[0].hasPrefix("/"), !parts[0].hasPrefix("~"),
              !parts[0].split(separator: "/").contains("..") else { return nil }
        return .file(String(parts[0]), n)
    }
}

private struct FileHandler: EnvironmentKey {
    static let defaultValue: (String, Int) -> Void = { _, _ in }
}

extension EnvironmentValues {
    var terminalOpenFile: (String, Int) -> Void {
        get { self[FileHandler.self] }
        set { self[FileHandler.self] = newValue }
    }
}

private struct Layout: Equatable, Sendable {
    var bounds: CGSize
    var font: CGFloat
    var scale: CGFloat
    var paper: UInt32 = 0x0a0a0e
    var cell: CGSize {
        CGSize(width: ceil(font * 0.6 * scale) / scale, height: ceil(font * 1.4))
    }
    var columns: Int { min(512, max(20, Int(bounds.width / cell.width))) }
    var rows: Int { min(256, max(4, Int(bounds.height / cell.height))) }
}

/// The worker has no connection to a socket. Only explicit input events can return bytes.
private final class VTWorker: @unchecked Sendable {
    let queue = DispatchQueue(label: "Terminal rendering", qos: .userInitiated)
    var grid: VTGrid?
    var canvas: VTCanvas?
    var layout: Layout?
    var consumed = 0
    var tail = Data()

    func update(_ data: Data, offset: Int, layout next: Layout) {
        let start = consumed - offset
        let valid = start >= tail.count && start <= data.count &&
            data.dropFirst(max(0, start - tail.count)).prefix(tail.count).elementsEqual(tail)
        if grid == nil || !valid {
            grid = VTGrid(next.columns, next.rows)
            grid?.setPaper(next.paper)
        }
        if layout != next {
            grid?.resize(next.columns, next.rows)
            grid?.setPaper(next.paper)
            canvas = VTCanvas(size: next.font, scale: next.scale)
            layout = next
        }
        if let grid, !data.isEmpty { grid.feed(data.dropFirst(valid ? start : 0)) }
        consumed = offset + data.count
        tail = Data(data.suffix(64))
    }
}

@MainActor
final class VTDisplay: ObservableObject {
    @Published var image: CGImage?
    @Published var font: CGFloat = 13
    @Published var pasteReview: String?
    @Published var linkReview: URL?
    @Published var finding = false
    @Published var matches = 0
    @Published var marked = ""
    var lines: [String] = []
    var selection: String?
    var mouse = false
    var config: TerminalRendererConfig?
    var openFile: (String, Int) -> Void = { _, _ in }
    private let worker = VTWorker()
    private var layout: Layout?
    private var drawing = false, requested = false, blink = false, cursorOn = true
    var cell: CGSize { layout?.cell ?? CGSize(width: 8, height: 18) }
    var editable: Bool { config?.isEditable == true }

    func update(_ value: TerminalRendererConfig, size: CGSize, scale: CGFloat) {
        let back = ColorStore.shared.palette.background
        let paper = [back.red, back.green, back.blue].reduce(UInt32(0)) { $0 << 8 | UInt32(($1 * 255).rounded()) }
        let next = Layout(bounds: size, font: font, scale: scale, paper: paper)
        let needsSize = layout?.columns != next.columns || layout?.rows != next.rows || !editable
        config = value
        layout = next
        if needsSize && editable { value.onResize(next.columns, next.rows) }
        cursorOn = true
        draw()
    }

    func tick(reduced: Bool) {
        guard blink else { return }
        if reduced && cursorOn { return }
        cursorOn = reduced || !cursorOn
        draw()
    }

    private func draw() {
        guard let config, let layout else { return }
        guard !drawing else { requested = true; return }
        drawing = true
        let data = config.output, offset = config.outputOffset, visible = cursorOn, typing = config.isEditable
        worker.queue.async { [weak self, worker] in
            worker.update(data, offset: offset, layout: layout)
            let frame = worker.grid?.snapshot() ?? VTFrame()
            // Output of a shell that has ended gets no cursor, which would say one can type.
            let image = worker.canvas?.draw(frame, bounds: layout.bounds, cursorOn: typing && (visible || !frame.blink))
            let text = frame.text
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.drawing = false
                self.mouse = frame.mouse
                self.blink = frame.blink
                if self.lines != text {
                    let new = frame.dirty.compactMap { text.indices.contains($0) ? text[$0] : nil }.last { !$0.isEmpty }
                    if let new, !self.lines.isEmpty { self.announce(new) }
                    self.lines = text
                }
                self.image = image
                if self.requested { self.requested = false; self.draw() }
            }
        }
    }

    private var lastNotice = Date.distantPast
    private func announce(_ text: String) {
        guard Date().timeIntervalSince(lastNotice) > 1 else { return }
        lastNotice = Date()
        #if os(macOS)
        if NSWorkspace.shared.isVoiceOverEnabled, let window = NSApp.keyWindow {
            NSAccessibility.post(element: window, notification: .announcementRequested,
                                 userInfo: [.announcement: String(text.prefix(240)), .priority: NSAccessibilityPriorityLevel.low.rawValue])
        }
        #else
        if UIAccessibility.isVoiceOverRunning { UIAccessibility.post(notification: .announcement, argument: String(text.prefix(240))) }
        #endif
    }

    private func use<T: Sendable>(_ job: @escaping @Sendable (VTGrid) -> T, then: @escaping @MainActor (T) -> Void) {
        worker.queue.async { [weak self, worker] in
            guard let grid = worker.grid else { return }
            let result = job(grid)
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                then(result)
                self.draw()
            }
        }
    }

    private func send(_ data: Data) {
        guard editable, !data.isEmpty else { return }
        config?.onInput(data)
    }

    func key(_ text: String, special: String = "", mods: UInt16 = 0, release: Bool = false, repeated: Bool = false) {
        guard editable else { return }
        use({ grid in
            grid.scroll(nil)
            return grid.key(text, special: special, mods: mods, release: release, repeatKey: repeated)
        }, then: { [weak self] in self?.send($0) })
    }

    func paste(_ text: String, confirmed: Bool = false) {
        guard editable, text.utf8.count <= 1_048_576 else { return }
        use({ $0.paste(text, confirmed: confirmed) }, then: { [weak self] data in
            if let data { self?.send(data) }
            else if !confirmed { self?.pasteReview = text }
        })
    }

    func clear() {
        use({ $0.feed(Data("\u{1b}[3J\u{1b}[2J\u{1b}[H".utf8)) }, then: { _ in })
        clearSelection()
    }

    func find(_ query: String) {
        selectionChanged(nil)
        use({ $0.find(query) }, then: { [weak self] in self?.matches = $0 })
    }

    private func position(_ point: CGPoint) -> (Int, Int) {
        let x = min((layout?.columns ?? 1) - 1, max(0, Int(point.x / cell.width)))
        let y = min((layout?.rows ?? 1) - 1, max(0, Int(point.y / cell.height)))
        return (x, y)
    }

    func point(_ p: CGPoint, button: Int, motion: Bool = false, up: Bool = false, mods: UInt16 = 0) {
        let (x,y) = position(p)
        use({ $0.pointer(x: x, y: y, button: button, motion: motion, up: up, mods: mods) },
            then: { [weak self] in self?.send($0) })
    }

    func scroll(_ delta: Int) { use({ $0.scroll(delta) }, then: { _ in }) }

    func select(_ from: CGPoint, _ to: CGPoint, clicks: Int = 1, block: Bool = false) {
        let (x,y) = position(from), (col,row) = position(to)
        use({ $0.select(x, y, to: col, row, clicks: clicks, block: block) },
            then: { [weak self] in self?.selectionChanged($0) })
    }

    func clearSelection() {
        selectionChanged(nil)
        use({ $0.clearSelection() }, then: { _ in })
    }

    private func selectionChanged(_ text: String?) {
        selection = text
        config?.onSelectionChange(text)
    }

    func open(_ point: CGPoint) {
        let (x,y) = position(point)
        use({ grid -> String? in
            if let uri = grid.uri(x,y) { return uri }
            let frame = grid.snapshot()
            guard frame.lines.indices.contains(y) else { return nil }
            let row = frame.lines[y]
            guard row.indices.contains(x) else { return nil }
            func space(_ i: Int) -> Bool { row[i].width > 0 && (row[i].text.isEmpty || row[i].text == " ") }
            var a = x, b = x
            while a > 0 && !space(a - 1) { a -= 1 }
            while b + 1 < row.count && !space(b + 1) { b += 1 }
            return row[a...b].map(\.text).joined()
        }, then: { [weak self] value in
            guard let value, let target = VTLink.target(value) else { return }
            switch target {
            case let .web(url): self?.linkReview = url
            case let .file(path, n): self?.openFile(path, n)
            }
        })
    }
}

struct GhosttyView: TerminalRenderer {
    let config: TerminalRendererConfig
    var body: some View { VTPanel(config: config).id(config.sessionKey) }
}

private struct VTPanel: View {
    let config: TerminalRendererConfig
    @StateObject private var display = VTDisplay()
    @State private var query = ""
    @FocusState private var searchFocus: Bool
    @Environment(\.displayScale) private var scale
    @Environment(\.accessibilityReduceMotion) private var reduced
    @Environment(\.terminalOpenFile) private var openFile
    @Environment(\.openURL) private var openURL

    var body: some View {
        GeometryReader { proxy in
            ZStack(alignment: .topLeading) {
                HG.background
                if let image = display.image {
                    Image(decorative: image, scale: scale).interpolation(.none)
                        .accessibilityRepresentation {
                            VStack {
                                ForEach(display.lines.indices, id: \.self) { i in
                                    Text(verbatim: display.lines[i])
                                }
                            }
                        }
                }
                VTInput(display: display, focus: config.focusTrigger, editable: config.isEditable)
                if !display.marked.isEmpty { Text(verbatim: display.marked).background(HG.raised) }
                if display.finding {
                    HStack {
                        TextField(Copy.Screen.labelFind, text: $query).focused($searchFocus) // words: draft
                            .onSubmit { display.find(query) }
                        Text("\(display.matches)")
                        IconButton(.close, Copy.Terminal.close, size: Sized.iconSmall) { display.find(""); display.finding = false }
                    }.padding(6).background(HG.raised).onAppear { searchFocus = true }
                }
            }
            .clipped()
            .onAppear { _ = HGFonts.register; refresh(proxy.size) }
            .onChange(of: proxy.size) { _, size in refresh(size) }
            .onChange(of: config.output) { _, _ in refresh(proxy.size) }
            .onChange(of: config.outputOffset) { _, _ in refresh(proxy.size) }
            .onChange(of: config.isEditable) { _, _ in refresh(proxy.size) }
            .onChange(of: display.font) { _, _ in refresh(proxy.size) }
            .onChange(of: scale) { _, _ in refresh(proxy.size) }
        }
        .padding(.horizontal, 12)
        .background(HG.background)
        .task(id: reduced) {
            while !Task.isCancelled {
                do { try await Task.sleep(for: .milliseconds(550)) } catch { return }
                display.tick(reduced: reduced)
            }
        }
        .sheet(isPresented: Binding(get: { display.pasteReview != nil }, set: { if !$0 { display.pasteReview = nil } })) {
            VStack {
                ScrollView { Text(verbatim: display.pasteReview ?? "").textSelection(.enabled) }
                HStack {
                    Button(Copy.Files.cancel) { display.pasteReview = nil }
                    Button(Copy.Files.paste) {
                        if let text = display.pasteReview { display.paste(text, confirmed: true) }
                        display.pasteReview = nil
                    }
                }
            }.padding().frame(minWidth: 300, minHeight: 180)
        }
        .alert(Copy.Screen.labelOpenAddress, isPresented: Binding(get: { display.linkReview != nil }, set: { if !$0 { display.linkReview = nil } }), presenting: display.linkReview) { url in // words: draft
            Button(Copy.Files.cancel, role: .cancel) {}
            Button(Copy.Actions.open) { openURL(url) }
        } message: { url in Text(verbatim: url.absoluteString) }
    }

    private func refresh(_ size: CGSize) {
        display.openFile = openFile
        display.update(config, size: size, scale: scale)
    }
}
#endif
