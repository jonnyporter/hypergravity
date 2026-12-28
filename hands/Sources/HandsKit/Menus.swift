import AppKit

/// The menus of an app in the menu bar. They can be read and used without opening them.
struct Menus {
    /// The first menu belongs to macOS. It can lock, restart or switch off the Mac.
    private let menus: [Element]

    init(_ app: Element) throws {
        guard let bar = app.element(kAXMenuBarAttribute) else { throw Trouble(.notPossible, "This app has no menus.") }
        menus = Array(bar.children.dropFirst())
    }

    /// This menu starts parts of other apps. It is left out everywhere.
    private static let services: Set = [
        "services", "dienste", "servicios", "servizi", "serviços", "diensten", "tjänster", "tjenester", "palvelut", "usługi",
        "службы", "サービス", "服务", "服務", "서비스", "خدمات", "שירותים",
    ]

    /// Copy, Cut and Paste as the first word, for menus that say nothing else about them.
    private static let clipboardWords: Set = [
        "copy", "cut", "paste", "kopieren", "ausschneiden", "einsetzen", "einfügen", "copier", "couper", "coller", "copiar", "cortar",
        "pegar", "colar", "copia", "taglia", "incolla", "kopiëren", "kopieer", "knip", "plak", "kopiera", "klipp", "klistra", "kopier",
        "klip", "sæt", "kopioi", "leikkaa", "sijoita", "kopiuj", "wytnij", "wklej", "копировать", "скопировать", "вырезать", "вставить",
        "نسخ", "قص", "لصق", "העתק", "גזור", "הדבק",
    ]
    private static let clipboardSigns = ["拷贝", "复制", "剪切", "粘贴", "拷貝", "複製", "剪下", "貼上", "コピー", "カット", "ペースト", "복사", "오려", "붙여"]

    private static let shape = [
        kAXTitleAttribute, kAXEnabledAttribute, "AXMenuItemMarkChar", "AXMenuItemCmdChar", "AXMenuItemCmdModifiers",
        "AXMenuItemCmdVirtualKey", kAXIdentifierAttribute, kAXChildrenAttribute,
    ]

    struct Item {
        var element: Element
        var title: String
        var isEnabled: Bool
        var hasMark: Bool
        var letter: String
        var code: Int?
        /// 1 Shift, 2 Option, 4 Control, 8 without Command
        var modifiers: Int
        /// Mostly the name of what it does, such as `copy:`.
        var identifier: String
        var submenu: Element?

        /// Copy, Cut and Paste use the clipboard of the person. In the menu bar their keys are the same in every language.
        /// The menu of a text or a row shows no keys, and there the name of the action or the first word says it.
        var usesClipboard: Bool {
            if ["C", "X"].contains(letter) && modifiers & 13 == 0 || letter == "V" && modifiers & 12 == 0 { return true }
            if ["copy", "cut:", "paste"].contains(where: identifier.lowercased().hasPrefix) { return true }
            let title = title.lowercased(), first = title.split { !$0.isLetter }.first.map(String.init) ?? ""
            return Menus.clipboardWords.contains(first) || Menus.clipboardSigns.contains(where: title.contains)
        }

        func fits(_ key: Key) -> Bool {
            guard !letter.isEmpty || code != nil else { return false }
            var wanted = key.hasCommand ? 0 : 8
            if key.flags.contains(.maskShift) { wanted |= 1 }
            if key.flags.contains(.maskAlternate) { wanted |= 2 }
            if key.flags.contains(.maskControl) { wanted |= 4 }
            guard modifiers == wanted || key.isShiftOfKeyboard && modifiers == wanted & ~1 else { return false }
            if let letter = key.letter { return self.letter == letter.uppercased() }
            return code == Int(key.code) || key.signs.contains(letter)
        }

        var choice: Choice {
            var states: [String] = []
            if !isEnabled { states.append("disabled") }
            if hasMark { states.append("on") }
            if submenu != nil { states.append("more") }
            var keys: String?
            if !letter.isEmpty, modifiers & 8 == 0 {
                let names = [(4, "ctrl"), (2, "option"), (1, "shift")].filter { modifiers & $0.0 != 0 }.map(\.1)
                keys = (names + ["cmd", letter == "\r" ? "return" : letter.lowercased()]).joined(separator: "+")
            }
            return Choice(title: title, keys: keys, states: states)
        }
    }

