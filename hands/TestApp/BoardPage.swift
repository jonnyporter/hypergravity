import AppKit

/// Squares that say nothing about themselves, and a card that can be dragged onto a box.
final class BoardPage: Page {
    private let board = Board(frame: NSRect(x: 12, y: 40, width: 470, height: 220))
    private let box = DropBox(frame: NSRect(x: 250, y: 280, width: 200, height: 70))

    override init(frame: NSRect) {
        super.init(frame: NSRect(x: 0, y: 0, width: 500, height: 430))
        label("Seats", 16, 14, 200)
        addSubview(board)
        addSubview(Card(frame: NSRect(x: 16, y: 280, width: 150, height: 70)))
        addSubview(box)
    }

    required init?(coder: NSCoder) { nil }

    func state() -> [String: Any] {
        ["on": board.on.sorted(), "at": board.squares.map { [$0.minX, $0.minY] }, "dropped": box.count, "last": board.last]
    }
}

/// Draws and handles the pointer itself, like a game or a drawing app. It has no words for anybody.
final class Board: NSView {
    private(set) var squares = (0..<6).map { NSRect(x: 20 + $0 * 74, y: 80, width: 50, height: 50) }
    private(set) var on = Set<Int>()
    private(set) var last = ""
    private var held: (index: Int, offset: NSPoint, moved: Bool)?

    override var isFlipped: Bool { true }
    /// As in most apps: the first press in a window that is not in use does nothing in it.
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { false }

    override func draw(_ dirtyRect: NSRect) {
        NSColor.textBackgroundColor.setFill()
        bounds.fill()
        for (index, square) in squares.enumerated() {
            (on.contains(index) ? NSColor.systemGreen : NSColor.systemGray).setFill()
            NSBezierPath(roundedRect: square, xRadius: 6, yRadius: 6).fill()
        }
    }

    private func point(_ event: NSEvent) -> NSPoint { convert(event.locationInWindow, from: nil) }

    override func mouseDown(with event: NSEvent) {
        // Simulate a drawing app that explicitly brings its document forward.
        if CommandLine.arguments.contains("--raise-on-press") { window?.orderFront(nil) }
        let at = point(event)
        last = "down \(Int(at.x)),\(Int(at.y)) clicks \(event.clickCount)"
        Report.did("board down", ["x": Int(at.x), "y": Int(at.y), "clicks": event.clickCount])
        if let index = squares.lastIndex(where: { $0.contains(at) }) {
            held = (index, NSPoint(x: at.x - squares[index].minX, y: at.y - squares[index].minY), false)
        }
    }

    override func mouseDragged(with event: NSEvent) {
        guard let held else { return }
        let at = point(event)
        squares[held.index].origin = NSPoint(x: at.x - held.offset.x, y: at.y - held.offset.y)
        self.held?.moved = true
        needsDisplay = true
    }

    override func mouseUp(with event: NSEvent) {
        guard let held else { return }
        if held.moved {
            let to = squares[held.index].origin
            Report.did("moved", ["square": held.index, "x": Int(to.x), "y": Int(to.y)])
        } else {
            if on.remove(held.index) == nil { on.insert(held.index) }
            Report.did("square", ["n": held.index, "on": on.contains(held.index)])
        }
        self.held = nil
        needsDisplay = true
    }

    override func rightMouseDown(with event: NSEvent) { Report.did("board right", ["x": Int(point(event).x)]) }
}

/// Can be dragged with the pointer, but only inside this app.
final class Card: NSView, NSDraggingSource {
    static let kind = NSPasteboard.PasteboardType("net.oovra.hypergravity.hands.card")

    override init(frame: NSRect) {
        super.init(frame: frame)
        setAccessibilityElement(true)
        setAccessibilityRole(.image)
        setAccessibilityLabel("Receipt card")
    }

    required init?(coder: NSCoder) { nil }

    override func draw(_ dirtyRect: NSRect) {
        NSColor.systemYellow.setFill()
        NSBezierPath(roundedRect: bounds.insetBy(dx: 2, dy: 2), xRadius: 8, yRadius: 8).fill()
    }

    override func mouseDragged(with event: NSEvent) {
        let item = NSPasteboardItem()
        item.setString("card", forType: Self.kind)
        let dragged = NSDraggingItem(pasteboardWriter: item)
        dragged.setDraggingFrame(bounds, contents: NSImage(size: bounds.size))
        Report.did("drag began")
        beginDraggingSession(with: [dragged], event: event, source: self)
    }

    func draggingSession(_ session: NSDraggingSession, sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation {
        context == .withinApplication ? .copy : []
    }
}

final class DropBox: NSView {
    private(set) var count = 0

    override init(frame: NSRect) {
        super.init(frame: frame)
        registerForDraggedTypes([Card.kind])
        setAccessibilityElement(true)
        setAccessibilityRole(.group)
        setAccessibilityLabel("Receipts")
    }

    required init?(coder: NSCoder) { nil }

    override func draw(_ dirtyRect: NSRect) {
        NSColor.separatorColor.setStroke()
        NSBezierPath(roundedRect: bounds.insetBy(dx: 2, dy: 2), xRadius: 8, yRadius: 8).stroke()
    }

    override func draggingEntered(_ sender: any NSDraggingInfo) -> NSDragOperation { .copy }
    override func performDragOperation(_ sender: any NSDraggingInfo) -> Bool {
        count += 1
        Report.did("dropped")
        return true
    }
}
