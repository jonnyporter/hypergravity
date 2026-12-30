import Foundation

/// What a model needs in memory with a full conversation of this length.
struct ContextMemory: Codable, Equatable, Sendable {
    let tokens: Int
    let bytes: Int64
}

enum ModelState: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
    case loaded
    case loading
    case ready
    case tooLarge = "too_large"
    case downloading
    case incomplete
    case driveMissing = "drive_missing"
    case noAccess = "no_access"
    case unsupported
}

enum ModelFit: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
    case yes
    case tight
    case no
}

/// What guesses the next words for a model, so that it writes faster.
struct ModelHelper: Codable, Equatable, Sendable {
    enum State: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case there
        case builtIn = "built_in"
        case missing
        case downloading
    }

    let state: State
    let used: Bool
    let sizeBytes: Int64
    let line: String
    let downloadID: String?

    enum CodingKeys: String, CodingKey {
        case state, used, line
        case sizeBytes = "size_bytes"
        case downloadID = "download_id"
    }

    init(
        state: State,
        used: Bool = false,
        sizeBytes: Int64 = 0,
        line: String = "",
        downloadID: String? = nil
    ) {
        self.state = state
        self.used = used
        self.sizeBytes = sizeBytes
        self.line = line
        self.downloadID = downloadID
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = try c.decode(State.self, forKey: .state)
        used = c.kindly(.used) ?? false
        sizeBytes = c.kindly(.sizeBytes) ?? 0
        line = c.kindly(.line) ?? ""
        downloadID = c.kindly(.downloadID)
    }
}

