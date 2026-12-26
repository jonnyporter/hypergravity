import Foundation

/// Where a custom keyboard shortcut is active. Bindings clash only when contexts overlap.
enum KeyContext: String, Codable, CaseIterable, Hashable, Sendable {
    case everywhere, composer, changes, files, checks, list

    func overlaps(_ other: KeyContext) -> Bool {
        self == .everywhere || other == .everywhere || self == other
    }

    var displayName: String {
        switch self {
        case .everywhere: return Copy.Screen.labelEverywhere // words: draft
        case .composer: return Copy.Screen.labelInMessageBox // words: draft
        case .changes: return Copy.Screen.labelInChanges // words: draft
        case .files: return Copy.Screen.labelInFiles // words: draft
        case .checks: return Copy.Screen.labelInChecks // words: draft
        case .list: return Copy.Screen.labelInSessionList // words: draft
        }
    }
}

/// Modifier keys supported in keybindings.json and shortcut validation.
enum KeyModifier: String, Codable, CaseIterable, Hashable, Sendable {
    case command, option, control, shift

    /// Canonical order written to keybindings.json.
    static let jsonOrder: [KeyModifier] = [.command, .option, .control, .shift]
    /// Display order matching macOS menus and `AppCommand.text`.
    static let symbolOrder: [KeyModifier] = [.control, .option, .shift, .command]

    var symbol: String {
        switch self {
        case .control: return "⌃"
        case .option: return "⌥"
        case .shift: return "⇧"
        case .command: return "⌘"
        }
    }

    /// Shift alone does not keep a printing key from interrupting typing.
    var isShortcutModifier: Bool { self != .shift }

    static func canonical(_ modifiers: [KeyModifier]) -> [KeyModifier] {
        let present = Set(modifiers)
        return jsonOrder.filter { present.contains($0) }
    }
}

/// Normalized key plus modifier set used for rule checks and overlap comparisons.
struct KeyCombo: Equatable, Hashable, Sendable {
    let key: String
    let modifiers: Set<KeyModifier>

    init(key: String, modifiers: Set<KeyModifier> = []) {
        self.key = Self.normalizeKey(key) ?? key
        self.modifiers = modifiers
    }

    static func normalizeKey(_ raw: String) -> String? {
        if raw == " " { return "space" }
        if raw == "\r" || raw == "\n" { return "return" }
        if raw == "\t" { return "tab" }
        if raw == "\u{1B}" { return "escape" }
        if raw == "\u{8}" || raw == "\u{7F}" { return "delete" }
        if raw == "\u{F700}" { return "up" }
        if raw == "\u{F701}" { return "down" }
        if raw == "\u{F702}" { return "left" }
        if raw == "\u{F703}" { return "right" }
        guard !raw.isEmpty else { return nil }
        guard raw == raw.trimmingCharacters(in: .whitespacesAndNewlines) else { return nil }
        let lower = raw.lowercased()
        switch lower {
        case "return", "enter": return "return"
        case "delete", "backspace": return "delete"
        case "tab": return "tab"
        case "space": return "space"
        case "escape", "esc": return "escape"
        case "up", "uparrow": return "up"
        case "down", "downarrow": return "down"
        case "left", "leftarrow": return "left"
        case "right", "rightarrow": return "right"
        default:
            guard lower.unicodeScalars.count == 1,
                  let scalar = lower.unicodeScalars.first,
                  scalar.value >= 0x21 && scalar.value <= 0x7E else {
                return nil
            }
            return lower
        }
    }

    static func displayKey(_ normalized: String) -> String {
        switch normalized {
        case "return": return Copy.Screen.labelReturn
        case "delete": return Copy.Screen.labelDelete2
        case "tab": return Copy.Screen.labelTab
        case "space": return Copy.Screen.labelSpace
        case "escape": return Copy.Screen.labelEsc
        case "up": return "↑"
        case "down": return "↓"
        case "left": return "←"
        case "right": return "→"
        default: return normalized.uppercased()
        }
    }

    var displayText: String {
        let prefix = KeyModifier.symbolOrder.filter { modifiers.contains($0) }.map(\.symbol).joined()
        return prefix + Self.displayKey(key)
    }

