import Foundation
import Testing
@testable import Shared

private actor OfferGate<Value: Sendable> {
    private var continuation: CheckedContinuation<Value, Error>?
    private(set) var isWaiting = false

    func wait() async throws -> Value {
        try await withCheckedThrowingContinuation { continuation in
            self.continuation = continuation
            self.isWaiting = true
        }
    }

    func resume(returning value: Value) {
        isWaiting = false
        continuation?.resume(returning: value)
        continuation = nil
    }

    func resume(throwing error: Error) {
        isWaiting = false
        continuation?.resume(throwing: error)
        continuation = nil
    }
}

@MainActor
private func waitFor(_ check: @MainActor () async -> Bool) async {
    for _ in 0..<20_000 {
        if await check() { return }
        try? await Task.sleep(for: .milliseconds(1))
    }
}

/// Wraps `MadeUpModels` so tests can gate, fail, and count `/api/models/suggested` requests.
private actor SuggestedControllingModels: ModelsHelper {
    let inner = MadeUpModels()
    var suggestedHandler: (@Sendable () async throws -> ModelOffersResponse)?
    private(set) var suggestedCalls = 0

    func setSuggested(_ response: ModelOffersResponse) async {
        await inner.setSuggested(response)
    }

    func setSuggestedHandler(_ handler: (@Sendable () async throws -> ModelOffersResponse)?) {
        suggestedHandler = handler
    }

    func setSearchHandler(_ handler: (@Sendable (String) async throws -> ModelOffersResponse)?) async {
        await inner.setSearchHandler(handler)
    }

    var searchCalls: [String] {
        get async { await inner.searchCalls }
    }

    func fetchModelList(again: Bool) async throws -> ModelsResponse {
        try await inner.fetchModelList(again: again)
    }

    func loadModel(modelID: String, contextLength: Int) async throws -> LoadModelResponse {
        try await inner.loadModel(modelID: modelID, contextLength: contextLength)
    }

    func fetchModelLoading() async throws -> LoadingModel? {
        try await inner.fetchModelLoading()
    }

    func cancelModelLoad() async throws -> Bool {
        try await inner.cancelModelLoad()
    }

    func unloadModels() async throws -> UnloadModelResponse {
        try await inner.unloadModels()
    }

    func trashModel(modelID: String, confirmed: Bool) async throws -> TrashAnswer {
        try await inner.trashModel(modelID: modelID, confirmed: confirmed)
    }

    func revealModel(modelID: String) async throws {
        try await inner.revealModel(modelID: modelID)
    }

    func fetchModelSettings() async throws -> ModelSettings {
        try await inner.fetchModelSettings()
    }

    func changeModelSettings(_ change: ModelSettingsChange) async throws -> ModelSettings {
        try await inner.changeModelSettings(change)
    }

    func addModelPlace(path: String) async throws {
        try await inner.addModelPlace(path: path)
    }

    func forgetModelPlace(path: String) async throws {
        try await inner.forgetModelPlace(path: path)
    }

    func fetchSuggestedModels() async throws -> ModelOffersResponse {
        suggestedCalls += 1
        if let suggestedHandler {
            return try await suggestedHandler()
        }
        return try await inner.fetchSuggestedModels()
    }

    func searchModels(query: String) async throws -> ModelOffersResponse {
        try await inner.searchModels(query: query)
    }

    func startDownload(repo: String, variant: String?) async throws -> ModelDownload {
        try await inner.startDownload(repo: repo, variant: variant)
    }

    func downloadHelper(modelID: String) async throws -> ModelDownload {
        try await inner.downloadHelper(modelID: modelID)
    }

    func fetchDownloads() async throws -> [ModelDownload] {
        try await inner.fetchDownloads()
    }

    func changeDownload(id: String, action: DownloadAction) async throws -> ModelDownload {
        try await inner.changeDownload(id: id, action: action)
    }
}

struct GetModelTests {
    @Test @MainActor func pickerOpensCatalogWithTheRequestedRepository() async throws {
        let helper = SuggestedControllingModels()
        let offer = try Made.offer("team/model", name: "Example", [:])
        await helper.setSearchHandler { query in
            #expect(query == "team/model")
            return ModelOffersResponse(models: [offer], line: nil)
        }
        let work = ModelsWork(helper, searchDelay: .seconds(60))
        work.browseCatalog("https://huggingface.co/team/model/tree/main?token=sample")
        work.openOffers()
        await work.settled()
        #expect(work.query == "team/model")
        #expect(work.onOffer == [offer])
        #expect(!work.isSearching)
    }

    @Test func catalogHandoffAcceptsNamesAndRepositoryLinksOnly() {
        #expect(ModelsWork.catalogQuery("   Qwen 2.5  ") == "Qwen 2.5")
        #expect(ModelsWork.catalogQuery("Team/Example-GGUF") == "Team/Example-GGUF")
        #expect(ModelsWork.catalogQuery("https://huggingface.co/Team/Model/tree/main?token=sample#file") == "Team/Model")
        #expect(ModelsWork.catalogQuery("hf.co/Team/Model") == "Team/Model")
        #expect(ModelsWork.catalogQuery("https://huggingface.co.invalid/a/b") == "")
        #expect(ModelsWork.catalogQuery("file:///Users/Example/Secret") == "")
        #expect(ModelsWork.catalogQuery(String(repeating: "z", count: 300)).count == 200)
    }

    // MARK: - Page state: suggestions, search, loading, offline

    @Test func pageStateCoversSuggestionsSearchLoadingOfflineAndEmpty() throws {
        let suggestion = try Made.offer("lmstudio-community/Qwen3.8-27B-MLX-4bit", name: "Qwen3.8 27B", [
            "note": "Strongest for coding, though slower to reply.",
        ])

        let withSuggestions = GetModelPageState.make(
            query: "",
            offers: [suggestion],
            offerLine: nil,
            isSearching: false,
            isLoadingSuggested: false,
            hasLoadedSuggested: true
        )
        #expect(withSuggestions.isQueryEmpty)
        #expect(withSuggestions.heading == "Suggested for this computer")
        #expect(withSuggestions.statusLine == nil)
        #expect(withSuggestions.bannerLine == nil)

        let phoneSuggestions = GetModelPageState.make(
            query: "",
            offers: [suggestion],
            offerLine: nil,
            isSearching: false,
            isLoadingSuggested: false,
            hasLoadedSuggested: true,
            device: .phone
        )
        #expect(phoneSuggestions.heading == "Suggested for your computer")

        let loadingInitial = GetModelPageState.make(
            query: "",
            offers: [],
            offerLine: nil,
            isSearching: false,
            isLoadingSuggested: true,
            hasLoadedSuggested: false
        )
        #expect(loadingInitial.heading == "Suggested for this computer")
        #expect(loadingInitial.statusLine == "Looking for models")

        let nothingToSuggest = GetModelPageState.make(
            query: "   ",
            offers: [],
            offerLine: "Not enough memory on your Mac for suggested models",
            isSearching: false,
            isLoadingSuggested: false,
            hasLoadedSuggested: true
        )
        #expect(nothingToSuggest.statusLine == "Not enough memory on your Mac for suggested models")

        let searchingEmpty = GetModelPageState.make(
            query: "gemma",
            offers: [],
            offerLine: nil,
            isSearching: true,
            isLoadingSuggested: false,
            hasLoadedSuggested: true
        )
        #expect(!searchingEmpty.isQueryEmpty)
        #expect(searchingEmpty.heading == "Results")
        #expect(searchingEmpty.statusLine == "Searching")

        let searchingWithPrevious = GetModelPageState.make(
            query: "gemma",
            offers: [suggestion],
            offerLine: nil,
            isSearching: true,
            isLoadingSuggested: false,
            hasLoadedSuggested: true
        )
        #expect(searchingWithPrevious.heading == "Searching")
        #expect(searchingWithPrevious.statusLine == nil)

        let searchOffline = GetModelPageState.make(
            query: "gemma",
            offers: [],
            offerLine: "Can’t reach huggingface.co. Check your internet connection.",
            isSearching: false,
            isLoadingSuggested: false,
            hasLoadedSuggested: true
        )
        #expect(searchOffline.heading == "Results")
        #expect(searchOffline.statusLine == "Can’t reach huggingface.co. Check your internet connection.")

        let searchEmptyNoLine = GetModelPageState.make(
            query: "zzz",
            offers: [],
            offerLine: nil,
            isSearching: false,
            isLoadingSuggested: false,
            hasLoadedSuggested: true
        )
        #expect(searchEmptyNoLine.statusLine == "No matching models.")

        let withBanner = GetModelPageState.make(
            query: "gemma",
            offers: [suggestion],
            offerLine: "Showing cached results",
            isSearching: false,
            isLoadingSuggested: false,
            hasLoadedSuggested: true
        )
        #expect(withBanner.heading == "Results")
        #expect(withBanner.bannerLine == "Showing cached results")
        #expect(withBanner.statusLine == nil)
    }

