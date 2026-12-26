import AppKit
import Darwin
import Foundation
import Observation

/// Loads, validates, persists, exports, and imports Mac keyboard shortcut overrides.
@MainActor
@Observable
final class KeymapStore {
    static let shared = KeymapStore()
    static let didChangeNotification = Notification.Name("HypergravityKeymapDidChange")

    enum RebindResult: Equatable, Sendable {
        case applied
        case clash([KeyBindingIssue], conflictingCommands: [KeyBinding])
        case rejected(KeyBindingIssue)
        case saveFailed(String)
    }

    enum ImportResult: Equatable, Sendable {
        case imported(count: Int)
        case rejected(String)
    }

    /// Manifest defaults not yet represented in `AppCommand`, kept in sync with `default-keybindings.json`.
    nonisolated static let reservedManifestDefaults: [KeyBinding] = [
        KeyBinding(command: "agreed", key: "6", modifiers: [.command, .option], when: .everywhere),
        KeyBinding(command: "whyLine", key: "y", modifiers: [.command, .option], when: .everywhere),
    ]

    let fileURL: URL
    let defaults: [KeyBinding]
    let reservedDefaults: [KeyBinding]

    private(set) var overrides: [KeyBinding] = []
    private(set) var effective: [KeyBinding]
    private(set) var lastError: String?
    private(set) var revision = 0
    /// Suppresses global scoped-key dispatch while the user is recording a new shortcut.
    var isRecordingShortcut = false

    @ObservationIgnored private var defaultsByID: [String: KeyBinding]
    @ObservationIgnored private var reservedDefaultsByID: [String: KeyBinding]
    @ObservationIgnored private var effectiveByID: [String: KeyBinding]
    @ObservationIgnored private var overridesByID: [String: KeyBinding]

    init(
        fileURL: URL = KeymapStore.defaultFileURL(),
        defaults: [KeyBinding] = AppCommand.defaultBindings,
        reservedDefaults: [KeyBinding] = KeymapStore.reservedManifestDefaults,
        loadImmediately: Bool = true
    ) {
        self.fileURL = fileURL
        self.defaults = defaults
        self.reservedDefaults = reservedDefaults
        self.defaultsByID = Dictionary(uniqueKeysWithValues: defaults.map { ($0.command, $0) })
        self.reservedDefaultsByID = Dictionary(uniqueKeysWithValues: reservedDefaults.map { ($0.command, $0) })
        self.effective = defaults
        self.effectiveByID = self.defaultsByID
        self.overridesByID = [:]
        if loadImmediately {
            load()
        }
    }

