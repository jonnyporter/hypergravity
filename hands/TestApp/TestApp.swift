import AppKit
import SwiftUI

@MainActor
final class TestApp: NSObject, NSApplicationDelegate, NSWindowDelegate, NSMenuItemValidation {
    let corner: Int
    /// The windows lie under all others, whatever the app does with them, so that nobody has them in the way. Dragging is
    /// tried with a window that nothing covers.
    let level: NSWindow.Level
    let form = FormPage()
    let table: TablePage
    let board = BoardPage()
    let web = WebPage()
    let odd: OddPage
    private let tabs = NSTabView()
    private(set) var window: NSWindow!
    private var details: NSWindow?
    private var cover: NSWindow?

    init(corner: Int, isOnTop: Bool, rows: Int, folder: URL?) {
        self.corner = corner
        table = TablePage(rows: rows)
        odd = OddPage(folder: folder)
        level = isOnTop ? .floating : NSWindow.Level(rawValue: NSWindow.Level.normal.rawValue - 1)
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let size = NSSize(width: 520, height: 470)
        window = NSWindow(
            contentRect: NSRect(origin: place(of: size), size: size),
            styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false
        )
        window.title = "Expenses"
        window.level = level
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.animationBehavior = .none

        for (name, page) in [("Form", form as NSView), ("Table", table), ("Board", board), ("Web", web), ("Swift", NSHostingView(rootView: SwiftForm())), ("Odd", odd)] {
            let item = NSTabViewItem(identifier: name)
            item.label = name
            item.view = page
            tabs.addTabViewItem(item)
        }
        tabs.frame = NSRect(origin: .zero, size: size)
        tabs.autoresizingMask = [.width, .height]
        window.contentView = tabs
        // Behind everything. The person who works on this Mac sees it only where nothing else is.
        window.orderBack(nil)
        window.makeMain()
        Report.did("ready", ["window": window.windowNumber])
    }

    /// Also when somebody only told it so.
    func applicationDidBecomeActive(_ notification: Notification) { Report.did("believes it is in front") }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool { true }

    private func place(of size: NSSize) -> NSPoint {
        let room = (NSScreen.screens.first?.visibleFrame) ?? NSRect(x: 0, y: 0, width: 1400, height: 800)
        return NSPoint(
            x: room.maxX - size.width - CGFloat(corner % 4) * 40,
            y: room.minY + CGFloat(corner / 4) * 40
        )
    }

    // MARK: What the test asks