    // MARK: - Filled button, suggestions, search fit words

    @Test func firstSuggestionGetsFilledButtonWhileOthersAndSearchAreQuiet() throws {
        let best = try Made.offer("lmstudio-community/Qwen3.8-27B-MLX-4bit", name: "Qwen3.8 27B", [
            "variant": "Qwen3.8-27B-MLX-4bit",
            "size_bytes": Int64(16 * 1_073_741_824),
            "note": "Strongest for coding, though slower to reply.",
        ])
        let fast = try Made.offer("lmstudio-community/Qwen3.6-35B-MLX-4bit", name: "Qwen3.6 35B A3B", [
            "variant": "Qwen3.6-35B-MLX-4bit",
            "size_bytes": Int64(20 * 1_073_741_824),
            "note": "Fast replies and solid for coding.",
        ])
        let tightSearch = try Made.offer("bartowski/Llama-70B-GGUF", name: "Llama 70B", [
            "engine": "llama",
            "variant": "Llama-70B-Q4_K_M",
            "quant_format": "Q4_K_M",
            "size_bytes": Int64(38 * 1_073_741_824),
            "fit": "tight",
        ])
        let normalSearch = try Made.offer("mlx-community/Gemma-4-12B-4bit", name: "Gemma 4 12B", [
            "engine": "mlx",
            "variant": "Gemma-4-12B-4bit",
            "quant_format": "4-bit",
            "size_bytes": Int64(7 * 1_073_741_824),
            "fit": "yes",
        ])

        guard case let .offer(firstRow) = GetModelRow.make(offer: best, isFirstSuggestion: true) else {
            Issue.record("expected offer row")
            return
        }
        #expect(firstRow.isFilled)
        #expect(firstRow.action == .get(repo: "lmstudio-community/Qwen3.8-27B-MLX-4bit", variant: "Qwen3.8-27B-MLX-4bit"))
        #expect(firstRow.subtitle == "Strongest for coding, though slower to reply.")
        #expect(firstRow.sizeText == "16 GB")

        guard case let .offer(secondRow) = GetModelRow.make(offer: fast, isFirstSuggestion: false) else {
            Issue.record("expected offer row")
            return
        }
        #expect(!secondRow.isFilled)
        #expect(secondRow.action?.title == "Download")
        #expect(secondRow.subtitle == "Fast replies and solid for coding.")

        // Search results never use a filled button and name tight fit in words.
        guard case let .offer(tightRow) = GetModelRow.make(offer: tightSearch, isFirstSuggestion: false) else {
            Issue.record("expected offer row")
            return
        }
        #expect(!tightRow.isFilled)
        #expect(tightRow.subtitle == "Fits if you close other apps, bartowski")
        #expect(tightRow.action == .get(repo: "bartowski/Llama-70B-GGUF", variant: "Llama-70B-Q4_K_M"))

        guard case let .offer(normalRow) = GetModelRow.make(offer: normalSearch, isFirstSuggestion: false) else {
            Issue.record("expected offer row")
            return
        }
        #expect(!normalRow.isFilled)
        #expect(normalRow.subtitle == "mlx-community")
    }

    // MARK: - Gated and insufficient disk room

    @Test func gatedOffersOpenPageAndInsufficientRoomHidesButton() throws {
        let gated = try Made.offer("meta-llama/Llama-3.3-70B", name: "Llama 3.3 70B", [
            "gated": true,
            "gated_line": "You need an account and must accept this model’s terms on huggingface.co. Open the page?",
            "page": "https://huggingface.co/meta-llama/Llama-3.3-70B",
        ])
        guard case let .offer(gatedRow) = GetModelRow.make(offer: gated, isFirstSuggestion: true) else {
            Issue.record("expected offer row")
            return
        }
        #expect(!gatedRow.isFilled)
        #expect(gatedRow.subtitle == "You need an account and must accept this model’s terms on huggingface.co. Open the page?")
        #expect(gatedRow.action == .openPage(URL(string: "https://huggingface.co/meta-llama/Llama-3.3-70B")!))
        #expect(gatedRow.action?.title == "Open page")

        // Gated offer without gated_line falls back to Copy.Models.gatedLine.
        let gatedFallback = try Made.offer("org/private", name: "Private 8B", ["gated": true])
        guard case let .offer(fallbackRow) = GetModelRow.make(offer: gatedFallback) else {
            Issue.record("expected offer row")
            return
        }
        #expect(fallbackRow.subtitle == Copy.Models.gatedLine)
        #expect(fallbackRow.action == .openPage(URL(string: "https://huggingface.co/org/private")!))

        // Insufficient disk space shows room_line verbatim and offers no button, even if gated or first.
        let noRoom = try Made.offer("org/huge-gguf", name: "Huge 70B", [
            "variant": "Huge-Q4_K_M",
            "size_bytes": Int64(42 * 1_073_741_824),
            "gated": true,
            "room_line": "This download needs 42.0 GB of disk space. Only 12.0 GB is free.",
            "variants": [
                ["repo": "org/huge-gguf", "variant": "Huge-Q2_K", "quant_format": "Q2_K", "size_bytes": Int64(24 * 1_073_741_824), "fit": "yes"],
                ["repo": "org/huge-gguf", "variant": "Huge-Q4_K_M", "quant_format": "Q4_K_M", "size_bytes": Int64(42 * 1_073_741_824), "fit": "yes"],
                ["repo": "org/huge-gguf", "variant": "Huge-Q8_0", "quant_format": "Q8_0", "size_bytes": Int64(70 * 1_073_741_824), "fit": "no"],
            ],
        ])
        guard case let .offer(noRoomDefault) = GetModelRow.make(offer: noRoom, isFirstSuggestion: true) else {
            Issue.record("expected offer row")
            return
        }
        #expect(noRoomDefault.subtitle == "This download needs 42.0 GB of disk space. Only 12.0 GB is free.")
        #expect(noRoomDefault.action == nil)
        #expect(!noRoomDefault.isFilled)

        // Switching to a larger variant keeps room_line and no button.
        let largerID = noRoom.variants[2].id
        guard case let .offer(noRoomLarger) = GetModelRow.make(offer: noRoom, selectedVariantID: largerID) else {
            Issue.record("expected offer row")
            return
        }
        #expect(noRoomLarger.action == nil)
        #expect(noRoomLarger.subtitle == "This download needs 42.0 GB of disk space. Only 12.0 GB is free.")

        // Switching to a smaller variant clears the default room_line so the person can try it.
        let smallerID = noRoom.variants[0].id
        let ungatedNoRoom = try Made.offer("org/huge-gguf", name: "Huge 70B", [
            "variant": "Huge-Q4_K_M",
            "size_bytes": Int64(42 * 1_073_741_824),
            "room_line": "This download needs 42.0 GB of disk space. Only 30.0 GB is free.",
            "variants": [
                ["repo": "org/huge-gguf", "variant": "Huge-Q2_K", "quant_format": "Q2_K", "size_bytes": Int64(24 * 1_073_741_824), "fit": "yes"],
                ["repo": "org/huge-gguf", "variant": "Huge-Q4_K_M", "quant_format": "Q4_K_M", "size_bytes": Int64(42 * 1_073_741_824), "fit": "yes"],
            ],
        ])
        guard case let .offer(smallerRow) = GetModelRow.make(offer: ungatedNoRoom, selectedVariantID: smallerID) else {
            Issue.record("expected offer row")
            return
        }
        #expect(smallerRow.action == .get(repo: "org/huge-gguf", variant: "Huge-Q2_K"))
        #expect(smallerRow.sizeText == "24 GB")
    }

    // MARK: - Expanded details and variant selection (GGUF and MLX)

