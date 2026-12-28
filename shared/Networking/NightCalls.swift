import Foundation
import Observation

enum NightPath {
    static func segment(_ raw: String) throws -> String {
        guard !raw.isEmpty,
              raw != ".",
              raw != "..",
              !raw.contains("/"),
              !raw.contains("\\"),
              !raw.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            throw APIError.invalidURL(raw)
        }
        return raw
    }

    static func task(id: String) throws -> String {
        "/api/night/tasks/\(try segment(id))"
    }
}

enum NightSupport {
    /// True only when the route itself is missing on an older helper (405 or bare 404),
    /// never for entity-specific 404 details or 409 conflicts.
    static func isRouteMissing(_ error: Error) -> Bool {
        (error as? APIError)?.isOlderHelperRoute == true
    }

    static func isMacOnlyForbidden(_ error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        if case .forbidden = apiError { return true }
        return apiError.statusCode == 403
    }

    static func errorMessage(for error: Error, macOnly: Bool = false) -> String {
        if isRouteMissing(error) { return Copy.Night.olderHelper }
        if macOnly && isMacOnlyForbidden(error) { return Copy.Night.changeOnMac }
        if let apiError = error as? APIError, let text = apiError.errorDescription, !text.isEmpty {
            return text
        }
        return Copy.Night.couldNotSave
    }
}

@MainActor @Observable
final class NightComposer {
    private(set) var saving = false
    var notice: String?
    private(set) var failed = false

    static func matches(_ text: String) -> Bool {
        text.split(maxSplits: 1, whereSeparator: \.isWhitespace).first == Substring(Copy.Night.slashCommand)
    }

    static func marked(_ text: String) -> String {
        guard !matches(text) else { return text }
        var pending = PastedDraft(text)
        pending.prompt = Copy.Night.slashCommand + " " + pending.prompt
        return pending.message
    }

    func queue(_ text: String, project: String?, worker: Worker?, attached: Bool,
               keys: KeyWatch, client: NightHelper?, accepted: @escaping () -> Void) {
        guard !saving else { return }
        failed = true
        notice = nil
        let draft = PastedDraft(text)
        let words = draft.prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        let prompt = String(words.dropFirst(Self.matches(words) ? Copy.Night.slashCommand.count : 0))
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !attached, draft.given.isEmpty, draft.files.isEmpty, !prompt.isEmpty else {
            notice = Copy.Screen.labelEnterATextTaskWithoutAttachments
            return
        }
        guard let project, !project.isEmpty, !WithoutProject.covers(project) else {
            notice = Copy.Night.nonGitRefusal
            return
        }
        guard let client else { notice = Copy.Night.couldNotSave; return }
        guard keys.maySend(prompt) else { return }
        saving = true
        Task {
            defer { saving = false }
            do {
                _ = try await client.addNightTask(.init(project: project, prompt: prompt, worker: worker))
                accepted()
                failed = false
                notice = Copy.Night.addedToTonight
            } catch { notice = NightSupport.errorMessage(for: error) }
        }
    }
}

protocol NightHelper: AnyObject, Sendable {
    func fetchNightOverview() async throws -> NightOverviewResponse
    func fetchNightPlan() async throws -> NightPlanResponse
    func addNightTask(_ request: NightTaskCreateRequest) async throws -> NightTaskCreateResponse
    func removeNightTask(id: String) async throws -> NightMutationResponse
    func reorderNightPlan(ids: [String]) async throws -> NightMutationResponse
    func updateNightSettings(_ update: NightSettingsUpdate) async throws -> NightSettings
    func startNight(planHash: String) async throws -> NightMutationResponse
    func pauseNight() async throws -> NightMutationResponse
    func stopNight() async throws -> NightMutationResponse
    func fetchNightReport(shiftID: String?) async throws -> NightReport
    func markNightReportSeen() async throws -> NightReportSeenResponse
    func fetchNightKeepAwake() async throws -> Bool
    func fetchWeek(days: Int, path: String?) async throws -> WeekReportResponse
    func fetchWeekItems(metric: String, path: String?) async throws -> WeekItemsResponse
    func addAlwaysAllowedCommand(_ command: String, projectPath: String) async throws
}

extension NightHelper {
    func fetchNightOverviewIfSupported() async throws -> NightOverviewResponse? {
        do {
            return try await fetchNightOverview()
        } catch where NightSupport.isRouteMissing(error) {
            return nil
        }
    }

    func fetchWeekIfSupported(days: Int = WeekLimits.defaultDays, path: String? = nil) async throws -> WeekReportResponse? {
        do {
            return try await fetchWeek(days: days, path: path)
        } catch where NightSupport.isRouteMissing(error) {
            return nil
        }
    }

    func markNightReportSeenSafely() async throws {
        do {
            _ = try await markNightReportSeen()
        } catch {
            if error.isCancellation { throw error }
            if case APIError.unauthorized = error { throw error }
            if NightSupport.isRouteMissing(error) { return }
            throw error
        }
    }
}