struct ModelInfo: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let displayName: String
    let architecture: String
    let paramsLabel: String
    let quantFormat: String
    var sizeBytes: Int64
    var loaded: Bool
    let isAbliterated: Bool
    let isVision: Bool
    let acceptsAudio: Bool
    let fitsInMemory: Bool
    var state: ModelState
    var line: String?
    let notes: [String]
    var progress: Double?
    let engine: String?
    let usesTools: Bool
    let thinks: Bool
    let contextMax: Int?
    let contextAuto: Int?
    let contextPossible: Int?
    var contextLength: Int?
    let contextMemory: [ContextMemory]
    var memoryBytes: Int64?
    let fit: ModelFit
    let folder: String?
    let owners: [String]
    let publisher: String?
    let repo: String?
    var downloadID: String?
    var helper: ModelHelper?
    var computer: String?
    var computerOS: String?
    var borrowedEfforts: [ReasoningEffort]?

    enum CodingKeys: String, CodingKey {
        case id
        case displayName = "display_name"
        case architecture
        case paramsLabel = "params_label"
        case quantFormat = "quant_format"
        case sizeBytes = "size_bytes"
        case loaded
        case isAbliterated = "is_abliterated"
        case isVision = "is_vision"
        case acceptsAudio = "accepts_audio"
        case fitsInMemory = "fits_in_memory"
        case state
        case line
        case notes
        case progress
        case engine
        case usesTools = "uses_tools"
        case thinks
        case contextMax = "context_max"
        case contextAuto = "context_auto"
        case contextPossible = "context_possible"
        case contextLength = "context_length"
        case contextMemory = "context_memory"
        case memoryBytes = "memory_bytes"
        case fit
        case folder
        case owners
        case publisher
        case repo
        case downloadID = "download_id"
        case helper
        case computer = "place_name"
        case borrowedEfforts = "efforts"
    }

    init(
        id: String,
        displayName: String,
        architecture: String = "",
        paramsLabel: String = "",
        quantFormat: String = "",
        sizeBytes: Int64 = 0,
        loaded: Bool = false,
        isAbliterated: Bool = false,
        isVision: Bool = false,
        acceptsAudio: Bool = false,
        fitsInMemory: Bool = true,
        contextMax: Int? = nil,
        contextAuto: Int? = nil,
        contextPossible: Int? = nil,
        contextMemory: [ContextMemory] = [],
        state: ModelState? = nil,
        line: String? = nil,
        notes: [String] = [],
        progress: Double? = nil,
        engine: String? = nil,
        usesTools: Bool = true,
        thinks: Bool = false,
        contextLength: Int? = nil,
        memoryBytes: Int64? = nil,
        fit: ModelFit? = nil,
        folder: String? = nil,
        owners: [String] = [],
        publisher: String? = nil,
        repo: String? = nil,
        downloadID: String? = nil,
        helper: ModelHelper? = nil
    ) {
        let resolvedState = state ?? (loaded ? .loaded : (fitsInMemory ? .ready : .tooLarge))
        self.id = id
        self.displayName = displayName
        self.architecture = architecture
        self.paramsLabel = paramsLabel
        self.quantFormat = quantFormat
        self.sizeBytes = sizeBytes
        self.loaded = loaded || resolvedState == .loaded
        self.isAbliterated = isAbliterated
        self.isVision = isVision
        self.acceptsAudio = acceptsAudio
        self.fitsInMemory = fitsInMemory && resolvedState != .tooLarge
        self.state = resolvedState
        self.line = line
        self.notes = notes
        self.progress = progress
        self.engine = engine
        self.usesTools = usesTools
        self.thinks = thinks
        self.contextMax = contextMax
        self.contextAuto = contextAuto
        self.contextPossible = contextPossible
        self.contextLength = contextLength
        self.contextMemory = contextMemory
        self.memoryBytes = memoryBytes
        self.fit = fit ?? (self.fitsInMemory ? .yes : .no)
        self.folder = folder
        self.owners = owners
        self.publisher = publisher
        self.repo = repo
        self.downloadID = downloadID
        self.helper = helper
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        displayName = try c.decodeIfPresent(String.self, forKey: .displayName) ?? id
        architecture = try c.decodeIfPresent(String.self, forKey: .architecture) ?? ""
        paramsLabel = try c.decodeIfPresent(String.self, forKey: .paramsLabel) ?? ""
        quantFormat = try c.decodeIfPresent(String.self, forKey: .quantFormat) ?? ""
        sizeBytes = try c.decodeIfPresent(Int64.self, forKey: .sizeBytes) ?? 0
        let rawLoaded: Bool? = c.kindly(.loaded)
        isAbliterated = try c.decodeIfPresent(Bool.self, forKey: .isAbliterated) ?? false
        isVision = try c.decodeIfPresent(Bool.self, forKey: .isVision) ?? false
        acceptsAudio = c.kindly(.acceptsAudio) ?? false
        let rawFits: Bool? = c.kindly(.fitsInMemory)

        // Newer helpers may add states this version does not know. Keep the row with its line.
        let hasState = c.contains(.state) && !((try? c.decodeNil(forKey: .state)) ?? true)
        if hasState {
            let rawState: String? = c.kindly(.state)
            state = rawState.flatMap(ModelState.init(rawValue:)) ?? .unsupported
        } else if rawLoaded == true {
            state = .loaded
        } else if rawFits == false {
            state = .tooLarge
        } else {
            state = .ready
        }

        loaded = rawLoaded ?? (state == .loaded)
        fitsInMemory = rawFits ?? (state != .tooLarge)
        line = c.kindly(.line)
        notes = c.kindly(all: .notes)
        progress = c.kindly(.progress)
        engine = c.kindly(.engine)
        usesTools = c.kindly(.usesTools) ?? true
        thinks = c.kindly(.thinks) ?? false
        contextMax = c.kindly(.contextMax)
        contextAuto = c.kindly(.contextAuto)
        contextPossible = c.kindly(.contextPossible)
        contextLength = c.kindly(.contextLength)
        contextMemory = c.kindly(all: .contextMemory)
        memoryBytes = c.kindly(.memoryBytes)
        fit = c.kindly(.fit) ?? (fitsInMemory ? .yes : .no)
        folder = c.kindly(.folder)
        owners = c.kindly(all: .owners)
        publisher = c.kindly(.publisher)
        repo = c.kindly(.repo)
        downloadID = c.kindly(.downloadID)
        helper = c.kindly(.helper)
        if Worker(modelID: id).lender != nil {
            computer = c.kindly(.computer)
            borrowedEfforts = ReasoningEffort.unique(c.kindly(all: .borrowedEfforts))
        }
    }

    var formattedSize: String {
        guard sizeBytes > 0 else { return "" }
        if AppLanguage.current != "en" { return AppLanguage.bytes(sizeBytes, style: .file) }
        let formatter = ByteCountFormatter()
        formatter.allowedUnits = [.useGB, .useMB]
        formatter.countStyle = .file
        return formatter.string(fromByteCount: sizeBytes)
    }

    var isMuseGlimmer: Bool {
        id.localizedCaseInsensitiveContains("muse") ||
        displayName.localizedCaseInsensitiveContains("muse") ||
        architecture.localizedCaseInsensitiveContains("muse")
    }
}