    @Test func expandedDetailsIncludeAllFieldsAndVariantSelectionUpdatesTarget() throws {
        let gguf = try Made.offer("lmstudio-community/Qwen3.8-27B-GGUF", name: "Qwen3.8 27B", [
            "engine": "llama",
            "variant": "Qwen3.8-27B-Q4_K_M",
            "quant_format": "Q4_K_M",
            "size_bytes": Int64(18 * 1_073_741_824),
            "context_auto": 131_072,
            "licence": "apache-2.0",
            "licence_line": "Model license, apache-2.0",
            "helper_bytes": Int64(1_181_116_006),
            "helper_line": "Includes a helper model (1.1 GB) for faster replies",
            "page": "https://huggingface.co/lmstudio-community/Qwen3.8-27B-GGUF",
            "note": "Strongest for coding, though slower to reply.",
            "variants": [
                ["repo": "lmstudio-community/Qwen3.8-27B-GGUF", "variant": "Qwen3.8-27B-Q4_K_M", "quant_format": "Q4_K_M", "size_bytes": Int64(18 * 1_073_741_824), "fit": "yes"],
                ["repo": "lmstudio-community/Qwen3.8-27B-GGUF", "variant": "Qwen3.8-27B-Q8_0", "quant_format": "Q8_0", "size_bytes": Int64(30 * 1_073_741_824), "fit": "tight"],
                ["repo": "lmstudio-community/Qwen3.8-27B-GGUF", "variant": "Qwen3.8-27B-BF16", "quant_format": "BF16", "size_bytes": Int64(54 * 1_073_741_824), "fit": "no"],
            ],
        ])

        guard case let .offer(defaultRow) = GetModelRow.make(offer: gguf, isFirstSuggestion: true) else {
            Issue.record("expected offer row")
            return
        }
        let details = defaultRow.details
        #expect(details.facts.map(\.kind) == [.publisher, .format, .memory, .longestConversation])
        #expect(details.facts[0].value == "lmstudio-community")
        #expect(details.facts[1].value == "GGUF, Q4_K_M")
        #expect(details.facts[2].value == "Fits in memory")
        #expect(details.facts[3].value == "128K")
        #expect(details.facts[3].isMono)
        #expect(details.licenceLine == "Model license, apache-2.0")
        #expect(details.helperLine == "Includes a helper model (1.1 GB) for faster replies")
        #expect(details.pageURL == URL(string: "https://huggingface.co/lmstudio-community/Qwen3.8-27B-GGUF"))
        #expect(details.variants.count == 3)
        #expect(details.variants[0].title == "Q4_K_M" && details.variants[0].isSelected && details.variants[0].note == nil)
        #expect(details.variants[1].title == "Q8_0" && !details.variants[1].isSelected && details.variants[1].note == "Fits if you close other apps")
        #expect(details.variants[2].title == "BF16" && details.variants[2].note == "Too large for your computer’s memory")

        // Choosing the tight Q8_0 variant updates size, format, memory, subtitle, and download target.
        let q8ID = gguf.variants[1].id
        guard case let .offer(q8Row) = GetModelRow.make(offer: gguf, selectedVariantID: q8ID, isFirstSuggestion: true) else {
            Issue.record("expected offer row")
            return
        }
        #expect(q8Row.sizeText == "30 GB")
        #expect(q8Row.subtitle == "Fits if you close other apps")
        #expect(q8Row.action == .get(repo: "lmstudio-community/Qwen3.8-27B-GGUF", variant: "Qwen3.8-27B-Q8_0"))
        #expect(q8Row.details.facts.first { $0.kind == .format }?.value == "GGUF, Q8_0")
        #expect(q8Row.details.facts.first { $0.kind == .memory }?.value == "Fits if you close other apps")
        #expect(!q8Row.details.facts.contains { $0.kind == .longestConversation })
        #expect(q8Row.details.helperLine == nil)

        // Choosing a too-large variant drops the filled button emphasis.
        let bf16ID = gguf.variants[2].id
        guard case let .offer(bf16Row) = GetModelRow.make(offer: gguf, selectedVariantID: bf16ID, isFirstSuggestion: true) else {
            Issue.record("expected offer row")
            return
        }
        #expect(!bf16Row.isFilled)
        guard case let .offer(phone) = GetModelRow.make(offer: gguf, selectedVariantID: bf16ID, device: .phone) else {
            Issue.record("expected phone offer")
            return
        }
        #expect(phone.action == nil)
        #expect(phone.subtitle == Copy.Models.fitTooLarge)
        #expect(phone.alternative?.id == q8ID)
        #expect(phone.alternative?.note == Copy.Models.fitTight)
        #expect(bf16Row.subtitle == "Too large for your computer’s memory")

        // MLX variants each have their own repo: choosing 8-bit switches both download repo and page URL.
        let mlx = try Made.offer("mlx-community/Qwen3-30B-4bit", name: "Qwen3 30B", [
            "engine": "mlx",
            "variant": "Qwen3-30B-4bit",
            "quant_format": "4-bit",
            "size_bytes": Int64(16 * 1_073_741_824),
            "licence": "mit",
            "helper_bytes": Int64(1_181_116_006),
            "page": "javascript:alert(1)",
            "variants": [
                ["repo": "mlx-community/Qwen3-30B-4bit", "variant": "Qwen3-30B-4bit", "quant_format": "4-bit", "size_bytes": Int64(16 * 1_073_741_824), "fit": "yes"],
                ["repo": "mlx-community/Qwen3-30B-8bit", "variant": "Qwen3-30B-8bit", "quant_format": "8-bit", "size_bytes": Int64(31 * 1_073_741_824), "fit": "yes"],
            ],
        ])
        guard case let .offer(mlx4) = GetModelRow.make(offer: mlx) else {
            Issue.record("expected offer row")
            return
        }
        // Invalid non-http page falls back safely to huggingface.co.
        #expect(mlx4.details.pageURL == URL(string: "https://huggingface.co/mlx-community/Qwen3-30B-4bit"))
        // Licence and helper fallbacks work when *_line is absent.
        #expect(mlx4.details.licenceLine == "Model license, mit")
        #expect(mlx4.details.helperLine == "Includes a helper model (1.1 GB) for faster replies")

        let mlx8ID = mlx.variants[1].id
        guard case let .offer(mlx8) = GetModelRow.make(offer: mlx, selectedVariantID: mlx8ID) else {
            Issue.record("expected offer row")
            return
        }
        #expect(mlx8.action == .get(repo: "mlx-community/Qwen3-30B-8bit", variant: "Qwen3-30B-8bit"))
        #expect(mlx8.details.pageURL == URL(string: "https://huggingface.co/mlx-community/Qwen3-30B-8bit"))
        #expect(mlx8.details.facts.first { $0.kind == .format }?.value == "MLX, 8-bit")
        // Larger non-default variants do not promise a helper model even when fit is yes.
        #expect(mlx8.details.helperLine == nil)

        // Larger GGUF variant with fit == yes also omits helperLine because helper eligibility is
        // only computed by the helper for the default variant.
        let largeFitGGUF = try Made.offer("org/qwen-gguf", name: "Qwen 27B", [
            "engine": "llama",
            "variant": "Qwen-Q4_K_M",
            "quant_format": "Q4_K_M",
            "size_bytes": Int64(18 * 1_073_741_824),
            "helper_bytes": Int64(1_181_116_006),
            "helper_line": "Includes a helper model (1.1 GB) for faster replies",
            "variants": [
                ["repo": "org/qwen-gguf", "variant": "Qwen-Q4_K_M", "quant_format": "Q4_K_M", "size_bytes": Int64(18 * 1_073_741_824), "fit": "yes"],
                ["repo": "org/qwen-gguf", "variant": "Qwen-Q8_0", "quant_format": "Q8_0", "size_bytes": Int64(30 * 1_073_741_824), "fit": "yes"],
            ],
        ])
        guard case let .offer(largeQ8) = GetModelRow.make(
            offer: largeFitGGUF,
            selectedVariantID: largeFitGGUF.variants[1].id
        ) else {
            Issue.record("expected offer row for Q8_0")
            return
        }
        #expect(largeQ8.details.helperLine == nil)

        // Single-variant offer omits the variants picker.
        let single = try Made.offer("org/only-one", name: "Only One", [
            "variants": [
                ["repo": "org/only-one", "variant": "only", "quant_format": "4-bit", "size_bytes": Int64(4 * 1_073_741_824), "fit": "yes"],
            ],
        ])
        guard case let .offer(singleRow) = GetModelRow.make(offer: single) else {
            Issue.record("expected offer row")
            return
        }
        #expect(singleRow.details.variants.isEmpty)

        // Duplicate quant formats fall back to distinct variant names.
        let dupQuant = try Made.offer("org/dup-gguf", name: "Dup 8B", [
            "variant": "Dup-8B-Q4_K_M-v1",
            "variants": [
                ["repo": "org/dup-gguf", "variant": "Dup-8B-Q4_K_M-v1", "quant_format": "Q4_K_M", "size_bytes": Int64(5 * 1_073_741_824), "fit": "yes"],
                ["repo": "org/dup-gguf", "variant": "Dup-8B-Q4_K_M-v2", "quant_format": "Q4_K_M", "size_bytes": Int64(5 * 1_073_741_824), "fit": "yes"],
            ],
        ])
        guard case let .offer(dupRow) = GetModelRow.make(offer: dupQuant) else {
            Issue.record("expected offer row")
            return
        }
        #expect(dupRow.details.variants.map(\.title) == ["Dup-8B-Q4_K_M-v1", "Dup-8B-Q4_K_M-v2"])
    }

