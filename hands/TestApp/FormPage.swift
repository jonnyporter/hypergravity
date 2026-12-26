import AppKit

final class FormPage: Page, NSTextFieldDelegate, NSTextViewDelegate {
    let name = NSTextField(), email = NSTextField(), amount = NSTextField(string: "0"), secret = NSSecureTextField()
    let notes = NSTextView()
    private let category = NSPopUpButton(), city = NSComboBox()
    private let paid = NSButton(checkboxWithTitle: "Paid", target: nil, action: nil)
    private let once = NSButton(radioButtonWithTitle: "Once", target: nil, action: nil)
    private let monthly = NSButton(radioButtonWithTitle: "Monthly", target: nil, action: nil)
    private let priority = NSSlider(value: 3, minValue: 0, maxValue: 10, target: nil, action: nil)
    private let copies = NSStepper()
    private var status: NSTextField!
    /// What the app itself believes. It learns of a text only when somebody has left the field, as many apps do.
    private var known: [String: String] = ["Amount": "0"]

    override init(frame: NSRect) {
        super.init(frame: NSRect(x: 0, y: 0, width: 500, height: 430))
        build()
    }

    required init?(coder: NSCoder) { nil }

    private func build() {
        for (index, (text, field)) in [("Name:", name), ("Email:", email), ("Amount:", amount), ("Password:", secret)].enumerated() {
            let y = CGFloat(14 + index * 30)
            label(text, 16, y + 2, 72)
            field.frame = NSRect(x: 92, y: y, width: 180, height: 22)
            field.delegate = self
            field.identifier = NSUserInterfaceItemIdentifier(String(text.dropLast()))
            addSubview(field)
        }
        secret.stringValue = "hunter2"

        label("Category:", 290, 16, 70)
        category.frame = NSRect(x: 362, y: 11, width: 120, height: 26)
        category.addItems(withTitles: ["Travel", "Food", "Tools"])
        category.target = self
        category.action = #selector(changed)
        label("City:", 290, 46, 70)
        city.frame = NSRect(x: 362, y: 42, width: 120, height: 26)
        city.addItems(withObjectValues: ["Berlin", "Lisbon", "Oslo"])
        city.setAccessibilityLabel("City")
        paid.frame = NSRect(x: 290, y: 76, width: 70, height: 20)
        once.frame = NSRect(x: 362, y: 76, width: 60, height: 20)
        monthly.frame = NSRect(x: 422, y: 76, width: 74, height: 20)
        once.state = .on
        for box in [paid, once, monthly] {
            box.target = self
            box.action = #selector(changed)
        }
        priority.frame = NSRect(x: 362, y: 104, width: 90, height: 24)
        priority.setAccessibilityLabel("Priority")
        priority.target = self
        priority.action = #selector(changed)
        copies.frame = NSRect(x: 462, y: 102, width: 18, height: 26)
        copies.setAccessibilityLabel("Copies")
        copies.target = self
        copies.action = #selector(changed)
        [category, city, paid, once, monthly, priority, copies].forEach(addSubview)
        label("Priority:", 290, 106, 70)

        label("Notes:", 16, 146, 72)
        let scroll = NSScrollView(frame: NSRect(x: 92, y: 144, width: 390, height: 110))
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        notes.frame = NSRect(x: 0, y: 0, width: 375, height: 110)
        notes.isVerticallyResizable = true
        notes.autoresizingMask = [.width]
        notes.isRichText = false
        notes.allowsUndo = true
        notes.isAutomaticSpellingCorrectionEnabled = false
        notes.setAccessibilityLabel("Notes")
        notes.delegate = self
        scroll.documentView = notes
        addSubview(scroll)

        addSubview(Press("Save…", NSRect(x: 12, y: 268, width: 90, height: 28)) { [weak self] in self?.save(nil) })
        addSubview(Press("Send", NSRect(x: 104, y: 268, width: 80, height: 28)) { [weak self] in self?.send(nil) })
        addSubview(Press("Delete…", NSRect(x: 186, y: 268, width: 90, height: 28)) { [weak self] in self?.delete() })
        addSubview(Press("Reset…", NSRect(x: 278, y: 268, width: 90, height: 28)) { [weak self] in self?.reset() })
        let gear = Press("", NSRect(x: 372, y: 268, width: 34, height: 28)) { [weak self] in self?.tell("Pressed the gear") }
        gear.image = NSImage(size: NSSize(width: 14, height: 14), flipped: false) { area in
            NSColor.labelColor.setStroke()
            NSBezierPath(ovalIn: area.insetBy(dx: 2, dy: 2)).stroke()
            return true
        }
        gear.imagePosition = .imageOnly
        addSubview(gear)
        let off = Press("Pay", NSRect(x: 408, y: 268, width: 74, height: 28)) {}
        off.isEnabled = false
        addSubview(off)
        addSubview(Press("Does nothing", NSRect(x: 12, y: 300, width: 120, height: 28)) {})
        addSubview(Press("Slow", NSRect(x: 134, y: 300, width: 80, height: 28)) { [weak self] in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { MainActor.assumeIsolated { self?.tell("Slow is done") } }
        })
        addSubview(Press("Load", NSRect(x: 216, y: 300, width: 80, height: 28)) { [weak self] in
            DispatchQueue.main.asyncAfter(deadline: .now() + 2.2) { MainActor.assumeIsolated { self?.tell("Loaded 12 rows") } }
        })
        status = label("Nothing saved yet", 16, 340, 460)
        status.identifier = NSUserInterfaceItemIdentifier("status")
    }

