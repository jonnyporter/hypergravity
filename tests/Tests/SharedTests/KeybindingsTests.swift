import Foundation
import Testing
@testable import Shared

struct KeybindingsTests {
    private static func repoRoot() -> URL {
        // tests/Tests/SharedTests/KeybindingsTests.swift -> repo root (code/)
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private static func loadDefaults() throws -> KeybindingsFile {
        let url = repoRoot()
            .appendingPathComponent("shared")
            .appendingPathComponent("Resources")
            .appendingPathComponent("default-keybindings.json")
        let data = try Data(contentsOf: url)
        return try JSONDecoder().decode(KeybindingsFile.self, from: data)
    }

    private static func parseAppCommandShortcuts() throws -> [String: (key: String, modifiers: [KeyModifier])] {
        let url = repoRoot()
            .appendingPathComponent("mac")
            .appendingPathComponent("Hypergravity")
            .appendingPathComponent("Model")
            .appendingPathComponent("AppCommand.swift")
        let text = try String(contentsOf: url, encoding: .utf8)
        let lines = text.components(separatedBy: .newlines)

        var cases: [String] = []
        var inEnumCases = false
        for line in lines {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("enum AppCommand:") {
                inEnumCases = true
                continue
            }
            if inEnumCases {
                if trimmed.hasPrefix("var id:") {
                    break
                }
                if trimmed.hasPrefix("case ") {
                    let rest = trimmed.dropFirst("case ".count)
                    for part in rest.split(separator: ",") {
                        let name = part.trimmingCharacters(in: .whitespaces)
                        if !name.isEmpty { cases.append(name) }
                    }
                }
            }
        }

        let keyMap: [String: String] = [
            ".return": "return",
            ".delete": "delete",
            ".upArrow": "up",
            ".downArrow": "down",
            ".leftArrow": "left",
            ".rightArrow": "right",
            ".escape": "escape",
            ".space": "space",
            ".tab": "tab",
        ]
        let modMap: [String: KeyModifier] = [
            ".command": .command,
            ".option": .option,
            ".control": .control,
            ".shift": .shift,
        ]
        var shortcuts: [String: (key: String, modifiers: [KeyModifier])] = [:]
        var inShortcut = false
        let pattern = try NSRegularExpression(
            pattern: #"^case \.(\w+): return \.init\(([^,)]+)(?:, modifiers: \[([^\]]*)\])?\)$"#
        )

        for line in lines {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("var shortcut: KeyboardShortcut") {
                inShortcut = true
                continue
            }
            if inShortcut && trimmed == "}" {
                break
            }
            guard inShortcut, trimmed.hasPrefix("case .") else { continue }
            let range = NSRange(trimmed.startIndex..<trimmed.endIndex, in: trimmed)
            guard let match = pattern.firstMatch(in: trimmed, range: range),
                  let nameRange = Range(match.range(at: 1), in: trimmed),
                  let keyRange = Range(match.range(at: 2), in: trimmed) else {
                Issue.record("Could not parse AppCommand shortcut line: \(trimmed)")
                continue
            }
            let name = String(trimmed[nameRange])
            let rawKey = trimmed[keyRange].trimmingCharacters(in: .whitespaces)
            let normalizedKey: String
            if rawKey.hasPrefix("\"") && rawKey.hasSuffix("\"") && rawKey.count >= 3 {
                let inner = String(rawKey.dropFirst().dropLast())
                normalizedKey = KeyCombo.normalizeKey(inner) ?? inner
            } else if let mapped = keyMap[rawKey] {
                normalizedKey = mapped
            } else {
                Issue.record("Unknown AppCommand key token: \(rawKey)")
                continue
            }

            let modifiers: [KeyModifier]
            if let modsRange = Range(match.range(at: 3), in: trimmed) {
                let rawMods = trimmed[modsRange]
                    .split(separator: ",")
                    .map { $0.trimmingCharacters(in: .whitespaces) }
                    .filter { !$0.isEmpty }
                modifiers = KeyModifier.canonical(rawMods.compactMap { modMap[$0] })
            } else {
                modifiers = [.command]
            }
            shortcuts[name] = (key: normalizedKey, modifiers: modifiers)
        }

        #expect(Set(shortcuts.keys) == Set(cases))
        #expect(cases.count >= 35)
        return shortcuts
    }

    @Test func defaultManifestIsValidAndMirrorsTerminalTable() throws {
        let file = try Self.loadDefaults()
        #expect(file.version == 1)
        #expect(KeymapValidator.validateAll(file.bindings).isEmpty)

        let byID = Dictionary(uniqueKeysWithValues: file.bindings.map { ($0.command, $0) })
        #expect(byID.count == file.bindings.count)

        let expected: [String: (String, [KeyModifier], KeyContext)] = [
            "changes": ("1", [.command, .option], .everywhere),
            "plan": ("2", [.command, .option], .everywhere),
            "files": ("3", [.command, .option], .everywhere),
            "checks": ("4", [.command, .option], .everywhere),
            "env": ("5", [.command, .option], .everywhere),
            "agreed": ("6", [.command, .option], .everywhere),
            "preview": ("7", [.command, .option], .everywhere),
            "terminal": ("`", [.control], .everywhere),
            "whyLine": ("y", [.command, .option], .everywhere),
            "rules": ("r", [.command, .control], .everywhere),
            "decisions": ("j", [.command, .option], .everywhere),
            "dictate": ("m", [.command, .option], .everywhere),
            "readAloud": ("l", [.command, .control], .everywhere),
            "thisMac": ("0", [.command], .everywhere),
            "listOrder": ("g", [.command, .option], .everywhere),
            "later": ("l", [.command, .shift], .everywhere),
            "archive": ("e", [.command, .shift], .everywhere),
            "previousSession": ("up", [.command, .option], .everywhere),
            "nextSession": ("down", [.command, .option], .everywhere),
            "send": ("return", [], .composer),
        ]
        for (command, spec) in expected {
            let entry = try #require(byID[command])
            #expect(entry.key == spec.0)
            #expect(entry.modifiers == spec.1)
            #expect(entry.when == spec.2)
        }
    }

    @Test func defaultManifestMatchesAppCommandSwift() throws {
        let file = try Self.loadDefaults()
        let byID = Dictionary(uniqueKeysWithValues: file.bindings.map { ($0.command, $0) })
        let appCommands = try Self.parseAppCommandShortcuts()
        for (command, shortcut) in appCommands {
            let entry = try #require(byID[command], "Missing AppCommand.\(command) in default-keybindings.json")
            #expect(entry.key == shortcut.key, "Key mismatch for \(command)")
            #expect(entry.modifiers == shortcut.modifiers, "Modifiers mismatch for \(command)")
        }
    }

    private static let allContexts: [KeyContext] = [.everywhere, .composer, .changes, .files, .checks, .list]
    private static let reservedShortcuts: [(String, [KeyModifier])] = [
        ("q", [.command]),
        ("h", [.command]),
        ("h", [.command, .option]),
        ("w", [.command]),
        ("m", [.command]),
        (",", [.command]),
        ("f", [.command, .control]),
        ("tab", [.command]),
        ("tab", [.command, .shift]),
        ("space", [.command]),
        ("space", [.control]),
        ("space", [.command, .control]),
    ]
    private static let fixedMenuShortcuts: [(String, [KeyModifier])] = [
        ("f", [.command]),
        ("f", [.command, .option]),
        ("g", [.command]),
        ("g", [.command, .shift]),
        ("e", [.command]),
        ("0", [.command, .option]),
        ("1", [.command]),
        ("2", [.command]),
        ("3", [.command]),
        ("4", [.command]),
        ("5", [.command]),
        ("6", [.command]),
        ("7", [.command]),
        ("8", [.command]),
        ("9", [.command]),
    ]
    private static let editingShortcuts: [(String, [KeyModifier])] = [
        ("e", [.option]),
        ("n", [.option, .shift]),
        ("z", [.command]),
        ("z", [.command, .shift]),
        ("x", [.command]),
        ("c", [.command]),
        ("v", [.command]),
        ("a", [.command]),
    ]
    private static let editingContexts: Set<KeyContext> = [.everywhere, .composer, .files]

    @Test func reservedEscapeAndFixedMenuKeysAreRejected() {
        for (key, modifiers) in Self.reservedShortcuts {
            for context in [KeyContext.everywhere, .list] {
                let binding = KeyBinding(
                    command: "changes",
                    key: key,
                    modifiers: modifiers,
                    when: context
                )
                #expect(KeymapValidator.validate(binding).map(\.code) == [.reserved])
            }
        }

        for mods: [KeyModifier] in [[], [.command], [.option]] {
            for context in Self.allContexts {
                let binding = KeyBinding(command: "changes", key: "escape", modifiers: mods, when: context)
                #expect(KeymapValidator.validate(binding).map(\.code) == [.escape])
            }
        }

        for (key, modifiers) in Self.fixedMenuShortcuts {
            for context in [KeyContext.everywhere, .changes] {
                let binding = KeyBinding(
                    command: "changes",
                    key: key,
                    modifiers: modifiers,
                    when: context
                )
                #expect(KeymapValidator.validate(binding).map(\.code) == [.fixedMenu])
            }
        }
    }

    @Test func editingKeysFollowContextRules() {
        for (key, modifiers) in Self.editingShortcuts {
            for context in Self.allContexts {
                let binding = KeyBinding(
                    command: "changes",
                    key: key,
                    modifiers: modifiers,
                    when: context
                )
                let codes = KeymapValidator.validate(binding).map(\.code)
                if Self.editingContexts.contains(context) {
                    #expect(codes == [.editing])
                } else {
                    #expect(codes.isEmpty)
                }
            }
        }
    }

    @Test func nonPrintingAndBareKeyRules() {
        let bareReturnAllowed: Set<KeyContext> = [.composer, .list, .checks]
        let bareDeleteAllowed: Set<KeyContext> = [.list]
        let bareArrowAllowed: Set<KeyContext> = [.list, .checks]

        for key in ["a", "1", ".", "/", "`", "space", "tab"] {
            for context in Self.allContexts {
                let binding = KeyBinding(command: "changes", key: key, modifiers: [], when: context)
                #expect(KeymapValidator.validate(binding).map(\.code) == [.modifierRequired])
            }
        }
        for key in ["a", "return", "delete", "up", "space"] {
            let binding = KeyBinding(command: "changes", key: key, modifiers: [.shift], when: .list)
            #expect(KeymapValidator.validate(binding).map(\.code) == [.modifierRequired])
        }
        for context in Self.allContexts {
            let ret = KeyBinding(command: "send", key: "return", modifiers: [], when: context)
            #expect(
                KeymapValidator.validate(ret).map(\.code)
                    == (bareReturnAllowed.contains(context) ? [] : [.contextRestricted])
            )
            let del = KeyBinding(command: "delete", key: "delete", modifiers: [], when: context)
            #expect(
                KeymapValidator.validate(del).map(\.code)
                    == (bareDeleteAllowed.contains(context) ? [] : [.contextRestricted])
            )
            for arrow in ["up", "down", "left", "right"] {
                let move = KeyBinding(command: "nextSession", key: arrow, modifiers: [], when: context)
                #expect(
                    KeymapValidator.validate(move).map(\.code)
                        == (bareArrowAllowed.contains(context) ? [] : [.contextRestricted])
                )
            }
        }
        let optSpace = KeyBinding(command: "search", key: "space", modifiers: [.option], when: .everywhere)
        #expect(KeymapValidator.validate(optSpace).isEmpty)
    }

    @Test func rejectedBindingsDoNotCauseFalseClashes() {
        let returnDefaults = [
            KeyBinding(command: "newSession", key: "n", modifiers: [.command], when: .everywhere),
            KeyBinding(command: "send", key: "return", modifiers: [], when: .composer),
        ]
        let returnResult = KeymapValidator.resolve(
            defaults: returnDefaults,
            overrides: [KeyBinding(command: "newSession", key: "return", modifiers: [], when: .everywhere)]
        )
        #expect(returnResult.issues.map(\.code) == [.contextRestricted])
        #expect(returnResult.issues.map(\.command) == ["newSession"])
        #expect(returnResult.clashes.isEmpty)

        let editingDefaults = [
            KeyBinding(command: "newSession", key: "n", modifiers: [.command], when: .everywhere),
            KeyBinding(command: "files", key: "z", modifiers: [.command], when: .changes),
        ]
        let editingResult = KeymapValidator.resolve(
            defaults: editingDefaults,
            overrides: [KeyBinding(command: "newSession", key: "z", modifiers: [.command], when: .everywhere)]
        )
        #expect(editingResult.issues.map(\.code) == [.editing])
        #expect(editingResult.issues.map(\.command) == ["newSession"])
        #expect(editingResult.clashes.isEmpty)
    }

    @Test func contextOverlapOverrideAndUnbindResolution() throws {
        let defaults = [
            KeyBinding(command: "changes", key: "1", modifiers: [.command, .option], when: .everywhere),
            KeyBinding(command: "files", key: "3", modifiers: [.command, .option], when: .everywhere),
            KeyBinding(command: "checks", key: "4", modifiers: [.command, .option], when: .everywhere),
            KeyBinding(command: "send", key: "return", modifiers: [], when: .composer),
        ]

        let valid = KeymapValidator.resolve(
            defaults: defaults,
            overrides: [
                KeyBinding(command: "changes", key: "d", modifiers: [.option, .command], when: .changes),
                KeyBinding(command: "files", key: "d", modifiers: [.command, .option], when: .files),
                KeyBinding(command: "checks", key: "1", modifiers: [.command, .option], when: .everywhere),
                KeyBinding(command: "send", key: "enter", modifiers: [.control], when: .composer),
            ]
        )
        #expect(valid.isValid)
        #expect(valid.effective.first { $0.command == "changes" }?.modifiers == [.command, .option])
        #expect(valid.effective.first { $0.command == "send" }?.combo == KeyCombo(key: "return", modifiers: [.control]))

        let clashed = KeymapValidator.resolve(
            defaults: defaults,
            overrides: [
                KeyBinding(command: "changes", key: "d", modifiers: [.command, .option], when: .everywhere),
                KeyBinding(command: "files", key: "d", modifiers: [.command, .option], when: .changes),
            ]
        )
        #expect(clashed.clashes.count == 1)
        #expect(clashed.clashes.first?.command == "files")
        #expect(clashed.clashes.first?.conflictingCommand == "changes")
        #expect(clashed.clashes.first?.conflictingContext == .everywhere)

        let unbind = KeyBinding(command: "files", key: nil, modifiers: [], when: .everywhere)
        let encoded = try JSONEncoder().encode(KeybindingsFile(bindings: [unbind]))
        let jsonString = try #require(String(data: encoded, encoding: .utf8))
        #expect(jsonString.contains(#""key":null"#))
        let decoded = try JSONDecoder().decode(KeybindingsFile.self, from: encoded)
        #expect(decoded.bindings == [unbind])

        let unknownStrict = KeymapValidator.resolve(
            defaults: defaults,
            overrides: [KeyBinding(command: "future", key: "d", modifiers: [.command, .option])],
            strictCommands: true
        )
        #expect(unknownStrict.issues.map(\.code) == [.unknownCommand])

        let unknownRelaxed = KeymapValidator.resolve(
            defaults: defaults,
            overrides: [KeyBinding(command: "future", key: "d", modifiers: [.command, .option])],
            strictCommands: false
        )
        #expect(unknownRelaxed.isValid)
    }

    @Test func schemaValidationAndKindlyResponseDecoding() throws {
        let shorthand = Data(#"{"version":1,"bindings":[{"command":"changes","key":null}]}"#.utf8)
        let parsed = try JSONDecoder().decode(KeybindingsFile.self, from: shorthand)
        #expect(parsed.bindings == [KeyBinding(command: "changes", key: nil, modifiers: [], when: .everywhere)])

        let badPayloads = [
            #"{"version":2,"bindings":[]}"#,
            #"{"version":1,"bindings":[{"command":"","key":null}]}"#,
            #"{"version":1,"bindings":[{"command":"changes","key":"d","modifiers":["super"],"when":"everywhere"}]}"#,
            #"{"version":1,"bindings":[{"command":"changes","key":"d","modifiers":["command"],"when":"sidebar"}]}"#,
            #"{"version":1,"bindings":[{"command":"changes","key":"","modifiers":["command"],"when":"everywhere"}]}"#,
            #"{"version":1,"bindings":[{"command":"changes","key":"   ","modifiers":["command"],"when":"everywhere"}]}"#,
            #"{"version":1,"bindings":[{"command":"changes","key":"superkey","modifiers":["command"],"when":"everywhere"}]}"#,
            #"{"version":1,"bindings":[{"command":"changes","key":123,"modifiers":["command"],"when":"everywhere"}]}"#,
        ]
        for raw in badPayloads {
            #expect(throws: (any Error).self) {
                try JSONDecoder().decode(KeybindingsFile.self, from: Data(raw.utf8))
            }
        }

        let sparseResponse = Data(#"{"version":1,"bindings":[{"command":"changes","key":"d","modifiers":["command","option"],"when":"everywhere"},{"command":"files","key":"superkey","modifiers":["command"],"when":"everywhere"},"bad"]}"#.utf8)
        let response = try JSONDecoder().decode(KeysResponse.self, from: sparseResponse)
        #expect(response.version == 1)
        #expect(response.path.isEmpty)
        #expect(response.bindings.count == 1)
        #expect(response.bindings.first?.displayText == "⌥⌘D")
        #expect(response.error == nil)

        #expect(KeymapValidator.validate(KeyBinding(command: "changes", key: "superkey", modifiers: [.command])).map(\.code) == [.invalidKey])
        #expect(KeymapValidator.validate(KeyBinding(command: "changes", key: "", modifiers: [.command])).map(\.code) == [.invalidKey])
    }
}
