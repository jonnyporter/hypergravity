import AppKit
import Observation

/// Launch and old-phone pairing decisions, kept outside `AppDelegate` so tests can verify them.
enum LaunchPolicy {
    enum LaunchAction: Equatable, Sendable {
        case stayInMenuBar
        case openMain
        case none
    }

    static func launchAction(
        isLoginLaunch: Bool,
        showsMenuBarItem: Bool,
        hasWindows: Bool
    ) -> LaunchAction {
        if isLoginLaunch, showsMenuBarItem {
            return .stayInMenuBar
        }
        return hasWindows ? .none : .openMain
    }

    /// Offers a new code once after updating to version 3 when an older phone checks in,
    /// without gating on the retired welcome launch window.
    static func shouldOfferPairingForOldPhone(hasShownNewCode: Bool) -> Bool {
        !hasShownNewCode
    }
}

/// What the person chose for this app on this Mac. Nothing here concerns the phone.
@MainActor
@Observable
final class Preferences {
    var offeredPermissions: Bool { didSet { store(offeredPermissions, "OfferedPermissions") } }
    var awakeForPhone: Bool { didSet { store(awakeForPhone, "AwakeForPhone") } }
    var keepsAwake: Bool { didSet { store(keepsAwake, "KeepAwake") } }
    var notifications: NotificationChoice { didSet { defaults.set(notifications.rawValue, forKey: "Notifications") } }
    var showsMenuBarItem: Bool { didSet { store(showsMenuBarItem, "MenuBarItem") } }
    /// The welcome was read to its end.
    var isWelcomed: Bool { didSet { store(isWelcomed, "Welcomed") } }
    /// The pairing window has come up by itself after the update to version 3. It does that once.
    var hasShownNewCode: Bool { didSet { store(hasShownNewCode, "ShownNewCode") } }
    /// Someone has seen where it goes when its window is closed.
    var knowsMenuBar: Bool { didSet { store(knowsMenuBar, "KnowsMenuBar") } }
    var hidesReachHint: Bool { didSet { store(hidesReachHint, "HidesReachHint") } }
    var hasQuickQuestion: Bool { didSet { store(hasQuickQuestion, "QuickQuestion") } }
    var quickQuestionKey: KeyChoice { didSet { storeKey() } }
    var hasSlingshot: Bool { didSet { store(hasSlingshot, "Slingshot") } }
    var listensSlingshot: Bool { didSet { store(listensSlingshot, "ListenSlingshot") } }
    var readsSlingshot: Bool { didSet { store(readsSlingshot, "ReadSlingshot") } }
    var slingshotStrict: Bool { didSet { store(slingshotStrict, "SlingshotStrict") } }
    var slingshotKey: KeyChoice { didSet { defaults.set(try? JSONEncoder().encode(slingshotKey), forKey: "SlingshotKey") } }
    var listOrder: ListOrder { didSet { defaults.set(listOrder.rawValue, forKey: "ListOrder") } }

    /// The choices of the last new session, for the next one.
    private(set) var lastFolder: String? { didSet { defaults.set(lastFolder, forKey: "LastFolder") } }
    private(set) var recentFolders: [String] { didSet { defaults.set(recentFolders, forKey: "RecentFolders") } }
    var bypassDefault: String? { didSet { defaults.set(bypassDefault, forKey: "BypassDefault") } }
    var lastMode: AgentMode { didSet { defaults.set(lastMode.rawValue, forKey: "LastMode") } }

    @ObservationIgnored private let defaults: UserDefaults

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        func flag(_ key: String, _ fallback: Bool) -> Bool { defaults.object(forKey: key) as? Bool ?? fallback }
        #if HG_TESTING
        offeredPermissions = true
        #else
        offeredPermissions = flag("OfferedPermissions", false)
        #endif
        awakeForPhone = flag("AwakeForPhone", false)
        keepsAwake = flag("KeepAwake", true)
        if let raw = defaults.string(forKey: "Notifications"), let choice = NotificationChoice(rawValue: raw) {
            notifications = choice
        } else if defaults.object(forKey: "NotifyWaiting") != nil || defaults.object(forKey: "NotifyDone") != nil {
            let waiting = flag("NotifyWaiting", true)
            let done = flag("NotifyDone", true)
            notifications = waiting ? (done ? .alsoReady : .needsYou) : .off
        } else {
            notifications = .needsYou
        }
        showsMenuBarItem = flag("MenuBarItem", true)
        isWelcomed = flag("Welcomed", false)
        hasShownNewCode = flag("ShownNewCode", false)
        knowsMenuBar = flag("KnowsMenuBar", false)
        hidesReachHint = flag("HidesReachHint", false)
        hasQuickQuestion = flag("QuickQuestion", false)
        quickQuestionKey = defaults.data(forKey: "QuickQuestionKey")
            .flatMap { try? JSONDecoder().decode(KeyChoice.self, from: $0) } ?? .original
        hasSlingshot = flag("Slingshot", true)
        listensSlingshot = flag("ListenSlingshot", true)
        readsSlingshot = flag("ReadSlingshot", true)
        slingshotStrict = flag("SlingshotStrict", false)
        slingshotKey = defaults.data(forKey: "SlingshotKey")
            .flatMap { try? JSONDecoder().decode(KeyChoice.self, from: $0) } ?? .slingshot
        listOrder = defaults.string(forKey: "ListOrder").flatMap(ListOrder.init) ?? .state
        lastFolder = defaults.string(forKey: "LastFolder")
        recentFolders = defaults.stringArray(forKey: "RecentFolders") ?? []
        bypassDefault = defaults.string(forKey: "BypassDefault")
        lastMode = AgentMode.lastChoice(in: defaults)
    }

    func used(folder: String) {
        lastFolder = folder
        recentFolders = Array(([folder] + recentFolders.filter { $0 != folder }).prefix(8))
    }

    private func store(_ value: Bool, _ key: String) { defaults.set(value, forKey: key) }

    private func storeKey() {
        defaults.set(try? JSONEncoder().encode(quickQuestionKey), forKey: "QuickQuestionKey")
    }
}

