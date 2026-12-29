import ApplicationServices
import Foundation

/// Reads one window: what is visible and of use, in the order in which a person would read it.
struct Reader {
    /// More than this helps nobody. The rest is counted, and scrolling or searching brings it up.
    static let maxThings = 400
    static let maxText = 2_000
    static let maxRows = 200

    /// Something found in the window, before it has a number.
    struct Found {
        var element: Element
        var role: String
        var name = ""
        var value: String?
        var length: Int?
        var states: [String] = []
        var section: String?
        var row: Element?
        var frame: CGRect
        /// The part of it that is in sight. None for something that was only found by a search.
        var seen = CGRect.null
        var identifier: String?
        var isWeb = false
        var isSecret = false
        var site: String?
        var address: String?
        /// A text in a field that nobody can change. What it is about stands beside it, as with any field.
        var isFixed = false
    }

    private struct Place {
        var section: String?
        var clip: CGRect
        var row: Element?
        var isWeb = false
        var site: String?
    }

    private static let shape = [
        kAXRoleAttribute, kAXSubroleAttribute, kAXRoleDescriptionAttribute, kAXTitleAttribute, kAXDescriptionAttribute,
        kAXPositionAttribute, kAXSizeAttribute, kAXHiddenAttribute, kAXIdentifierAttribute,
    ]

    private(set) var found: [Found] = []
    private(set) var more = 0
    /// Where passwords are, on the screen. Pictures are blacked out there.
    private(set) var secrets: [CGRect] = []
    /// The largest thing that scrolls, and how far down it is.
    private(set) var scroller: (element: Element, size: CGFloat, percent: Int?)?
    /// The largest web page in the window, with its site and address.
    private(set) var page: (size: CGFloat, site: String?, address: String?)?
    /// Whether the app did not answer everything in time.
    private(set) var isSlow = false
    /// Whether there was more than anybody can read.
    private(set) var isTooMuch = false
    var isComplete: Bool { !isSlow && !isTooMuch }
    /// Pages, and large parts that may become one, that have not said yet what is in them. Browsers begin with that only
    /// when somebody asks.
    private(set) var silent: [Silent] = []
    struct Silent { var element: Element; var isPage: Bool; var isWeb = false; var frame: CGRect }
    /// Whether a web page in it is not complete yet.
    private(set) var isLoading = false
    private var visits = 0
    private let end: ContinuousClock.Instant
    private let maxThings: Int, maxVisits: Int

    /// Reads what is inside `top`, as far as `frame` shows it. `title` is known already and not worth a line. `isWhole`:
    /// everything, however much it is. A picture shows more than four hundred things too, and one of them may be a password.
    init(_ top: Element, frame: CGRect, title: String = "", isWhole: Bool = false, patience: Duration = .milliseconds(1_500)) {
        end = ContinuousClock.now + max(patience, isWhole ? .seconds(3) : .zero)
        (maxThings, maxVisits) = isWhole ? (.max, 12_000) : (Self.maxThings, 4_000)
        let place = Place(clip: frame)
        for child in sorted(shapes(of: top.children), isWeb: false) { walk(child.0, child.1, place) }
        found.removeAll { $0.role == "text" && !title.isEmpty && $0.name == title && $0.frame.maxY < frame.minY + 60 }
        joinLabels()
        dropEchoes()
    }

    init(found: [Found] = []) {
        end = .now
        (maxThings, maxVisits) = (Self.maxThings, 0)
        self.found = found
    }

    private mutating func mayGoOn(besides more: Int = 0) -> Bool {
        if visits + more >= maxVisits { isTooMuch = true } else if ContinuousClock.now >= end { isSlow = true } else { return true }
        return false
    }

    /// The things in a part, each with what it says about itself, as long as there is time.
    private mutating func shapes(of elements: [Element]) -> [(Element, Facts)] {
        var list: [(Element, Facts)] = []
        for element in elements {
            guard mayGoOn(besides: list.count) else { break }
            list.append((element, element.read(Self.shape)))
        }
        return list
    }

    // MARK: The walk