/// A folder where the helper looks for models.
struct ModelPlace: Codable, Identifiable, Equatable, Sendable {
    enum Kind: String, Codable, Equatable, Hashable, Sendable {
        case app
        case own
        case added
    }

    enum State: String, Codable, Equatable, Hashable, Sendable {
        case there
        case driveMissing = "drive_missing"
        case noAccess = "no_access"
    }

    var id: String { path }
    let path: String
    let name: String
    let kind: Kind
    let state: State
    let line: String?
    let models: Int
    let leftOut: Int

    enum CodingKeys: String, CodingKey {
        case path, name, kind, state, line, models
        case leftOut = "left_out"
    }

    init(
        path: String,
        name: String,
        kind: Kind = .added,
        state: State = .there,
        line: String? = nil,
        models: Int = 0,
        leftOut: Int = 0
    ) {
        self.path = path
        self.name = name
        self.kind = kind
        self.state = state
        self.line = line
        self.models = models
        self.leftOut = leftOut
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        name = c.kindly(.name) ?? PathWords.name(path)
        kind = c.kindly(.kind) ?? .added
        state = c.kindly(.state) ?? .there
        line = c.kindly(.line)
        models = c.kindly(.models) ?? 0
        leftOut = c.kindly(.leftOut) ?? 0
    }
}

/// Whether one of the built-in engines is available on this Mac.
struct EngineStatus: Codable, Equatable, Sendable {
    let there: Bool
    let line: String?

    enum CodingKeys: String, CodingKey {
        case there, line
    }

    init(there: Bool = false, line: String? = nil) {
        self.there = there
        self.line = line
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        there = c.kindly(.there) ?? false
        line = c.kindly(.line)
    }
}

struct ModelsResponse: Codable, Equatable, Sendable {
    let models: [ModelInfo]
    let places: [ModelPlace]
    let engines: [String: EngineStatus]
    let looking: Bool

    enum CodingKeys: String, CodingKey {
        case models, places, engines, looking
    }

    init(
        models: [ModelInfo] = [],
        places: [ModelPlace] = [],
        engines: [String: EngineStatus] = [:],
        looking: Bool = false
    ) {
        self.models = models
        self.places = places
        self.engines = engines
        self.looking = looking
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        models = c.kindly(all: .models)
        places = c.kindly(all: .places)
        engines = c.kindly(.engines) ?? [:]
        looking = c.kindly(.looking) ?? false
    }
}

/// A model on huggingface.co that can be fetched onto this Mac.
struct ModelOffer: Codable, Identifiable, Equatable, Sendable {
    enum Have: String, Codable, Equatable, Hashable, Sendable {
        case no
        case yes
        case downloading
    }

    struct Variant: Codable, Identifiable, Equatable, Sendable {
        var id: String { variant.isEmpty ? repo : "\(repo)::\(variant)" }
        let repo: String
        let variant: String
        let quantFormat: String
        let sizeBytes: Int64
        let fit: ModelFit
        let contextAuto: Int?