    // MARK: - Download speed and status line formatting

    @Test func downloadSpeedAndStatusLineFormatHowFarHowFastAndHowLongStill() throws {
        #expect(ModelRowWords.speedText(bytesPerSecond: nil) == nil)
        #expect(ModelRowWords.speedText(bytesPerSecond: 0) == nil)
        #expect(ModelRowWords.speedText(bytesPerSecond: -100) == nil)
        #expect(ModelRowWords.speedText(bytesPerSecond: 512) == "512 B a second")
        #expect(ModelRowWords.speedText(bytesPerSecond: 512_000) == "512 KB a second")
        #expect(ModelRowWords.speedText(bytesPerSecond: 999_600) == "1 MB a second")
        #expect(ModelRowWords.speedText(bytesPerSecond: 4_500_000) == "4.5 MB a second")
        #expect(ModelRowWords.speedText(bytesPerSecond: 50_000_000) == "50 MB a second")
        #expect(ModelRowWords.speedText(bytesPerSecond: 999_600_000) == "1 GB a second")
        #expect(ModelRowWords.speedText(bytesPerSecond: 1_240_000_000) == "1.2 GB a second")
        #expect(ModelRowWords.speedText(bytesPerSecond: 1_260_000_000) == "1.3 GB a second")

        let row = try Made.model("download:d1", name: "Qwen 14B", state: "downloading", line: "Downloading, 2.0 of 8.0 GB", [
            "download_id": "d1",
            "progress": 0.25,
        ])
        let running = try Made.download("d1", state: "running", [
            "line": "Downloading, 2.0 of 8.0 GB",
            "progress": 0.25,
            "bytes_per_second": 50_000_000,
            "left_line": "2 minutes left",
        ])
        #expect(ModelRowWords.stateLine(for: row, download: running) == "Downloading, 2.0 of 8.0 GB, 50 MB a second, 2 minutes left")

        // Non-running states do not append stale speed.
        let paused = try Made.download("d1", state: "paused", [
            "line": "Download paused",
            "progress": 0.25,
            "bytes_per_second": 50_000_000,
        ])
        let pausedRow = try Made.model("download:d1", name: "Qwen 14B", state: "downloading", line: "Download paused", ["download_id": "d1"])
        #expect(ModelRowWords.stateLine(for: pausedRow, download: paused) == "Download paused")

        // Helper download lines include speed and remaining time while running.
        let helper = ModelHelper(state: .downloading, used: false, sizeBytes: 1_000_000_000, line: "Downloading, 0.4 of 1.0 GB", downloadID: "h1")
        let helperDL = try Made.download("h1", state: "running", [
            "line": "Downloading, 0.4 of 1.0 GB",
            "bytes_per_second": 25_000_000,
            "left_line": "Less than 1 minute left",
            "helper_of": "m1",
        ])
        #expect(ModelRowWords.helperLine(for: helper, download: helperDL) == "Downloading, 0.4 of 1.0 GB, 25 MB a second, Less than 1 minute left")
    }

    // MARK: - Live lifecycle transitions on an offer row

