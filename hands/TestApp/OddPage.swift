import AppKit

/// Things that go wrong easily, as they are found in real apps.
final class OddPage: Page, NSTextFieldDelegate, NSPopoverDelegate {
    private let address = NSTextField(string: "start.example.com"), clock = NSTextField(labelWithString: "0")
    private let comment = NSTextField(), single = NSTextField()
    private var total: NSTextField!
    private var popover: NSPopover?
    private var timer: Timer?
    private var ticks = 0
    private var place = "start.example.com"
    /// Where the panel for saving opens. Without a folder there is none.
    let folder: URL?

    init(folder: URL?) {
        self.folder = folder
        super.init(frame: NSRect(x: 0, y: 0, width: 500, height: 430))
        build()
    }

    required init?(coder: NSCoder) { nil }

    private func build() {
        // Goes back to where it was when somebody leaves it, and goes on only with Return, as in a browser.
        let bar = NSView(frame: NSRect(x: 0, y: 4, width: 500, height: 30))
        bar.setAccessibilityElement(true)
        bar.setAccessibilityRole(.toolbar)
        address.frame = NSRect(x: 92, y: 4, width: 280, height: 22)
        address.setAccessibilityLabel("Address")
        address.delegate = self
        bar.addSubview(address)
        addSubview(bar)

        // Secrets that no attribute calls a secret.
        label("API key:", 16, 44, 72)
        let key = field("sk-live-999", 92, 42)
        key.isEditable = false
        label("Password:", 290, 44, 70)
        label("open-text-77", 362, 44, 120)
        field("plain-hunter", 92, 70).placeholderString = "Password"
        label("סיסמה", 456, 72, 40)
        field("hebrew-hunter", 290, 70, 160)
        label("الاسم", 456, 102, 40)
        field("Jane", 290, 100, 160)
        label("Reference:", 16, 102, 72)
        let fixed = field("R-2041", 92, 100)
        fixed.isEditable = false

        label("Clock:", 16, 132, 72)
        clock.frame = NSRect(x: 92, y: 132, width: 100, height: 18)
        addSubview(clock)
        total = label("Total: $10.00", 290, 132, 180)
        label("For the garden", 290, 152, 180)
        addSubview(Press("Confirm", NSRect(x: 12, y: 160, width: 100, height: 28)) { [weak self] in Report.did("confirmed", ["total": self?.total.stringValue ?? ""]) })
        let note = Press("Add a comment", NSRect(x: 114, y: 160, width: 140, height: 28)) { [weak self] in self?.showPopover() }
        addSubview(note)
        if folder != nil { addSubview(Press("Save to a file…", NSRect(x: 256, y: 160, width: 140, height: 28)) { [weak self] in self?.savePanel() }) }
        addSubview(Shy(frame: NSRect(x: 12, y: 200, width: 470, height: 170)))
        let message = Message(frame: NSRect(x: 12, y: 380, width: 470, height: 40))
        message.setAccessibilityLabel("Message")
        addSubview(message)
    }

    @discardableResult
    private func field(_ text: String, _ x: CGFloat, _ y: CGFloat, _ width: CGFloat = 180) -> NSTextField {
        let made = NSTextField(string: text)
        made.frame = NSRect(x: x, y: y, width: width, height: 22)
        addSubview(made)
        return made
    }

    /// It ticks only while somebody could see it.
    override func viewDidMoveToWindow() {
        timer?.invalidate()
        timer = nil
        guard window != nil else { return }
        timer = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self else { return }
                self.ticks += 1
                self.clock.stringValue = "\(self.ticks)"
            }
        }
    }

    func state() -> [String: Any] { ["address": address.stringValue, "place": place, "popover": popover?.isShown ?? false, "comment": comment.stringValue] }

    func set(total: String) { self.total.stringValue = total }

    func controlTextDidEndEditing(_ notification: Notification) {
        guard notification.object as? NSTextField === address else { return }
        if notification.userInfo?["NSTextMovement"] as? Int == NSTextMovement.return.rawValue {
            place = address.stringValue
            Report.did("went", ["to": place])
        } else {
            address.stringValue = place
        }
    }

    // MARK: A popover that closes with any click beside it

    private func showPopover() {
        let page = Page(frame: NSRect(x: 0, y: 0, width: 220, height: 80))
        comment.frame = NSRect(x: 12, y: 12, width: 196, height: 22)
        comment.setAccessibilityLabel("Comment")
        page.addSubview(comment)
        page.addSubview(Press("Add", NSRect(x: 130, y: 44, width: 78, height: 28)) { [weak self] in Report.did("comment", ["text": self?.comment.stringValue ?? ""]) })
        let holder = NSViewController()
        holder.view = page
        let made = NSPopover()
        made.contentViewController = holder
        made.behavior = .transient
        made.animates = false
        made.delegate = self
        popover = made
        made.show(relativeTo: NSRect(x: 114, y: 160, width: 140, height: 28), of: self, preferredEdge: .maxY)
    }

    /// Says also what closed it, because many things can.
    func popoverDidClose(_ notification: Notification) {
        let calls = Thread.callStackSymbols.compactMap { $0.split(separator: " ", maxSplits: 3, omittingEmptySubsequences: true).last }.dropFirst()
        Report.did("popover closed", ["by": calls.prefix(16).joined(separator: " < ").prefix(900).description])
    }

    // MARK: The panel of macOS

    private func savePanel() {
        guard let window, let folder else { return }
        let panel = NSSavePanel()
        panel.directoryURL = folder
        panel.nameFieldStringValue = "Untitled.txt"
        panel.beginSheetModal(for: window) { answer in
            Report.did("panel closed", ["to": answer == .OK ? panel.url?.lastPathComponent ?? "" : ""])
        }
    }
}

/// The field of an app for messages. It takes only keys, and Return sends what is in it.
final class Message: NSTextView {
    override func setAccessibilitySelectedText(_ text: String?) {}
    override func setAccessibilityValue(_ value: Any?) {}

    override func insertNewline(_ sender: Any?) {
        Report.did("message", ["text": string])
        string = ""
    }
}

/// Says what is in it only after somebody asked the app for more, as Firefox does and apps with a browser inside.
final class Shy: NSView {
    static var isAsked = false

    override var isFlipped: Bool { true }

    override init(frame: NSRect) {
        super.init(frame: frame)
        setAccessibilityElement(true)
        setAccessibilityRole(.group)
        addSubview(Press("Hidden at first", NSRect(x: 10, y: 10, width: 160, height: 28)) { Report.did("pressed", ["what": "Hidden at first"]) })
    }

    required init?(coder: NSCoder) { nil }

    override func accessibilityChildren() -> [Any]? { Self.isAsked ? super.accessibilityChildren() : [] }
}