        enum CodingKeys: String, CodingKey {
            case repo, variant, fit
            case contextAuto = "context_auto"
            case quantFormat = "quant_format"
            case sizeBytes = "size_bytes"
        }

        init(
            repo: String,
            variant: String = "",
            quantFormat: String = "",
            sizeBytes: Int64 = 0,
            fit: ModelFit = .yes,
            contextAuto: Int? = nil
        ) {
            self.repo = repo
            self.variant = variant
            self.quantFormat = quantFormat
            self.sizeBytes = sizeBytes
            self.fit = fit
            self.contextAuto = contextAuto
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            repo = try c.decode(String.self, forKey: .repo)
            variant = c.kindly(.variant) ?? ""
            quantFormat = c.kindly(.quantFormat) ?? ""
            sizeBytes = c.kindly(.sizeBytes) ?? 0
            fit = c.kindly(.fit) ?? .yes
            contextAuto = c.kindly(.contextAuto)
        }
    }

    var id: String { repo }
    let repo: String
    let displayName: String
    let publisher: String
    let downloadCount: Int?
    let architecture: String
    let paramsLabel: String
    let engine: String?
    let variant: String
    let quantFormat: String
    let sizeBytes: Int64
    let variants: [Variant]
    let fit: ModelFit
    let contextAuto: Int?
    let isVision: Bool
    let usesTools: Bool
    let thinks: Bool
    let licence: String?
    let licenceLine: String?
    let gated: Bool
    let gatedLine: String?
    let page: String?
    let have: Have
    let modelID: String?
    let downloadID: String?
    let helperBytes: Int64?
    let helperLine: String?
    let roomLine: String?
    let note: String?

    enum CodingKeys: String, CodingKey {
        case repo, publisher, architecture, engine, variant, variants, fit, thinks
        case downloadCount = "download_count"
        case licence, gated, page, have, note
        case displayName = "display_name"
        case paramsLabel = "params_label"
        case quantFormat = "quant_format"
        case sizeBytes = "size_bytes"
        case contextAuto = "context_auto"
        case isVision = "is_vision"
        case usesTools = "uses_tools"
        case licenceLine = "licence_line"
        case gatedLine = "gated_line"
        case modelID = "model_id"
        case downloadID = "download_id"
        case helperBytes = "helper_bytes"
        case helperLine = "helper_line"
        case roomLine = "room_line"
    }

    init(
        repo: String,
        displayName: String,
        publisher: String = "",
        downloadCount: Int? = nil,
        architecture: String = "",
        paramsLabel: String = "",
        engine: String? = nil,
        variant: String = "",
        quantFormat: String = "",
        sizeBytes: Int64 = 0,
        variants: [Variant] = [],
        fit: ModelFit = .yes,
        contextAuto: Int? = nil,
        isVision: Bool = false,
        usesTools: Bool = true,
        thinks: Bool = false,
        licence: String? = nil,
        licenceLine: String? = nil,
        gated: Bool = false,
        gatedLine: String? = nil,
        page: String? = nil,
        have: Have = .no,
        modelID: String? = nil,
        downloadID: String? = nil,
        helperBytes: Int64? = nil,
        helperLine: String? = nil,
        roomLine: String? = nil,
        note: String? = nil
    ) {
        self.repo = repo
        self.displayName = displayName
        self.publisher = publisher
        self.downloadCount = downloadCount
        self.architecture = architecture
        self.paramsLabel = paramsLabel
        self.engine = engine
        self.variant = variant
        self.quantFormat = quantFormat
        self.sizeBytes = sizeBytes
        self.variants = variants
        self.fit = fit
        self.contextAuto = contextAuto
        self.isVision = isVision
        self.usesTools = usesTools
        self.thinks = thinks
        self.licence = licence
        self.licenceLine = licenceLine
        self.gated = gated
        self.gatedLine = gatedLine
        self.page = page
        self.have = have
        self.modelID = modelID
        self.downloadID = downloadID
        self.helperBytes = helperBytes
        self.helperLine = helperLine
        self.roomLine = roomLine
        self.note = note
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        repo = try c.decode(String.self, forKey: .repo)
        displayName = c.kindly(.displayName) ?? repo
        publisher = c.kindly(.publisher) ?? ""
        downloadCount = c.kindly(.downloadCount)
        architecture = c.kindly(.architecture) ?? ""
        paramsLabel = c.kindly(.paramsLabel) ?? ""
        engine = c.kindly(.engine)
        variant = c.kindly(.variant) ?? ""
        quantFormat = c.kindly(.quantFormat) ?? ""
        sizeBytes = c.kindly(.sizeBytes) ?? 0
        variants = c.kindly(all: .variants)
        fit = c.kindly(.fit) ?? .yes
        contextAuto = c.kindly(.contextAuto)
        isVision = c.kindly(.isVision) ?? false
        usesTools = c.kindly(.usesTools) ?? true
        thinks = c.kindly(.thinks) ?? false
        licence = c.kindly(.licence)
        licenceLine = c.kindly(.licenceLine)
        gated = c.kindly(.gated) ?? false
        gatedLine = c.kindly(.gatedLine)
        page = c.kindly(.page)
        have = c.kindly(.have) ?? .no
        modelID = c.kindly(.modelID)
        downloadID = c.kindly(.downloadID)
        helperBytes = c.kindly(.helperBytes)
        helperLine = c.kindly(.helperLine)
        roomLine = c.kindly(.roomLine)
        note = c.kindly(.note)
    }
}