private struct AddAlwaysAllowedBody: Encodable {
    let addAlwaysAllowed: [String]

    enum CodingKeys: String, CodingKey {
        case addAlwaysAllowed = "add_always_allowed"
    }
}

extension APIClient: NightHelper {
    func fetchNightOverview() async throws -> NightOverviewResponse {
        let overview: NightOverviewResponse = try await send(method: "GET", path: "/api/night", timeout: 15)
        NightLimits.chosenHour = overview.settings.morningHour
        return overview
    }

    func fetchNightPlan() async throws -> NightPlanResponse {
        try await send(method: "GET", path: "/api/night/plan", timeout: 20)
    }

    func addNightTask(_ request: NightTaskCreateRequest) async throws -> NightTaskCreateResponse {
        try await send(method: "POST", path: "/api/night/tasks", body: request, timeout: 20)
    }

    func removeNightTask(id: String) async throws -> NightMutationResponse {
        try await send(method: "DELETE", path: try NightPath.task(id: id), timeout: 20)
    }

    func reorderNightPlan(ids: [String]) async throws -> NightMutationResponse {
        try await send(method: "POST", path: "/api/night/plan/reorder", body: NightReorderRequest(ids: ids), timeout: 20)
    }

    func updateNightSettings(_ update: NightSettingsUpdate) async throws -> NightSettings {
        let settings: NightSettings = try await send(method: "PATCH", path: "/api/night/settings", body: update, timeout: 20)
        NightLimits.chosenHour = settings.morningHour
        return settings
    }

    func startNight(planHash: String) async throws -> NightMutationResponse {
        try await send(method: "POST", path: "/api/night/start", body: NightStartRequest(planHash: planHash), timeout: 30)
    }

    func pauseNight() async throws -> NightMutationResponse {
        try await send(method: "POST", path: "/api/night/pause", timeout: 20)
    }

    func stopNight() async throws -> NightMutationResponse {
        try await send(method: "POST", path: "/api/night/stop", timeout: 20)
    }

    func fetchNightReport(shiftID: String? = nil) async throws -> NightReport {
        var query: [URLQueryItem] = []
        if let shiftID, !shiftID.isEmpty {
            query.append(URLQueryItem(name: "shift_id", value: shiftID))
        }
        return try await send(method: "GET", path: "/api/night/report", queryItems: query, timeout: 20)
    }

    func markNightReportSeen() async throws -> NightReportSeenResponse {
        try await send(method: "POST", path: "/api/night/report/seen", timeout: 15)
    }

    func markDisplayedReportSeen(_ report: NightReport) async throws -> Bool {
        guard report.isUnread else { return true }
        guard !report.shiftID.isEmpty else { return false }
        return try await markNightReportSeen(shiftID: report.shiftID).ok
    }

    func markNightReportSeen(shiftID: String) async throws -> NightReportSeenResponse {
        try await send(method: "POST", path: "/api/night/report/seen",
                       queryItems: [URLQueryItem(name: "shift_id", value: shiftID)], timeout: 15)
    }

    func fetchNightKeepAwake() async throws -> Bool {
        let status: NightKeepAwakeStatus = try await send(method: "GET", path: "/api/status", timeout: 10)
        return status.nightKeepAwake
    }

    func fetchWeek(days: Int = WeekLimits.defaultDays, path: String? = nil) async throws -> WeekReportResponse {
        var query = [URLQueryItem(name: "days", value: String(days))]
        if let path, !path.isEmpty {
            query.append(URLQueryItem(name: "path", value: path))
        }
        return try await send(method: "GET", path: "/api/week", queryItems: query, timeout: 20)
    }

    func fetchWeekItems(metric: String, path: String? = nil) async throws -> WeekItemsResponse {
        var query = [URLQueryItem(name: "metric", value: metric)]
        if let path, !path.isEmpty {
            query.append(URLQueryItem(name: "path", value: path))
        }
        return try await send(method: "GET", path: "/api/week/items", queryItems: query, timeout: 20)
    }

    func addAlwaysAllowedCommand(_ command: String, projectPath: String) async throws {
        guard !command.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw APIError.serverError(statusCode: 422, message: Copy.Validation.commandIsEmpty)
        }
        let picture: ProjectPicture = try await send(
            method: "PATCH",
            path: "/api/project",
            queryItems: [URLQueryItem(name: "path", value: projectPath)],
            body: AddAlwaysAllowedBody(addAlwaysAllowed: [command]),
            timeout: 20
        )
        // Older helpers ignore unknown fields in ProjectChange and return HTTP 200 unchanged.
        guard picture.alwaysAllowed.contains(command) else {
            throw APIError.serverError(statusCode: 501, message: Copy.Night.olderHelper)
        }
    }
}