    @Test func offerRowTransitionsThroughStartingDownloadingPausedCancelledDoneReadyAndLoaded() throws {
        let offer = try Made.offer("org/qwen-4bit", name: "Qwen 14B", [
            "variant": "qwen-4bit",
            "size_bytes": Int64(8 * 1_073_741_824),
            "note": "Fast replies and solid for coding.",
        ])

        // 1. While startDownload HTTP call is in flight, button stays "Get" and is disabled.
        let startingKey = ModelsWork.offerKey(repo: "org/qwen-4bit", variant: "qwen-4bit")
        guard case let .offer(startingRow) = GetModelRow.make(
            offer: offer,
            isFirstSuggestion: true,
            startingOffers: [startingKey]
        ) else {
            Issue.record("expected offer row while starting")
            return
        }
        #expect(startingRow.isDisabled)
        #expect(startingRow.action?.title == "Download")

        // 2. Once download begins, row switches to live ModelPresentation with Pause + Cancel.
        let runningDL = try Made.download("d1", repo: "org/qwen-4bit", name: "Qwen 14B", state: "running", [
            "variant": "qwen-4bit",
            "line": "Downloading, 2.0 of 8.0 GB",
            "total_bytes": Int64(8 * 1_073_741_824),
            "progress": 0.25,
            "bytes_per_second": 40_000_000,
            "left_line": "3 minutes left",
        ])
        let dlRow = try Made.model("download:d1", name: "Qwen 14B", state: "downloading", line: "Downloading, 2.0 of 8.0 GB", [
            "download_id": "d1",
            "repo": "org/qwen-4bit",
            "progress": 0.25,
            "size_bytes": Int64(8 * 1_073_741_824),
        ])
        guard case let .model(downloading) = GetModelRow.make(
            offer: offer,
            isFirstSuggestion: true,
            rows: [dlRow],
            downloads: [runningDL]
        ) else {
            Issue.record("expected downloading model row")
            return
        }
        #expect(downloading.canOpenPage)
        #expect(downloading.download == runningDL)
        #expect(downloading.offers == [
            .pauseDownload(id: "d1", rowID: "download:d1"),
            .cancelDownload(id: "d1", rowID: "download:d1"),
        ])
        #expect(
            ModelRowWords.subtitle(for: downloading.model, download: downloading.download)
                == "Downloading, 2.0 of 8.0 GB, 40 MB a second, 3 minutes left"
        )

        // 3. Paused and failed downloads offer Resume + Cancel.
        let failedDL = try Made.download("d1", repo: "org/qwen-4bit", name: "Qwen 14B", state: "failed", [
            "variant": "qwen-4bit",
            "line": "Download failed, drive disconnected",
            "why": "drive disconnected",
            "progress": 0.25,
        ])
        guard case let .model(failed) = GetModelRow.make(offer: offer, rows: [dlRow], downloads: [failedDL]) else {
            Issue.record("expected failed model row")
            return
        }
        #expect(failed.offers == [
            .resumeDownload(id: "d1", rowID: "download:d1"),
            .cancelDownload(id: "d1", rowID: "download:d1"),
        ])

        // 4. Cancelled download reverts to offer row even when the offer originally said have == downloading.
        let staleDownloadingOffer = try Made.offer("org/qwen-4bit", name: "Qwen 14B", [
            "variant": "qwen-4bit",
            "have": "downloading",
            "download_id": "d1",
        ])
        guard case let .offer(afterCancel) = GetModelRow.make(
            offer: staleDownloadingOffer,
            rows: [dlRow],
            downloads: [],
            cancelledDownloadIDs: ["d1"],
            hasLoadedModels: true
        ) else {
            Issue.record("expected offer row after cancel")
            return
        }
        #expect(afterCancel.action == .get(repo: "org/qwen-4bit", variant: "qwen-4bit"))

        // 5. Finished download while refresh is pending immediately says Ready and offers Load.
        let doneDL = try Made.download("d1", repo: "org/qwen-4bit", name: "Qwen 14B", state: "done", [
            "variant": "qwen-4bit",
            "line": "Download complete",
            "progress": 1.0,
            "model_id": "qwen-14b",
        ])
        guard case let .model(pendingReady) = GetModelRow.make(
            offer: offer,
            rows: [],
            downloads: [doneDL],
            pendingArrivals: ["d1"],
            hasLoadedModels: true
        ) else {
            Issue.record("expected ready model row during pending arrival")
            return
        }
        #expect(pendingReady.subtitleOverride == "Ready")
        #expect(pendingReady.offers == [.load(modelID: "qwen-14b")])
        #expect(!pendingReady.canOpenPage)

        // 6. Arrived model in rows says Ready and offers Load (and tight fit says so too).
        let readyModel = try Made.model("qwen-14b", name: "Qwen 14B", state: "ready", line: "Fits in memory", ["fit": "yes"])
        guard case let .model(arrivedReady) = GetModelRow.make(
            offer: offer,
            rows: [readyModel],
            downloads: [doneDL],
            hasLoadedModels: true
        ) else {
            Issue.record("expected arrived ready row")
            return
        }
        #expect(arrivedReady.subtitleOverride == "Ready")
        #expect(arrivedReady.offers == [.load(modelID: "qwen-14b")])
        #expect(arrivedReady.canOpenPage)

        let tightReady = try Made.model("qwen-14b", name: "Qwen 14B", state: "ready", line: "Fits if you close other apps", ["fit": "tight"])
        guard case let .model(arrivedTight) = GetModelRow.make(
            offer: offer,
            rows: [tightReady],
            downloads: [doneDL],
            hasLoadedModels: true
        ) else {
            Issue.record("expected arrived tight ready row")
            return
        }
        #expect(arrivedTight.subtitleOverride == "Ready, fits if you close other apps")

        // 7. Once loading or loaded, row uses live helper state line and Cancel / Unload.
        let loadedModel = try Made.model("qwen-14b", name: "Qwen 14B", state: "loaded", line: "Loaded")
        guard case let .model(loadedRow) = GetModelRow.make(
            offer: offer,
            rows: [loadedModel],
            downloads: [doneDL],
            hasLoadedModels: true
        ) else {
            Issue.record("expected loaded row")
            return
        }
        #expect(loadedRow.subtitleOverride == nil)
        #expect(loadedRow.offers == [.unload(modelID: "qwen-14b")])

        // 8. After moving the model to Trash, stale offer.have == yes and old done download revert to Get.
        let staleHaveOffer = try Made.offer("org/qwen-4bit", name: "Qwen 14B", [
            "variant": "qwen-4bit",
            "have": "yes",
            "model_id": "qwen-14b",
        ])
        guard case let .offer(afterTrash) = GetModelRow.make(
            offer: staleHaveOffer,
            rows: [],
            downloads: [doneDL],
            pendingArrivals: [],
            hasLoadedModels: true
        ) else {
            Issue.record("expected offer row after model was trashed")
            return
        }
        #expect(afterTrash.action == .get(repo: "org/qwen-4bit", variant: "qwen-4bit"))
    }

    @Test func returningToOfferPicksUpActiveDownloadOfAnotherVariant() throws {
        let offer = try Made.offer("org/qwen-gguf", name: "Qwen 27B", [
            "variant": "Qwen-Q4_K_M",
            "variants": [
                ["repo": "org/qwen-gguf", "variant": "Qwen-Q4_K_M", "quant_format": "Q4_K_M", "size_bytes": Int64(18 * 1_073_741_824), "fit": "yes"],
                ["repo": "org/qwen-gguf", "variant": "Qwen-Q8_0", "quant_format": "Q8_0", "size_bytes": Int64(30 * 1_073_741_824), "fit": "tight"],
            ],
        ])
        let q8Download = try Made.download("d8", repo: "org/qwen-gguf", name: "Qwen 27B", state: "running", [
            "variant": "Qwen-Q8_0",
            "line": "Downloading, 5.0 of 30.0 GB",
            "progress": 0.16,
        ])

        guard case let .model(active) = GetModelRow.make(
            offer: offer,
            selectedVariantID: nil,
            downloads: [q8Download]
        ) else {
            Issue.record("expected active Q8 download to be picked up automatically")
            return
        }
        #expect(active.download?.id == "d8")
        #expect(active.offers.first == .pauseDownload(id: "d8", rowID: "download:d8"))
    }

    @Test func completedDownloadOfNonDefaultVariantStaysReadyWithoutVariantSelection() throws {
        // GGUF non-default variant (same repo, different variant name).
        let ggufOffer = try Made.offer("org/qwen-gguf", name: "Qwen 27B", [
            "variant": "Qwen-Q4_K_M",
            "have": "no",
            "variants": [
                ["repo": "org/qwen-gguf", "variant": "Qwen-Q4_K_M", "quant_format": "Q4_K_M", "size_bytes": Int64(18 * 1_073_741_824), "fit": "yes"],
                ["repo": "org/qwen-gguf", "variant": "Qwen-Q8_0", "quant_format": "Q8_0", "size_bytes": Int64(30 * 1_073_741_824), "fit": "tight"],
            ],
        ])
        let q8Done = try Made.download("d8", repo: "org/qwen-gguf", name: "Qwen 27B", state: "done", [
            "variant": "Qwen-Q8_0",
            "line": "Download complete",
            "total_bytes": Int64(30 * 1_073_741_824),
            "progress": 1.0,
            "model_id": "qwen-q8",
        ])
        let q8Ready = try Made.model("qwen-q8", name: "Qwen 27B", state: "ready", line: "Fits in memory", ["fit": "yes"])

        // While the model list refresh is still pending arrival, stay Ready with Load.
        guard case let .model(pendingQ8) = GetModelRow.make(
            offer: ggufOffer,
            selectedVariantID: nil,
            rows: [],
            downloads: [q8Done],
            pendingArrivals: ["d8"],
            hasLoadedModels: true
        ) else {
            Issue.record("expected pending completed Q8_0 row")
            return
        }
        #expect(pendingQ8.subtitleOverride == "Ready")
        #expect(pendingQ8.offers == [.load(modelID: "qwen-q8")])

        // Once arrived in rows and returning with selectedVariantID == nil, stay Ready and open qwen-q8.
        guard case let .model(arrivedQ8) = GetModelRow.make(
            offer: ggufOffer,
            selectedVariantID: nil,
            rows: [q8Ready],
            downloads: [q8Done],
            hasLoadedModels: true
        ) else {
            Issue.record("expected arrived completed Q8_0 row")
            return
        }
        #expect(arrivedQ8.model.id == "qwen-q8")
        #expect(arrivedQ8.subtitleOverride == "Ready")
        #expect(arrivedQ8.offers == [.load(modelID: "qwen-q8")])
        #expect(arrivedQ8.canOpenPage)

        // Explicit choice of the default variant still shows Get for Q4_K_M.
        guard case let .offer(explicitDefault) = GetModelRow.make(
            offer: ggufOffer,
            selectedVariantID: ggufOffer.variants[0].id,
            rows: [q8Ready],
            downloads: [q8Done],
            hasLoadedModels: true
        ) else {
            Issue.record("expected explicit default variant to stay an offer")
            return
        }
        #expect(explicitDefault.action == .get(repo: "org/qwen-gguf", variant: "Qwen-Q4_K_M"))

        // Once qwen-q8 is trashed, revert to the default Get offer.
        guard case let .offer(afterTrash) = GetModelRow.make(
            offer: ggufOffer,
            selectedVariantID: nil,
            rows: [],
            downloads: [q8Done],
            pendingArrivals: [],
            hasLoadedModels: true
        ) else {
            Issue.record("expected row to revert to Get after non-default model is trashed")
            return
        }
        #expect(afterTrash.action == .get(repo: "org/qwen-gguf", variant: "Qwen-Q4_K_M"))

        // MLX non-default variant (different repo).
        let mlxOffer = try Made.offer("mlx-community/Qwen3-30B-4bit", name: "Qwen3 30B", [
            "engine": "mlx",
            "variant": "Qwen3-30B-4bit",
            "have": "no",
            "variants": [
                ["repo": "mlx-community/Qwen3-30B-4bit", "variant": "Qwen3-30B-4bit", "quant_format": "4-bit", "size_bytes": Int64(16 * 1_073_741_824), "fit": "yes"],
                ["repo": "mlx-community/Qwen3-30B-8bit", "variant": "Qwen3-30B-8bit", "quant_format": "8-bit", "size_bytes": Int64(31 * 1_073_741_824), "fit": "yes"],
            ],
        ])
        let mlx8Done = try Made.download("d-mlx8", repo: "mlx-community/Qwen3-30B-8bit", name: "Qwen3 30B", state: "done", [
            "variant": "Qwen3-30B-8bit",
            "line": "Download complete",
            "total_bytes": Int64(31 * 1_073_741_824),
            "progress": 1.0,
            "model_id": "qwen3-30b-8bit",
        ])
        let mlx8Ready = try Made.model("qwen3-30b-8bit", name: "Qwen3 30B", state: "ready", line: "Fits in memory", ["fit": "yes"])
        guard case let .model(arrivedMLX8) = GetModelRow.make(
            offer: mlxOffer,
            selectedVariantID: nil,
            rows: [mlx8Ready],
            downloads: [mlx8Done],
            hasLoadedModels: true
        ) else {
            Issue.record("expected arrived MLX 8-bit row")
            return
        }
        #expect(arrivedMLX8.model.id == "qwen3-30b-8bit")
        #expect(arrivedMLX8.subtitleOverride == "Ready")
        #expect(arrivedMLX8.offers == [.load(modelID: "qwen3-30b-8bit")])
        #expect(arrivedMLX8.canOpenPage)
    }

    // MARK: - ModelsWork lifecycle: openOffers, search recovery, zero results, refresh races

    @Test @MainActor func openOffersInitialLoadShowsLookingAndActiveEmptySearchShowsSearchingOnce() async throws {
        let helper = SuggestedControllingModels()
        let suggestedGate = OfferGate<ModelOffersResponse>()
        let searchGate = OfferGate<ModelOffersResponse>()
        let suggested = try Made.offer("org/qwen-27b", name: "Qwen 27B", ["note": "Strongest for coding."])

        await helper.setSuggestedHandler {
            try await suggestedGate.wait()
        }
        await helper.setSearchHandler { _ in
            try await searchGate.wait()
        }

        let work = ModelsWork(helper, searchDelay: .milliseconds(10))
        work.openOffers()
        await waitFor { await suggestedGate.isWaiting }

        #expect(work.isLoadingSuggested)
        #expect(!work.isSearching)
        let loadingState = GetModelPageState.make(
            query: work.query,
            offers: work.onOffer,
            offerLine: work.onOfferLine,
            isSearching: work.isSearching,
            isLoadingSuggested: work.isLoadingSuggested,
            hasLoadedSuggested: work.hasLoadedSuggested
        )
        #expect(loadingState.heading == "Suggested for this computer")
        #expect(loadingState.statusLine == "Looking for models")

        await suggestedGate.resume(returning: ModelOffersResponse(models: [suggested], line: nil))
        await work.settled()
        #expect(!work.isLoadingSuggested)
        #expect(work.onOffer == [suggested])

        // Empty active search shows Results as heading and Searching only once in statusLine.
        await helper.setSearchHandler { _ in
            ModelOffersResponse(models: [], line: "No models found for “zzz”")
        }
        work.search("zzz")
        work.searchNow()
        await work.settled()
        #expect(work.onOffer.isEmpty)

        await helper.setSearchHandler { _ in
            try await searchGate.wait()
        }
        work.search("gemma")
        work.searchNow()
        await waitFor { await searchGate.isWaiting }

        let emptySearchState = GetModelPageState.make(
            query: work.query,
            offers: work.onOffer,
            offerLine: work.onOfferLine,
            isSearching: work.isSearching,
            isLoadingSuggested: work.isLoadingSuggested,
            hasLoadedSuggested: work.hasLoadedSuggested
        )
        #expect(emptySearchState.heading == "Results")
        #expect(emptySearchState.statusLine == "Searching")

        await searchGate.resume(returning: ModelOffersResponse(models: [], line: "No models found for “gemma”"))
        await work.settled()
    }

    @Test @MainActor func clearingFailedSearchRestoresCachedSuggestionsWithoutStaleErrorBanner() async throws {
        let helper = SuggestedControllingModels()
        let s1 = try Made.offer("org/qwen-27b", name: "Qwen 27B", ["note": "Strongest for coding."])
        let s2 = try Made.offer("org/gemma-12b", name: "Gemma 12B", ["note": "Good for coding and conversation."])
        let gemma = try Made.offer("org/gemma-4-12b", name: "Gemma 4 12B")
        await helper.setSuggested(ModelOffersResponse(models: [s1, s2], line: nil))

        let work = ModelsWork(helper, searchDelay: .milliseconds(10))
        await work.loadSuggested()
        let callsAfterInitial = await helper.suggestedCalls
        #expect(work.onOffer == [s1, s2])
        #expect(work.suggestedLine == nil)

        // Search fails with 503.
        await helper.setSearchHandler { _ in
            throw APIError.serverError(statusCode: 503, message: "Can’t reach huggingface.co. Check your internet connection.")
        }
        work.search("llama")
        work.searchNow()
        await work.settled()
        #expect(work.onOffer.isEmpty)
        #expect(work.needsOffersRetry)

        // Clearing search immediately restores cached suggestions with no new suggested request or banner.
        work.search("")
        #expect(work.onOffer == [s1, s2])
        #expect(work.onOfferLine == nil)
        #expect(!work.isSearching)
        #expect(!work.isLoadingSuggested)
        #expect(await helper.suggestedCalls == callsAfterInitial)
        let restoredState = GetModelPageState.make(
            query: work.query,
            offers: work.onOffer,
            offerLine: work.onOfferLine,
            isSearching: work.isSearching,
            isLoadingSuggested: work.isLoadingSuggested,
            hasLoadedSuggested: work.hasLoadedSuggested
        )
        #expect(restoredState.bannerLine == nil)

        // A failing background suggestion refresh must not write a stale error into suggestedLine.
        await helper.setSuggestedHandler {
            throw APIError.serverError(statusCode: 503, message: "Temporary helper error")
        }
        work.openOffers()
        await work.settled()
        #expect(work.suggested == [s1, s2])
        #expect(work.suggestedLine == nil)
        #expect(work.onOffer == [s1, s2])
        #expect(work.onOfferLine == nil)

        // Searching and clearing again still restores clean suggestions with no error banner.
        await helper.setSearchHandler { _ in
            ModelOffersResponse(models: [gemma], line: nil)
        }
        work.search("gemma")
        work.searchNow()
        await work.settled()
        #expect(work.onOffer == [gemma])

        work.search("")
        #expect(work.onOffer == [s1, s2])
        #expect(work.onOfferLine == nil)
        let afterSecondClear = GetModelPageState.make(
            query: work.query,
            offers: work.onOffer,
            offerLine: work.onOfferLine,
            isSearching: work.isSearching,
            isLoadingSuggested: work.isLoadingSuggested,
            hasLoadedSuggested: work.hasLoadedSuggested
        )
        #expect(afterSecondClear.bannerLine == nil)
    }

    @Test @MainActor func offerRetryFollowsTheFlagInEitherLanguage() async {
        let helper = SuggestedControllingModels()
        await helper.setSuggested(ModelOffersResponse(line: "Try again", retryable: false))
        let work = ModelsWork(helper, searchDelay: .milliseconds(10))
        await work.loadSuggested()
        #expect(!work.needsOffersRetry)
        #expect(!work.needsSuggestedLoad)
        await helper.setSearchHandler { _ in ModelOffersResponse(line: "Try again") }
        work.search("legacy")
        work.searchNow()
        await work.settled()
        #expect(!work.needsOffersRetry)
        await helper.setSearchHandler { _ in ModelOffersResponse(line: "Keine Verbindung", retryable: true) }
        work.search("test")
        work.searchNow()
        await work.settled()
        #expect(work.needsOffersRetry)
        work.search("")
        await work.settled()
        #expect(!work.needsOffersRetry)
    }

    @Test @MainActor func onlineZeroResultAnswersDoNotRequeryOnFocusReturn() async throws {
        let helper = SuggestedControllingModels()
        await helper.setSuggested(ModelOffersResponse(
            models: [],
            line: "Not enough memory on your Mac for suggested models"
        ))

        let work = ModelsWork(helper, searchDelay: .milliseconds(10))
        await work.loadSuggested()
        let suggestedAfterLoad = await helper.suggestedCalls
        #expect(!work.needsOffersRetry)
        work.retryOffersIfNeeded()
        await work.settled()
        #expect(await helper.suggestedCalls == suggestedAfterLoad)

        // "No models found" does not retry on focus return, even if the query says "offline".
        await helper.setSearchHandler { wanted in
            ModelOffersResponse(models: [], line: "No models found for “\(wanted)”")
        }
        work.search("zzz")
        work.searchNow()
        await work.settled()
        let callsAfterZzz = await helper.searchCalls.count
        #expect(!work.needsOffersRetry)
        work.retryOffersIfNeeded()
        work.openOffers()
        await work.settled()
        #expect(await helper.searchCalls.count == callsAfterZzz)

        work.search("offline")
        work.searchNow()
        await work.settled()
        let callsAfterOfflineWord = await helper.searchCalls.count
        #expect(!work.needsOffersRetry)
        work.retryOffersIfNeeded()
        await work.settled()
        #expect(await helper.searchCalls.count == callsAfterOfflineWord)

        // "All models ... are too large" does not retry on focus return.
        await helper.setSearchHandler { wanted in
            ModelOffersResponse(models: [], line: "All models for “\(wanted)” are too large for your Mac")
        }
        work.search("70b")
        work.searchNow()
        await work.settled()
        let callsAfterTooLarge = await helper.searchCalls.count
        #expect(!work.needsOffersRetry)
        work.retryOffersIfNeeded()
        await work.settled()
        #expect(await helper.searchCalls.count == callsAfterTooLarge)

        // Site trouble notice IS retryable on return.
        await helper.setSearchHandler { _ in
            ModelOffersResponse(models: [], line: "huggingface.co isn’t responding as expected. Try again later.", retryable: true)
        }
        work.search("gemma")
        work.searchNow()
        await work.settled()
        let callsAfterTrouble = await helper.searchCalls.count
        #expect(work.needsOffersRetry)
        work.retryOffersIfNeeded()
        await work.settled()
        #expect(await helper.searchCalls.count == callsAfterTrouble + 1)
    }

    @Test @MainActor func openOffersBackgroundRefreshIsTrackedAndIgnoresStaleResponses() async throws {
        let helper = SuggestedControllingModels()
        let s1 = try Made.offer("org/qwen-old", name: "Qwen Old", ["note": "Old suggestion."])
        let s2 = try Made.offer("org/qwen-new", name: "Qwen New", ["note": "Fresh suggestion."])
        let s3 = try Made.offer("org/qwen-latest", name: "Qwen Latest", ["note": "Latest suggestion."])
        await helper.setSuggested(ModelOffersResponse(models: [s1], line: nil))

        let work = ModelsWork(helper)
        await work.loadSuggested()
        #expect(work.onOffer == [s1])

        // 1. Background refresh from openOffers() is awaited by settled(), and an older request
        // finishing before a newer one must not clear isLoadingSuggested or overwrite results.
        let gate1 = OfferGate<ModelOffersResponse>()
        let gate2 = OfferGate<ModelOffersResponse>()
        await helper.setSuggestedHandler {
            try await gate1.wait()
        }
        work.openOffers()
        await waitFor { await gate1.isWaiting }
        #expect(work.isLoadingSuggested)

        await helper.setSuggestedHandler {
            try await gate2.wait()
        }
        work.openOffers()
        await waitFor { await gate2.isWaiting }

        // Older request finishes first with stale data while newer request is still in flight.
        await gate1.resume(returning: ModelOffersResponse(models: [s1], line: nil))
        try? await Task.sleep(for: .milliseconds(10))
        #expect(work.isLoadingSuggested)

        let settleTask = Task { @MainActor in
            await work.settled()
            return work.onOffer
        }
        try? await Task.sleep(for: .milliseconds(10))
        await gate2.resume(returning: ModelOffersResponse(models: [s2], line: nil))
        let settledOffers = await settleTask.value
        #expect(settledOffers == [s2])
        #expect(!work.isLoadingSuggested)
        #expect(work.suggested == [s2])
        #expect(work.onOffer == [s2])

        // 2. Older request finishing AFTER a newer request must not overwrite newer suggestions.
        let slowGate = OfferGate<ModelOffersResponse>()
        let fastGate = OfferGate<ModelOffersResponse>()
        await helper.setSuggestedHandler {
            try await slowGate.wait()
        }
        work.openOffers()
        await waitFor { await slowGate.isWaiting }

        await helper.setSuggestedHandler {
            try await fastGate.wait()
        }
        work.openOffers()
        await waitFor { await fastGate.isWaiting }

        await fastGate.resume(returning: ModelOffersResponse(models: [s3], line: nil))
        await work.settled()
        #expect(work.suggested == [s3])
        #expect(work.onOffer == [s3])

        await slowGate.resume(returning: ModelOffersResponse(models: [s1], line: nil))
        try? await Task.sleep(for: .milliseconds(10))
        #expect(work.suggested == [s3])
        #expect(work.onOffer == [s3])
    }

    // MARK: - ModelsWork offline retry, immediate search, and offer download errors

    @Test @MainActor func offlineSearchSaysSoAndRetriesAutomaticallyOnReturn() async throws {
        let helper = MadeUpModels()
        let gemma = try Made.offer("org/gemma-4-12b", name: "Gemma 4 12B")
        let suggested = try Made.offer("org/qwen-27b", name: "Qwen 27B", ["note": "Strongest for coding."])
        await helper.setSuggested(ModelOffersResponse(models: [suggested], line: nil))

        let offlineMessage = "Can’t reach huggingface.co. Check your internet connection."
        await helper.setSearchHandler { _ in
            ModelOffersResponse(models: [], line: offlineMessage, retryable: true)
        }

        let work = ModelsWork(helper, searchDelay: .milliseconds(20))
        await work.loadSuggested()
        #expect(!work.needsOffersRetry)

        // Search while offline: shows helper's one-line message and marks retry needed.
        work.search("gemma")
        await work.settled()
        #expect(work.onOffer.isEmpty)
        #expect(work.onOfferLine == offlineMessage)
        #expect(work.needsOffersRetry)

        // Coming back once internet is restored retries immediately without waiting for debounce.
        await helper.setSearchHandler { _ in
            ModelOffersResponse(models: [gemma], line: nil)
        }
        work.retryOffersIfNeeded()
        await work.settled()
        #expect(work.onOffer == [gemma])
        #expect(work.onOfferLine == nil)
        #expect(!work.needsOffersRetry)

        // Coming back again when results are already loaded does not trigger another search.
        let callsAfterSuccess = await helper.searchCalls.count
        work.retryOffersIfNeeded()
        await work.settled()
        #expect(await helper.searchCalls.count == callsAfterSuccess)

        // Thrown 503 search error also clears stale offers and retries automatically on return.
        await helper.setSearchHandler { _ in
            throw APIError.serverError(statusCode: 503, message: offlineMessage)
        }
        work.search("llama")
        work.searchNow()
        await work.settled()
        #expect(work.onOffer.isEmpty)
        #expect(work.onOfferLine == offlineMessage)
        #expect(work.needsOffersRetry)
        #expect(work.problem == nil)

        await helper.setSearchHandler { _ in
            ModelOffersResponse(models: [gemma], line: nil)
        }
        work.openOffers()
        await work.settled()
        #expect(work.onOffer == [gemma])
        #expect(!work.needsOffersRetry)
    }

    @Test @MainActor func startingOfferTracksBusyStateAndPlacesErrorsOnThatOffer() async throws {
        let helper = MadeUpModels()
        let gate = OfferGate<ModelDownload>()
        await helper.setStartDownloadHandler { _, _ in
            try await gate.wait()
        }

        let work = ModelsWork(helper)
        await work.refresh()

        let first = Task { await work.download(repo: "org/qwen", variant: "Q8_0") }
        await waitFor { await gate.isWaiting }
        let q8Key = ModelsWork.offerKey(repo: "org/qwen", variant: "Q8_0")
        let q4Key = ModelsWork.offerKey(repo: "org/qwen", variant: "Q4_K_M")
        #expect(work.startingOffers.contains(q8Key))
        #expect(!work.startingOffers.contains(q4Key))

        // Second tap on the same variant does nothing while starting.
        let duplicate = await work.download(repo: "org/qwen", variant: "Q8_0")
        #expect(duplicate == nil)

        // A 507 no-room failure records on that variant without setting top-level problem.
        await gate.resume(throwing: APIError.serverError(
            statusCode: 507,
            message: "This download needs 30.0 GB of disk space. Only 12.0 GB is free."
        ))
        let result = await first.value
        #expect(result == nil)
        #expect(!work.startingOffers.contains(q8Key))
        #expect(work.problem == nil)
        #expect(work.problem(forOffer: "org/qwen", variant: "Q8_0") == "This download needs 30.0 GB of disk space. Only 12.0 GB is free.")
        #expect(work.problem(forOffer: "org/qwen", variant: "Q4_K_M") == nil)

        work.dismissOfferProblem(for: "org/qwen", variant: "Q8_0")
        #expect(work.problem(forOffer: "org/qwen", variant: "Q8_0") == nil)
    }

    // MARK: - Voice rules

    @Test func getModelCopyFollowsVoiceRules() {
        let samples = [
            Copy.Models.searchHubPrompt,
            Copy.Models.searchHubLabel,
            Copy.Models.clear,
            Copy.Models.suggestedHeading,
            Copy.Models.suggestedHeading(on: .phone),
            Copy.Models.searchResultsHeading,
            Copy.Models.searching,
            Copy.Models.get,
            Copy.Models.openPage,
            Copy.Models.showOnHuggingFace,
            Copy.Models.ready,
            Copy.Models.readyTight,
            Copy.Models.gatedLine,
            Copy.Models.fitYes,
            Copy.Models.fitTight,
            Copy.Models.fitTooLarge,
            Copy.Models.speed("50 MB"),
            Copy.Models.publisher,
            Copy.Models.format,
            Copy.Models.memory,
            Copy.Models.variants,
            Copy.Models.license("apache-2.0"),
            Copy.Models.helperAlong("1.1 GB"),
            Copy.Models.showsDetails,
            Copy.Models.hidesDetails,
            ModelRowWords.speedText(bytesPerSecond: 50_000_000) ?? "",
            ModelRowWords.speedText(bytesPerSecond: 1_200_000_000) ?? "",
            ModelRowWords.speedText(bytesPerSecond: 512_000) ?? "",
        ]

        for text in samples {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("--"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.contains("·"))
            #expect(!text.contains("/"))
            #expect(!text.contains("|"))
            #expect(!text.localizedCaseInsensitiveContains("token"))
            #expect(!text.localizedCaseInsensitiveContains("context"))
            #expect(!text.localizedCaseInsensitiveContains("quantization"))
            #expect(!text.localizedCaseInsensitiveContains("please"))
            #expect(!text.localizedCaseInsensitiveContains("successfully"))
            #expect(!text.localizedCaseInsensitiveContains("LLM"))
            #expect(!text.localizedCaseInsensitiveContains("weights"))
            #expect(!text.localizedCaseInsensitiveContains("engine"))
        }
    }
}