    private mutating func walk(_ element: Element, _ facts: Facts, _ place: Place) {
        visits += 1
        guard mayGoOn() else { return }
        if facts.error == .cannotComplete { isSlow = true }
        guard facts.error == .success, facts.flag(kAXHiddenAttribute) != true else { return }
        let role = facts.text(kAXRoleAttribute), subrole = facts.text(kAXSubroleAttribute)
        guard !Self.ignored.contains(role) else { return }

        // Groups sometimes have no size of their own, so only a real one can hide what is inside.
        let frame = facts.frame ?? .null
        let seen = frame.intersection(place.clip)
        let isVisible = !seen.isNull && seen.width >= 2 && seen.height >= 2
        if !isVisible, frame.width >= 1, frame.height >= 1 { return }

        let secretName = [
            facts.text(kAXTitleAttribute), facts.text(kAXDescriptionAttribute), facts.text(kAXIdentifierAttribute),
        ].joined(separator: " ")
        if Rules.isSecret(
            role: role, subrole: subrole, name: secretName,
            roleDescription: facts.text(kAXRoleDescriptionAttribute)
        ) {
            secrets.append(frame)
            let hint = element.text(kAXPlaceholderValueAttribute)
            add(Found(element: element, role: "password", name: name(element, facts, help: hint), frame: frame, isSecret: true), place, facts)
            return
        }

        switch role {
        case kAXStaticTextRole:
            addText(element, facts, frame, place)
        case kAXTextFieldRole, kAXTextAreaRole, kAXComboBoxRole, "AXDateTimeArea", "AXTimeField":
            addField(element, facts, role, frame, place)
        case kAXRowRole:
            addRow(element, facts, frame, place)
        case kAXTableRole, kAXOutlineRole:
            walkTable(element, facts, role, frame, place)
        case kAXImageRole:
            let name = name(element, facts)
            if !name.isEmpty { add(Found(element: element, role: "image", name: name, frame: frame), place, facts) }
            else { into(element, place) }
        case "AXHeading":
            let text = Self.words(inside: element, limit: 20).joined(separator: " ")
            add(Found(element: element, role: "heading", name: text.isEmpty ? name(element, facts) : text, frame: frame), place, facts)
        case kAXScrollAreaRole:
            var inside = place
            inside.clip = place.clip.intersection(frame)
            noteScroll(element, frame)
            into(element, inside)
        case "AXWebArea":
            var inside = place
            inside.isWeb = true
            inside.row = nil
            let web = element.read(["AXLoaded", kAXURLAttribute])
            let address = Site.address(of: web.values[kAXURLAttribute])
            inside.site = Site.of(address, around: place.site)
            notePage(seen: seen, frame: frame, site: inside.site, address: address)
            let title = name(element, facts), before = found.count
            if web.flag("AXLoaded") != true { isLoading = true }
            inside.section = title.isEmpty ? "Page" : "Page \"\(title)\""
            into(element, inside)
            if found.count == before { silent.append(Silent(element: element, isPage: true, frame: seen)) }
        case "AXPopover":
            // It hangs over the edge of its window.
            var inside = Place(section: Self.popover, clip: frame)
            inside.isWeb = place.isWeb
            inside.site = place.site
            into(element, inside)
        case kAXToolbarRole:
            var inside = place
            inside.section = Self.toolbar
            into(element, inside)
        case kAXTabGroupRole:
            walkTabs(element, facts, place)
        default:
            if let kind = Self.pressable[role] {
                addPressable(element, facts, kind, subrole, frame, place)
            } else {
                var inside = place
                let title = [facts.text(kAXTitleAttribute), facts.text(kAXDescriptionAttribute)].first { !$0.isEmpty } ?? ""
                if !title.isEmpty, title.count < 60, role != kAXCellRole { inside.section = title }
                let before = found.count
                let isEmpty = into(element, inside) == 0
                // Something that has a name and says nothing more, such as a place to drop things on.
                if found.count == before, more == 0, !title.isEmpty, role != kAXCellRole {
                    add(Found(element: element, role: "group", name: Self.short(title), frame: frame), place, facts)
                } else if role == kAXGroupRole, seen.width * seen.height > 60_000, isEmpty {
                    silent.append(Silent(element: element, isPage: false, isWeb: place.isWeb, frame: seen))
                }
            }
        }
    }