struct ModelOffersResponse: Codable, Equatable, Sendable {
    let retryable: Bool?
    let models: [ModelOffer]
    let line: String?

    enum CodingKeys: String, CodingKey {
        case models, line, retryable
    }

    init(models: [ModelOffer] = [], line: String? = nil, retryable: Bool? = nil) {
        self.retryable = retryable
        self.models = models
        self.line = line
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        models = c.kindly(all: .models)
        retryable = c.kindly(.retryable)
        line = c.kindly(.line)
    }
}

struct ModelDownload: Codable, Identifiable, Equatable, Sendable {
    enum State: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case waiting
        case running
        case paused
        case offline
        case checking
        case done
        case failed
        case cancelled

        var isFinished: Bool { self == .done || self == .cancelled }
        var canResume: Bool { self == .paused || self == .failed }
    }

    let id: String
    let repo: String
    let variant: String
    let displayName: String
    let state: State
    let line: String
    let doneBytes: Int64
    let totalBytes: Int64
    let progress: Double
    let bytesPerSecond: Int64?
    let secondsLeft: Int?
    let leftLine: String?
    let folder: String?
    let modelID: String?
    let why: String?
    let helperOf: String?

    enum CodingKeys: String, CodingKey {
        case id, repo, variant, state, line, progress, folder, why
        case displayName = "display_name"
        case doneBytes = "done_bytes"
        case totalBytes = "total_bytes"
        case bytesPerSecond = "bytes_per_second"
        case secondsLeft = "seconds_left"
        case leftLine = "left_line"
        case modelID = "model_id"
        case helperOf = "helper_of"
    }

    init(
        id: String,
        repo: String,
        variant: String = "",
        displayName: String,
        state: State = .waiting,
        line: String = "",
        doneBytes: Int64 = 0,
        totalBytes: Int64 = 0,
        progress: Double = 0,
        bytesPerSecond: Int64? = nil,
        secondsLeft: Int? = nil,
        leftLine: String? = nil,
        folder: String? = nil,
        modelID: String? = nil,
        why: String? = nil,
        helperOf: String? = nil
    ) {
        self.id = id
        self.repo = repo
        self.variant = variant
        self.displayName = displayName
        self.state = state
        self.line = line
        self.doneBytes = doneBytes
        self.totalBytes = totalBytes
        self.progress = progress
        self.bytesPerSecond = bytesPerSecond
        self.secondsLeft = secondsLeft
        self.leftLine = leftLine
        self.folder = folder
        self.modelID = modelID
        self.why = why
        self.helperOf = helperOf
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        repo = c.kindly(.repo) ?? ""
        variant = c.kindly(.variant) ?? ""
        displayName = c.kindly(.displayName) ?? repo
        state = c.kindly(.state) ?? .waiting
        line = c.kindly(.line) ?? ""
        doneBytes = c.kindly(.doneBytes) ?? 0
        totalBytes = c.kindly(.totalBytes) ?? 0
        progress = c.kindly(.progress) ?? 0
        bytesPerSecond = c.kindly(.bytesPerSecond)
        secondsLeft = c.kindly(.secondsLeft)
        leftLine = c.kindly(.leftLine)
        folder = c.kindly(.folder)
        modelID = c.kindly(.modelID)
        why = c.kindly(.why)
        helperOf = c.kindly(.helperOf)
    }
}