struct CatalogFilterTests {
    private let gguf = ModelOffer(repo: "org/local", displayName: "Local", downloadCount: 800,
                                  engine: "llama", sizeBytes: 900, contextAuto: 4096, isVision: true)
    private let mlx = ModelOffer(repo: "org/apple", displayName: "Apple", downloadCount: 420,
                                 engine: "mlx", sizeBytes: 450, fit: .tight, contextAuto: 8192,
                                 isVision: true, usesTools: false, thinks: true)
    private let unknown = ModelOffer(repo: "org/other", displayName: "Other", fit: .no)

    @Test func resultsAreUniqueAndFiltersCompose() {
        let input = [mlx, gguf, gguf, unknown]
        var filter = CatalogFilter()
        #expect(filter.results(input) == [mlx, gguf, unknown])
        filter.format = .mlx
        filter.vision = true
        filter.thinks = true
        #expect(filter.results(input) == [mlx])
        filter.tools = true
        #expect(filter.results(input).isEmpty)
        #expect(filter.count == 4)
        filter.clear()
        filter.fits = true
        #expect(filter.results(input) == [gguf])
        filter.format = .gguf
        #expect(filter.results(input) == [gguf])
        #expect(CatalogFilter.countLine(0, total: 0) == "0 results")
        #expect(CatalogFilter.countLine(1, total: 1) == "1 result")
        #expect(CatalogFilter.countLine(1, total: 3) == "1 of 3 results")
    }

