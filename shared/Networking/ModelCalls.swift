import Foundation

/// What the helper on the Mac does with models, as docs/plan/models.md describes it.
/// `ModelsWork` talks only through this protocol so tests can supply a made-up helper.
protocol ModelsHelper: AnyObject, Sendable {
    func fetchModelList(again: Bool) async throws -> ModelsResponse
    func loadModel(modelID: String, contextLength: Int) async throws -> LoadModelResponse
    func fetchModelLoading() async throws -> LoadingModel?
    func cancelModelLoad() async throws -> Bool
    func unloadModels() async throws -> UnloadModelResponse
    func trashModel(modelID: String, confirmed: Bool) async throws -> TrashAnswer
    func revealModel(modelID: String) async throws
    func fetchModelSettings() async throws -> ModelSettings
    func changeModelSettings(_ change: ModelSettingsChange) async throws -> ModelSettings
    func addModelPlace(path: String) async throws
    func forgetModelPlace(path: String) async throws
    func fetchSuggestedModels() async throws -> ModelOffersResponse
    func searchModels(query: String) async throws -> ModelOffersResponse
    func startDownload(repo: String, variant: String?) async throws -> ModelDownload
    func downloadHelper(modelID: String) async throws -> ModelDownload
    func fetchDownloads() async throws -> [ModelDownload]
    func changeDownload(id: String, action: DownloadAction) async throws -> ModelDownload
}

struct ModelIDBody: Encodable, Equatable, Sendable {
    static let trashPath = "/api/models/trash"
    let modelID: String
    var confirmed: Bool?

    enum CodingKeys: String, CodingKey {
        case confirmed
        case modelID = "model_id"
    }
}

private struct PlaceBody: Encodable {
    let path: String
}

private struct StartDownloadBody: Encodable {
    let repo: String
    let variant: String?
}

private struct DownloadChangeBody: Encodable {
    let `do`: DownloadAction
}

private struct LoadingAnswer: Decodable {
    let loading: LoadingModel?
}

private struct StoppedAnswer: Decodable {
    let stopped: Bool
}

private struct TrashQuestionBody: Decodable {
    let question: String?
    let apps: [String]?
}

private struct EmptyAnswer: Decodable {}

extension APIClient: ModelsHelper {
    func fetchModelList(again: Bool = false) async throws -> ModelsResponse {
        let query = again ? [URLQueryItem(name: "again", value: "1")] : []
        return try await send(method: "GET", path: "/api/models", queryItems: query, timeout: 20)
    }

    func fetchModelLoading() async throws -> LoadingModel? {
        let answer: LoadingAnswer = try await send(method: "GET", path: "/api/models/loading", timeout: 10)
        return answer.loading
    }

    func cancelModelLoad() async throws -> Bool {
        let answer: StoppedAnswer = try await send(method: "POST", path: "/api/models/load/cancel", timeout: 10)
        return answer.stopped
    }

    func trashModel(modelID: String, confirmed: Bool) async throws -> TrashAnswer {
        let (statusCode, data) = try await sendStatus(
            method: "POST",
            path: ModelIDBody.trashPath,
            body: ModelIDBody(modelID: modelID, confirmed: confirmed),
            timeout: 30
        )
        if (200...299).contains(statusCode) {
            return .inTrash
        }
        if statusCode == 409,
           let body = try? JSONDecoder().decode(TrashQuestionBody.self, from: data),
           let question = body.question,
           !question.isEmpty {
            return .asks(question: question, apps: body.apps ?? [])
        }
        throw failure(statusCode, data)
    }

    func revealModel(modelID: String) async throws {
        let _: EmptyAnswer = try await send(
            method: "POST",
            path: "/api/models/reveal",
            body: ModelIDBody(modelID: modelID),
            timeout: 15
        )
    }

    func fetchModelSettings() async throws -> ModelSettings {
        try await send(method: "GET", path: "/api/models/settings", timeout: 15)
    }

    func changeModelSettings(_ change: ModelSettingsChange) async throws -> ModelSettings {
        try await send(method: "PATCH", path: "/api/models/settings", body: change, timeout: 20)
    }

    func addModelPlace(path: String) async throws {
        let _: EmptyAnswer = try await send(
            method: "POST",
            path: "/api/models/places",
            body: PlaceBody(path: path),
            timeout: 20
        )
    }

    func forgetModelPlace(path: String) async throws {
        let _: EmptyAnswer = try await send(
            method: "DELETE",
            path: "/api/models/places",
            body: PlaceBody(path: path),
            timeout: 20
        )
    }

    func fetchSuggestedModels() async throws -> ModelOffersResponse {
        try await send(method: "GET", path: "/api/models/suggested", timeout: 15)
    }

    func searchModels(query: String) async throws -> ModelOffersResponse {
        try await send(
            method: "GET",
            path: "/api/models/search",
            queryItems: [URLQueryItem(name: "q", value: query)],
            timeout: 20
        )
    }

    func startDownload(repo: String, variant: String? = nil) async throws -> ModelDownload {
        try await send(
            method: "POST",
            path: "/api/models/downloads",
            body: StartDownloadBody(repo: repo, variant: variant),
            timeout: 30
        )
    }

    func downloadHelper(modelID: String) async throws -> ModelDownload {
        try await send(
            method: "POST",
            path: "/api/models/helper",
            body: ModelIDBody(modelID: modelID),
            timeout: 30
        )
    }

    func fetchDownloads() async throws -> [ModelDownload] {
        let answer: ModelDownloadsResponse = try await send(method: "GET", path: "/api/models/downloads", timeout: 15)
        return answer.downloads
    }

    func changeDownload(id: String, action: DownloadAction) async throws -> ModelDownload {
        let encoded = id.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? id
        return try await send(
            method: "POST",
            path: "/api/models/downloads/\(encoded)",
            body: DownloadChangeBody(do: action),
            timeout: 30
        )
    }
}