    static func items(of menu: Element) -> [Item] {
        menu.children.compactMap { element in
            let facts = element.read(shape)
            let title = facts.text(kAXTitleAttribute)
            guard facts.error == .success, !title.isEmpty, !services.contains(title.lowercased()) else { return nil }
            return Item(
                element: element, title: title, isEnabled: facts.flag(kAXEnabledAttribute) ?? true,
                hasMark: !facts.text("AXMenuItemMarkChar").isEmpty, letter: facts.text("AXMenuItemCmdChar"),
                code: facts.number("AXMenuItemCmdVirtualKey").map(Int.init), modifiers: facts.number("AXMenuItemCmdModifiers").map(Int.init) ?? 8,
                identifier: facts.text(kAXIdentifierAttribute), submenu: facts.elements(kAXChildrenAttribute)?.first
            )
        }
    }

    var names: [Choice] { menus.map { Choice(title: $0.text(kAXTitleAttribute), states: ["more"]) } }

    func point(at title: String) -> CGPoint? {
        guard let index = Self.best(title, in: menus.map({ $0.text(kAXTitleAttribute) })),
              let frame = menus[index].read([kAXPositionAttribute, kAXSizeAttribute]).frame, !frame.isEmpty else { return nil }
        return CGPoint(x: frame.midX, y: frame.midY)
    }

    /// The command at the end of a path such as `["File", "Export", "PDF"]`, with the path as it is written in the menus,
    /// or what there is to choose from.
    func find(_ path: [String]) throws -> (item: Item?, path: [String], choices: [Choice]) {
        let titles = menus.map { $0.text(kAXTitleAttribute) }, first = path.first ?? ""
        guard let index = Self.best(first, in: titles) else { throw Trouble(.unclear, "There is no menu \(first). There are: \(titles.joined(separator: ", ")).") }
        guard var menu = menus[index].children.first else { throw Trouble(.notPossible, "The menu \(titles[index]) is empty.") }
        var names = [titles[index]]
        for (place, name) in path.enumerated().dropFirst() {
            let items = Self.items(of: menu)
            guard let index = Self.best(name, in: items.map(\.title)) else {
                throw Trouble(.unclear, "There is no \(name). There are: \(items.prefix(40).map(\.title).joined(separator: ", ")).")
            }
            let item = items[index]
            names.append(item.title)
            guard let submenu = item.submenu else {
                guard place == path.count - 1 else { throw Trouble(.unclear, "\(item.title) has no more entries.") }
                return (item, names, [])
            }
            menu = submenu
        }
        return (nil, names, Self.items(of: menu).map(\.choice))
    }

    /// The command that has this key. `last` is the way to it the last time: going through all menus of a large app takes
    /// long, and their owner makes some of them anew each time.
    func command(for key: Key, last: [String]? = nil) -> (path: [String], item: Item)? {
        let end = ContinuousClock.now + .seconds(2)
        func look(in menu: Element, _ path: [String], _ depth: Int) -> (path: [String], item: Item)? {
            for item in Self.items(of: menu) where ContinuousClock.now < end {
                if let submenu = item.submenu {
                    if depth < 3, let found = look(in: submenu, path + [item.title], depth + 1) { return found }
                } else if item.fits(key) {
                    return (path + [item.title], item)
                }
            }
            return nil
        }
        func inside(_ title: String) -> Element? { menus.first { $0.text(kAXTitleAttribute) == title }?.children.first }
        if let last, let first = last.first, var menu = inside(first) {
            for name in last.dropFirst().dropLast() {
                guard let next = Self.items(of: menu).first(where: { $0.title == name })?.submenu else { break }
                menu = next
            }
            if let item = Self.items(of: menu).first(where: { $0.submenu == nil && $0.fits(key) }) { return (last.dropLast() + [item.title], item) }
        }
        for menu in menus {
            if let inside = menu.children.first, let found = look(in: inside, [menu.text(kAXTitleAttribute)], 1) { return found }
        }
        return nil
    }

    /// The entry that is meant: the same words, or the same without the dots at the end. Or the only one that begins so,
    /// where whoever asked is told which one it is before anything happens.
    static func best(_ name: String, in titles: [String], isBeginningEnough: Bool = true) -> Int? {
        func plain(_ text: String) -> String {
            text.lowercased().replacingOccurrences(of: "…", with: "").replacingOccurrences(of: "...", with: "").trimmingCharacters(in: .whitespaces)
        }
        if let same = titles.firstIndex(of: name) { return same }
        let wanted = plain(name)
        guard !wanted.isEmpty else { return nil }
        if let same = titles.firstIndex(where: { plain($0) == wanted }) { return same }
        guard isBeginningEnough else { return nil }
        let similar = titles.indices.filter { plain(titles[$0]).hasPrefix(wanted) }
        return similar.count == 1 ? similar[0] : nil
    }
}