    func answer(_ line: String) {
        guard let asked = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any] else { return }
        let to = asked["to"] as? String ?? ""
        switch asked["do"] as? String {
        case "state":
            Report.say(["state": state()])
        case "tab":
            tabs.selectTabViewItem(withIdentifier: to)
            Report.did("tab")
        case "cover":
            coverUp()
            Report.did("covered")
        case "minimise":
            window.miniaturize(nil)
            Report.did("minimised")
        case "back":
            window.deminiaturize(nil)
            window.orderBack(nil)
            Report.did("back")
        case "elsewhere":
            Report.did(Elsewhere.move(window) ? "elsewhere" : "only one space")
        case "hide":
            NSApp.hide(nil)
            Report.did("hidden")
        case "details":
            showDetails(nil)
            Report.did("details")
        case "focus":
            window.makeFirstResponder(to == "notes" ? form.notes : to == "name" ? form.name : nil)
            Report.did("focus")
        case "sheet":
            let sheet = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 200, height: 60), styleMask: [.titled], backing: .buffered, defer: false)
            sheet.isReleasedWhenClosed = false
            sheet.contentView = Press("Fine", NSRect(x: 50, y: 16, width: 100, height: 28)) { [weak self, weak sheet] in
                if let sheet { self?.window.endSheet(sheet) }
            }
            window.beginSheet(sheet)
            Report.did("sheet")
        case "total":
            odd.set(total: to)
            Report.did("total")
        case "quit":
            exit(0)
        default:
            Report.did("nothing")
        }
    }

    private func state() -> [String: Any] {
        [
            "form": form.state(), "table": table.state(), "board": board.state(), "odd": odd.state(),
            "tab": tabs.selectedTabViewItem?.label ?? "", "active": NSApp.isActive,
            "windows": NSApp.windows.filter(\.isVisible).map(\.title),
            "key": NSApp.keyWindow?.title ?? "", "main": NSApp.mainWindow?.title ?? "",
            "in use": (window.firstResponder as? NSView)?.identifier?.rawValue ?? "",
        ]
    }

    /// A window of our own over the first one, so that the hands can be tried on something that nobody can see.
    private func coverUp() {
        let over = NSWindow(contentRect: window.frame.insetBy(dx: -4, dy: -4), styleMask: [.borderless], backing: .buffered, defer: false)
        over.isReleasedWhenClosed = false
        over.backgroundColor = .windowBackgroundColor
        over.animationBehavior = .none
        over.title = "Cover"
        over.level = level
        over.order(.above, relativeTo: window.windowNumber)
        cover = over
    }

    // MARK: Menus

    func makeMenu() -> NSMenu {
        func item(_ title: String, _ action: Selector?, _ key: String = "", _ mask: NSEvent.ModifierFlags = .command) -> NSMenuItem {
            let made = NSMenuItem(title: title, action: action, keyEquivalent: key)
            made.keyEquivalentModifierMask = mask
            return made
        }
        func menu(_ title: String, _ items: [NSMenuItem]) -> NSMenuItem {
            let holder = NSMenuItem(title: title, action: nil, keyEquivalent: "")
            holder.submenu = NSMenu(title: title)
            items.forEach { holder.submenu?.addItem($0) }
            return holder
        }
        let bar = NSMenu()
        bar.addItem(menu("Hands Test", [item("About Hands Test", #selector(menuPressed)), item("Quit Hands Test", #selector(menuPressed), "q")]))
        bar.addItem(menu("File", [
            item("New", #selector(menuPressed), "n"),
            item("Save…", #selector(saveFromMenu), "s"),
            menu("Export", [item("PDF…", #selector(menuPressed)), item("Table (CSV)…", #selector(menuPressed), "e", [.command, .shift])]),
            .separator(),
            item("Send", #selector(sendFromMenu), "\r"),
        ]))
        bar.addItem(menu("Edit", [
            item("Undo", Selector(("undo:")), "z"),
            .separator(),
            item("Copy", #selector(NSText.copy(_:)), "c"),
            item("Paste", #selector(NSText.paste(_:)), "v"),
            item("Select All", #selector(NSText.selectAll(_:)), "a"),
            item("Make Upper Case", #selector(NSResponder.uppercaseWord(_:)), "u"),
            item("Remove Everything", #selector(menuPressed), "\u{8}"),
            item("Copy as Text", #selector(menuPressed)),
        ]))
        bar.addItem(menu("View", [
            item("Show Details", #selector(showDetails), "d"),
            item("Large Type", #selector(largeType)),
            item("Only With a Table", #selector(onlyWithTable), "t"),
            item("Never Possible", #selector(menuPressed)),
            item("Show Colors", #selector(menuPressed), "c", [.command, .shift]),
            item("Start Over", #selector(menuPressed), String(UnicodeScalar(NSF5FunctionKey)!), []),
        ]))
        return bar
    }

    private var isLarge = false

    func validateMenuItem(_ item: NSMenuItem) -> Bool {
        if item.action == #selector(largeType) { item.state = isLarge ? .on : .off }
        if item.action == #selector(onlyWithTable) { return tabs.selectedTabViewItem?.label == "Table" }
        return item.title != "Never Possible"
    }

    @objc func menuPressed(_ sender: NSMenuItem) { Report.did("menu", ["what": sender.title]) }
    @objc func onlyWithTable(_ sender: Any?) { Report.did("menu", ["what": "Only With a Table"]) }
    @objc func largeType(_ sender: Any?) {
        isLarge.toggle()
        Report.did("menu", ["what": "Large Type", "on": isLarge])
    }

    @objc func saveFromMenu(_ sender: Any?) { form.save(nil) }
    @objc func sendFromMenu(_ sender: Any?) { form.send(nil) }

    @objc func showDetails(_ sender: Any?) {
        if let details { details.orderBack(nil); return }
        let made = NSWindow(
            contentRect: NSRect(x: window.frame.minX - 30, y: window.frame.minY + 120, width: 260, height: 120),
            styleMask: [.titled, .closable], backing: .buffered, defer: false
        )
        made.title = "Details"
        // A file that isn't there is enough to say which one it would be.
        made.representedURL = URL(fileURLWithPath: "/tmp/Details of a trip.txt")
        made.level = level
        made.isReleasedWhenClosed = false
        made.animationBehavior = .none
        let page = Page(frame: NSRect(x: 0, y: 0, width: 260, height: 120))
        page.label("Project:", 16, 20, 60)
        let field = NSTextField(string: "Cabin")
        field.frame = NSRect(x: 80, y: 18, width: 160, height: 22)
        page.addSubview(field)
        page.addSubview(Press("Close Details", NSRect(x: 80, y: 60, width: 140, height: 28)) { [weak made] in
            made?.close()
            Report.did("pressed", ["what": "Close Details"])
        })
        made.contentView = page
        made.order(.below, relativeTo: window.windowNumber)
        details = made
    }
}