    static let toolbar = "Toolbar"
    static let popover = "Popover"

    /// How many parts it has.
    @discardableResult
    private mutating func into(_ element: Element, _ place: Place) -> Int {
        let children = shapes(of: element.children)
        for child in sorted(children, isWeb: place.isWeb) { walk(child.0, child.1, place) }
        return children.count
    }

    private mutating func add(_ thing: Found, _ place: Place, _ facts: Facts) {
        guard found.count < maxThings else { more += 1; return }
        var thing = thing
        let identifier = facts.text(kAXIdentifierAttribute)
        // Names that were given by a machine are different the next time.
        if !identifier.isEmpty, !identifier.hasPrefix("_NS:"), identifier.count < 80 { thing.identifier = identifier }
        thing.section = place.section
        thing.row = place.row
        thing.isWeb = place.isWeb
        thing.site = place.isWeb ? place.site : nil
        thing.seen = thing.frame.intersection(place.clip)
        found.append(thing)
    }

    // MARK: Kinds of things

    /// Words that carry no use of their own: parts of other controls, and the buttons of the window itself.
    private static let ignored: Set = [
        kAXScrollBarRole, kAXSplitterRole, kAXGrowAreaRole, kAXRulerRole, kAXValueIndicatorRole, kAXHandleRole, kAXSheetRole,
        "AXColumn", "AXMenuBar",
    ]

    static let pressable = [
        kAXButtonRole: "button", "AXLink": "link", kAXCheckBoxRole: "checkbox", kAXRadioButtonRole: "radio",
        kAXPopUpButtonRole: "popup", kAXMenuButtonRole: "menu", kAXSliderRole: "slider", kAXIncrementorRole: "stepper",
        kAXDisclosureTriangleRole: "disclosure", kAXColorWellRole: "color", kAXProgressIndicatorRole: "progress",
        kAXLevelIndicatorRole: "level", kAXMenuItemRole: "item", "AXSwitch": "switch",
    ]

    /// Whether a click on this kind of thing does something.
    static func isPressable(_ role: String) -> Bool { !["slider", "progress", "level", "color"].contains(role) && (pressable.values.contains(role) || role == "tab") }

    private static let windowButtons: Set = [kAXCloseButtonSubrole, kAXMinimizeButtonSubrole, kAXZoomButtonSubrole, "AXFullScreenButton"]

    private mutating func addPressable(_ element: Element, _ facts: Facts, _ kind: String, _ subrole: String, _ frame: CGRect, _ place: Place) {
        guard !Self.windowButtons.contains(subrole) else { return }
        let names = [kAXValueAttribute, kAXEnabledAttribute, kAXFocusedAttribute, kAXSelectedAttribute, kAXHelpAttribute]
            + (kind == "link" ? [kAXURLAttribute] : [])
        let state = element.read(names)
        var thing = Found(element: element, role: kind, name: name(element, facts, help: state.text(kAXHelpAttribute)), frame: frame)
        if state.flag(kAXEnabledAttribute) == false { thing.states.append("disabled") }
        let value = state.number(kAXValueAttribute)
        switch kind {
        case "checkbox", "switch":
            if subrole == "AXSwitch" || subrole == "AXToggle" { thing.role = "switch" }
            thing.states.append(value == 1 ? "on" : value == 2 ? "mixed" : "off")
        case "radio":
            if subrole == "AXTabButton" { thing.role = "tab" }
            if value == 1 { thing.states.append("selected") }
        case "disclosure":
            thing.states.append(value == 1 ? "open" : "closed")
        case "popup", "menu", "color":
            thing.value = state.text(kAXValueAttribute)
        case "slider", "stepper", "progress", "level":
            thing.value = value.map { ($0 * 100).rounded() / 100 }.map { $0 == $0.rounded() ? String(Int($0)) : String($0) }
        case "link":
            if thing.name.isEmpty { thing.name = Self.words(inside: element, limit: 12).joined(separator: " ") }
            thing.address = Site.address(of: state.values[kAXURLAttribute])
        case "button":
            if thing.name.isEmpty { thing.name = Self.words(inside: element, limit: 6).joined(separator: " ") }
            if state.flag(kAXSelectedAttribute) == true { thing.states.append("selected") }
        default: break
        }
        if thing.value?.isEmpty == true { thing.value = nil }
        // A popup without a name of its own carries its choice as the name.
        if thing.name == thing.value { thing.name = "" }
        add(thing, place, facts)
    }

