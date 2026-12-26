import AppKit

final class TablePage: Page, NSTableViewDataSource, NSTableViewDelegate {
    private let table = NSTableView()
    private let customers = ["Fenwick", "Marlow", "Ashdown", "Lakeside", "Granite"]
    private var done = Set<Int>()
    private let rows: Int

    init(rows: Int) {
        self.rows = rows
        super.init(frame: NSRect(x: 0, y: 0, width: 500, height: 430))
        for (id, title, width) in [("done", "Done", 44.0), ("number", "Number", 80), ("customer", "Customer", 180), ("amount", "Amount", 100)] {
            let column = NSTableColumn(identifier: NSUserInterfaceItemIdentifier(id))
            column.title = title
            column.width = width
            table.addTableColumn(column)
        }
        table.dataSource = self
        table.delegate = self
        table.setAccessibilityLabel("Invoices")
        table.target = self
        table.doubleAction = #selector(opened)
        let menu = NSMenu()
        for title in ["Mark as paid", "Copy number", "Delete invoice"] {
            let item = NSMenuItem(title: title, action: #selector(picked), keyEquivalent: "")
            item.target = self
            menu.addItem(item)
        }
        table.menu = menu
        let scroll = NSScrollView(frame: NSRect(x: 12, y: 12, width: 470, height: 340))
        scroll.hasVerticalScroller = true
        scroll.documentView = table
        addSubview(scroll)
    }

    required init?(coder: NSCoder) { nil }

    func state() -> [String: Any] {
        let seen = table.rows(in: table.visibleRect)
        return ["selected": table.selectedRow, "first": seen.location, "last": seen.location + seen.length - 1, "done": done.sorted()]
    }

    /// The menu that a right click opens.
    @objc private func picked(_ sender: NSMenuItem) {
        Report.did("picked", ["what": sender.title, "row": table.clickedRow, "selected": table.selectedRow])
    }

    @objc private func opened() { Report.did("opened", ["row": table.clickedRow]) }

    func numberOfRows(in tableView: NSTableView) -> Int { rows }

    func tableView(_ tableView: NSTableView, viewFor column: NSTableColumn?, row: Int) -> NSView? {
        let cell = NSTableCellView()
        switch column?.identifier.rawValue {
        case "done":
            let box = NSButton(checkboxWithTitle: "", target: self, action: #selector(ticked))
            box.state = done.contains(row) ? .on : .off
            box.tag = row
            box.frame = NSRect(x: 8, y: 0, width: 24, height: 18)
            box.setAccessibilityLabel("Done")
            cell.addSubview(box)
        case "number": add("R-\(1000 + row)", to: cell)
        case "customer": add(customers[row % customers.count], to: cell)
        default: add(String(format: "%.2f", Double(row * 37 % 900) + 0.5), to: cell)
        }
        return cell
    }

    private func add(_ text: String, to cell: NSTableCellView) {
        let made = NSTextField(labelWithString: text)
        made.frame = NSRect(x: 2, y: 0, width: 170, height: 17)
        cell.addSubview(made)
        cell.textField = made
    }

    @objc private func ticked(_ sender: NSButton) {
        if sender.state == .on { done.insert(sender.tag) } else { done.remove(sender.tag) }
        Report.did("ticked", ["row": sender.tag, "on": sender.state == .on])
    }

    func tableViewSelectionDidChange(_ notification: Notification) { Report.did("selected", ["row": table.selectedRow]) }
}