    var hasShortcutModifier: Bool {
        modifiers.contains { $0.isShortcutModifier }
    }
}

/// One command binding in `default-keybindings.json` or `~/.hypergravity/keybindings.json`.
/// A nil `key` explicitly unbinds the command.
struct KeyBinding: Codable, Equatable, Hashable, Sendable {
    let command: String
    var key: String?
    var modifiers: [KeyModifier]
    var when: KeyContext

    init(
        command: String,
        key: String?,
        modifiers: [KeyModifier] = [],
        when: KeyContext = .everywhere
    ) {
        self.command = command
        self.key = key.map { KeyCombo.normalizeKey($0) ?? $0 }
        self.modifiers = KeyModifier.canonical(modifiers)
        self.when = when
    }

    var isUnbound: Bool { key == nil }

    var combo: KeyCombo? {
        guard let key, let normalized = KeyCombo.normalizeKey(key) else { return nil }
        return KeyCombo(key: normalized, modifiers: Set(modifiers))
    }

    var displayText: String? {
        guard let combo else { return nil }
        return combo.displayText
    }

    enum CodingKeys: String, CodingKey {
        case command, key, modifiers, when
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawCommand = try c.decode(String.self, forKey: .command)
        let trimmed = rawCommand.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw DecodingError.dataCorruptedError(
                forKey: .command, in: c, debugDescription: "Command name is empty."
            )
        }
        command = trimmed
        if let rawKey = try c.decodeIfPresent(String.self, forKey: .key) {
            guard let normalized = KeyCombo.normalizeKey(rawKey) else {
                throw DecodingError.dataCorruptedError(
                    forKey: .key, in: c, debugDescription: "Unrecognized key: \(rawKey)."
                )
            }
            key = normalized
        } else {
            key = nil
        }
        if let rawModifiers = try c.decodeIfPresent([String].self, forKey: .modifiers) {
            var parsed: [KeyModifier] = []
            for name in rawModifiers {
                guard let modifier = KeyModifier(rawValue: name) else {
                    throw DecodingError.dataCorruptedError(
                        forKey: .modifiers, in: c, debugDescription: "Unknown modifier: \(name)."
                    )
                }
                parsed.append(modifier)
            }
            modifiers = KeyModifier.canonical(parsed)
        } else {
            modifiers = []
        }
        if let rawContext = try c.decodeIfPresent(String.self, forKey: .when) {
            guard let context = KeyContext(rawValue: rawContext) else {
                throw DecodingError.dataCorruptedError(
                    forKey: .when, in: c, debugDescription: "Unknown context: \(rawContext)."
                )
            }
            when = context
        } else {
            when = .everywhere
        }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(command, forKey: .command)
        // Encode null explicitly so unbind overrides survive round trips.
        try c.encode(key, forKey: .key)
        try c.encode(KeyModifier.canonical(modifiers), forKey: .modifiers)
        try c.encode(when, forKey: .when)
    }
}

/// On-disk schema for `default-keybindings.json` and `~/.hypergravity/keybindings.json`.
struct KeybindingsFile: Codable, Equatable, Sendable {
    static let currentVersion = 1

    var version: Int
    var bindings: [KeyBinding]

    init(version: Int = Self.currentVersion, bindings: [KeyBinding] = []) {
        self.version = version
        self.bindings = bindings
    }

    enum CodingKeys: String, CodingKey {
        case version, bindings
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let parsedVersion = try c.decode(Int.self, forKey: .version)
        guard parsedVersion == Self.currentVersion else {
            throw DecodingError.dataCorruptedError(
                forKey: .version,
                in: c,
                debugDescription: "Unsupported keybindings version: \(parsedVersion)."
            )
        }
        version = parsedVersion
        bindings = try c.decode([KeyBinding].self, forKey: .bindings)
    }
}

