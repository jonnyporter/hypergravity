import Foundation

struct PendingVoiceConfirmation: Equatable, Sendable {
    let itemID: String
    let actionName: String
    let prompt: String
    let requiresFaceID: Bool
}

enum VoiceDecisionResult: Equatable, Sendable {
    case action(name: String, note: String? = nil)
    case answer(text: String, isCustom: Bool)
    case blockedRequiresReview(message: String)
    case needsConfirmation(pending: PendingVoiceConfirmation)
    case later
    case putAside
    case previous
    case openReview
    case readAloud
    case unmatched(message: String)
}

enum VoiceConfirmationResult: Equatable, Sendable {
    case confirmed(PendingVoiceConfirmation)
    case cancelled
    case unmatched(message: String)
}

/// Parses spoken answers for the Decisions queue. Ambiguous speech never approves, at-stake or
/// must-read items block voice approval, and irreversible non-approval actions require read-back.
enum VoiceDecisionParser {
    static let confirmationTimeout: TimeInterval = 8.0

    static let irreversibleActions: Set<String> = [
        "land",
        "land_group",
        "always_allow",
        "clean_up",
        "remove_loser",
        "keep_race",
        "go_back",
        "push",
    ]

    private static let hedgeWords: Set<String> = [
        "maybe", "perhaps", "possibly", "probably", "might", "guess", "suppose",
        "unsure", "idk", "wait", "hold", "hmm", "hm", "um", "uh", "uhh", "umm",
        "err", "er", "sort", "kind", "unless", "except", "but", "if",
    ]

    private static let negationWords: Set<String> = [
        "no", "nope", "nah", "not", "don't", "dont", "won't", "wont", "never",
        "cancel", "stop", "deny", "refuse", "reject", "abort", "skip", "later",
    ]

    private static let fillerWords: Set<String> = ["um", "uh", "uhh", "umm", "hmm", "hm", "er", "err"]

    private static let affirmativeTokens: Set<String> = [
        "yes", "yeah", "yep", "yup", "ok", "okay", "sure", "allow", "approve", "confirm",
    ]

    private static let deferralOrControlWords: Set<String> = [
        "later", "snooze", "skip", "pass", "next", "previous", "prev", "cancel", "stop",
        "abort", "pause", "read", "repeat", "review", "open",
    ]

    private static let optionStopWords: Set<String> = [
        "a", "an", "and", "at", "by", "for", "from", "in", "into", "is", "it", "of",
        "on", "or", "the", "to", "with",
    ]

    private static let affirmativePhrases: Set<String> = [
        "yes", "yes please", "yeah", "yep", "yup", "ok", "okay", "sure",
        "allow", "allow it", "approve", "approve it", "yes allow", "yes allow it",
        "yes approve", "yes approve it",
    ]

    private static let confirmPhrases: Set<String> = [
        "yes", "yes please", "yeah", "yep", "yup", "confirm", "yes confirm",
        "do it", "yes do it",
    ]

    private static let denyOnlyPhrases: Set<String> = [
        "no", "nope", "nah", "deny", "deny it", "refuse", "refuse it", "reject", "reject it",
        "no thanks", "don't allow", "dont allow", "do not allow", "don't approve",
        "dont approve", "do not approve", "don't do it", "do not do it",
    ]

    private static let cancelOnlyPhrases: Set<String> = [
        "no", "nope", "nah", "cancel", "stop", "never mind", "nevermind", "abort",
        "deny", "refuse", "reject", "don't", "dont", "do not",
    ]

    private static let laterPhrases: Set<String> = [
        "later", "remind me later", "not now", "snooze", "snooze it", "ask later",
    ]

    private static let putAsidePhrases: Set<String> = [
        "put aside", "skip", "skip it", "next", "next one", "pass", "move on",
    ]

    private static let previousPhrases: Set<String> = [
        "previous", "prev", "last one", "back one", "go to previous",
    ]

    private static let reviewPhrases: Set<String> = [
        "review", "open", "open session", "open rule", "show details", "show more",
        "open it", "let me see",
    ]