    @Test func orderUsesAvailableMetadataAndKeepsUnknownValuesLast() throws {
        let input = [unknown, mlx, gguf]
        #expect(CatalogFilter(order: .popular).results(input) == [gguf, mlx, unknown])
        #expect(CatalogFilter(order: .long).results(input) == [mlx, gguf, unknown])
        #expect(CatalogFilter(order: .small).results(input) == [mlx, gguf, unknown])
        let data = Data(#"{"models":[{"repo":"a/b","download_count":730},{"repo":"c/d"}]}"#.utf8)
        let decoded = try JSONDecoder().decode(ModelOffersResponse.self, from: data)
        #expect(decoded.models.map(\.downloadCount) == [730, nil])
    }

    @Test func filesPutTheRecommendationFirstAndSearchAcrossTerms() {
        let variants = [
            ModelOffer.Variant(repo: "org/repo", variant: "heavy", quantFormat: "Q8", fit: .no),
            ModelOffer.Variant(repo: "org/repo", variant: "small", quantFormat: "Q3"),
            ModelOffer.Variant(repo: "org/repo", variant: "balanced", quantFormat: "Q4")
        ]
        let offer = ModelOffer(repo: "org/repo", displayName: "Name", variant: "balanced", variants: variants)
        guard case let .offer(item) = GetModelRow.make(offer: offer, selectedVariantID: variants[1].id)
        else { Issue.record("Expected a remote offer"); return }
        let choices = item.details.variants
        let preferred = variants[2].id
        #expect(CatalogFiles.visible(choices, recommended: preferred, query: "").map(\.title) == ["Q4", "Q3", "Q8"])
        #expect(CatalogFiles.visible(choices, recommended: preferred, query: " SMALL q3 ").map(\.id) == [variants[1].id])
        #expect(CatalogFiles.visible(choices, recommended: preferred, query: "q8 small").isEmpty)
    }

    @Test func detailDownloadFollowsSelectedFileAndRechecksFit() {
        let big = ModelOffer.Variant(repo: "a/b", variant: "big", quantFormat: "Q8", sizeBytes: 8_000_000_000, fit: .no)
        let small = ModelOffer.Variant(repo: "a/b", variant: "small", quantFormat: "Q4", sizeBytes: 4_000_000_000, contextAuto: 32768)
        let item = ModelOffer(repo: "a/b", displayName: "Example", engine: "llama", variant: big.variant,
                              sizeBytes: big.sizeBytes, variants: [big, small], fit: .no)
        guard case let .offer(original) = GetModelRow.make(offer: item, selectedVariantID: big.id, device: .phone),
              case let .offer(chosen) = GetModelRow.make(offer: item, selectedVariantID: small.id, device: .phone)
        else { Issue.record("Expected remote offers"); return }
        #expect(original.action == nil)
        #expect(chosen.action == .get(repo: small.repo, variant: small.variant))
        #expect(chosen.sizeText == ModelRowWords.sizeText(bytes: small.sizeBytes))
        #expect(chosen.details.facts.contains { $0.kind == .longestConversation && $0.value == ContextScale.label(32768) })
        #expect(item.summary(for: small).contains("Q4"))
        #expect(item.context(for: small) == 32768)
        #expect(CatalogFilter(fits: true).results([item], active: [item.id: small]) == [item])
        #expect(CatalogFilter(fits: true).results([item], active: [item.id: big]).isEmpty)
        #expect(chosen.details.variants.filter(\.isSelected).map(\.id) == [small.id])
    }

    @Test @MainActor func pastedLinksNeverSendCredentialsInTheSearchField() async {
        let helper = SuggestedControllingModels()
        await helper.setSearchHandler { _ in ModelOffersResponse() }
        let work = ModelsWork(helper, searchDelay: .milliseconds(10))
        work.search("https://huggingface.co/Maker/Repo/tree/main?token=test#fragment")
        work.searchNow()
        await work.settled()
        #expect(work.query == "Maker/Repo")
        #expect(await helper.searchCalls == ["Maker/Repo"])
        work.search("data with ")
        #expect(work.query == "data with ")
        work.search("https://example.org/private?token=test")
        await work.settled()
        #expect(await helper.searchCalls == ["Maker/Repo"])
    }
}