/// System, editing, and fixed menu shortcuts enforced identically by the helper and apps.
enum SystemKeys {
    static let alwaysReserved: Set<KeyCombo> = [
        KeyCombo(key: "q", modifiers: [.command]),
        KeyCombo(key: "h", modifiers: [.command]),
        KeyCombo(key: "h", modifiers: [.command, .option]),
        KeyCombo(key: "w", modifiers: [.command]),
        KeyCombo(key: "m", modifiers: [.command]),
        KeyCombo(key: ",", modifiers: [.command]),
        KeyCombo(key: "f", modifiers: [.command, .control]),
        KeyCombo(key: "tab", modifiers: [.command]),
        KeyCombo(key: "tab", modifiers: [.command, .shift]),
        KeyCombo(key: "space", modifiers: [.command]),
        KeyCombo(key: "space", modifiers: [.control]),
        KeyCombo(key: "space", modifiers: [.command, .control]),
    ]

    static let editingKeys: Set<KeyCombo> = [
        KeyCombo(key: "z", modifiers: [.command]),
        KeyCombo(key: "z", modifiers: [.command, .shift]),
        KeyCombo(key: "x", modifiers: [.command]),
        KeyCombo(key: "c", modifiers: [.command]),
        KeyCombo(key: "v", modifiers: [.command]),
        KeyCombo(key: "a", modifiers: [.command]),
    ]

    static let editingContexts: Set<KeyContext> = [.everywhere, .composer, .files]

    static let fixedMenuKeys: Set<KeyCombo> = {
        var keys: Set<KeyCombo> = [
            KeyCombo(key: "f", modifiers: [.command]),
            KeyCombo(key: "f", modifiers: [.command, .option]),
            KeyCombo(key: "g", modifiers: [.command]),
            KeyCombo(key: "g", modifiers: [.command, .shift]),
            KeyCombo(key: "e", modifiers: [.command]),
            KeyCombo(key: "0", modifiers: [.command, .option]),
        ]
        for digit in 1...9 {
            keys.insert(KeyCombo(key: String(digit), modifiers: [.command]))
        }
        return keys
    }()

    static let bareReturnContexts: Set<KeyContext> = [.composer, .list, .checks]
    static let bareDeleteContexts: Set<KeyContext> = [.list]
    static let bareArrowContexts: Set<KeyContext> = [.list, .checks]
    static let arrowKeys: Set<String> = ["up", "down", "left", "right"]
}

/// One validation problem or clash found in a keybinding configuration.
struct KeyBindingIssue: Codable, Equatable, Hashable, Sendable {
    enum Kind: String, Codable, Sendable {
        case invalidKey = "invalid_key"
        case escape
        case reserved
        case fixedMenu = "fixed_menu"
        case modifierRequired = "modifier_required"
        case contextRestricted = "context_restricted"
        case editing
        case duplicateCommand = "duplicate_command"
        case unknownCommand = "unknown_command"
        case clash
    }

    let code: Kind
    let command: String
    let keys: String?
    let when: KeyContext
    let message: String
    let conflictingCommand: String?
    let conflictingContext: KeyContext?

    init(
        code: Kind,
        command: String,
        keys: String?,
        when: KeyContext,
        message: String,
        conflictingCommand: String? = nil,
        conflictingContext: KeyContext? = nil
    ) {
        self.code = code
        self.command = command
        self.keys = keys
        self.when = when
        self.message = message
        self.conflictingCommand = conflictingCommand
        self.conflictingContext = conflictingContext
    }

    enum CodingKeys: String, CodingKey {
        case code, command, keys, when, message
        case conflictingCommand = "conflicting_command"
        case conflictingContext = "conflicting_context"
    }
}

/// Result of merging defaults with override entries and validating the full keymap.
struct KeymapResolution: Equatable, Sendable {
    let effective: [KeyBinding]
    let issues: [KeyBindingIssue]

    var clashes: [KeyBindingIssue] {
        issues.filter { $0.code == .clash }
    }

    var isValid: Bool { issues.isEmpty }
}