    private static let readAloudPhrases: Set<String> = [
        "read", "read aloud", "read it", "repeat", "read again", "say again", "say that again",
    ]

    private static let alwaysPhrases: Set<String> = [
        "always", "always allow", "always allow it", "always here", "allow always",
    ]

    private static let landPhrases: Set<String> = [
        "merge", "merge it", "merge into main", "land", "land it",
    ]

    private static let landGroupPhrases: Set<String> = [
        "merge all", "merge group", "land group",
    ]

    private static let cleanUpPhrases: Set<String> = [
        "clean up", "remove copy", "remove its copy", "delete copy",
    ]

    private static let removeLoserPhrases: Set<String> = [
        "remove loser", "remove other copy", "remove the other copy",
    ]

    private static let keepRacePhrases: Set<String> = [
        "keep race", "keep this one",
    ]

    private static let goBackPhrases: Set<String> = [
        "go back", "undo changes", "revert", "revert changes", "restore files",
    ]

    private static let pushPhrases: Set<String> = [
        "push", "push it", "push changes",
    ]

    private static let ordinals: [String: Int] = [
        "1": 0, "one": 0, "first": 0,
        "2": 1, "two": 1, "second": 1,
        "3": 2, "three": 2, "third": 2,
        "4": 3, "four": 3, "fourth": 3,
        "5": 4, "five": 4, "fifth": 4,
    ]

    static func parse(_ rawTranscript: String, for item: DecisionItem) -> VoiceDecisionResult {
        let trimmed = rawTranscript.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            return .unmatched(message: Copy.Decisions.voiceFallback)
        }

        let isQuestionMark = trimmed.contains("?")
        let normalized = normalize(trimmed)
        let tokens = normalized.split(separator: " ").map(String.init)
        guard !tokens.isEmpty, !tokens.allSatisfy({ fillerWords.contains($0) }) else {
            return .unmatched(message: Copy.Decisions.voiceFallback)
        }

        // Match explicit question options and ordinals before navigation verbs like "later" or "skip".
        if item.why.lowercased() == "question" {
            if !isQuestionMark,
               !tokens.contains(where: { hedgeWords.contains($0) }),
               let matched = matchExplicitOption(normalized: normalized, tokens: tokens, options: item.options) {
                return .answer(text: matched, isCustom: false)
            }
        }

        if laterPhrases.contains(normalized) { return .later }
        if putAsidePhrases.contains(normalized) { return .putAside }
        if previousPhrases.contains(normalized) { return .previous }
        if reviewPhrases.contains(normalized) { return .openReview }
        if readAloudPhrases.contains(normalized) { return .readAloud }

        if item.why.lowercased() == "question" {
            return parseQuestion(
                raw: trimmed,
                normalized: normalized,
                tokens: tokens,
                hasQuestionMark: isQuestionMark,
                item: item
            )
        }

        // Check explicit negation before affirmative phrases so "no, don't allow" always denies.
        if !isQuestionMark,
           let denied = parseDenial(raw: trimmed, normalized: normalized, tokens: tokens, item: item) {
            return denied
        }

        if isAmbiguous(tokens: tokens, hasQuestionMark: isQuestionMark) {
            return .unmatched(message: Copy.Decisions.voiceFallback)
        }

        if let specific = parseIrreversibleRequest(normalized: normalized, item: item) {
            return specific
        }

        if item.isRuleStep && normalized == "cancel",
           item.actions.contains(where: { $0.name == "cancel" }) {
            return .action(name: "cancel")
        }

        if affirmativePhrases.contains(normalized) {
            return parseAffirmative(for: item)
        }