    private mutating func addText(_ element: Element, _ facts: Facts, _ frame: CGRect, _ place: Place) {
        var text = element.text(kAXValueAttribute)
        if text.isEmpty { text = name(element, facts) }
        text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        if Rules.isSecretValue(text) {
            secrets.append(frame)
            add(Found(element: element, role: "password", name: "", frame: frame, isSecret: true), place, facts)
            return
        }
        // In a page one sentence often comes in pieces: a word in bold, a link, the rest.
        if let last = found.last, Self.joinsText(last, with: frame, text: text, in: place.section, row: place.row, isWeb: place.isWeb, site: place.site) {
            let joined = last.name + " " + text
            found[found.count - 1].frame = last.frame.union(frame)
            found[found.count - 1].seen = last.seen.union(frame.intersection(place.clip))
            if Rules.isSecretValue(joined) {
                found[found.count - 1].name = ""
                hide(found.count - 1)
                return
            }
            found[found.count - 1].name = joined
            return
        }
        add(Found(element: element, role: "text", name: String(text.prefix(Self.maxText)), length: text.count > Self.maxText ? text.count : nil, frame: frame), place, facts)
    }

    /// Whether a text continues the previous one on the same line, within the same site and section.
    static func joinsText(_ last: Found, with frame: CGRect, text: String, in section: String?, row: Element?, isWeb: Bool, site: String?) -> Bool {
        isWeb && last.role == "text" && last.isWeb && last.site == site && last.section == section && last.length == nil
            && !Rules.isSecretLabel(last.name) && abs(last.frame.midY - frame.midY) < 4
            && last.name.count + text.count < maxText && last.row == row
    }

    private mutating func addField(_ element: Element, _ facts: Facts, _ role: String, _ frame: CGRect, _ place: Place) {
        let state = element.read([kAXEnabledAttribute, kAXFocusedAttribute, kAXPlaceholderValueAttribute, kAXNumberOfCharactersAttribute, kAXHelpAttribute])
        var name = name(element, facts, help: state.text(kAXPlaceholderValueAttribute))
        if name.isEmpty { name = state.text(kAXHelpAttribute) }
        // The words that say so may be any of these.
        if [
            name, facts.text(kAXDescriptionAttribute), facts.text(kAXIdentifierAttribute),
            state.text(kAXPlaceholderValueAttribute), state.text(kAXHelpAttribute),
        ].contains(where: Rules.isSecretName) {
            secrets.append(frame)
            return add(Found(element: element, role: "password", name: name, frame: frame, isSecret: true), place, facts)
        }
        let kind = switch role {
        case kAXTextAreaRole: "textarea"
        case kAXComboBoxRole: "combobox"
        case kAXTextFieldRole: facts.text(kAXSubroleAttribute) == kAXSearchFieldSubrole ? "search" : "field"
        default: "date"
        }
        var thing = Found(element: element, role: kind, name: name, frame: frame)
        let text = Self.text(of: element, characters: state.number(kAXNumberOfCharactersAttribute).map(Int.init))
        if Rules.isSecretValue(text.beginning) {
            secrets.append(frame)
            return add(Found(element: element, role: "password", name: name, frame: frame, isSecret: true), place, facts)
        }
        thing.value = text.beginning
        thing.length = text.length > text.beginning.count ? text.length : nil
        if state.flag(kAXEnabledAttribute) == false { thing.states.append("disabled") }
        // A text that nobody can change reads like any other text.
        if role != kAXComboBoxRole, !element.canSet(kAXValueAttribute), !(state.flag(kAXFocusedAttribute) ?? false) {
            if text.beginning.isEmpty { return }
            thing.role = "text"
            thing.name = [name, text.beginning].filter { !$0.isEmpty }.joined(separator: ": ")
            thing.value = nil
            thing.isFixed = name.isEmpty
        }
        add(thing, place, facts)
    }

