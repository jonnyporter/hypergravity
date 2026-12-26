import Foundation

/// Guardrails for Shortcuts and Siri App Intents.
///
/// Decision eligibility (`at_stake`, `fits_banner`, sandbox checks, held rule steps) stays in
/// `a8-4`'s `DecisionQueue`. This type only enforces the intent rules: no `auto` start mode, no
/// `always_allow` action, and `allow_custom` enforcement on open questions.
enum IntentPolicy {
    /// Modes allowed when starting a session from Shortcuts or Siri. `auto` is omitted on purpose.
    enum StartMode: String, CaseIterable, Codable, Equatable, Sendable {
        case ask
        case plan
        case agent
    }

    struct StartRequest: Equatable, Sendable {
        let project: String
        let prompt: String
        let mode: StartMode
    }

    enum StartValidationError: Equatable, Error, Sendable {
        case missingProject
        case missingPrompt
        case disallowedMode(String)
    }

    enum AnswerActionResult: Equatable, Sendable {
        case proceed(action: String)
        case forbiddenAlwaysAllow
        case needsAppReview
    }

    enum QuestionAnswerResult: Equatable, Sendable {
        case accepted(String)
        case missingAnswer
        case customNotAllowed
    }

    static let forbiddenActions: Set<String> = ["always_allow", "approve_always", "approve_hook"]

    static func startMode(from raw: String) -> StartMode? {
        StartMode(rawValue: normalized(raw))
    }

    static func validateStart(
        project rawProject: String,
        prompt rawPrompt: String,
        mode rawMode: String
    ) -> Result<StartRequest, StartValidationError> {
        let project = rawProject.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !project.isEmpty else { return .failure(.missingProject) }
        let prompt = rawPrompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !prompt.isEmpty else { return .failure(.missingPrompt) }
        guard let mode = startMode(from: rawMode) else {
            return .failure(.disallowedMode(normalized(rawMode)))
        }
        return .success(StartRequest(project: project, prompt: prompt, mode: mode))
    }

    static func isAllowedAction(_ raw: String) -> Bool {
        let action = normalized(raw)
        return !action.isEmpty && !forbiddenActions.contains(action)
    }

    static func allowedActions(_ actions: [String]) -> [String] {
        actions.filter(isAllowedAction)
    }

    /// Combines the intent-level `always_allow` ban with the caller's `canDecide` flag from `a8-4`.
    static func checkAction(_ raw: String, canDecide: Bool) -> AnswerActionResult {
        let action = normalized(raw)
        guard !action.isEmpty else { return .needsAppReview }
        if forbiddenActions.contains(action) {
            return .forbiddenAlwaysAllow
        }
        guard canDecide else {
            return .needsAppReview
        }
        return .proceed(action: action)
    }

    static func validateQuestionAnswer(
        _ rawAnswer: String,
        options: [String],
        allowCustom: Bool
    ) -> QuestionAnswerResult {
        let answer = rawAnswer.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !answer.isEmpty else { return .missingAnswer }
        if let matched = options.first(where: { $0.trimmingCharacters(in: .whitespacesAndNewlines) == answer }) {
            return .accepted(matched)
        }
        guard allowCustom else { return .customNotAllowed }
        return .accepted(answer)
    }

    private static func normalized(_ raw: String) -> String {
        raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }
}