        return .unmatched(message: Copy.Decisions.voiceFallback)
    }

    static func parseConfirmation(
        _ rawTranscript: String,
        pending: PendingVoiceConfirmation,
        elapsed: TimeInterval? = nil
    ) -> VoiceConfirmationResult {
        if let elapsed, elapsed >= confirmationTimeout {
            return .cancelled
        }

        let trimmed = rawTranscript.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            return .cancelled
        }

        let hasQuestionMark = trimmed.contains("?")
        let normalized = normalize(trimmed)
        let tokens = normalized.split(separator: " ").map(String.init)
        guard !tokens.isEmpty else {
            return .cancelled
        }

        if cancelOnlyPhrases.contains(normalized) || tokens.first == "no" || tokens.contains("cancel") {
            return .cancelled
        }

        if isAmbiguous(tokens: tokens, hasQuestionMark: hasQuestionMark) {
            return .unmatched(message: Copy.Decisions.voiceFallback)
        }

        if confirmPhrases.contains(normalized) || matchesActionConfirm(normalized, actionName: pending.actionName) {
            return .confirmed(pending)
        }

        return .unmatched(message: Copy.Decisions.voiceFallback)
    }

    static func readBackPrompt(
        for action: DecisionItem.Action?,
        actionName: String,
        item: DecisionItem
    ) -> String {
        switch actionName {
        case "land":
            return Copy.Decisions.voiceConfirm(effect: Copy.ReadAloud.mergeIntoMain("\(item.title)"), verb: "merge")
        case "land_group":
            return Copy.Decisions.voiceConfirm(effect: Copy.ReadAloud.mergeAllPartsOfIntoMain("\(item.title)"), verb: "merge")
        case "always_allow":
            let command = item.proof.text.trimmingCharacters(in: .whitespacesAndNewlines)
            let subject = command.isEmpty ? Copy.ReadAloud.thisCommand : command
            let project = item.project.isEmpty ? Copy.ReadAloud.thisProject : item.project
            return Copy.Decisions.voiceConfirm(effect: Copy.ReadAloud.alwaysAllowIn("\(subject)", "\(project)"), verb: "always allow")
        case "clean_up":
            return Copy.Decisions.voiceConfirm(effect: Copy.ReadAloud.removeTheCopyFor("\(item.title)"), verb: "remove it")
        case "remove_loser":
            return Copy.Decisions.voiceConfirm(effect: Copy.ReadAloud.removeTheOtherCopyFor("\(item.title)"), verb: "remove it")
        case "keep_race":
            return Copy.Decisions.voiceConfirm(effect: Copy.ReadAloud.keepFromThisRace("\(item.title)"), verb: "keep it")
        case "go_back":
            return Copy.Decisions.voiceConfirm(effect: Copy.ReadAloud.restoreFilesFor("\(item.title)"), verb: "restore them")
        case "push":
            return Copy.Decisions.voiceConfirm(effect: Copy.ReadAloud.push("\(item.title)"), verb: "push")
        default:
            let label = action?.title ?? actionName
            return Copy.Decisions.voiceConfirm(effect: Copy.ReadAloud.labelFor("\(label)", "\(item.title)"), verb: "continue")
        }
    }

    // MARK: - Private parsing

    private static func parseQuestion(
        raw: String,
        normalized: String,
        tokens: [String],
        hasQuestionMark: Bool,
        item: DecisionItem
    ) -> VoiceDecisionResult {
        if hasQuestionMark || tokens.contains(where: { hedgeWords.contains($0) }) {
            return .unmatched(message: Copy.Decisions.voiceFallback)
        }

        let options = item.options
        if !options.isEmpty {
            if let explicit = matchExplicitOption(normalized: normalized, tokens: tokens, options: options) {
                return .answer(text: explicit, isCustom: false)
            }
            let distinctiveTokens = tokens.filter { !optionStopWords.contains($0) && $0.count >= 2 }
            if !distinctiveTokens.isEmpty && !tokens.contains(where: { negationWords.contains($0) }) {
                let matches = options.filter { option in
                    let optionTokens = Set(normalize(option).split(separator: " ").map(String.init))
                    return tokens.allSatisfy { optionTokens.contains($0) }
                }
                if matches.count == 1 {
                    return .answer(text: matches[0], isCustom: false)
                }
            }
        }

        guard item.allowCustom || options.isEmpty else {
            return .unmatched(message: Copy.Decisions.voiceChooseOption)
        }

        // Bare "yes" / "no" without matching options are ambiguous for open-ended questions.
        if affirmativePhrases.contains(normalized) || denyOnlyPhrases.contains(normalized) {
            return .unmatched(message: options.isEmpty ? Copy.Decisions.voiceFallback : Copy.Decisions.voiceChooseOption)
        }

        if let customNote = stripLeadingNo(from: raw) {
            return .answer(text: customNote, isCustom: true)
        }
        return .answer(text: raw, isCustom: true)
    }

    private static func parseDenial(
        raw: String,
        normalized: String,
        tokens: [String],
        item: DecisionItem
    ) -> VoiceDecisionResult? {
        let isRuleStep = item.isRuleStep
        let denyAction = isRuleStep ? "deny" : "refuse"
        let hasDenyIntent = denyOnlyPhrases.contains(normalized)
            || tokens.first == "no"
            || tokens.first == "nope"
            || tokens.first == "nah"
            || tokens.first == "deny"
            || tokens.first == "refuse"
            || tokens.first == "reject"

        guard hasDenyIntent else { return nil }
        let allowsDeny = isRuleStep
            || item.why.lowercased() == "approval"
            || item.actions.contains(where: { $0.name == "refuse" || $0.name == "deny" })
        guard allowsDeny else {
            return .unmatched(message: Copy.Decisions.voiceFallback)
        }

        if denyOnlyPhrases.contains(normalized) {
            return .action(name: denyAction, note: nil)
        }
        if let note = stripLeadingNo(from: raw) {
            let noteNormalized = normalize(note)
            if denyOnlyPhrases.contains(noteNormalized) {
                return .action(name: denyAction, note: note)
            }
            let noteTokens = noteNormalized.split(separator: " ").map(String.init)
            if isAmbiguousDenialNote(noteTokens) {
                return .unmatched(message: Copy.Decisions.voiceFallback)
            }
            return .action(name: denyAction, note: note)
        }
        return .unmatched(message: Copy.Decisions.voiceFallback)
    }

    private static func isAmbiguousDenialNote(_ tokens: [String]) -> Bool {
        if tokens.contains(where: {
            hedgeWords.contains($0)
                || affirmativeTokens.contains($0)
                || deferralOrControlWords.contains($0)
        }) {
            return true
        }
        let blockedPhrases = [
            ["not", "now"],
            ["put", "aside"],
            ["never", "mind"],
            ["don't", "know"],
            ["dont", "know"],
        ]
        for phrase in blockedPhrases where containsPhrase(tokens, phrase) {
            return true
        }
        return false
    }

    private static func containsPhrase(_ tokens: [String], _ phrase: [String]) -> Bool {
        guard !phrase.isEmpty, tokens.count >= phrase.count else { return false }
        for start in 0...(tokens.count - phrase.count) {
            if Array(tokens[start..<(start + phrase.count)]) == phrase {
                return true
            }
        }
        return false
    }

    private static func matchExplicitOption(
        normalized: String,
        tokens: [String],
        options: [String]
    ) -> String? {
        guard !options.isEmpty else { return nil }
        if let index = ordinalIndex(in: tokens), options.indices.contains(index) {
            return options[index]
        }
        return options.first(where: { normalize($0) == normalized })
    }

    private static func parseIrreversibleRequest(
        normalized: String,
        item: DecisionItem
    ) -> VoiceDecisionResult? {
        let candidate: String?
        if alwaysPhrases.contains(normalized) {
            candidate = "always_allow"
        } else if landPhrases.contains(normalized) {
            candidate = "land"
        } else if landGroupPhrases.contains(normalized) {
            candidate = "land_group"
        } else if cleanUpPhrases.contains(normalized) {
            candidate = "clean_up"
        } else if removeLoserPhrases.contains(normalized) {
            candidate = "remove_loser"
        } else if keepRacePhrases.contains(normalized) {
            candidate = "keep_race"
        } else if goBackPhrases.contains(normalized) {
            candidate = "go_back"
        } else if pushPhrases.contains(normalized) {
            candidate = "push"
        } else {
            candidate = nil
        }

        guard let name = candidate else { return nil }
        if item.isAtStake || !item.canDecide {
            return .blockedRequiresReview(message: Copy.Decisions.voiceMustReview)
        }
        guard let offered = item.actions.first(where: { $0.name == name }) else {
            return .unmatched(message: Copy.Decisions.voiceFallback)
        }
        return confirmation(for: offered, actionName: name, item: item)
    }

    private static func parseAffirmative(for item: DecisionItem) -> VoiceDecisionResult {
        if item.isAtStake || !item.canDecide {
            return .blockedRequiresReview(message: Copy.Decisions.voiceMustReview)
        }

        if item.why.lowercased() == "approval" || item.isRuleStep {
            return .action(name: "allow")
        }

        guard let primary = item.actions.first(where: { !$0.isQuiet }) ?? item.actions.first else {
            return .unmatched(message: Copy.Decisions.voiceFallback)
        }
        if primary.name == "review" {
            return .blockedRequiresReview(message: Copy.Decisions.voiceMustReview)
        }
        if isIrreversibleNonApproval(primary) {
            return confirmation(for: primary, actionName: primary.name, item: item)
        }
        return .action(name: primary.name)
    }

    private static func confirmation(
        for action: DecisionItem.Action?,
        actionName: String,
        item: DecisionItem
    ) -> VoiceDecisionResult {
        let prompt = readBackPrompt(for: action, actionName: actionName, item: item)
        return .needsConfirmation(pending: PendingVoiceConfirmation(
            itemID: item.id,
            actionName: actionName,
            prompt: prompt,
            requiresFaceID: true
        ))
    }

    private static func isIrreversibleNonApproval(_ action: DecisionItem.Action) -> Bool {
        if action.name == "allow" || action.name == "refuse" || action.name == "deny" {
            return false
        }
        return action.irreversible || irreversibleActions.contains(action.name)
    }

    private static func isAmbiguous(tokens: [String], hasQuestionMark: Bool) -> Bool {
        if hasQuestionMark { return true }
        if tokens.contains(where: { hedgeWords.contains($0) || negationWords.contains($0) }) {
            return true
        }
        return false
    }

    private static func matchesActionConfirm(_ normalized: String, actionName: String) -> Bool {
        switch actionName {
        case "land":
            return normalized == "yes merge" || normalized == "yes land"
        case "land_group":
            return normalized == "yes merge" || normalized == "yes merge all" || normalized == "yes land"
        case "always_allow":
            return normalized == "yes always" || normalized == "yes always allow"
        case "clean_up", "remove_loser":
            return normalized == "yes remove" || normalized == "yes remove it" || normalized == "yes clean up"
        case "keep_race":
            return normalized == "yes keep" || normalized == "yes keep it"
        case "go_back":
            return normalized == "yes restore" || normalized == "yes go back"
        case "push":
            return normalized == "yes push"
        default:
            return false
        }
    }

    private static func ordinalIndex(in tokens: [String]) -> Int? {
        if tokens.count == 1 {
            return ordinals[tokens[0]]
        }
        if tokens.count == 2, ["option", "number", "choice", "the"].contains(tokens[0]) {
            return ordinals[tokens[1]]
        }
        return nil
    }

    private static func stripLeadingNo(from raw: String) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let prefixes = ["no,", "no ", "nope,", "nope ", "nah,", "nah "]
        let lowered = trimmed.lowercased()
        for prefix in prefixes where lowered.hasPrefix(prefix) {
            let rest = trimmed.dropFirst(prefix.count)
                .trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
            let restTokens = normalize(rest).split(separator: " ").map(String.init)
            if !rest.isEmpty && !restTokens.allSatisfy({ fillerWords.contains($0) }) {
                return rest
            }
        }
        return nil
    }

    private static func normalize(_ raw: String) -> String {
        let folded = raw
            .lowercased()
            .replacingOccurrences(of: "’", with: "'")
            .replacingOccurrences(of: "‘", with: "'")
        let allowed = CharacterSet.alphanumerics.union(.whitespaces).union(CharacterSet(charactersIn: "'"))
        let scalars = folded.unicodeScalars.map { allowed.contains($0) ? Character($0) : " " }
        return String(scalars)
            .split(whereSeparator: { $0.isWhitespace })
            .joined(separator: " ")
    }
}