struct ModelDownloadsResponse: Codable, Equatable, Sendable {
    let downloads: [ModelDownload]

    enum CodingKeys: String, CodingKey {
        case downloads
    }

    init(downloads: [ModelDownload] = []) {
        self.downloads = downloads
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        downloads = c.kindly(all: .downloads)
    }
}

enum DownloadAction: String, Codable, Equatable, Sendable {
    case pause
    case resume
    case cancel
}

struct ModelSettings: Codable, Equatable, Sendable {
    enum RunWith: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case own
        case lmstudio
    }

    var idleMinutes: Int
    var folder: String
    var folderForNew: String
    var keepReadGB: Int
    var runWith: RunWith
    var useHelperModels: Bool
    /// Missing on older helpers. Zero chooses a size for each load.
    var defaultContextLength: Int?

    enum CodingKeys: String, CodingKey {
        case folder
        case idleMinutes = "idle_minutes"
        case folderForNew = "folder_for_new"
        case keepReadGB = "keep_read_gb"
        case runWith = "run_with"
        case useHelperModels = "use_helper_models"
        case defaultContextLength = "default_context_length"
    }

    init(
        idleMinutes: Int = 15,
        folder: String = "",
        folderForNew: String = "",
        keepReadGB: Int = 8,
        runWith: RunWith = .own,
        useHelperModels: Bool = false,
        defaultContextLength: Int? = 0
    ) {
        self.idleMinutes = idleMinutes
        self.folder = folder
        self.folderForNew = folderForNew
        self.keepReadGB = keepReadGB
        self.runWith = runWith
        self.useHelperModels = useHelperModels
        self.defaultContextLength = defaultContextLength
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        idleMinutes = c.kindly(.idleMinutes) ?? 15
        folder = c.kindly(.folder) ?? ""
        folderForNew = c.kindly(.folderForNew) ?? ""
        keepReadGB = c.kindly(.keepReadGB) ?? 8
        runWith = c.kindly(.runWith) ?? .own
        useHelperModels = c.kindly(.useHelperModels) ?? false
        defaultContextLength = c.kindly(.defaultContextLength)
    }
}

/// Only fields that are set are sent to the helper.
struct ModelSettingsChange: Encodable, Equatable, Sendable {
    var idleMinutes: Int?
    var folder: String?
    var keepReadGB: Int?
    var runWith: ModelSettings.RunWith?
    var useHelperModels: Bool?
    var defaultContextLength: Int?

    enum CodingKeys: String, CodingKey {
        case folder
        case idleMinutes = "idle_minutes"
        case keepReadGB = "keep_read_gb"
        case runWith = "run_with"
        case useHelperModels = "use_helper_models"
        case defaultContextLength = "default_context_length"
    }
}

/// What the loaded or loading model is doing at this moment, from `/api/status`.
struct ModelNow: Codable, Equatable, Sendable {
    enum State: String, Codable, Equatable, Hashable, Sendable {
        case loaded
        case loading
    }

    enum Doing: String, Codable, Equatable, Hashable, Sendable {
        case reading
        case writing
        case preparing
    }