/// Validates keybindings against reserved, editing, non-printing, and context overlap rules.
enum KeymapValidator {
    static func validate(
        _ binding: KeyBinding,
        against existing: [KeyBinding] = [],
        knownCommands: Set<String>? = nil
    ) -> [KeyBindingIssue] {
        var issues: [KeyBindingIssue] = []
        if let knownCommands, !knownCommands.contains(binding.command) {
            issues.append(
                KeyBindingIssue(
                    code: .unknownCommand,
                    command: binding.command,
                    keys: binding.displayText,
                    when: binding.when,
                    message: Copy.Screen.labelUnknownCommand("\(binding.command)") // words: draft
                )
            )
        }
        guard let rawKey = binding.key else {
            return issues
        }
        guard let normalized = KeyCombo.normalizeKey(rawKey) else {
            let message = rawKey.isEmpty
                ? Copy.Screen.labelChooseAKeyForThisShortcut // words: draft
                : Copy.Screen.labelUnrecognizedKey("\(rawKey)") // words: draft
            issues.append(
                KeyBindingIssue(
                    code: .invalidKey,
                    command: binding.command,
                    keys: nil,
                    when: binding.when,
                    message: message
                )
            )
            return issues
        }
        let combo = KeyCombo(key: normalized, modifiers: Set(binding.modifiers))
        let display = combo.displayText
        if let singleIssue = checkRules(combo: combo, command: binding.command, when: binding.when, display: display) {
            issues.append(singleIssue)
            return issues
        }
        for other in existing where other.command != binding.command {
            guard let otherCombo = other.combo, otherCombo == combo, binding.when.overlaps(other.when) else {
                continue
            }
            issues.append(
                KeyBindingIssue(
                    code: .clash,
                    command: binding.command,
                    keys: display,
                    when: binding.when,
                    message: Copy.Screen.labelAlreadyUsedBy("\(other.command)", "\(other.when.displayName)"), // words: draft
                    conflictingCommand: other.command,
                    conflictingContext: other.when
                )
            )
        }
        return issues
    }

    static func validateAll(
        _ bindings: [KeyBinding],
        knownCommands: Set<String>? = nil
    ) -> [KeyBindingIssue] {
        var issues: [KeyBindingIssue] = []
        var seenCommands: Set<String> = []
        var accepted: [KeyBinding] = []
        for binding in bindings {
            if !seenCommands.insert(binding.command).inserted {
                issues.append(
                    KeyBindingIssue(
                        code: .duplicateCommand,
                        command: binding.command,
                        keys: binding.displayText,
                        when: binding.when,
                        message: Copy.Screen.labelShortcutForIsListedMoreThanOnce("\(binding.command)") // words: draft
                    )
                )
                continue
            }
            let found = validate(binding, against: accepted, knownCommands: knownCommands)
            issues.append(contentsOf: found)
            if binding.combo != nil,
               found.allSatisfy({ $0.code == .clash || $0.code == .unknownCommand }) {
                accepted.append(binding)
            }
        }
        return issues
    }

    static func resolve(
        defaults: [KeyBinding],
        overrides: [KeyBinding],
        strictCommands: Bool = true
    ) -> KeymapResolution {
        let known = Set(defaults.map(\.command))
        var issues: [KeyBindingIssue] = []
        var overrideMap: [String: KeyBinding] = [:]
        for override in overrides {
            if overrideMap[override.command] != nil {
                issues.append(
                    KeyBindingIssue(
                        code: .duplicateCommand,
                        command: override.command,
                        keys: override.displayText,
                        when: override.when,
                        message: Copy.Screen.labelShortcutForIsListedMoreThanOnce("\(override.command)") // words: draft
                    )
                )
                continue
            }
            if !known.contains(override.command) {
                if strictCommands {
                    issues.append(
                        KeyBindingIssue(
                            code: .unknownCommand,
                            command: override.command,
                            keys: override.displayText,
                            when: override.when,
                            message: Copy.Screen.labelUnknownCommand("\(override.command)") // words: draft
                        )
                    )
                }
                continue
            }
            overrideMap[override.command] = override
        }

        let effective = defaults.map { overrideMap[$0.command] ?? $0 }
        let bindingIssues = validateAll(effective)
        issues.append(contentsOf: bindingIssues)
        return KeymapResolution(effective: effective, issues: issues)
    }