    /// The text of a field. In a long one only the part that can be seen.
    static func text(of element: Element, characters: Int? = nil, limit: Int = maxText) -> (beginning: String, length: Int) {
        let length = characters ?? element.value(kAXNumberOfCharactersAttribute).flatMap { ($0 as? NSNumber)?.intValue }
        if let length, length > limit {
            var range = CFRange(location: 0, length: limit)
            if let shown = element.value(kAXVisibleCharacterRangeAttribute), CFGetTypeID(shown) == AXValueGetTypeID() {
                var visible = CFRange()
                if AXValueGetValue(shown as! AXValue, .cfRange, &visible), visible.length > 0 {
                    range = CFRange(location: visible.location, length: min(visible.length, limit))
                }
            }
            return (part(of: element, range) ?? "", length)
        }
        let text = element.text(kAXValueAttribute)
        return (String(text.prefix(limit)), max(text.count, 0))
    }

    static func part(of element: Element, _ range: CFRange) -> String? {
        var range = range
        guard let wanted = AXValueCreate(.cfRange, &range) else { return nil }
        var text: CFTypeRef?
        let result = AXUIElementCopyParameterizedAttributeValue(element.ref, kAXStringForRangeParameterizedAttribute as CFString, wanted, &text)
        return result == .success ? text as? String : nil
    }

    // MARK: Tables

    private mutating func walkTable(_ element: Element, _ facts: Facts, _ role: String, _ frame: CGRect, _ place: Place) {
        // Long tables make a row only when somebody asks for it, so nobody asks for all of them.
        let state = element.read(["AXVisibleRows", kAXHeaderAttribute]), count = element.count(kAXRowsAttribute)
        let visible = state.elements("AXVisibleRows") ?? element.elements(kAXRowsAttribute, most: Self.maxRows)
        let name = name(element, facts)
        let header = state.element(kAXHeaderAttribute).map { Self.words(inside: $0, limit: 20) } ?? []
        var inside = place
        inside.section = name.isEmpty ? "Table" : "Table \"\(name)\""
        if role == kAXOutlineRole { inside.section = name.isEmpty ? "List" : "List \"\(name)\"" }
        var parts: [String] = []
        if !header.isEmpty { parts.append(header.joined(separator: " | ")) }
        if count > 0, let first = visible.first,
           let from = (first.value(kAXIndexAttribute) as? NSNumber)?.intValue ?? element.elements(kAXRowsAttribute, most: 3_000).firstIndex(of: first) {
            parts.append("rows \(from + 1) to \(from + visible.count) of \(count)")
        }
        var thing = Found(element: element, role: role == kAXOutlineRole ? "list" : "table", name: name, value: parts.joined(separator: ", "), frame: frame)
        if thing.value?.isEmpty == true { thing.value = nil }
        add(thing, inside, facts)
        if visible.isEmpty {
            into(element, inside)
        } else {
            for row in shapes(of: visible) { walk(row.0, row.1, inside) }
        }
    }

    private mutating func addRow(_ element: Element, _ facts: Facts, _ frame: CGRect, _ place: Place) {
        let state = element.read([kAXSelectedAttribute, "AXDisclosing", "AXDisclosedRows"])
        var texts: [String] = [], controls: [(Element, Facts, String?)] = []
        var left = 60
        var previousLabel = ""
        gather(element, into: &texts, &controls, previousLabel: &previousLabel, left: &left)
        var thing = Found(element: element, role: "row", name: String(texts.joined(separator: " | ").prefix(Self.maxText)), frame: frame)
        if state.flag(kAXSelectedAttribute) == true { thing.states.append("selected") }
        if let isOpen = state.flag("AXDisclosing"), isOpen || state.elements("AXDisclosedRows")?.isEmpty == false {
            thing.states.append(isOpen ? "open" : "closed")
        }
        add(thing, place, facts)
        var inside = place
        inside.row = element
        for (control, shape, secretLabel) in controls {
            if let secretLabel {
                let controlFrame = shape.frame ?? .null
                secrets.append(controlFrame)
                add(Found(element: control, role: "password", name: secretLabel, frame: controlFrame, isSecret: true), inside, shape)
            } else {
                walk(control, shape, inside)
            }
        }
    }

