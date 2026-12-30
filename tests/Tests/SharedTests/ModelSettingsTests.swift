import Foundation
import Testing
@testable import Shared

private actor SettingsGate<Value: Sendable> {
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

/// Helper test double with fine-grained control over settings and folder routes.
private actor SettingsTestHelper: ModelsHelper {
    var defaultFolder = "/Users/sam/.lmstudio/models"
    var listResponse = ModelsResponse(engines: ["llama": EngineStatus(there: true), "mlx": EngineStatus(there: true)])
    var settings = ModelSettings(
        idleMinutes: 15,
        folder: "",
        folderForNew: "/Users/sam/.lmstudio/models",
        keepReadGB: 8,
        runWith: .own
    )

    var fetchSettingsHandler: (@Sendable () async throws -> ModelSettings)?
    var changeSettingsHandler: (@Sendable (ModelSettingsChange) async throws -> ModelSettings)?
    var addPlaceHandler: (@Sendable (String) async throws -> Void)?
    var forgetPlaceHandler: (@Sendable (String) async throws -> Void)?
    private var queuedLists: [ModelsResponse] = []

    private(set) var changeCalls: [ModelSettingsChange] = []
    private(set) var addedPlaces: [String] = []
    private(set) var forgottenPlaces: [String] = []
    private(set) var listAgainCalls: [Bool] = []

    func setSettings(_ next: ModelSettings) { settings = next }
    func setList(_ response: ModelsResponse) { listResponse = response }
    func enqueueLists(_ responses: [ModelsResponse]) { queuedLists.append(contentsOf: responses) }
    func setFetchSettingsHandler(_ handler: (@Sendable () async throws -> ModelSettings)?) {
        fetchSettingsHandler = handler
    }
    func setChangeSettingsHandler(_ handler: (@Sendable (ModelSettingsChange) async throws -> ModelSettings)?) {
        changeSettingsHandler = handler
    }
    func setAddPlaceHandler(_ handler: (@Sendable (String) async throws -> Void)?) {
        addPlaceHandler = handler
    }
    func setForgetPlaceHandler(_ handler: (@Sendable (String) async throws -> Void)?) {
        forgetPlaceHandler = handler
    }

    func applyDefaultChange(_ change: ModelSettingsChange) -> ModelSettings {
        if let idle = change.idleMinutes { settings.idleMinutes = idle }
        if let folder = change.folder {
            settings.folder = folder
            settings.folderForNew = folder.isEmpty ? defaultFolder : folder
        }
        if let keep = change.keepReadGB { settings.keepReadGB = keep }
        if let length = change.defaultContextLength { settings.defaultContextLength = length }
        if let runWith = change.runWith { settings.runWith = runWith }
        return settings
    }

    func fetchModelList(again: Bool) async throws -> ModelsResponse {
        try Task.checkCancellation()
        listAgainCalls.append(again)
        if !queuedLists.isEmpty {
            let next = queuedLists.removeFirst()
            listResponse = next
            return next
        }
        return listResponse
    }

    func loadModel(modelID: String, contextLength: Int) async throws -> LoadModelResponse {
        LoadModelResponse(status: "loaded", modelID: modelID, contextLength: contextLength)
    }

    func fetchModelLoading() async throws -> LoadingModel? { nil }
    func cancelModelLoad() async throws -> Bool { true }
    func unloadModels() async throws -> UnloadModelResponse { UnloadModelResponse(status: "unloaded") }
    func trashModel(modelID: String, confirmed: Bool) async throws -> TrashAnswer { .inTrash }
    func revealModel(modelID: String) async throws {}

    func fetchModelSettings() async throws -> ModelSettings {
        try Task.checkCancellation()
        if let fetchSettingsHandler { return try await fetchSettingsHandler() }
        return settings
    }

    func changeModelSettings(_ change: ModelSettingsChange) async throws -> ModelSettings {
        try Task.checkCancellation()
        changeCalls.append(change)
        if let changeSettingsHandler { return try await changeSettingsHandler(change) }
        return applyDefaultChange(change)
    }

    func addModelPlace(path: String) async throws {
        try Task.checkCancellation()
        addedPlaces.append(path)
        if let addPlaceHandler { try await addPlaceHandler(path) }
    }

    func forgetModelPlace(path: String) async throws {
        try Task.checkCancellation()
        forgottenPlaces.append(path)
        if let forgetPlaceHandler { try await forgetPlaceHandler(path) }
    }

    func fetchSuggestedModels() async throws -> ModelOffersResponse { ModelOffersResponse() }
    func searchModels(query: String) async throws -> ModelOffersResponse { ModelOffersResponse() }
    func startDownload(repo: String, variant: String?) async throws -> ModelDownload {
        ModelDownload(id: "d1", repo: repo, displayName: repo)
    }
    func downloadHelper(modelID: String) async throws -> ModelDownload {
        ModelDownload(id: "h1", repo: "org/helper", displayName: "Helper", helperOf: modelID)
    }
    func fetchDownloads() async throws -> [ModelDownload] { [] }
    func changeDownload(id: String, action: DownloadAction) async throws -> ModelDownload {
        ModelDownload(id: id, repo: "org/model", displayName: "Model")
    }
}

struct ModelSettingsTests {

    // MARK: - Folders presentation

    @Test func placeRowsFormatNameShortPathModelCountStatesAndForgetEligibility() {
        let lmStudio = ModelPlace(
            path: "/Users/sam/.lmstudio/models",
            name: "LM Studio",
            kind: .app,
            state: .there,
            models: 3
        )
        let lmRow = ModelSettingsModel.placeRow(for: lmStudio)
        #expect(lmRow.name == "LM Studio")
        #expect(lmRow.displayPath == "~/.lmstudio/models")
        #expect(lmRow.countText == "3 models")
        #expect(lmRow.problemLine == nil)
        #expect(!lmRow.offersOpenSetting)
        #expect(!lmRow.canForget)

        let ownEmpty = ModelPlace(
            path: "/Users/sam/.hypergravity/models",
            name: "Hypergravity",
            kind: .own,
            state: .there,
            models: 0
        )
        let ownRow = ModelSettingsModel.placeRow(for: ownEmpty)
        #expect(ownRow.countText == "No models")
        #expect(!ownRow.canForget)

        let addedSingle = ModelPlace(
            path: "/Volumes/Work/LocalModels",
            name: "",
            kind: .added,
            state: .there,
            models: 1
        )
        let addedRow = ModelSettingsModel.placeRow(for: addedSingle)
        #expect(addedRow.name == "LocalModels")
        #expect(addedRow.displayPath == "/Volumes/Work/LocalModels")
        #expect(addedRow.countText == "1 model")
        #expect(addedRow.canForget)
        #expect(!addedRow.offersOpenSetting)

        // A place matching the active custom download destination cannot be forgotten.
        #expect(!ModelSettingsModel.placeRow(for: addedSingle, customDestination: "/Volumes/Work/LocalModels").canForget)
        #expect(!ModelSettingsModel.placeRow(for: addedSingle, customDestination: "/Volumes/Work/LocalModels/").canForget)
        #expect(ModelSettingsModel.placeRow(for: addedSingle, customDestination: "/Volumes/Other/Models").canForget)

        // Drive missing with known models keeps count and shows the helper's exact line.
        let missingWithModels = ModelPlace(
            path: "/Volumes/Archive/Models",
            name: "Models",
            kind: .added,
            state: .driveMissing,
            line: "Drive disconnected, Archive",
            models: 2
        )
        let missingRow = ModelSettingsModel.placeRow(for: missingWithModels)
        #expect(missingRow.countText == "2 models")
        #expect(missingRow.problemLine == "Drive disconnected, Archive")
        #expect(!missingRow.offersOpenSetting)
        #expect(missingRow.canForget)

        // Drive missing with 0 models omits "No models" and falls back when line is absent.
        let missingEmpty = ModelPlace(
            path: "/Volumes/Archive/Empty",
            name: "Empty",
            kind: .added,
            state: .driveMissing,
            line: nil,
            models: 0
        )
        let missingEmptyRow = ModelSettingsModel.placeRow(for: missingEmpty)
        #expect(missingEmptyRow.countText == nil)
        #expect(missingEmptyRow.problemLine == Copy.Models.driveMissing)

        // Blocked folder offers "Open Settings" and shows the helper's line.
        let blocked = ModelPlace(
            path: "/Users/sam/Documents/Models",
            name: "Models",
            kind: .added,
            state: .noAccess,
            line: "macOS doesn’t allow access to this folder.",
            models: 0
        )
        let blockedRow = ModelSettingsModel.placeRow(for: blocked)
        #expect(blockedRow.countText == nil)
        #expect(blockedRow.problemLine == "macOS doesn’t allow access to this folder.")
        #expect(blockedRow.offersOpenSetting)
        #expect(blockedRow.canForget)

        // Blocked folder without helper line uses fallback.
        let blockedFallback = ModelPlace(
            path: "/Users/sam/Desktop/Models",
            name: "Models",
            kind: .app,
            state: .noAccess,
            line: nil,
            models: 0
        )
        #expect(ModelSettingsModel.placeRow(for: blockedFallback).problemLine == Copy.Models.placeNoAccess)
        #expect(ModelSettingsModel.placeRow(for: blockedFallback).offersOpenSetting)

        #expect(!ModelSettingsModel.hasAddedPlaces([lmStudio, ownEmpty]))
        #expect(ModelSettingsModel.hasAddedPlaces([lmStudio, addedSingle]))
        #expect(!ModelSettingsModel.hasAddedPlaces([lmStudio, addedSingle], customDestination: "/Volumes/Work/LocalModels"))
        #expect(ModelSettingsModel.hasAddedPlaces([lmStudio, addedSingle, missingWithModels], customDestination: "/Volumes/Work/LocalModels"))
        #expect(ModelSettingsModel.hasAddedPlaces([lmStudio, addedSingle], customDestination: ""))
    }

    // MARK: - New models go to and folder panel start path

    @Test func destinationDistinguishesDefaultAndCustomFolders() {
        let automatic = ModelSettings(
            idleMinutes: 15,
            folder: "",
            folderForNew: "/Users/sam/.lmstudio/models",
            keepReadGB: 8,
            runWith: .own
        )
        let defaultDest = ModelSettingsModel.destination(for: automatic)
        #expect(defaultDest.path == "/Users/sam/.lmstudio/models")
        #expect(defaultDest.displayPath == "~/.lmstudio/models")
        #expect(!defaultDest.isCustom)

        let custom = ModelSettings(
            idleMinutes: 15,
            folder: "/Volumes/SSD/Models",
            folderForNew: "/Volumes/SSD/Models",
            keepReadGB: 8,
            runWith: .own
        )
        let customDest = ModelSettingsModel.destination(for: custom)
        #expect(customDest.path == "/Volumes/SSD/Models")
        #expect(customDest.displayPath == "/Volumes/SSD/Models")
        #expect(customDest.isCustom)
    }

    @Test func panelStartPathSkipsExternalVolumesAndUnavailablePlaces() {
        let localThere = ModelPlace(
            path: "/Users/sam/.lmstudio/models",
            name: "LM Studio",
            kind: .app,
            state: .there,
            models: 2
        )
        let silentDrive = ModelPlace(
            path: "/Volumes/Archive/Models",
            name: "Models",
            kind: .added,
            state: .driveMissing,
            line: "Drive not responding, Archive",
            models: 1
        )
        let onlineDrive = ModelPlace(
            path: "/Volumes/FastSSD/Models",
            name: "Models",
            kind: .added,
            state: .there,
            models: 1
        )
        let blockedLocal = ModelPlace(
            path: "/Users/sam/Documents/Models",
            name: "Models",
            kind: .added,
            state: .noAccess,
            models: 0
        )
        let places = [localThere, silentDrive, onlineDrive, blockedLocal]

        // External volumes never pass a starting directory to NSOpenPanel.
        #expect(ModelSettingsModel.panelStartPath(for: "/Volumes/Archive/Models", places: places) == nil)
        #expect(ModelSettingsModel.panelStartPath(for: "/Volumes/FastSSD/Models", places: places) == nil)
        #expect(ModelSettingsModel.panelStartPath(for: "/Volumes", places: places) == nil)

        // Unavailable local places and children under them return nil.
        #expect(ModelSettingsModel.panelStartPath(for: "/Users/sam/Documents/Models", places: places) == nil)
        #expect(ModelSettingsModel.panelStartPath(for: "/Users/sam/Documents/Models/Sub", places: places) == nil)

        // Known healthy local place opens directly; unlisted local path opens its parent.
        #expect(ModelSettingsModel.panelStartPath(for: "/Users/sam/.lmstudio/models", places: places) == "/Users/sam/.lmstudio/models")
        #expect(ModelSettingsModel.panelStartPath(for: "/Users/sam/.hypergravity/models", places: places) == "/Users/sam/.hypergravity")
        #expect(ModelSettingsModel.panelStartPath(for: "   ", places: places) == nil)
    }

    // MARK: - Unload after and room on disk

    @Test func idleChoicesAndLabelsMatchTheFiveStopsAndCustomValues() {
        #expect(ModelSettingsModel.idleChoices == [5, 15, 30, 60, 0])
        #expect(ModelSettingsModel.idleChoices.map(ModelSettingsModel.idleLabel(for:)) == [
            "5 min",
            "15 min",
            "30 min",
            "60 min",
            "Never",
        ])
        for held in ModelSettingsModel.idleChoices + [-5] {
            #expect(ModelSettingsModel.idleChoices(holding: held) == ModelSettingsModel.idleChoices)
        }
        #expect(ModelSettingsModel.idleChoices(holding: 10) == [5, 10, 15, 30, 60, 0])
        #expect(ModelSettingsModel.idleChoices(holding: 90) == [5, 15, 30, 60, 90, 0])
    }

    @Test func keepReadLabelsAndParsingHandleValidOutOfRangeAndInvalidInput() {
        #expect(ModelSettingsModel.keepReadChoices == [0, 4, 8, 16, 32])
        #expect(ModelSettingsModel.keepReadChoices.map(ModelSettingsModel.keepReadLabel(for:)) == [
            "Off",
            "4 GB",
            "8 GB",
            "16 GB",
            "32 GB",
        ])

        #expect(ModelSettingsModel.parseKeepReadGB("8") == 8)
        #expect(ModelSettingsModel.parseKeepReadGB(" 16 GB ") == 16)
        #expect(ModelSettingsModel.parseKeepReadGB("24gb") == 24)
        #expect(ModelSettingsModel.parseKeepReadGB("0") == 0)
        #expect(ModelSettingsModel.parseKeepReadGB("Off") == 0)
        #expect(ModelSettingsModel.parseKeepReadGB("none") == 0)
        #expect(ModelSettingsModel.parseKeepReadGB("500") == 500)
        #expect(ModelSettingsModel.parseKeepReadGB("600") == 500)
        #expect(ModelSettingsModel.parseKeepReadGB("99999999999999999999999999") == 500)

        #expect(ModelSettingsModel.parseKeepReadGB("") == nil)
        #expect(ModelSettingsModel.parseKeepReadGB("   ") == nil)
        #expect(ModelSettingsModel.parseKeepReadGB("-5") == nil)
        #expect(ModelSettingsModel.parseKeepReadGB("8.5") == nil)
        #expect(ModelSettingsModel.parseKeepReadGB("abc") == nil)
        #expect(ModelSettingsModel.parseKeepReadGB("GB") == nil)
    }

    @Test func keepReadFieldRefusalRevertsWithoutResubmittingAndPresetsCancelBlurCommit() {
        var field = ModelSettingsModel.KeepReadFieldState()
        field.sync(confirmed: 8)
        #expect(field.text == "8")

        // Case 1: Return submit that is refused reverts to 8 and blur never re-submits 24.
        #expect(field.focusChanged(isFocused: true, current: 8) == nil)
        field.text = "24"
        #expect(field.submit(current: 8) == 24)
        #expect(!field.isFocused)
        #expect(!field.hasPendingEdit)
        #expect(field.text == "24")

        // Helper refuses and reverts confirmed value back to 8.
        field.syncAfterSave(confirmed: 8)
        #expect(field.text == "8")

        // Subsequent blur (Dismiss, switching tabs, or closing Settings) does not re-send.
        #expect(field.focusChanged(isFocused: false, current: 8) == nil)
        #expect(field.text == "8")

        // Case 2: Tapping a preset while focused cancels blur commit so only one save runs.
        #expect(field.focusChanged(isFocused: true, current: 8) == nil)
        field.text = "24"
        field.selectPreset(16)
        #expect(field.text == "16")
        #expect(!field.isFocused)
        #expect(!field.hasPendingEdit)
        // Blur arrives with old current == 8 before the async preset save updates settings.
        #expect(field.focusChanged(isFocused: false, current: 8) == nil)
        #expect(field.text == "16")

        // If the preset save is refused, syncAfterSave restores 8.
        field.syncAfterSave(confirmed: 8)
        #expect(field.text == "8")

        // Case 3: Invalid edit restores current on blur; active typing survives earlier save sync.
        #expect(field.focusChanged(isFocused: true, current: 8) == nil)
        field.text = "abc"
        #expect(field.focusChanged(isFocused: false, current: 8) == nil)
        #expect(field.text == "8")

        #expect(field.focusChanged(isFocused: true, current: 8) == nil)
        field.text = "32"
        field.syncAfterSave(confirmed: 8)
        #expect(field.text == "32")
        #expect(field.focusChanged(isFocused: false, current: 8) == 32)
    }

    // MARK: - Runner choice and LM Studio address

    @Test func runnersAndLMStudioAddressVisibilityFollowInstallationAndSelection() {
        // Without LM Studio installed and Perigee active: only Perigee, no LM Studio address.
        let ownOnly = ModelSettingsModel.runners(current: .own, isLMStudioInstalled: false)
        #expect(ownOnly.map(\.runWith) == [.own])
        #expect(ownOnly[0].title == "Perigee")
        #expect(ownOnly[0].isSelected)
        #expect(!ModelSettingsModel.showsLMStudioAddress(runWith: .own, isLMStudioInstalled: false))

        // LM Studio installed while Perigee is active: both choices, LM Studio address shown.
        let withInstalled = ModelSettingsModel.runners(current: .own, isLMStudioInstalled: true)
        #expect(withInstalled.map(\.runWith) == [.own, .lmstudio])
        #expect(withInstalled.map(\.title) == ["Perigee", "LM Studio"])
        #expect(withInstalled[0].isSelected && !withInstalled[1].isSelected)
        #expect(ModelSettingsModel.showsLMStudioAddress(runWith: .own, isLMStudioInstalled: true))

        // LM Studio chosen even when not installed locally: both shown so person can switch back, address shown.
        let chosenNotInstalled = ModelSettingsModel.runners(current: .lmstudio, isLMStudioInstalled: false)
        #expect(chosenNotInstalled.map(\.runWith) == [.own, .lmstudio])
        #expect(!chosenNotInstalled[0].isSelected && chosenNotInstalled[1].isSelected)
        #expect(ModelSettingsModel.showsLMStudioAddress(runWith: .lmstudio, isLMStudioInstalled: false))

        // LM Studio installed and chosen.
        let chosenInstalled = ModelSettingsModel.runners(current: .lmstudio, isLMStudioInstalled: true)
        #expect(chosenInstalled.map(\.runWith) == [.own, .lmstudio])
        #expect(!chosenInstalled[0].isSelected && chosenInstalled[1].isSelected)
        #expect(ModelSettingsModel.showsLMStudioAddress(runWith: .lmstudio, isLMStudioInstalled: true))

        // Older helper without local models always shows LM Studio address.
        #expect(ModelSettingsModel.showsLMStudioAddress(runWith: nil, isLMStudioInstalled: false, supportsLocalModels: false))
    }

    @Test func lmStudioAddressFieldSerializesCorrectionsPreservesTypingAndDiscardsWhenSwitchingToPerigee() {
        var field = ModelSettingsModel.LMStudioAddressFieldState()
        field.sync(saved: "http://127.0.0.1:1234")
        #expect(field.text == "http://127.0.0.1:1234")
        #expect(!field.canSave)

        // Start saving a mistyped remote URL.
        #expect(field.focusChanged(isFocused: true) == nil)
        field.text = "http://10.0.0.99:1234"
        #expect(field.canSave)
        #expect(field.submit() == "http://10.0.0.99:1234")
        #expect(field.inFlight == "http://10.0.0.99:1234")
        #expect(!field.canSave)

        // While first save is in flight, active typing is never overwritten when it finishes.
        #expect(field.focusChanged(isFocused: true) == nil)
        field.text = "http://10.0.0.9:1234"
        #expect(field.canSave)
        #expect(field.finishSave(sent: "http://10.0.0.99:1234", saved: "http://10.0.0.99:1234", error: nil) == nil)
        #expect(field.text == "http://10.0.0.9:1234")
        #expect(field.inFlight == nil)

        // Submitting a corrected URL while another save is in flight queues it instead of dropping it.
        #expect(field.submit() == "http://10.0.0.9:1234")
        #expect(field.inFlight == "http://10.0.0.9:1234")
        #expect(field.focusChanged(isFocused: true) == nil)
        field.text = "http://10.0.0.10:1234"
        #expect(field.canSave)
        #expect(field.submit() == nil)
        #expect(field.queued == "http://10.0.0.10:1234")
        #expect(!field.canSave)

        // When the first save finishes, finishSave yields the queued URL to send next.
        let next = field.finishSave(sent: "http://10.0.0.9:1234", saved: "http://10.0.0.9:1234", error: nil)
        #expect(next == "http://10.0.0.10:1234")
        #expect(field.inFlight == "http://10.0.0.10:1234")
        #expect(field.queued == nil)
        #expect(field.text == "http://10.0.0.10:1234")

        // When the queued save finishes with a normalized URL from the helper, unfocused text updates.
        #expect(field.finishSave(sent: "http://10.0.0.10:1234", saved: "http://10.0.0.10:1234", error: nil) == nil)
        #expect(field.inFlight == nil)
        #expect(field.saved == "http://10.0.0.10:1234")
        #expect(field.problem == nil)

        // Refused save reverts unfocused text back to saved and keeps the helper's error line.
        #expect(field.focusChanged(isFocused: true) == nil)
        field.text = "ftp://bad"
        #expect(field.submit() == "ftp://bad")
        #expect(field.finishSave(sent: "ftp://bad", saved: "http://10.0.0.10:1234", error: "Address must start with http:// or https://.") == nil)
        #expect(field.text == "http://10.0.0.10:1234")
        #expect(field.problem == "Address must start with http:// or https://.")

        // Switching to Perigee discards an uncommitted edit so onDisappear never saves it.
        #expect(field.focusChanged(isFocused: true) == nil)
        field.text = "http://half-typed"
        field.discardEdit()
        #expect(!field.isFocused)
        #expect(!field.hasPendingEdit)
        #expect(field.text == "http://10.0.0.10:1234")
        #expect(field.problem == nil)
        #expect(field.focusChanged(isFocused: false) == nil)

        // Re-submitting the in-flight URL cancels a queued replacement, and blank input restores target.
        #expect(field.focusChanged(isFocused: true) == nil)
        field.text = "http://10.0.0.11:1234"
        #expect(field.submit() == "http://10.0.0.11:1234")
        #expect(field.focusChanged(isFocused: true) == nil)
        field.text = "http://10.0.0.12:1234"
        #expect(field.submit() == nil)
        #expect(field.queued == "http://10.0.0.12:1234")
        #expect(field.focusChanged(isFocused: true) == nil)
        field.text = "   "
        #expect(field.focusChanged(isFocused: false) == nil)
        #expect(field.text == "http://10.0.0.12:1234")
        #expect(field.focusChanged(isFocused: true) == nil)
        field.text = "http://10.0.0.11:1234"
        #expect(field.submit() == nil)
        #expect(field.queued == nil)
    }

    // MARK: - Immediate save, optimistic update, serialization, and rollback on refusal

    @Test @MainActor func changesShowImmediatelySaveAndRevertWithHelperLineWhenRefused() async throws {
        let helper = SettingsTestHelper()
        let work = ModelsWork(helper)
        await work.loadSettings()
        #expect(work.settings?.idleMinutes == 15)
        #expect(work.settings?.keepReadGB == 8)
        #expect(work.settings?.folder == "")
        #expect(work.settings?.folderForNew == "/Users/sam/.lmstudio/models")
        #expect(work.settings?.runWith == .own)

        // Optimistic update while PATCH is in flight, then reverts with refusal line on error.
        let refuseGate = SettingsGate<ModelSettings>()
        await helper.setChangeSettingsHandler { _ in
            try await refuseGate.wait()
        }

        let idleTask = Task { await work.changeSettings(ModelSettingsChange(idleMinutes: 60)) }
        await waitFor { await refuseGate.isWaiting }
        #expect(work.settings?.idleMinutes == 60)

        await refuseGate.resume(throwing: APIError.serverError(statusCode: 403, message: "This can only be done on your Mac."))
        await idleTask.value
        #expect(work.settings?.idleMinutes == 15)
        #expect(work.settingsProblem(for: .idleMinutes) == "This can only be done on your Mac.")
        #expect(work.problem == "This can only be done on your Mac.")
        #expect(work.generalSettingsProblem == nil)

        // A folder change that is refused reverts both folder and folderForNew with its line.
        await helper.setChangeSettingsHandler { _ in
            throw APIError.serverError(statusCode: 409, message: "Drive not responding, Archive")
        }
        await work.changeSettings(ModelSettingsChange(folder: "/Volumes/Archive/Models"))
        #expect(work.settings?.folder == "")
        #expect(work.settings?.folderForNew == "/Users/sam/.lmstudio/models")
        #expect(work.settingsProblem(for: .folderForNew) == "Drive not responding, Archive")

        // A subsequent valid folder change clears only that section's error, saves, and can reset to default.
        await helper.setChangeSettingsHandler(nil)
        await work.changeSettings(ModelSettingsChange(folder: "/Volumes/SSD/Models"))
        #expect(work.settings?.folder == "/Volumes/SSD/Models")
        #expect(work.settings?.folderForNew == "/Volumes/SSD/Models")
        #expect(work.settingsProblem(for: .folderForNew) == nil)
        // Earlier unrelated section problem stays visible until addressed or dismissed.
        #expect(work.settingsProblem(for: .idleMinutes) == "This can only be done on your Mac.")

        // Resetting back to default sends empty folder and restores helper's chosen folder.
        await work.changeSettings(ModelSettingsChange(folder: ""))
        #expect(work.settings?.folder == "")
        #expect(work.settings?.folderForNew == "/Users/sam/.lmstudio/models")
        #expect(!ModelSettingsModel.destination(for: try #require(work.settings)).isCustom)

        // Refused keepReadGB and runWith changes also revert with their section errors.
        await helper.setChangeSettingsHandler { _ in
            throw APIError.serverError(statusCode: 400, message: "Disk limit rejected.")
        }
        await work.changeSettings(ModelSettingsChange(keepReadGB: 32))
        #expect(work.settings?.keepReadGB == 8)
        #expect(work.settingsProblem(for: .keepReadGB) == "Disk limit rejected.")

        await helper.setChangeSettingsHandler { _ in
            throw APIError.serverError(statusCode: 409, message: "LM Studio isn’t available.")
        }
        await work.changeSettings(ModelSettingsChange(runWith: .lmstudio))
        #expect(work.settings?.runWith == .own)
        #expect(work.settingsProblem(for: .runWith) == "LM Studio isn’t available.")

        // Dismissing a section problem clears it and matching top-level problem.
        work.dismissSettingsProblem(for: .runWith)
        #expect(work.settingsProblem(for: .runWith) == nil)
        #expect(work.problem == nil)
    }

    @Test @MainActor func folderChangeRescansImmediatelyWhileRunnerChangeUsesCachedList() async {
        let helper = SettingsTestHelper()
        let work = ModelsWork(helper)
        await work.loadSettings()

        await work.changeSettings(ModelSettingsChange(idleMinutes: 30))
        #expect(await helper.listAgainCalls.isEmpty)

        await work.changeSettings(ModelSettingsChange(folder: "/Volumes/SSD/Models"))
        #expect(await helper.listAgainCalls == [true])

        await work.changeSettings(ModelSettingsChange(folder: ""))
        #expect(await helper.listAgainCalls == [true, true])

        await work.changeSettings(ModelSettingsChange(runWith: .lmstudio))
        #expect(await helper.listAgainCalls == [true, true, false])
    }

    @Test @MainActor func rapidChangesSerializeInOrderWithoutDroppingOrFlickering() async throws {
        let helper = SettingsTestHelper()
        let work = ModelsWork(helper)
        await work.loadSettings()

        let firstGate = SettingsGate<ModelSettings>()
        let secondGate = SettingsGate<ModelSettings>()
        await helper.setChangeSettingsHandler { change in
            if change.idleMinutes == 30 {
                return try await firstGate.wait()
            }
            if change.idleMinutes == 60 {
                return try await secondGate.wait()
            }
            return await helper.applyDefaultChange(change)
        }

        // First change is in flight when second change arrives for the same field.
        let first = Task { await work.changeSettings(ModelSettingsChange(idleMinutes: 30)) }
        await waitFor { await firstGate.isWaiting }
        #expect(work.settings?.idleMinutes == 30)

        let second = Task { await work.changeSettings(ModelSettingsChange(idleMinutes: 60)) }
        await waitFor { work.settings?.idleMinutes == 60 }
        #expect(work.settings?.idleMinutes == 60)

        // The second PATCH must wait until the first finishes before calling the helper.
        try? await Task.sleep(for: .milliseconds(20))
        #expect(!(await secondGate.isWaiting))
        #expect(await helper.changeCalls == [ModelSettingsChange(idleMinutes: 30)])

        // Completing the first change must not flicker the displayed value back to 30.
        let afterFirst = await helper.applyDefaultChange(ModelSettingsChange(idleMinutes: 30))
        await firstGate.resume(returning: afterFirst)
        await first.value
        #expect(work.settings?.idleMinutes == 60)

        await waitFor { await secondGate.isWaiting }
        let afterSecond = await helper.applyDefaultChange(ModelSettingsChange(idleMinutes: 60))
        await secondGate.resume(returning: afterSecond)
        await second.value
        #expect(work.settings?.idleMinutes == 60)

        // If a first change fails while a second different change is queued, first reverts and second runs after.
        let failGate = SettingsGate<ModelSettings>()
        await helper.setChangeSettingsHandler { change in
            if change.idleMinutes == 5 {
                return try await failGate.wait()
            }
            return await helper.applyDefaultChange(change)
        }
        let failing = Task { await work.changeSettings(ModelSettingsChange(idleMinutes: 5)) }
        await waitFor { await failGate.isWaiting }
        let succeeding = Task { await work.changeSettings(ModelSettingsChange(keepReadGB: 16)) }
        await waitFor { work.settings?.keepReadGB == 16 }

        try? await Task.sleep(for: .milliseconds(20))
        #expect(await helper.changeCalls == [
            ModelSettingsChange(idleMinutes: 30),
            ModelSettingsChange(idleMinutes: 60),
            ModelSettingsChange(idleMinutes: 5),
        ])

        await failGate.resume(throwing: APIError.serverError(statusCode: 500, message: "Couldn’t save idle time."))
        await failing.value
        await succeeding.value

        #expect(work.settings?.idleMinutes == 60)
        #expect(work.settings?.keepReadGB == 16)
        #expect(work.settingsProblem(for: .idleMinutes) == "Couldn’t save idle time.")
        #expect(work.settingsProblem(for: .keepReadGB) == nil)
        #expect(await helper.changeCalls == [
            ModelSettingsChange(idleMinutes: 30),
            ModelSettingsChange(idleMinutes: 60),
            ModelSettingsChange(idleMinutes: 5),
            ModelSettingsChange(keepReadGB: 16),
        ])
    }

    @Test @MainActor func queuedChangeForSameSectionClearsSupersededFailure() async {
        let helper = SettingsTestHelper()
        let work = ModelsWork(helper)
        await work.loadSettings()

        let firstGate = SettingsGate<ModelSettings>()
        await helper.setChangeSettingsHandler { change in
            if change.idleMinutes == 5 {
                return try await firstGate.wait()
            }
            return await helper.applyDefaultChange(change)
        }

        let failing = Task { await work.changeSettings(ModelSettingsChange(idleMinutes: 5)) }
        await waitFor { await firstGate.isWaiting }
        let succeeding = Task { await work.changeSettings(ModelSettingsChange(idleMinutes: 30)) }
        await waitFor { work.settings?.idleMinutes == 30 }

        await firstGate.resume(throwing: APIError.serverError(statusCode: 500, message: "Couldn’t save idle time."))
        await failing.value
        await succeeding.value

        #expect(work.settings?.idleMinutes == 30)
        #expect(work.settingsProblem(for: .idleMinutes) == nil)
        #expect(work.problem == nil)
        #expect(work.generalSettingsProblem == nil)
        #expect(await helper.changeCalls == [
            ModelSettingsChange(idleMinutes: 5),
            ModelSettingsChange(idleMinutes: 30),
        ])

        // If the queued change also fails, its refusal line is shown and the setting reverts to 30.
        let failBothGate = SettingsGate<ModelSettings>()
        await helper.setChangeSettingsHandler { change in
            if change.idleMinutes == 60 {
                return try await failBothGate.wait()
            }
            throw APIError.serverError(statusCode: 500, message: "Second failure.")
        }
        let failFirst = Task { await work.changeSettings(ModelSettingsChange(idleMinutes: 60)) }
        await waitFor { await failBothGate.isWaiting }
        let failSecond = Task { await work.changeSettings(ModelSettingsChange(idleMinutes: 0)) }
        await waitFor { work.settings?.idleMinutes == 0 }

        await failBothGate.resume(throwing: APIError.serverError(statusCode: 500, message: "First failure."))
        await failFirst.value
        await failSecond.value

        #expect(work.settings?.idleMinutes == 30)
        #expect(work.settingsProblem(for: .idleMinutes) == "Second failure.")
    }

    @Test @MainActor func loadSettingsDoesNotClobberInFlightOptimisticChange() async throws {
        let helper = SettingsTestHelper()
        let work = ModelsWork(helper)
        await work.loadSettings()

        let saveGate = SettingsGate<ModelSettings>()
        await helper.setChangeSettingsHandler { _ in
            try await saveGate.wait()
        }

        let saveTask = Task { await work.changeSettings(ModelSettingsChange(keepReadGB: 32)) }
        await waitFor { await saveGate.isWaiting }
        #expect(work.settings?.keepReadGB == 32)

        // Concurrent GET returns the old 8 GB while PATCH is still running.
        await work.loadSettings()
        #expect(work.settings?.keepReadGB == 32)

        let saved = await helper.applyDefaultChange(ModelSettingsChange(keepReadGB: 32))
        await saveGate.resume(returning: saved)
        await saveTask.value
        #expect(work.settings?.keepReadGB == 32)
    }

    @Test @MainActor func staleSettingsLoadDoesNotOverwriteNewerSaveAndOverlappingLoadsKeepLoadingState() async {
        let helper = SettingsTestHelper()
        let work = ModelsWork(helper)
        await work.loadSettings()
        #expect(work.settings?.keepReadGB == 8)

        // 1. A GET started before a PATCH must not overwrite the saved value when it finishes late.
        let staleGetGate = SettingsGate<ModelSettings>()
        await helper.setFetchSettingsHandler {
            try await staleGetGate.wait()
        }
        let staleLoad = Task { await work.loadSettings() }
        await waitFor { await staleGetGate.isWaiting }

        await work.changeSettings(ModelSettingsChange(keepReadGB: 32))
        #expect(work.settings?.keepReadGB == 32)

        await staleGetGate.resume(returning: ModelSettings(
            idleMinutes: 15,
            folder: "",
            folderForNew: "/Users/sam/.lmstudio/models",
            keepReadGB: 8,
            runWith: .own
        ))
        await staleLoad.value
        #expect(work.settings?.keepReadGB == 32)
        #expect(!work.isLoadingSettings)

        // 2. A GET started while a PATCH is in flight must not overwrite once the PATCH finishes first.
        let patchGate = SettingsGate<ModelSettings>()
        let midGetGate = SettingsGate<ModelSettings>()
        await helper.setChangeSettingsHandler { _ in
            try await patchGate.wait()
        }
        await helper.setFetchSettingsHandler {
            try await midGetGate.wait()
        }
        let patchTask = Task { await work.changeSettings(ModelSettingsChange(keepReadGB: 16)) }
        await waitFor { await patchGate.isWaiting }

        let midLoad = Task { await work.loadSettings() }
        await waitFor { await midGetGate.isWaiting }

        let saved16 = await helper.applyDefaultChange(ModelSettingsChange(keepReadGB: 16))
        await patchGate.resume(returning: saved16)
        await patchTask.value
        #expect(work.settings?.keepReadGB == 16)

        await midGetGate.resume(returning: ModelSettings(
            idleMinutes: 15,
            folder: "",
            folderForNew: "/Users/sam/.lmstudio/models",
            keepReadGB: 32,
            runWith: .own
        ))
        await midLoad.value
        #expect(work.settings?.keepReadGB == 16)
        #expect(!work.isLoadingSettings)

        // 3. Overlapping loads: earlier load finishing first keeps isLoadingSettings true and is ignored.
        let load1Gate = SettingsGate<ModelSettings>()
        let load2Gate = SettingsGate<ModelSettings>()
        await helper.setFetchSettingsHandler {
            try await load1Gate.wait()
        }
        let load1 = Task { await work.loadSettings() }
        await waitFor { await load1Gate.isWaiting }

        await helper.setFetchSettingsHandler {
            try await load2Gate.wait()
        }
        let load2 = Task { await work.loadSettings() }
        await waitFor { await load2Gate.isWaiting }
        #expect(work.isLoadingSettings)

        await load1Gate.resume(returning: ModelSettings(
            idleMinutes: 5,
            folder: "",
            folderForNew: "/Users/sam/.lmstudio/models",
            keepReadGB: 16,
            runWith: .own
        ))
        await load1.value
        #expect(work.isLoadingSettings)
        #expect(work.settings?.idleMinutes == 15)

        await load2Gate.resume(returning: ModelSettings(
            idleMinutes: 60,
            folder: "",
            folderForNew: "/Users/sam/.lmstudio/models",
            keepReadGB: 16,
            runWith: .own
        ))
        await load2.value
        #expect(!work.isLoadingSettings)
        #expect(work.settings?.idleMinutes == 60)

        // 4. Overlapping loads: newer load finishing first clears isLoadingSettings and older late reply is ignored.
        let slowGate = SettingsGate<ModelSettings>()
        let fastGate = SettingsGate<ModelSettings>()
        await helper.setFetchSettingsHandler {
            try await slowGate.wait()
        }
        let slowLoad = Task { await work.loadSettings() }
        await waitFor { await slowGate.isWaiting }

        await helper.setFetchSettingsHandler {
            try await fastGate.wait()
        }
        let fastLoad = Task { await work.loadSettings() }
        await waitFor { await fastGate.isWaiting }

        await fastGate.resume(returning: ModelSettings(
            idleMinutes: 30,
            folder: "",
            folderForNew: "/Users/sam/.lmstudio/models",
            keepReadGB: 16,
            runWith: .own
        ))
        await fastLoad.value
        #expect(!work.isLoadingSettings)
        #expect(work.settings?.idleMinutes == 30)

        await slowGate.resume(returning: ModelSettings(
            idleMinutes: 5,
            folder: "",
            folderForNew: "/Users/sam/.lmstudio/models",
            keepReadGB: 16,
            runWith: .own
        ))
        await slowLoad.value
        #expect(!work.isLoadingSettings)
        #expect(work.settings?.idleMinutes == 30)
    }

    @Test @MainActor func concurrentRefreshDoesNotClearSettingsLoadError() async {
        let helper = SettingsTestHelper()
        let work = ModelsWork(helper)
        await work.refresh()
        #expect(work.hasLoaded)
        #expect(work.supportsLocalModels)

        await helper.setFetchSettingsHandler {
            throw APIError.serverError(statusCode: 500, message: "Couldn’t read settings.")
        }
        await work.loadSettings()
        #expect(!work.isLoadingSettings)
        #expect(work.settings == nil)
        #expect(work.settingsLoadProblem == "Couldn’t read settings.")
        #expect(work.generalSettingsProblem == "Couldn’t read settings.")

        // A succeeding refresh clears work.problem but must keep the settings-load error visible.
        await work.refresh()
        #expect(work.problem == nil)
        #expect(work.settingsLoadProblem == "Couldn’t read settings.")
        #expect(work.generalSettingsProblem == "Couldn’t read settings.")

        // Dismissing clears both, and retrying successfully clears the error and loads settings.
        work.dismissProblem()
        #expect(work.settingsLoadProblem == nil)
        #expect(work.generalSettingsProblem == nil)

        await work.loadSettings()
        #expect(work.generalSettingsProblem == "Couldn’t read settings.")

        await helper.setFetchSettingsHandler(nil)
        await work.loadSettings()
        #expect(work.settingsLoadProblem == nil)
        #expect(work.generalSettingsProblem == nil)
        #expect(work.settings?.idleMinutes == 15)
    }

    // MARK: - Folders add, forget, busy state, and refusal

    @Test @MainActor func addingAndForgettingPlacesReportErrorsAndKeepBusyThroughScan() async throws {
        let helper = SettingsTestHelper()
        let engines = ["llama": EngineStatus(there: true), "mlx": EngineStatus(there: true)]
        let added = ModelPlace(path: "/Volumes/Extra/Models", name: "Models", kind: .added, state: .there, models: 2)
        await helper.setList(ModelsResponse(models: [], places: [added], engines: engines, looking: false))

        let work = ModelsWork(helper, lookInterval: .milliseconds(10))
        await work.refresh()
        #expect(work.places == [added])

        // Adding a non-existent folder shows the helper's refusal in the folders section.
        await helper.setAddPlaceHandler { _ in
            throw APIError.serverError(statusCode: 400, message: "Folder not found.")
        }
        await work.addPlace("/missing/folder")
        #expect(work.settingsProblem(for: .folders) == "Folder not found.")
        #expect(work.problem == "Folder not found.")
        #expect(work.generalSettingsProblem == nil)
        #expect(work.places == [added])
        #expect(await helper.addedPlaces == ["/missing/folder"])

        // Refusing forget keeps the folder in places and shows its line.
        await helper.setForgetPlaceHandler { _ in
            throw APIError.serverError(statusCode: 404, message: "This folder wasn’t added in Hypergravity.")
        }
        await work.forgetPlace(added.path)
        #expect(work.settingsProblem(for: .folders) == "This folder wasn’t added in Hypergravity.")
        #expect(!work.isPlaceBusy(added.path))
        #expect(work.places == [added])

        // Succeeding forget keeps the folder marked busy while the helper scans until it leaves places.
        await helper.setForgetPlaceHandler(nil)
        await helper.enqueueLists([
            ModelsResponse(models: [], places: [added], engines: engines, looking: true),
            ModelsResponse(models: [], places: [], engines: engines, looking: false),
        ])
        await work.forgetPlace(added.path)
        #expect(work.settingsProblem(for: .folders) == nil)
        #expect(work.isPlaceBusy(added.path))
        #expect(await helper.forgottenPlaces == [added.path, added.path])

        await waitFor { !work.isLooking && work.places.isEmpty }
        #expect(work.places.isEmpty)
        #expect(!work.isPlaceBusy(added.path))
    }

    @Test @MainActor func olderHelperSetsSettingsUnsupportedWithoutShowingAnError() async {
        let helper = SettingsTestHelper()
        await helper.setList(ModelsResponse(models: [], places: [], engines: [:], looking: false))
        await helper.setFetchSettingsHandler {
            throw APIError.serverError(statusCode: 404, message: "Not Found")
        }

        let work = ModelsWork(helper)
        await work.refresh()
        await work.loadSettings()

        #expect(!work.supportsLocalModels)
        #expect(work.settingsUnsupported)
        #expect(work.settings == nil)
        #expect(work.problem == nil)
        #expect(work.generalSettingsProblem == nil)
    }

    // MARK: - Voice rules and Perigee exclusivity

    @Test func modelSettingsCopyFollowsVoiceRulesAndKeepsPerigeeInOnePlace() {
        let samples = [
            Copy.Models.settingsName,
            Copy.Models.loadingSettings,
            Copy.Models.foldersHeading,
            Copy.Models.folderModelCount(0),
            Copy.Models.folderModelCount(1),
            Copy.Models.folderModelCount(1_200),
            Copy.Models.placeNoAccess,
            Copy.Models.noFolders,
            Copy.Models.addFolder,
            Copy.Models.addFolderPrompt,
            Copy.Models.addFolderMessage,
            Copy.Models.forgetFolder,
            Copy.Models.forgetFolderNote,
            Copy.Models.newModelsGoTo,
            Copy.Models.changeFolder,
            Copy.Models.chooseFolderPrompt,
            Copy.Models.chooseFolderMessage,
            Copy.Models.useDefaultFolder,
            Copy.Models.unloadAfter,
            Copy.Models.unloadAfterNote,
            Copy.Models.idleMinutes(5),
            Copy.Models.idleNever,
            Copy.Models.keepReadHeading,
            Copy.Models.keepReadNote,
            Copy.Models.keepReadFieldLabel,
            Copy.Models.gigabytesUnit,
            Copy.Models.keepReadOff,
            Copy.Models.keepReadAmount(8),
            Copy.Models.runWithHeading,
            Copy.Models.runnerPerigee,
            Copy.Models.runnerPerigeeNote,
            Copy.Models.runnerLMStudio,
            Copy.Models.runnerLMStudioNote,
            Copy.Models.lmStudioAddress,
            Copy.Models.lmStudioAddressNote,
            Copy.Models.useHelperModel,
            Copy.Models.useHelperModels,
            Copy.Models.useHelperModelsNote,
            Copy.Models.save,
        ]

        for text in samples {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("--"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.localizedCaseInsensitiveContains("please"))
            #expect(!text.localizedCaseInsensitiveContains("successfully"))
            #expect(!text.localizedCaseInsensitiveContains("token"))
            #expect(!text.localizedCaseInsensitiveContains("context"))
            #expect(!text.localizedCaseInsensitiveContains("quantization"))
            #expect(!text.localizedCaseInsensitiveContains("engine"))
            #expect(!text.localizedCaseInsensitiveContains("llm"))
        }

        // One-sentence explanations each end with a single period.
        for oneSentence in [
            Copy.Models.unloadAfterNote,
            Copy.Models.keepReadNote,
            Copy.Models.runnerPerigeeNote,
            Copy.Models.runnerLMStudioNote,
        ] {
            #expect(oneSentence.hasSuffix("."))
            #expect(oneSentence.filter { $0 == "." }.count == 1)
        }

        // Perigee appears only as the runner option name in model settings.
        let perigeeOccurrences = samples.filter { $0.localizedCaseInsensitiveContains("perigee") }
        #expect(perigeeOccurrences == ["Perigee"])
    }

    @Test func contextSettingDistinguishesOlderHelpersFromAutomatic() throws {
        let decoder = JSONDecoder()
        let older = try decoder.decode(ModelSettings.self, from: Data("{}".utf8))
        #expect(older.defaultContextLength == nil)
        for length in [0, 8192, 262144, 1048576] {
            let patch = try JSONEncoder().encode(ModelSettingsChange(defaultContextLength: length))
            #expect(try decoder.decode([String: Int].self, from: patch) == ["default_context_length": length])
            #expect(try decoder.decode(ModelSettings.self, from: patch).defaultContextLength == length)
        }
    }

    @Test @MainActor func defaultContextCanResetAndRollsBackOnFailure() async {
        let helper = SettingsTestHelper()
        let work = ModelsWork(helper)
        await work.loadSettings()
        await work.changeSettings(ModelSettingsChange(defaultContextLength: 524288))
        #expect(work.settings?.defaultContextLength == 524288)
        let saveGate = SettingsGate<ModelSettings>()
        await helper.setChangeSettingsHandler { _ in try await saveGate.wait() }
        let reset = Task { await work.changeSettings(ModelSettingsChange(defaultContextLength: 0)) }
        await waitFor { await saveGate.isWaiting }
        #expect(work.settings?.defaultContextLength == 0)
        await saveGate.resume(throwing: APIError.serverError(statusCode: 500, message: "Unable to save."))
        await reset.value
        #expect(work.settings?.defaultContextLength == 524288)
        #expect(work.settingsProblem(for: .defaultContextLength) == "Unable to save.")
        #expect(work.settingsProblem(for: .idleMinutes) == nil)
        await helper.setChangeSettingsHandler(nil)
        await work.changeSettings(ModelSettingsChange(defaultContextLength: 0))
        #expect(work.settings?.defaultContextLength == 0)
        #expect(work.settingsProblem(for: .defaultContextLength) == nil)
    }

    @Test func useHelperModelsDefaultsOffAndRoundTrips() throws {
        let older = try JSONDecoder().decode(ModelSettings.self, from: Data("{\"idle_minutes\":15}".utf8))
        #expect(older.useHelperModels == false)

        let optedIn = try JSONDecoder().decode(
            ModelSettings.self,
            from: Data("{\"idle_minutes\":15,\"use_helper_models\":true}".utf8)
        )
        #expect(optedIn.useHelperModels == true)

        let encoded = try JSONEncoder().encode(ModelSettingsChange(useHelperModels: true))
        let object = try #require(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
        #expect(object["use_helper_models"] as? Bool == true)
        #expect(object.count == 1)
    }
}