    private static func checkRules(
        combo: KeyCombo,
        command: String,
        when: KeyContext,
        display: String
    ) -> KeyBindingIssue? {
        if combo.key == "escape" {
            return KeyBindingIssue(
                code: .escape,
                command: command,
                keys: display,
                when: when,
                message: Copy.Screen.labelIsReservedForClosingPanelsAndCan("\(display)") // words: draft
            )
        }
        if SystemKeys.alwaysReserved.contains(combo) {
            return KeyBindingIssue(
                code: .reserved,
                command: command,
                keys: display,
                when: when,
                message: Copy.Screen.labelBelongsToMacosAndCanTBe("\(display)") // words: draft
            )
        }
        if SystemKeys.fixedMenuKeys.contains(combo) {
            return KeyBindingIssue(
                code: .fixedMenu,
                command: command,
                keys: display,
                when: when,
                message: Copy.Screen.labelIsUsedByHypergravityMenusAndCan("\(display)") // words: draft
            )
        }
        if combo.modifiers.isEmpty {
            if combo.key == "return" {
                if !SystemKeys.bareReturnContexts.contains(when) {
                    return KeyBindingIssue(
                        code: .contextRestricted,
                        command: command,
                        keys: display,
                        when: when,
                        message: Copy.Screen.labelCanOnlyBeUsedWithoutModifiersIn("\(display)") // words: draft
                    )
                }
                return nil
            }
            if combo.key == "delete" {
                if !SystemKeys.bareDeleteContexts.contains(when) {
                    return KeyBindingIssue(
                        code: .contextRestricted,
                        command: command,
                        keys: display,
                        when: when,
                        message: Copy.Screen.labelCanOnlyBeUsedWithoutModifiersIn2("\(display)") // words: draft
                    )
                }
                return nil
            }
            if SystemKeys.arrowKeys.contains(combo.key) {
                if !SystemKeys.bareArrowContexts.contains(when) {
                    return KeyBindingIssue(
                        code: .contextRestricted,
                        command: command,
                        keys: display,
                        when: when,
                        message: Copy.Screen.labelCanOnlyBeUsedWithoutModifiersIn3("\(display)") // words: draft
                    )
                }
                return nil
            }
            return KeyBindingIssue(
                code: .modifierRequired,
                command: command,
                keys: display,
                when: when,
                message: Copy.Screen.labelAddCommandOptionOrControlSoThis // words: draft
            )
        }
        if !combo.hasShortcutModifier {
            return KeyBindingIssue(
                code: .modifierRequired,
                command: command,
                keys: display,
                when: when,
                message: Copy.Screen.labelAddCommandOptionOrControlSoThis // words: draft
            )
        }
        let typesLetter = combo.key.count == 1 && combo.key.first?.isLetter == true
            && combo.modifiers.subtracting([.shift]) == [.option]
        if typesLetter || SystemKeys.editingKeys.contains(combo), SystemKeys.editingContexts.contains(when) {
            return KeyBindingIssue(
                code: .editing,
                command: command,
                keys: display,
                when: when,
                message: Copy.Screen.labelIsUsedForEditingTextInThis("\(display)") // words: draft
            )
        }
        return nil
    }
}

/// Kindly decoded reply from `GET /api/keys` and `PUT /api/keys`.
struct KeysResponse: Codable, Equatable, Sendable {
    var version: Int = KeybindingsFile.currentVersion
    var path: String = ""
    var defaults: [KeyBinding] = []
    var overrides: [KeyBinding] = []
    var bindings: [KeyBinding] = []
    var issues: [KeyBindingIssue] = []
    var clashes: [KeyBindingIssue] = []
    var error: String?

    enum CodingKeys: String, CodingKey {
        case version, path, defaults, overrides, bindings, issues, clashes, error
    }

    init(
        version: Int = KeybindingsFile.currentVersion,
        path: String = "",
        defaults: [KeyBinding] = [],
        overrides: [KeyBinding] = [],
        bindings: [KeyBinding] = [],
        issues: [KeyBindingIssue] = [],
        clashes: [KeyBindingIssue] = [],
        error: String? = nil
    ) {
        self.version = version
        self.path = path
        self.defaults = defaults
        self.overrides = overrides
        self.bindings = bindings
        self.issues = issues
        self.clashes = clashes
        self.error = error
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        version = c.kindly(.version) ?? KeybindingsFile.currentVersion
        path = c.kindly(.path) ?? ""
        defaults = c.kindly(all: .defaults)
        overrides = c.kindly(all: .overrides)
        bindings = c.kindly(all: .bindings)
        issues = c.kindly(all: .issues)
        clashes = c.kindly(all: .clashes)
        error = c.kindly(.error)
    }
}