    let modelID: String
    let displayName: String
    let engine: String?
    let state: State
    let line: String?
    let progress: Double?
    let memoryBytes: Int64?
    let memoryNote: String?
    let contextLength: Int?
    let contextUsed: Int?
    let doing: Doing?
    let sessionID: String?
    let readPerSecond: Double?
    let writePerSecond: Double?
    let unloadsAt: String?

    enum CodingKeys: String, CodingKey {
        case engine, state, line, progress, doing
        case modelID = "model_id"
        case displayName = "display_name"
        case memoryBytes = "memory_bytes"
        case memoryNote = "memory_note"
        case contextLength = "context_length"
        case contextUsed = "context_used"
        case sessionID = "session_id"
        case readPerSecond = "read_per_second"
        case writePerSecond = "write_per_second"
        case unloadsAt = "unloads_at"
    }

    init(
        modelID: String,
        displayName: String,
        engine: String? = nil,
        state: State = .loaded,
        line: String? = nil,
        progress: Double? = nil,
        memoryBytes: Int64? = nil,
        memoryNote: String? = nil,
        contextLength: Int? = nil,
        contextUsed: Int? = nil,
        doing: Doing? = nil,
        sessionID: String? = nil,
        readPerSecond: Double? = nil,
        writePerSecond: Double? = nil,
        unloadsAt: String? = nil
    ) {
        self.modelID = modelID
        self.displayName = displayName
        self.engine = engine
        self.state = state
        self.line = line
        self.progress = progress
        self.memoryBytes = memoryBytes
        self.memoryNote = memoryNote
        self.contextLength = contextLength
        self.contextUsed = contextUsed
        self.doing = doing
        self.sessionID = sessionID
        self.readPerSecond = readPerSecond
        self.writePerSecond = writePerSecond
        self.unloadsAt = unloadsAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        modelID = try c.decode(String.self, forKey: .modelID)
        displayName = c.kindly(.displayName) ?? modelID
        engine = c.kindly(.engine)
        state = try c.decode(State.self, forKey: .state)
        line = c.kindly(.line)
        progress = c.kindly(.progress)
        memoryBytes = c.kindly(.memoryBytes)
        memoryNote = c.kindly(.memoryNote)
        contextLength = c.kindly(.contextLength)
        contextUsed = c.kindly(.contextUsed)
        doing = c.kindly(.doing)
        sessionID = c.kindly(.sessionID)
        readPerSecond = c.kindly(.readPerSecond)
        writePerSecond = c.kindly(.writePerSecond)
        unloadsAt = c.kindly(.unloadsAt)
    }
}

/// The model that was loaded before, and why it went out of memory.
struct LastModel: Codable, Equatable, Sendable {
    let modelID: String
    let displayName: String
    let line: String

    enum CodingKeys: String, CodingKey {
        case line
        case modelID = "model_id"
        case displayName = "display_name"
    }

    init(modelID: String, displayName: String, line: String) {
        self.modelID = modelID
        self.displayName = displayName
        self.line = line
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        modelID = try c.decode(String.self, forKey: .modelID)
        displayName = c.kindly(.displayName) ?? modelID
        line = c.kindly(.line) ?? ""
    }
}

/// What `/api/models/loading` answers while a model goes into memory.
struct LoadingModel: Codable, Equatable, Sendable {
    let modelID: String
    let contextLength: Int?
    let progress: Double

    enum CodingKeys: String, CodingKey {
        case progress
        case modelID = "model_id"
        case contextLength = "context_length"
    }

    init(modelID: String, contextLength: Int? = nil, progress: Double = 0) {
        self.modelID = modelID
        self.contextLength = contextLength
        self.progress = progress
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        modelID = try c.decode(String.self, forKey: .modelID)
        contextLength = c.kindly(.contextLength)
        progress = c.kindly(.progress) ?? 0
    }
}

/// The question the helper asks before moving a model to the Trash.
struct TrashQuestion: Equatable, Sendable {
    let modelID: String
    let question: String
    let apps: [String]
}

enum TrashAnswer: Equatable, Sendable {
    case inTrash
    case asks(question: String, apps: [String])
}