    static func scrubRowCell(_ text: String, after previousLabel: String) -> (shown: String, isSecret: Bool, nextLabel: String) {
        if Rules.isSecretLabel(previousLabel) || Rules.isSecretValue(text) {
            return ("(hidden)", true, "")
        }
        return (text, false, text)
    }

    /// The words of a row, and what can be pressed or filled in inside it.
    private mutating func gather(
        _ element: Element, into texts: inout [String], _ controls: inout [(Element, Facts, String?)],
        previousLabel: inout String, left: inout Int
    ) {
        for child in element.children where left > 0 {
            left -= 1
            let shape = child.read(Self.shape)
            let name = [
                shape.text(kAXTitleAttribute), shape.text(kAXDescriptionAttribute), shape.text(kAXIdentifierAttribute),
            ].joined(separator: " ")
            let role = shape.text(kAXRoleAttribute)
            switch role {
            // Hidden like everywhere else, also when nobody can change it.
            case _ where Rules.isSecret(
                role: role, subrole: shape.text(kAXSubroleAttribute), name: name,
                roleDescription: shape.text(kAXRoleDescriptionAttribute)
            ):
                controls.append((child, shape, nil))
                previousLabel = ""
            // An embedded frame has its own site and must not be folded into the enclosing row.
            case "AXWebArea":
                controls.append((child, shape, nil))
                previousLabel = ""
            case kAXStaticTextRole:
                let text = child.text(kAXValueAttribute).trimmingCharacters(in: .whitespacesAndNewlines)
                if !text.isEmpty {
                    let cell = Self.scrubRowCell(text, after: previousLabel)
                    if cell.isSecret, let frame = shape.frame { secrets.append(frame) }
                    texts.append(cell.shown)
                    previousLabel = cell.nextLabel
                }
            case kAXTextFieldRole, kAXTextAreaRole:
                if child.canSet(kAXValueAttribute) {
                    let secretLabel = Rules.isSecretLabel(previousLabel)
                        ? previousLabel.trimmingCharacters(in: CharacterSet(charactersIn: ": "))
                        : nil
                    controls.append((child, shape, secretLabel))
                    previousLabel = ""
                } else if case let text = child.text(kAXValueAttribute).trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty {
                    let cell = Self.scrubRowCell(text, after: previousLabel)
                    if cell.isSecret, let frame = shape.frame { secrets.append(frame) }
                    texts.append(cell.shown)
                    previousLabel = cell.nextLabel
                }
            case kAXImageRole:
                let text = shape.text(kAXDescriptionAttribute)
                if !text.isEmpty { texts.append(text) }
                previousLabel = ""
            case _ where Self.pressable[role] != nil || role == kAXComboBoxRole:
                controls.append((child, shape, nil))
                previousLabel = ""
            default:
                gather(child, into: &texts, &controls, previousLabel: &previousLabel, left: &left)
            }
        }
    }

    private mutating func walkTabs(_ element: Element, _ facts: Facts, _ place: Place) {
        let tabs = Set(element.elements(kAXTabsAttribute))
        var inside = place
        if let shown = tabs.first(where: { ($0.value(kAXValueAttribute) as? NSNumber)?.intValue == 1 }) {
            inside.section = [shown.text(kAXTitleAttribute), shown.text(kAXDescriptionAttribute)].first { !$0.isEmpty }
        }
        let children = shapes(of: element.children)
        for tab in children where tabs.contains(tab.0) { walk(tab.0, tab.1, place) }
        for child in sorted(children, isWeb: place.isWeb) where !tabs.contains(child.0) { walk(child.0, child.1, inside) }
    }