/// Preset snooze options for putting a session aside.
enum LaterPreset: String, Equatable, Sendable {
    case oneHour
    case today
    case tomorrow
    case nextMonday
    case untilNeedsYou

    static func options(for now: Date = Date(), calendar: Calendar = .current) -> [LaterPreset] {
        let dayOption: LaterPreset = calendar.component(.hour, from: now) < 17 ? .today : .tomorrow
        return [.oneHour, dayOption, .nextMonday, .untilNeedsYou]
    }

    var title: String {
        switch self {
        case .oneHour: return Copy.List.laterOneHour
        case .today: return Copy.List.laterToday
        case .tomorrow: return Copy.List.laterTomorrow
        case .nextMonday: return Copy.List.laterMonday
        case .untilNeedsYou: return Copy.List.laterUntilNeedsYou
        }
    }

    /// Returns the `later` value expected by `PATCH /api/sessions/{id}`.
    func value(from now: Date = Date(), calendar: Calendar = .current) -> String {
        switch self {
        case .oneHour:
            return TimestampFormatter.iso(now.addingTimeInterval(3600))
        case .today:
            let target = calendar.date(bySettingHour: 18, minute: 0, second: 0, of: now) ?? now.addingTimeInterval(3600)
            return TimestampFormatter.iso(target)
        case .tomorrow:
            let start = calendar.startOfDay(for: now)
            let nextDay = calendar.date(byAdding: .day, value: 1, to: start) ?? now.addingTimeInterval(86_400)
            let target = calendar.date(bySettingHour: 9, minute: 0, second: 0, of: nextDay) ?? nextDay
            return TimestampFormatter.iso(target)
        case .nextMonday:
            let start = calendar.startOfDay(for: now)
            let weekday = calendar.component(.weekday, from: start)
            // Always advance strictly past today, even when today is Monday (weekday 2).
            let daysUntilMonday = ((9 - weekday) % 7)
            let offset = daysUntilMonday == 0 ? 7 : daysUntilMonday
            let monday = calendar.date(byAdding: .day, value: offset, to: start) ?? now.addingTimeInterval(86_400 * 7)
            let target = calendar.date(bySettingHour: 9, minute: 0, second: 0, of: monday) ?? monday
            return TimestampFormatter.iso(target)
        case .untilNeedsYou:
            return "needs_you"
        }
    }
}

/// A key with its modifiers, as pressed.
struct KeyChoice: Codable, Equatable, Sendable {
    var code: UInt16
    /// `NSEvent.ModifierFlags`, only the four that count.
    var modifiers: UInt
    /// What the key prints, for showing it.
    var character: String

    /// Option and Space.
    static let original = KeyChoice(code: 49, modifiers: NSEvent.ModifierFlags.option.rawValue, character: " ")

    /// Option, Shift and Space. With Control and Option macOS changes the keyboard's language.
    static let slingshot = KeyChoice(
        code: 49, modifiers: NSEvent.ModifierFlags([.option, .shift]).rawValue, character: " "
    )

    var flags: NSEvent.ModifierFlags { NSEvent.ModifierFlags(rawValue: modifiers) }

    init(code: UInt16, modifiers: UInt, character: String) {
        self.code = code
        self.modifiers = modifiers
        self.character = character
    }

    /// `nil` for a key without Command, Option or Control, which would get in the way of typing.
    init?(_ event: NSEvent) {
        let flags = event.modifierFlags.intersection([.command, .option, .control, .shift])
        guard !flags.isDisjoint(with: [.command, .option, .control]) else { return nil }
        self.init(code: event.keyCode, modifiers: flags.rawValue, character: event.charactersIgnoringModifiers ?? "")
    }

    var text: String {
        var text = ""
        if flags.contains(.control) { text += "⌃" }
        if flags.contains(.option) { text += "⌥" }
        if flags.contains(.shift) { text += "⇧" }
        if flags.contains(.command) { text += "⌘" }
        switch code {
        case 49: return text + "Space"
        case 36: return text + "Return"
        case 48: return text + "Tab"
        case 53: return text + "Esc"
        case 123: return text + "←"
        case 124: return text + "→"
        case 125: return text + "↓"
        case 126: return text + "↑"
        default: return text + character.uppercased()
        }
    }
}