    private func tell(_ text: String) {
        status.stringValue = text
        Report.did("said", ["what": text])
    }

    func state() -> [String: Any] {
        [
            "known": known, "name": name.stringValue, "email": email.stringValue, "amount": amount.stringValue,
            "secret": secret.stringValue, "notes": notes.string, "category": category.titleOfSelectedItem ?? "",
            "city": city.stringValue, "paid": paid.state == .on, "monthly": monthly.state == .on,
            "priority": priority.doubleValue, "copies": copies.doubleValue, "status": status.stringValue,
        ]
    }

    @objc private func changed(_ sender: NSControl) { Report.did("changed", ["what": sender.accessibilityLabel() ?? "", "to": sender.stringValue]) }

    // MARK: Texts

    func controlTextDidEndEditing(_ notification: Notification) {
        guard let field = notification.object as? NSTextField, field !== secret, let id = field.identifier?.rawValue else { return }
        // Takes back what is not a number, without a word, like many apps.
        if id == "Amount", Double(field.stringValue) == nil { field.stringValue = known[id] ?? "0" }
        known[id] = field.stringValue
        Report.did("left", ["what": id, "with": field.stringValue])
    }

    func textDidChange(_ notification: Notification) { Report.did("typed", ["length": notes.string.count]) }

    // MARK: Buttons

    @objc func send(_ sender: Any?) {
        window?.makeFirstResponder(nil)
        status.stringValue = "Sent to \(known["Email"] ?? "nobody")"
        Report.did("sent", ["to": known["Email"] ?? "", "name": known["Name"] ?? "", "amount": known["Amount"] ?? "", "notes": notes.string])
    }

    @objc func save(_ sender: Any?) {
        guard let window, window.attachedSheet == nil else { return }
        window.makeFirstResponder(nil)
        let sheet = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 320, height: 130), styleMask: [.titled], backing: .buffered, defer: false)
        sheet.isReleasedWhenClosed = false
        let page = Page(frame: NSRect(x: 0, y: 0, width: 320, height: 130))
        page.label("Save as:", 16, 24, 60)
        let field = NSTextField(string: "Untitled")
        field.frame = NSRect(x: 84, y: 22, width: 216, height: 22)
        field.setAccessibilityLabel("Save as")
        page.addSubview(field)
        let cancel = Press("Cancel", NSRect(x: 116, y: 80, width: 90, height: 28)) { [weak window, weak sheet] in
            if let sheet { window?.endSheet(sheet, returnCode: .cancel) }
        }
        cancel.keyEquivalent = "\u{1b}"
        let save = Press("Save", NSRect(x: 210, y: 80, width: 90, height: 28)) { [weak window, weak sheet] in
            if let sheet { window?.endSheet(sheet, returnCode: .OK) }
        }
        save.keyEquivalent = "\r"
        page.addSubview(cancel)
        page.addSubview(save)
        sheet.contentView = page
        window.beginSheet(sheet) { [weak self] answer in
            guard let self else { return }
            guard answer == .OK else { return self.tell("Not saved") }
            self.status.stringValue = "Saved as \(field.stringValue)"
            Report.did("saved", ["as": field.stringValue].merging(self.known) { old, _ in old })
        }
    }

    /// Asks in a sheet.
    private func delete() {
        guard let window else { return }
        let alert = NSAlert()
        alert.messageText = "Delete this expense?"
        alert.informativeText = "This cannot be undone."
        alert.addButton(withTitle: "Delete")
        alert.addButton(withTitle: "Keep")
        alert.beginSheetModal(for: window) { [weak self] answer in
            self?.tell(answer == .alertFirstButtonReturn ? "Deleted" : "Kept")
        }
    }

    /// Asks in a window of its own that holds up the whole app. A real alert would open in the middle of the screen,
    /// in front of what the person does.
    private func reset() {
        guard let window else { return }
        let asked = NSPanel(
            contentRect: NSRect(x: window.frame.minX + 100, y: window.frame.minY + 160, width: 300, height: 110),
            styleMask: [.titled], backing: .buffered, defer: false
        )
        asked.isReleasedWhenClosed = false
        asked.animationBehavior = .none
        asked.level = window.level
        let page = Page(frame: NSRect(x: 0, y: 0, width: 300, height: 110))
        page.label("Reset everything?", 16, 20, 260)
        let cancel = Press("Cancel", NSRect(x: 96, y: 66, width: 90, height: 28)) { NSApp.stopModal(withCode: .cancel) }
        cancel.keyEquivalent = "\u{1b}"
        let reset = Press("Reset", NSRect(x: 190, y: 66, width: 90, height: 28)) { NSApp.stopModal(withCode: .OK) }
        reset.keyEquivalent = "\r"
        page.addSubview(cancel)
        page.addSubview(reset)
        asked.contentView = page
        asked.order(.above, relativeTo: window.windowNumber)
        let answer = NSApp.runModal(for: asked)
        asked.orderOut(nil)
        tell(answer == .OK ? "Reset" : "Not reset")
    }
}