    private mutating func noteScroll(_ element: Element, _ frame: CGRect) {
        let size = frame.width * frame.height
        guard size > (scroller?.size ?? 0), let bar = element.element(kAXVerticalScrollBarAttribute) else { return }
        let value = (bar.value(kAXValueAttribute) as? NSNumber)?.doubleValue
        scroller = (element, size, value.map { Int(($0 * 100).rounded()) })
    }

    mutating func notePage(seen: CGRect, frame: CGRect, site: String?, address: String?) {
        let isVisible = !seen.isNull && seen.width >= 2 && seen.height >= 2
        guard isVisible || frame.isNull else { return }
        let size = isVisible ? seen.width * seen.height : 0
        guard page == nil || size > page!.size else { return }
        page = (size, site, address)
    }

    // MARK: Names

    private func name(_ element: Element, _ facts: Facts, help: String = "") -> String {
        for name in [facts.text(kAXTitleAttribute), facts.text(kAXDescriptionAttribute)] where !name.isEmpty { return Self.short(name) }
        if let label = element.element(kAXTitleUIElementAttribute) {
            let text = [label.text(kAXValueAttribute), label.text(kAXTitleAttribute)].first { !$0.isEmpty } ?? ""
            if !text.isEmpty { return Self.short(text) }
        }
        return Self.short(help)
    }

    private static func short(_ text: String) -> String {
        let line = text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        return line.count > 200 ? String(line.prefix(200)) : line
    }

    static func words(inside element: Element, limit: Int) -> [String] {
        var texts: [String] = [], left = limit * 3
        func look(_ element: Element) {
            for child in element.children where left > 0 && texts.count < limit {
                left -= 1
                let facts = child.read([kAXRoleAttribute, kAXValueAttribute, kAXTitleAttribute, kAXDescriptionAttribute])
                let text = facts.text(kAXRoleAttribute) == kAXStaticTextRole ? facts.text(kAXValueAttribute)
                    : [facts.text(kAXTitleAttribute), facts.text(kAXDescriptionAttribute)].first { !$0.isEmpty } ?? ""
                if text.isEmpty { look(child) } else { texts.append(short(text)) }
            }
        }
        look(element)
        return texts
    }

    /// A field without a name gets the words beside or above it, and the line with these words goes. What stands beside a
    /// word such as Password is hidden, whatever kind of thing it is.
    mutating func joinLabels() {
        let nameless: Set = ["field", "textarea", "combobox", "popup", "password", "slider", "stepper", "search", "date"]
        func words(_ label: Int) -> String { found[label].name.trimmingCharacters(in: CharacterSet(charactersIn: ": ")) }
        let texts = found.indices.filter { found[$0].role == "text" && !found[$0].isFixed }
        let labels = texts.filter { found[$0].name.count < 60 }, colons = texts.filter { found[$0].name.hasSuffix(":") }
        /// What stands behind "Number:" is most likely the number, and says nothing about the field that comes next.
        func isValue(_ text: Int) -> Bool {
            colons.contains {
                $0 != text && found[$0].section == found[text].section && found[$0].isWeb == found[text].isWeb
                    && found[$0].site == found[text].site && Self.isBeside(found[$0].frame, found[text].frame, found[$0].name)
            }
        }
        var used = Set<Int>()
        for index in found.indices where nameless.contains(found[index].role) || found[index].isFixed {
            let field = found[index]
            // Pages name their fields themselves. Only those that forgot it are looked at.
            if field.isWeb, !field.name.isEmpty { continue }
            let label = labels.filter {
                !used.contains($0) && found[$0].section == field.section && found[$0].isWeb == field.isWeb
                    && found[$0].site == field.site && Self.isLabel(found[$0], of: field)
            }
                .map { (isValue($0) ? 1 : 0, abs(found[$0].frame.midY - field.frame.midY), $0) }.min { ($0.0, $0.1) < ($1.0, $1.1) }?.2
            guard let label else { continue }
            let words = words(label)
            if field.isFixed {
                used.insert(label)
                found[index].name = Rules.isSecretName(words) ? words : "\(words): \(field.name)"
            } else {
                if field.name.isEmpty { found[index].name = words }
                if found[index].name.lowercased() == words.lowercased() { used.insert(label) }
            }
            if Rules.isSecretName(words) || !field.isFixed && Rules.isSecretName(found[index].name), !field.isSecret { hide(index) }
        }
        // Texts side by side, where the first says that the next one is a secret.
        let secret = Set(labels.filter { Rules.isSecretLabel(found[$0].name) })
        for label in secret.subtracting(used) {
            let place = found[label]
            for index in texts where !secret.contains(index) && found[index].section == place.section && found[index].row == place.row
                && found[index].isWeb == place.isWeb && found[index].site == place.site
                && Self.isBeside(place.frame, found[index].frame, place.name) {
                used.insert(label)
                found[index].name = words(label)
                hide(index)
            }
        }
        found = found.indices.filter { !used.contains($0) }.map { found[$0] }
    }