    nonisolated static func defaultFileURL(environment: [String: String] = ProcessInfo.processInfo.environment) -> URL {
        if let raw = environment["HYPERGRAVITY_CONFIG"]?.trimmingCharacters(in: .whitespacesAndNewlines),
           !raw.isEmpty {
            let expanded = (raw as NSString).expandingTildeInPath
            return URL(fileURLWithPath: expanded)
                .deletingLastPathComponent()
                .appendingPathComponent("keybindings.json")
        }
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".hypergravity")
            .appendingPathComponent("keybindings.json")
    }

    // MARK: - Queries

    func binding(for command: AppCommand) -> KeyBinding {
        // Touch observed state so views reading cached lookups re-render on keymap updates.
        _ = revision
        return effectiveByID[command.rawValue] ?? command.defaultKeyBinding
    }

    func defaultBinding(for command: AppCommand) -> KeyBinding {
        defaultsByID[command.rawValue] ?? command.defaultKeyBinding
    }

    func isCustom(_ command: AppCommand) -> Bool {
        binding(for: command) != defaultBinding(for: command)
    }

    func displayKeys(for command: AppCommand) -> String? {
        binding(for: command).displayText
    }

    func clearError() {
        lastError = nil
    }

    func commandTitle(_ id: String) -> String {
        if let command = AppCommand(rawValue: id) {
            return command.title
        }
        switch id {
        case "agreed": return Copy.Agreed.label
        case "whyLine": return Copy.WhyLine.menuItem
        default: return id
        }
    }

    func issueMessage(for issue: KeyBindingIssue) -> String {
        switch issue.code {
        case .reserved:
            return Copy.MovingIn.keyReserved(issue.keys ?? "")
        case .editing:
            return Copy.MovingIn.keyEditing(issue.keys ?? "")
        case .modifierRequired:
            return Copy.MovingIn.keyModifierRequired
        case .clash:
            let otherID = issue.conflictingCommand ?? issue.command
            let context = issue.conflictingContext?.displayName ?? issue.when.displayName
            return Copy.MovingIn.keyClash(command: commandTitle(otherID), context: context)
        case .invalidKey, .escape, .fixedMenu, .contextRestricted, .duplicateCommand, .unknownCommand:
            return issue.message
        }
    }

    func clashMessage(for issues: [KeyBindingIssue]) -> String {
        let targets = issues.map { issue -> String in
            let otherID = issue.conflictingCommand ?? issue.command
            let context = issue.conflictingContext?.displayName ?? issue.when.displayName
            return "\(commandTitle(otherID)) (\(context))"
        }
        return Copy.MovingIn.keyClashes(targets)
    }

    func filteredCommands(query: String) -> [(group: AppCommand.Group, commands: [AppCommand])] {
        let words = query.split(whereSeparator: \.isWhitespace)
        return AppCommand.Group.allCases.compactMap { group in
            let matches = group.commands.filter { command in
                guard !words.isEmpty else { return true }
                let active = binding(for: command)
                let haystack = [
                    command.title,
                    command.explanation,
                    command.rawValue,
                    active.displayText ?? Copy.MovingIn.unbound,
                    active.when.displayName,
                ].joined(separator: " ")
                return words.allSatisfy { haystack.localizedStandardContains($0) }
            }
            return matches.isEmpty ? nil : (group, matches)
        }
    }

    /// Returns the non-menu-equivalent command bound to `combo` in `context`, preferring exact context matches.
    func scopedCommand(for combo: KeyCombo, in context: KeyContext) -> AppCommand? {
        var everywhereMatch: AppCommand?
        for command in AppCommand.allCases {
            let active = binding(for: command)
            guard MainMenu.menuKey(for: active).isEmpty,
                  active.combo == combo,
                  active.when == .everywhere || active.when == context else {
                continue
            }
            if active.when == context {
                return command
            }
            if everywhereMatch == nil {
                everywhereMatch = command
            }
        }
        return everywhereMatch
    }

    // MARK: - Persistence

    func load() {
        let fm = FileManager.default
        guard fm.fileExists(atPath: fileURL.path) else {
            lastError = nil
            applyState(overrides: [], effective: defaults, notify: false)
            return
        }
        do {
            let data = try Data(contentsOf: fileURL)
            let validated = try validateOverridesData(data)
            lastError = nil
            applyState(overrides: validated.overrides, effective: validated.effective, notify: true)
        } catch {
            // Keep the previous bindings active when the file cannot be read or fails validation.
            lastError = Copy.MovingIn.keybindingsLoadFailed
        }
    }

    @discardableResult
    func attemptRebind(
        _ command: AppCommand,
        to combo: KeyCombo?,
        in context: KeyContext,
        replaceConflicts: Bool = false
    ) -> RebindResult {
        let candidate = KeyBinding(
            command: command.rawValue,
            key: combo?.key,
            modifiers: combo.map { KeyModifier.canonical(Array($0.modifiers)) } ?? [],
            when: context
        )
        let otherBindings = effective.filter { $0.command != command.rawValue } + effectiveReservedAndExtra()
        let issues = KeymapValidator.validate(candidate, against: otherBindings)
        if let blocking = issues.first(where: { $0.code != .clash }) {
            return .rejected(localized(blocking))
        }
        let clashes = issues.filter { $0.code == .clash }
        if !clashes.isEmpty && !replaceConflicts {
            let localizedIssues = clashes.map(localized)
            let conflictingCommands = clashes.map { clash -> KeyBinding in
                let otherID = clash.conflictingCommand ?? ""
                return otherBindings.first(where: { $0.command == otherID })
                    ?? KeyBinding(
                        command: otherID,
                        key: combo?.key,
                        modifiers: candidate.modifiers,
                        when: clash.conflictingContext ?? .everywhere
                    )
            }
            return .clash(localizedIssues, conflictingCommands: conflictingCommands)
        }

        var nextOverridesByID = overridesByID
        for clash in clashes {
            guard let conflictID = clash.conflictingCommand else { continue }
            let conflictWhen = otherBindings.first(where: { $0.command == conflictID })?.when ?? .everywhere
            let cleared = KeyBinding(command: conflictID, key: nil, modifiers: [], when: conflictWhen)
            let baseBinding = defaultsByID[conflictID] ?? reservedDefaultsByID[conflictID]
            if baseBinding == cleared {
                nextOverridesByID.removeValue(forKey: conflictID)
            } else {
                nextOverridesByID[conflictID] = cleared
            }
        }
        if defaultBinding(for: command) == candidate {
            nextOverridesByID.removeValue(forKey: command.rawValue)
        } else {
            nextOverridesByID[command.rawValue] = candidate
        }

        let ordered = orderedOverrides(from: nextOverridesByID)
        let resolution = KeymapValidator.resolve(defaults: defaults, overrides: ordered, strictCommands: false)
        if !persist(overrides: ordered) {
            return .saveFailed(Copy.MovingIn.keybindingsSaveFailed)
        }
        lastError = nil
        applyState(overrides: ordered, effective: resolution.effective, notify: true)
        return .applied
    }

    @discardableResult
    func reset(_ command: AppCommand) -> RebindResult {
        let original = defaultBinding(for: command)
        return attemptRebind(command, to: original.combo, in: original.when, replaceConflicts: false)
    }

    @discardableResult
    func resetAll() -> Bool {
        if !persist(overrides: []) {
            lastError = Copy.MovingIn.keybindingsSaveFailed
            return false
        }
        lastError = nil
        applyState(overrides: [], effective: defaults, notify: true)
        return true
    }

    func exportData() throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        var data = try encoder.encode(KeybindingsFile(version: KeybindingsFile.currentVersion, bindings: overrides))
        data.append(0x0A)
        return data
    }

    func exportTo(url: URL) throws {
        let data = try exportData()
        try Self.writePrivateAtomically(data, to: url)
    }

    func importData(_ data: Data) -> ImportResult {
        let validated: (overrides: [KeyBinding], effective: [KeyBinding])
        do {
            validated = try validateOverridesData(data)
        } catch let error as ImportValidationError {
            return .rejected(error.message)
        } catch {
            return .rejected(Copy.MovingIn.keybindingsImportInvalid)
        }
        if !persist(overrides: validated.overrides) {
            return .rejected(Copy.MovingIn.keybindingsSaveFailed)
        }
        lastError = nil
        applyState(overrides: validated.overrides, effective: validated.effective, notify: true)
        return .imported(count: validated.overrides.count)
    }

    func importFrom(url: URL) -> ImportResult {
        do {
            let data = try Data(contentsOf: url)
            return importData(data)
        } catch {
            return .rejected(Copy.MovingIn.keybindingsImportInvalid)
        }
    }

    // MARK: - Event Conversion

    nonisolated static func keyCombo(from event: NSEvent) -> KeyCombo? {
        guard event.type == .keyDown else { return nil }
        let flags = event.modifierFlags.intersection([.command, .option, .control, .shift])
        var modifiers: Set<KeyModifier> = []
        if flags.contains(.command) { modifiers.insert(.command) }
        if flags.contains(.option) { modifiers.insert(.option) }
        if flags.contains(.control) { modifiers.insert(.control) }
        if flags.contains(.shift) { modifiers.insert(.shift) }

        let key: String?
        switch event.keyCode {
        case 53: key = "escape"
        case 36, 76: key = "return"
        case 51: key = "delete"
        case 48: key = "tab"
        case 49: key = "space"
        case 123: key = "left"
        case 124: key = "right"
        case 125: key = "down"
        case 126: key = "up"
        default:
            key = event.charactersIgnoringModifiers.flatMap(KeyCombo.normalizeKey)
        }
        guard let key else { return nil }
        return KeyCombo(key: key, modifiers: modifiers)
    }

    // MARK: - Helpers

    private struct ImportValidationError: Error {
        let message: String
    }

    private func localized(_ issue: KeyBindingIssue) -> KeyBindingIssue {
        KeyBindingIssue(
            code: issue.code,
            command: issue.command,
            keys: issue.keys,
            when: issue.when,
            message: issueMessage(for: issue),
            conflictingCommand: issue.conflictingCommand,
            conflictingContext: issue.conflictingContext
        )
    }

    private func effectiveReservedAndExtra() -> [KeyBinding] {
        let reserved = reservedDefaults.map { overridesByID[$0.command] ?? $0 }
        let extra = overrides.filter { defaultsByID[$0.command] == nil && reservedDefaultsByID[$0.command] == nil }
        return reserved + extra
    }

    private func orderedOverrides(from map: [String: KeyBinding]) -> [KeyBinding] {
        var result: [KeyBinding] = []
        var used: Set<String> = []
        for binding in defaults {
            if let override = map[binding.command] {
                result.append(override)
                used.insert(binding.command)
            }
        }
        let extras = map.keys.filter { !used.contains($0) }.sorted()
        for id in extras {
            if let override = map[id] {
                result.append(override)
            }
        }
        return result
    }

    private func validateOverridesData(_ data: Data) throws -> (overrides: [KeyBinding], effective: [KeyBinding]) {
        let file: KeybindingsFile
        do {
            file = try JSONDecoder().decode(KeybindingsFile.self, from: data)
        } catch {
            throw ImportValidationError(message: Copy.MovingIn.keybindingsImportInvalid)
        }
        var seen: Set<String> = []
        for entry in file.bindings where !seen.insert(entry.command).inserted {
            let duplicate = KeyBindingIssue(
                code: .duplicateCommand,
                command: entry.command,
                keys: entry.displayText,
                when: entry.when,
                message: Copy.MovingIn.keyListedTwice(commandTitle(entry.command))
            )
            throw ImportValidationError(message: issueMessage(for: duplicate))
        }
        let resolution = KeymapValidator.resolve(defaults: defaults, overrides: file.bindings, strictCommands: false)
        if let first = resolution.issues.first {
            throw ImportValidationError(message: issueMessage(for: first))
        }
        let overrideMap = Dictionary(uniqueKeysWithValues: file.bindings.map { ($0.command, $0) })
        let reserved = reservedDefaults.map { overrideMap[$0.command] ?? $0 }
        let extra = file.bindings.filter { defaultsByID[$0.command] == nil && reservedDefaultsByID[$0.command] == nil }
        if !reserved.isEmpty || !extra.isEmpty {
            let allIssues = KeymapValidator.validateAll(resolution.effective + reserved + extra)
            if let first = allIssues.first {
                throw ImportValidationError(message: issueMessage(for: first))
            }
        }
        return (file.bindings, resolution.effective)
    }

    private func applyState(overrides: [KeyBinding], effective: [KeyBinding], notify: Bool) {
        self.overrides = overrides
        self.overridesByID = Dictionary(uniqueKeysWithValues: overrides.map { ($0.command, $0) })
        self.effective = effective
        self.effectiveByID = Dictionary(uniqueKeysWithValues: effective.map { ($0.command, $0) })
        if notify {
            revision += 1
            NotificationCenter.default.post(name: Self.didChangeNotification, object: self)
        }
    }

    private func persist(overrides: [KeyBinding]) -> Bool {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        guard var data = try? encoder.encode(
            KeybindingsFile(version: KeybindingsFile.currentVersion, bindings: overrides)
        ) else {
            lastError = Copy.MovingIn.keybindingsSaveFailed
            return false
        }
        data.append(0x0A)
        do {
            try Self.writePrivateAtomically(data, to: fileURL)
            return true
        } catch {
            lastError = Copy.MovingIn.keybindingsSaveFailed
            return false
        }
    }

    static func writePrivateAtomically(_ data: Data, to url: URL) throws {
        let fm = FileManager.default
        let parent = url.deletingLastPathComponent()
        let parentExisted = fm.fileExists(atPath: parent.path)
        if !parentExisted {
            try fm.createDirectory(at: parent, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        }
        let tempURL = parent.appendingPathComponent(".\(url.lastPathComponent).\(UUID().uuidString).tmp")
        let fd = tempURL.withUnsafeFileSystemRepresentation { path -> Int32 in
            guard let path else { return -1 }
            return Darwin.open(path, O_WRONLY | O_CREAT | O_EXCL, 0o600)
        }
        guard fd >= 0 else {
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
        var fdOpen = true
        var renamed = false
        defer {
            if fdOpen {
                _ = Darwin.close(fd)
            }
            if !renamed {
                try? fm.removeItem(at: tempURL)
            }
        }
        try data.withUnsafeBytes { rawBuffer in
            guard let base = rawBuffer.baseAddress else { return }
            var written = 0
            while written < rawBuffer.count {
                let count = Darwin.write(fd, base.advanced(by: written), rawBuffer.count - written)
                if count < 0 {
                    if errno == EINTR { continue }
                    throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
                }
                written += count
            }
        }
        if Darwin.fsync(fd) != 0 {
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
        fdOpen = false
        if Darwin.close(fd) != 0 {
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
        let renameResult = tempURL.withUnsafeFileSystemRepresentation { src in
            url.withUnsafeFileSystemRepresentation { dst in
                guard let src, let dst else { return Int32(-1) }
                return Darwin.rename(src, dst)
            }
        }
        guard renameResult == 0 else {
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
        renamed = true
        url.withUnsafeFileSystemRepresentation { path in
            if let path { _ = Darwin.chmod(path, 0o600) }
        }
    }
}