    /// Whether a text is where the label of a field would be: before it in the same line, or right above it.
    private static func isLabel(_ text: Found, of field: Found) -> Bool {
        if isBeside(text.frame, field.frame, text.name) { return true }
        let isAbove = text.frame.maxY <= field.frame.minY + 4 && field.frame.minY - text.frame.maxY < 14
            && abs(isRightToLeft(text.name) ? text.frame.maxX - field.frame.maxX : text.frame.minX - field.frame.minX) < 24
        let isAtTop = field.role == "textarea" && gap(text.frame, field.frame, text.name) && abs(text.frame.minY - field.frame.minY) < 12
        return isAbove || isAtTop
    }

    private static func isBeside(_ label: CGRect, _ field: CGRect, _ words: String) -> Bool {
        abs(label.midY - field.midY) < max(label.height, 14) * 0.7 && gap(label, field, words)
    }

    /// Whether the label ends shortly before the field begins. In Arabic and Hebrew that is on the right.
    private static func gap(_ label: CGRect, _ field: CGRect, _ words: String) -> Bool {
        let gap = isRightToLeft(words) ? label.minX - field.maxX : field.minX - label.maxX
        return gap >= -6 && gap < 60
    }

    private static func isRightToLeft(_ text: String) -> Bool {
        text.unicodeScalars.first { $0.properties.isAlphabetic }.map { (0x590...0x8ff).contains($0.value) || (0xfb1d...0xfefc).contains($0.value) } ?? false
    }

    /// Pages repeat the name of a control as a text beside it.
    mutating func dropEchoes() {
        found = found.indices.filter { index in
            let text = found[index]
            guard text.isWeb, text.role == "text" else { return true }
            return !(max(index - 2, 0)...min(index + 2, found.count - 1)).contains {
                $0 != index && found[$0].role != "text" && found[$0].isWeb && found[$0].site == text.site
                    && found[$0].name.caseInsensitiveCompare(text.name) == .orderedSame
            }
        }.map { found[$0] }
    }

    private mutating func hide(_ index: Int) {
        found[index].isSecret = true
        found[index].role = "password"
        found[index].value = nil
        found[index].length = nil
        secrets.append(found[index].frame)
    }

    // MARK: Order

    /// From the top to the bottom, and in one line from left to right. Pages have their own order already.
    private func sorted(_ children: [(Element, Facts)], isWeb: Bool) -> [(Element, Facts)] {
        guard !isWeb, children.count > 1 else { return children }
        let placed = children.map { ($0, $0.1.frame ?? .zero) }.sorted { $0.1.minY < $1.1.minY }
        var lines: [[((Element, Facts), CGRect)]] = []
        for child in placed {
            if let first = lines.last?.first?.1, child.1.midY < first.maxY - min(first.height, child.1.height) * 0.3 {
                lines[lines.count - 1].append(child)
            } else {
                lines.append([child])
            }
        }
        return lines.flatMap { $0.sorted { $0.1.minX < $1.1.minX } }.map(\.0)
    }
}
