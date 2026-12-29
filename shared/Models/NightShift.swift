import Foundation

// MARK: - Limits and helpers

private func nonEmptyTrimmed(_ raw: String?) -> String? {
    guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
        return nil
    }
    return trimmed
}

private func finiteNonNegative(_ raw: Double?) -> Double? {
    guard let raw, raw.isFinite, raw >= 0 else { return nil }
    return raw
}

private struct LossyOptionalDouble: Decodable {
    let value: Double?

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() {
            value = nil
        } else if let number = try? c.decode(Double.self), number.isFinite, number >= 0 {
            value = number
        } else {
            value = nil
        }
    }
}

enum NightLimits {
    /// Any hour, also for somebody who works at night.
    static let morningHourRange = 0...23
    static let defaultMorningHour = 7
    /// Only an end in these hours is called tonight and morning.
    static let nightHours = 4...11
    /// The end last heard from the Mac, for the words on buttons that don't come with it.
    static var chosenHour: Int {
        get { UserDefaults.standard.object(forKey: "night.morningHour") as? Int ?? defaultMorningHour }
        set { UserDefaults.standard.set(newValue, forKey: "night.morningHour") }
    }
    static let diskFloorGBRange = 1.0...100.0
    static let defaultDiskFloorGB = 5.0
    static let visibleRowCap = 20
    static let idleParallelSeconds = 300.0
}

// MARK: - Enums

enum NightShiftState: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case draft, running, paused, stopping, stopped, completed, unknown

    var isActive: Bool { self == .running || self == .stopping }
    var isPaused: Bool { self == .paused }
}

enum NightTaskSource: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case composer
    case issue
    case openPoint = "open_point"
    case unknown
}

enum NightTaskFit: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case fits, waits, unknown
}

enum NightTaskState: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case queued, waiting
    case sessionCreated = "session_created"
    case dispatching, running, checking, ready
    case needsYou = "needs_you"
    case notDone = "not_done"
    case skipped, unknown
}

enum NightPowerSource: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case ac, battery, unknown
}

enum NightThermalState: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case nominal, fair, serious, critical, unknown
}

// MARK: - /api/status additive field (older-helper safe)

/// Decodes `night_keep_awake` from `GET /api/status` without altering `ServerStatus`.
/// Missing or malformed values default to `false` for older helpers.
struct NightKeepAwakeStatus: Decodable, Equatable, Sendable {
    static let olderHelperDefault = NightKeepAwakeStatus(nightKeepAwake: false)

    let nightKeepAwake: Bool

    enum CodingKeys: String, CodingKey {
        case nightKeepAwake = "night_keep_awake"
    }

    init(nightKeepAwake: Bool = false) {
        self.nightKeepAwake = nightKeepAwake
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        nightKeepAwake = c.kindly(.nightKeepAwake) ?? false
    }

    static func decode(from data: Data) -> Bool {
        (try? JSONDecoder().decode(NightKeepAwakeStatus.self, from: data))?.nightKeepAwake ?? false
    }
}

// MARK: - Power probe and keep-awake policy

/// Mirrors `server/hypergravity_server/night_power.py` `PowerStatus`.
struct NightPowerStatus: Codable, Equatable, Sendable {
    var canStart: Bool
    var canStartLocal: Bool
    var maxParallel: Int
    var reason: String?
    var reasons: [String]
    var summary: String
    var diskFreeGB: Double?
    var diskFloorGB: Double
    var diskLowPath: String?
    var diskReadings: [String: Double?]
    var powerSource: NightPowerSource
    var onBattery: Bool
    var batteryPercent: Int?
    var keepAwakeAllowed: Bool
    var thermalState: NightThermalState
    var memoryTotalGB: Double?
    var memoryUsedGB: Double?
    var memoryAvailableGB: Double?
    var swapUsedGB: Double?
    var memoryShort: Bool
    var idleSeconds: Double?
    var userActive: Bool
    var checkedAt: String?

    enum CodingKeys: String, CodingKey {
        case reason, reasons, summary
        case canStart = "can_start"
        case canStartLocal = "can_start_local"
        case maxParallel = "max_parallel"
        case diskFreeGB = "disk_free_gb"
        case diskFloorGB = "disk_floor_gb"
        case diskLowPath = "disk_low_path"
        case diskReadings = "disk_readings"
        case powerSource = "power_source"
        case onBattery = "on_battery"
        case batteryPercent = "battery_percent"
        case keepAwakeAllowed = "keep_awake_allowed"
        case thermalState = "thermal_state"
        case memoryTotalGB = "memory_total_gb"
        case memoryUsedGB = "memory_used_gb"
        case memoryAvailableGB = "memory_available_gb"
        case swapUsedGB = "swap_used_gb"
        case memoryShort = "memory_short"
        case idleSeconds = "idle_seconds"
        case userActive = "user_active"
        case checkedAt = "checked_at"
    }

    init(
        canStart: Bool = false,
        canStartLocal: Bool = false,
        maxParallel: Int = 0,
        reason: String? = nil,
        reasons: [String] = [],
        summary: String = "",
        diskFreeGB: Double? = nil,
        diskFloorGB: Double = NightLimits.defaultDiskFloorGB,
        diskLowPath: String? = nil,
        diskReadings: [String: Double?] = [:],
        powerSource: NightPowerSource = .unknown,
        onBattery: Bool = false,
        batteryPercent: Int? = nil,
        keepAwakeAllowed: Bool = false,
        thermalState: NightThermalState = .unknown,
        memoryTotalGB: Double? = nil,
        memoryUsedGB: Double? = nil,
        memoryAvailableGB: Double? = nil,
        swapUsedGB: Double? = nil,
        memoryShort: Bool = false,
        idleSeconds: Double? = nil,
        userActive: Bool = false,
        checkedAt: String? = nil
    ) {
        self.canStart = canStart
        self.canStartLocal = canStartLocal
        self.maxParallel = max(0, maxParallel)
        self.reason = nonEmptyTrimmed(reason)
        self.reasons = reasons
        self.summary = summary
        self.diskFreeGB = finiteNonNegative(diskFreeGB)
        self.diskFloorGB = finiteNonNegative(diskFloorGB) ?? NightLimits.defaultDiskFloorGB
        self.diskLowPath = nonEmptyTrimmed(diskLowPath)
        self.diskReadings = diskReadings
        self.powerSource = powerSource
        self.onBattery = onBattery
        self.batteryPercent = batteryPercent.flatMap { (0...100).contains($0) ? $0 : nil }
        self.keepAwakeAllowed = keepAwakeAllowed
        self.thermalState = thermalState
        self.memoryTotalGB = finiteNonNegative(memoryTotalGB)
        self.memoryUsedGB = finiteNonNegative(memoryUsedGB)
        self.memoryAvailableGB = finiteNonNegative(memoryAvailableGB)
        self.swapUsedGB = finiteNonNegative(swapUsedGB)
        self.memoryShort = memoryShort
        self.idleSeconds = finiteNonNegative(idleSeconds)
        self.userActive = userActive
        self.checkedAt = nonEmptyTrimmed(checkedAt)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedPowerSource = (c.kindly(.powerSource) as String?)
            .flatMap { NightPowerSource(rawValue: $0) ?? .unknown } ?? .unknown
        let rawReadings: [String: LossyOptionalDouble]? = c.kindly(.diskReadings)
        let readings = rawReadings?.mapValues(\.value) ?? [:]
        self.init(
            canStart: c.kindly(.canStart) ?? false,
            canStartLocal: c.kindly(.canStartLocal) ?? false,
            maxParallel: c.kindly(.maxParallel) ?? 0,
            reason: c.kindly(.reason),
            reasons: c.kindly(all: .reasons),
            summary: c.kindly(.summary) ?? "",
            diskFreeGB: c.kindly(.diskFreeGB),
            diskFloorGB: c.kindly(.diskFloorGB) ?? NightLimits.defaultDiskFloorGB,
            diskLowPath: c.kindly(.diskLowPath),
            diskReadings: readings,
            powerSource: decodedPowerSource,
            onBattery: c.kindly(.onBattery) ?? (decodedPowerSource == .battery),
            batteryPercent: c.kindly(.batteryPercent),
            keepAwakeAllowed: c.kindly(.keepAwakeAllowed) ?? false,
            thermalState: (c.kindly(.thermalState) as String?)
                .flatMap { NightThermalState(rawValue: $0) ?? .unknown } ?? .unknown,
            memoryTotalGB: c.kindly(.memoryTotalGB),
            memoryUsedGB: c.kindly(.memoryUsedGB),
            memoryAvailableGB: c.kindly(.memoryAvailableGB),
            swapUsedGB: c.kindly(.swapUsedGB),
            memoryShort: c.kindly(.memoryShort) ?? false,
            idleSeconds: c.kindly(.idleSeconds),
            userActive: c.kindly(.userActive) ?? false,
            checkedAt: c.kindly(.checkedAt)
        )
    }
}

/// Shared sleep-prevention rule for `KeepAwake.swift`.
enum NightPowerPolicy {
    /// Holds the idle sleep assertion only on AC power, and drops night-shift hold
    /// immediately if the shift pauses, stops, or completes.
    static func shouldHoldAwake(
        isOnACPower: Bool,
        hasActiveWork: Bool,
        nightKeepAwake: Bool,
        shiftState: NightShiftState? = nil
    ) -> Bool {
        guard isOnACPower else { return false }
        if hasActiveWork { return true }
        guard nightKeepAwake else { return false }
        if let shiftState {
            return shiftState == .running
        }
        return true
    }

    static func shouldHoldAwake(
        power: NightPowerStatus?,
        hasActiveWork: Bool,
        nightKeepAwake: Bool,
        shiftState: NightShiftState? = nil
    ) -> Bool {
        let isOnAC = power.map { $0.powerSource == .ac && !$0.onBattery && $0.keepAwakeAllowed } ?? false
        return shouldHoldAwake(
            isOnACPower: isOnAC,
            hasActiveWork: hasActiveWork,
            nightKeepAwake: nightKeepAwake,
            shiftState: shiftState
        )
    }
}

// MARK: - Settings and shift

struct NightSettings: Codable, Equatable, Sendable {
    enum ValidationError: Equatable, Hashable, Identifiable, Sendable {
        case morningHour
        case diskFloorGB

        var id: String {
            switch self {
            case .morningHour: return "morning_hour"
            case .diskFloorGB: return "disk_floor_gb"
            }
        }

        var message: String {
            switch self {
            case .morningHour: return Copy.Night.morningTimeInvalid
            case .diskFloorGB: return Copy.Night.diskFloorInvalid
            }
        }
    }

    var morningHour: Int
    var diskFloorGB: Double
    var onlyWhenIdle: Bool

    enum CodingKeys: String, CodingKey {
        case morningHour = "morning_hour"
        case diskFloorGB = "disk_floor_gb"
        case onlyWhenIdle = "only_when_idle"
    }

    init(
        morningHour: Int = NightLimits.defaultMorningHour,
        diskFloorGB: Double = NightLimits.defaultDiskFloorGB,
        onlyWhenIdle: Bool = false
    ) {
        self.morningHour = morningHour
        self.diskFloorGB = diskFloorGB
        self.onlyWhenIdle = onlyWhenIdle
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        morningHour = c.kindly(.morningHour) ?? NightLimits.defaultMorningHour
        diskFloorGB = finiteNonNegative(c.kindly(.diskFloorGB)) ?? NightLimits.defaultDiskFloorGB
        onlyWhenIdle = c.kindly(.onlyWhenIdle) ?? false
    }

    static func isValidMorningHour(_ hour: Int) -> Bool {
        NightLimits.morningHourRange.contains(hour)
    }

    static func isValidDiskFloorGB(_ gb: Double) -> Bool {
        gb.isFinite && NightLimits.diskFloorGBRange.contains(gb)
    }

    func validationErrors() -> [ValidationError] {
        var errors: [ValidationError] = []
        if !Self.isValidMorningHour(morningHour) { errors.append(.morningHour) }
        if !Self.isValidDiskFloorGB(diskFloorGB) { errors.append(.diskFloorGB) }
        return errors
    }

    var isValid: Bool { validationErrors().isEmpty }
    var morningTargetLabel: String { NightFormatting.morningHour(morningHour) }
}

struct NightSettingsUpdate: Encodable, Equatable, Sendable {
    var morningHour: Int?
    var diskFloorGB: Double?
    var onlyWhenIdle: Bool?

    enum CodingKeys: String, CodingKey {
        case morningHour = "morning_hour"
        case diskFloorGB = "disk_floor_gb"
        case onlyWhenIdle = "only_when_idle"
    }

    init(morningHour: Int? = nil, diskFloorGB: Double? = nil, onlyWhenIdle: Bool? = nil) {
        self.morningHour = morningHour
        self.diskFloorGB = diskFloorGB
        self.onlyWhenIdle = onlyWhenIdle
    }
}

struct NightShift: Codable, Equatable, Identifiable, Sendable {
    let id: String
    var state: NightShiftState
    var morningHour: Int
    var diskFloorGB: Double
    var onlyWhenIdle: Bool
    var startedAt: String?
    var endedAt: String?
    var stopReason: String?
    var reportSeen: Bool
    var updatedAt: String?
    var taskCount: Int

    enum CodingKeys: String, CodingKey {
        case id, state
        case morningHour = "morning_hour"
        case diskFloorGB = "disk_floor_gb"
        case onlyWhenIdle = "only_when_idle"
        case startedAt = "started_at"
        case endedAt = "ended_at"
        case stopReason = "stop_reason"
        case reportSeen = "report_seen"
        case updatedAt = "updated_at"
        case taskCount = "task_count"
    }

    init(
        id: String,
        state: NightShiftState = .draft,
        morningHour: Int = NightLimits.defaultMorningHour,
        diskFloorGB: Double = NightLimits.defaultDiskFloorGB,
        onlyWhenIdle: Bool = false,
        startedAt: String? = nil,
        endedAt: String? = nil,
        stopReason: String? = nil,
        reportSeen: Bool = false,
        updatedAt: String? = nil,
        taskCount: Int = 0
    ) {
        self.id = id
        self.state = state
        self.morningHour = morningHour
        self.diskFloorGB = finiteNonNegative(diskFloorGB) ?? NightLimits.defaultDiskFloorGB
        self.onlyWhenIdle = onlyWhenIdle
        self.startedAt = nonEmptyTrimmed(startedAt)
        self.endedAt = nonEmptyTrimmed(endedAt)
        self.stopReason = nonEmptyTrimmed(stopReason)
        self.reportSeen = reportSeen
        self.updatedAt = nonEmptyTrimmed(updatedAt)
        self.taskCount = max(0, taskCount)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        guard let rawID = nonEmptyTrimmed(c.kindly(.id)) else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Missing shift id.")
        }
        self.init(
            id: rawID,
            state: (c.kindly(.state) as String?).flatMap { NightShiftState(rawValue: $0) ?? .unknown } ?? .draft,
            morningHour: c.kindly(.morningHour) ?? NightLimits.defaultMorningHour,
            diskFloorGB: c.kindly(.diskFloorGB) ?? NightLimits.defaultDiskFloorGB,
            onlyWhenIdle: c.kindly(.onlyWhenIdle) ?? false,
            startedAt: c.kindly(.startedAt),
            endedAt: c.kindly(.endedAt),
            stopReason: c.kindly(.stopReason),
            reportSeen: c.kindly(.reportSeen) ?? false,
            updatedAt: c.kindly(.updatedAt),
            taskCount: c.kindly(.taskCount) ?? 0
        )
    }
}

// MARK: - Plan

struct NightPlanItem: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    var position: Int
    var project: String
    var title: String
    var source: NightTaskSource
    var sourceRef: String?
    var assignedAgent: String
    var agentName: String
    var agentMode: AgentMode
    var sandboxPolicy: SandboxPolicy
    var autoApprove: Bool
    var fit: NightTaskFit
    var reason: String?
    var state: NightTaskState
    var sessionID: String?
    var estimatedMinutes: Int?
    var estimatedLimitShare: Double?
    var resumedCount: Int

    enum CodingKeys: String, CodingKey {
        case id, position, project, title, source, fit, reason, state
        case sourceRef = "source_ref"
        case assignedAgent = "assigned_agent"
        case agentName = "agent_name"
        case agentMode = "agent_mode"
        case sandboxPolicy = "sandbox_policy"
        case autoApprove = "auto_approve"
        case sessionID = "session_id"
        case estimatedMinutes = "estimated_minutes"
        case estimatedLimitShare = "estimated_limit_share"
        case resumedCount = "resumed_count"
    }

    private enum LegacyKeys: String, CodingKey {
        case fitState = "fit_state"
        case deferReason = "defer_reason"
    }

    init(
        id: String,
        position: Int = 0,
        project: String = "",
        title: String = "",
        source: NightTaskSource = .composer,
        sourceRef: String? = nil,
        assignedAgent: String = Worker.local,
        agentName: String? = nil,
        agentMode: AgentMode = .agent,
        sandboxPolicy: SandboxPolicy = .workspace,
        autoApprove: Bool = true,
        fit: NightTaskFit = .unknown,
        reason: String? = nil,
        state: NightTaskState = .queued,
        sessionID: String? = nil,
        estimatedMinutes: Int? = nil,
        estimatedLimitShare: Double? = nil,
        resumedCount: Int = 0
    ) {
        self.id = id
        self.position = position
        self.project = project
        self.title = title
        self.source = source
        self.sourceRef = nonEmptyTrimmed(sourceRef)
        let cleanAgent = nonEmptyTrimmed(assignedAgent) ?? Worker.local
        self.assignedAgent = cleanAgent
        self.agentName = nonEmptyTrimmed(agentName) ?? (cleanAgent == Worker.local ? "This computer" : cleanAgent)
        self.agentMode = agentMode
        self.sandboxPolicy = sandboxPolicy
        self.autoApprove = autoApprove
        self.fit = fit
        self.reason = nonEmptyTrimmed(reason)
        self.state = state
        self.sessionID = nonEmptyTrimmed(sessionID)
        self.estimatedMinutes = estimatedMinutes.map { max(0, $0) }
        self.estimatedLimitShare = finiteNonNegative(estimatedLimitShare)
        self.resumedCount = max(0, resumedCount)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let legacy = try decoder.container(keyedBy: LegacyKeys.self)
        guard let rawID = nonEmptyTrimmed(c.kindly(.id)) else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Missing task id.")
        }
        let fitField: String? = c.kindly(.fit)
        let legacyFitField: String? = legacy.kindly(.fitState)
        let rawFit = fitField ?? legacyFitField
        let reasonField: String? = c.kindly(.reason)
        let legacyReasonField: String? = legacy.kindly(.deferReason)
        let rawReason = reasonField ?? legacyReasonField
        self.init(
            id: rawID,
            position: c.kindly(.position) ?? 0,
            project: c.kindly(.project) ?? "",
            title: c.kindly(.title) ?? "",
            source: (c.kindly(.source) as String?)
                .flatMap { NightTaskSource(rawValue: $0) ?? .unknown } ?? .composer,
            sourceRef: c.kindly(.sourceRef),
            assignedAgent: c.kindly(.assignedAgent) ?? Worker.local,
            agentName: c.kindly(.agentName),
            // Fail-safe defaults avoid widening permissions on older or partial payloads.
            agentMode: (c.kindly(.agentMode) as String?).flatMap(AgentMode.init(rawValue:)) ?? .agent,
            sandboxPolicy: (c.kindly(.sandboxPolicy) as String?).flatMap(SandboxPolicy.init(rawValue:)) ?? .workspace,
            autoApprove: c.kindly(.autoApprove) ?? false,
            fit: rawFit.flatMap { NightTaskFit(rawValue: $0) ?? .unknown } ?? .unknown,
            reason: rawReason,
            state: (c.kindly(.state) as String?)
                .flatMap { NightTaskState(rawValue: $0) ?? .unknown } ?? .queued,
            sessionID: c.kindly(.sessionID),
            estimatedMinutes: c.kindly(.estimatedMinutes),
            estimatedLimitShare: c.kindly(.estimatedLimitShare),
            resumedCount: c.kindly(.resumedCount) ?? 0
        )
    }

    var projectName: String { PathWords.name(project) }

    func fitLabel(limitPercentLeft: Int? = nil) -> String {
        switch fit {
        case .fits:
            if assignedAgent == Worker.local { return Copy.Night.fitsFree }
            if let limitPercentLeft { return Copy.Night.fitsLeft(limitPercentLeft) }
            return reason ?? "Fits"
        case .waits:
            return reason ?? Copy.Night.waitsLimitTight
        case .unknown:
            return reason ?? ""
        }
    }
}

struct NightPlanResponse: Codable, Equatable, Sendable {
    var planHash: String
    var morningTarget: String?
    var fitsCount: Int
    var waitsCount: Int
    var notTouched: [String]
    var items: [NightPlanItem]

    enum CodingKeys: String, CodingKey {
        case items
        case planHash = "plan_hash"
        case morningTarget = "morning_target"
        case fitsCount = "fits_count"
        case waitsCount = "waits_count"
        case notTouched = "not_touched"
    }

    init(
        planHash: String = "",
        morningTarget: String? = nil,
        fitsCount: Int? = nil,
        waitsCount: Int? = nil,
        notTouched: [String] = [],
        items: [NightPlanItem] = []
    ) {
        self.planHash = planHash
        self.morningTarget = nonEmptyTrimmed(morningTarget)
        self.items = items
        self.fitsCount = max(0, fitsCount ?? items.filter { $0.fit == .fits }.count)
        self.waitsCount = max(0, waitsCount ?? items.filter { $0.fit == .waits }.count)
        self.notTouched = notTouched
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedItems: [NightPlanItem] = c.kindly(all: .items)
        self.init(
            planHash: c.kindly(.planHash) ?? "",
            morningTarget: c.kindly(.morningTarget),
            fitsCount: c.kindly(.fitsCount),
            waitsCount: c.kindly(.waitsCount),
            notTouched: c.kindly(all: .notTouched),
            items: decodedItems
        )
    }

    var hasPlanHash: Bool { !planHash.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
}

// MARK: - Morning report

struct NightReportReadyItem: Codable, Equatable, Hashable, Identifiable, Sendable {
    var taskID: String
    var sessionID: String?
    var title: String
    var proof: String
    var resumedCount: Int

    var id: String {
        if !taskID.isEmpty { return taskID }
        if let sessionID, !sessionID.isEmpty { return sessionID }
        return title
    }

    enum CodingKeys: String, CodingKey {
        case title, proof
        case taskID = "task_id"
        case sessionID = "session_id"
        case resumedCount = "resumed_count"
    }

    init(taskID: String = "", sessionID: String? = nil, title: String = "", proof: String = "", resumedCount: Int = 0) {
        self.taskID = taskID
        self.sessionID = nonEmptyTrimmed(sessionID)
        self.title = title
        self.proof = proof
        self.resumedCount = max(0, resumedCount)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            taskID: c.kindly(.taskID) ?? "",
            sessionID: c.kindly(.sessionID),
            title: c.kindly(.title) ?? "",
            proof: c.kindly(.proof) ?? "",
            resumedCount: c.kindly(.resumedCount) ?? 0
        )
    }
}

struct NightReportNeedsYouItem: Codable, Equatable, Hashable, Identifiable, Sendable {
    var taskID: String
    var sessionID: String?
    var title: String
    var question: String
    var why: String
    var images: [String]

    var id: String {
        if !taskID.isEmpty { return taskID }
        if let sessionID, !sessionID.isEmpty { return sessionID }
        return "\(why):\(title)"
    }

    enum CodingKeys: String, CodingKey {
        case title, question, why, images
        case taskID = "task_id"
        case sessionID = "session_id"
    }

    init(
        taskID: String = "",
        sessionID: String? = nil,
        title: String = "",
        question: String = "",
        why: String = "",
        images: [String] = []
    ) {
        self.taskID = taskID
        self.sessionID = nonEmptyTrimmed(sessionID)
        self.title = title
        self.question = question
        self.why = why
        self.images = images
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            taskID: c.kindly(.taskID) ?? "",
            sessionID: c.kindly(.sessionID),
            title: c.kindly(.title) ?? "",
            question: c.kindly(.question) ?? "",
            why: c.kindly(.why) ?? "",
            images: c.kindly(all: .images)
        )
    }
}

struct NightReportNotDoneItem: Codable, Equatable, Hashable, Identifiable, Sendable {
    var taskID: String
    var sessionID: String?
    var title: String
    var reason: String

    var id: String {
        if !taskID.isEmpty { return taskID }
        if let sessionID, !sessionID.isEmpty { return sessionID }
        return "\(title):\(reason)"
    }

    enum CodingKeys: String, CodingKey {
        case title, reason
        case taskID = "task_id"
        case sessionID = "session_id"
    }

    init(taskID: String = "", sessionID: String? = nil, title: String = "", reason: String = "") {
        self.taskID = taskID
        self.sessionID = nonEmptyTrimmed(sessionID)
        self.title = title
        self.reason = reason
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            taskID: c.kindly(.taskID) ?? "",
            sessionID: c.kindly(.sessionID),
            title: c.kindly(.title) ?? "",
            reason: c.kindly(.reason) ?? ""
        )
    }
}

struct NightReportAgentCost: Codable, Equatable, Hashable, Identifiable, Sendable {
    let agentID: String
    var agentName: String
    var tasks: Int
    var estimatedUSD: Double

    var id: String { agentID }

    enum CodingKeys: String, CodingKey {
        case tasks
        case agentID = "agent_id"
        case agentName = "agent_name"
        case estimatedUSD = "estimated_usd"
    }

    init(agentID: String, agentName: String? = nil, tasks: Int = 0, estimatedUSD: Double = 0) {
        let cleanID = nonEmptyTrimmed(agentID) ?? agentID
        self.agentID = cleanID
        self.agentName = nonEmptyTrimmed(agentName) ?? (cleanID == Worker.local ? "This computer" : cleanID)
        self.tasks = max(0, tasks)
        self.estimatedUSD = finiteNonNegative(estimatedUSD) ?? 0
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = nonEmptyTrimmed(c.kindly(.agentID))
        guard let rawID else {
            throw DecodingError.dataCorruptedError(forKey: .agentID, in: c, debugDescription: "Missing agent_id.")
        }
        self.init(
            agentID: rawID,
            agentName: c.kindly(.agentName),
            tasks: c.kindly(.tasks) ?? 0,
            estimatedUSD: c.kindly(.estimatedUSD) ?? 0
        )
    }

    func line(displayName: String? = nil) -> String {
        let label = nonEmptyTrimmed(displayName) ?? agentName
        if agentID == Worker.local {
            return Copy.Night.localCost(tasks: tasks)
        }
        return Copy.Night.agentCost(name: label, tasks: tasks, usd: WorkerFormatting.usd(estimatedUSD))
    }
}

struct NightReportCost: Codable, Equatable, Hashable, Sendable {
    var durationSeconds: Double
    var localTasks: Int
    var estimatedUSD: Double
    var byAgent: [NightReportAgentCost]

    enum CodingKeys: String, CodingKey {
        case durationSeconds = "duration_seconds"
        case localTasks = "local_tasks"
        case estimatedUSD = "estimated_usd"
        case byAgent = "by_agent"
    }

    init(
        durationSeconds: Double = 0,
        localTasks: Int = 0,
        estimatedUSD: Double = 0,
        byAgent: [NightReportAgentCost] = []
    ) {
        self.durationSeconds = finiteNonNegative(durationSeconds) ?? 0
        self.localTasks = max(0, localTasks)
        self.estimatedUSD = finiteNonNegative(estimatedUSD) ?? 0
        self.byAgent = byAgent
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            durationSeconds: c.kindly(.durationSeconds) ?? 0,
            localTasks: c.kindly(.localTasks) ?? 0,
            estimatedUSD: c.kindly(.estimatedUSD) ?? 0,
            byAgent: c.kindly(all: .byAgent)
        )
    }

    var totalTimeLine: String {
        Copy.Night.totalTime(NightFormatting.duration(seconds: durationSeconds))
    }

    var usdLabel: String { WorkerFormatting.usd(estimatedUSD) }
}

struct NightReport: Codable, Equatable, Sendable {
    var shiftID: String
    var isUnread: Bool
    var endedAt: String?
    var stopReason: String?
    var ready: [NightReportReadyItem]
    var needsYou: [NightReportNeedsYouItem]
    var notDone: [NightReportNotDoneItem]
    var cost: NightReportCost
    var summaryText: String?

    enum CodingKeys: String, CodingKey {
        case ready, cost
        case shiftID = "shift_id"
        case isUnread = "is_unread"
        case endedAt = "ended_at"
        case stopReason = "stop_reason"
        case needsYou = "needs_you"
        case notDone = "not_done"
        case summaryText = "summary_text"
    }

    private enum LegacyKeys: String, CodingKey {
        case reportSeen = "report_seen"
        case summary
    }

    init(
        shiftID: String = "",
        isUnread: Bool = false,
        endedAt: String? = nil,
        stopReason: String? = nil,
        ready: [NightReportReadyItem] = [],
        needsYou: [NightReportNeedsYouItem] = [],
        notDone: [NightReportNotDoneItem] = [],
        cost: NightReportCost = NightReportCost(),
        summaryText: String? = nil
    ) {
        self.shiftID = shiftID
        self.isUnread = isUnread
        self.endedAt = nonEmptyTrimmed(endedAt)
        self.stopReason = nonEmptyTrimmed(stopReason)
        self.ready = ready
        self.needsYou = needsYou
        self.notDone = notDone
        self.cost = cost
        self.summaryText = nonEmptyTrimmed(summaryText)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let legacy = try decoder.container(keyedBy: LegacyKeys.self)
        let unread: Bool
        if let explicit: Bool = c.kindly(.isUnread) {
            unread = explicit
        } else if let seen: Bool = legacy.kindly(.reportSeen) {
            unread = !seen
        } else {
            unread = false
        }
        let explicitSummary: String? = c.kindly(.summaryText)
        let legacySummary: String? = legacy.kindly(.summary)
        self.init(
            shiftID: c.kindly(.shiftID) ?? "",
            isUnread: unread,
            endedAt: c.kindly(.endedAt),
            stopReason: c.kindly(.stopReason),
            ready: c.kindly(all: .ready),
            needsYou: c.kindly(all: .needsYou),
            notDone: c.kindly(all: .notDone),
            cost: c.kindly(.cost) ?? NightReportCost(),
            summaryText: explicitSummary ?? legacySummary
        )
    }

    var countsLine: String {
        Copy.Night.reportCountsLine(ready: ready.count, needsYou: needsYou.count, notDone: notDone.count)
    }

    var reviewButtonTitle: String? {
        let count = waitingSessionIDs.count
        return count > 0 ? Copy.Night.reviewDecisions(count) : nil
    }

    var homeUnreadLine: String? {
        isUnread ? Copy.Night.homeUnreadStrip(ready: ready.count, needsYou: needsYou.count) : nil
    }

    var waitingSessionIDs: Set<String> {
        Set(needsYou.compactMap { nonEmptyTrimmed($0.sessionID) })
    }

    /// Reuses `a8`'s single `DecisionQueue`, filtered to waiting tasks from this report.
    func decisionQueue(from response: DecisionsResponse) -> DecisionQueue {
        DecisionQueue(response: response, sessionIDs: waitingSessionIDs)
    }

    /// Reuses `a8`'s single `DecisionQueue`, filtered to waiting tasks from this report.
    func decisionQueue(from items: [DecisionItem]) -> DecisionQueue {
        DecisionQueue(items: items, sessionIDs: waitingSessionIDs)
    }
}

struct NightReportSummary: Codable, Equatable, Sendable {
    var shiftID: String
    var isUnread: Bool
    var endedAt: String?
    var stopReason: String?
    var readyCount: Int
    var needsYouCount: Int
    var notDoneCount: Int
    var estimatedUSD: Double

    enum CodingKeys: String, CodingKey {
        case shiftID = "shift_id"
        case isUnread = "is_unread"
        case endedAt = "ended_at"
        case stopReason = "stop_reason"
        case readyCount = "ready_count"
        case needsYouCount = "needs_you_count"
        case notDoneCount = "not_done_count"
        case estimatedUSD = "estimated_usd"
    }

    private enum FullKeys: String, CodingKey {
        case ready, cost
        case needsYou = "needs_you"
        case notDone = "not_done"
        case reportSeen = "report_seen"
    }

    init(
        shiftID: String = "",
        isUnread: Bool = false,
        endedAt: String? = nil,
        stopReason: String? = nil,
        readyCount: Int = 0,
        needsYouCount: Int = 0,
        notDoneCount: Int = 0,
        estimatedUSD: Double = 0
    ) {
        self.shiftID = shiftID
        self.isUnread = isUnread
        self.endedAt = nonEmptyTrimmed(endedAt)
        self.stopReason = nonEmptyTrimmed(stopReason)
        self.readyCount = max(0, readyCount)
        self.needsYouCount = max(0, needsYouCount)
        self.notDoneCount = max(0, notDoneCount)
        self.estimatedUSD = finiteNonNegative(estimatedUSD) ?? 0
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let full = try decoder.container(keyedBy: FullKeys.self)
        let readyItems: [NightReportReadyItem] = full.kindly(all: .ready)
        let needsItems: [NightReportNeedsYouItem] = full.kindly(all: .needsYou)
        let notDoneItems: [NightReportNotDoneItem] = full.kindly(all: .notDone)
        let embeddedCost: NightReportCost? = full.kindly(.cost)
        let unread: Bool
        if let explicit: Bool = c.kindly(.isUnread) {
            unread = explicit
        } else if let seen: Bool = full.kindly(.reportSeen) {
            unread = !seen
        } else {
            unread = false
        }
        let explicitUSD: Double? = c.kindly(.estimatedUSD)
        self.init(
            shiftID: c.kindly(.shiftID) ?? "",
            isUnread: unread,
            endedAt: c.kindly(.endedAt),
            stopReason: c.kindly(.stopReason),
            readyCount: c.kindly(.readyCount) ?? readyItems.count,
            needsYouCount: c.kindly(.needsYouCount) ?? needsItems.count,
            notDoneCount: c.kindly(.notDoneCount) ?? notDoneItems.count,
            estimatedUSD: explicitUSD ?? embeddedCost?.estimatedUSD ?? 0
        )
    }

    var homeUnreadLine: String? {
        isUnread ? Copy.Night.homeUnreadStrip(ready: readyCount, needsYou: needsYouCount) : nil
    }

    var summaryLine: String {
        let usd = estimatedUSD > 0 ? WorkerFormatting.usd(estimatedUSD) : nil
        return Copy.Night.lastNightSummary(
            ready: readyCount,
            needsYou: needsYouCount,
            notDone: notDoneCount,
            usd: usd
        )
    }
}

// MARK: - Overview, requests, and global events

struct NightOverviewResponse: Codable, Equatable, Sendable {
    var shift: NightShift?
    var power: NightPowerStatus?
    var settings: NightSettings
    var lastReport: NightReportSummary?
    var suggestions: [RuleSuggestion]
    var nightKeepAwake: Bool
    var queuedCount: Int

    enum CodingKeys: String, CodingKey {
        case shift, power, settings, suggestions
        case lastReport = "last_report"
        case nightKeepAwake = "night_keep_awake"
        case queuedCount = "queued_count"
    }

    init(
        shift: NightShift? = nil,
        power: NightPowerStatus? = nil,
        settings: NightSettings? = nil,
        lastReport: NightReportSummary? = nil,
        suggestions: [RuleSuggestion] = [],
        nightKeepAwake: Bool = false,
        queuedCount: Int? = nil
    ) {
        self.shift = shift
        self.power = power
        self.settings = settings ?? shift.map {
            NightSettings(morningHour: $0.morningHour, diskFloorGB: $0.diskFloorGB, onlyWhenIdle: $0.onlyWhenIdle)
        } ?? NightSettings()
        self.lastReport = lastReport
        self.suggestions = suggestions
        self.nightKeepAwake = nightKeepAwake
        self.queuedCount = max(0, queuedCount ?? shift?.taskCount ?? 0)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedShift: NightShift? = c.kindly(.shift)
        self.init(
            shift: decodedShift,
            power: c.kindly(.power),
            settings: c.kindly(.settings),
            lastReport: c.kindly(.lastReport),
            suggestions: c.kindly(all: .suggestions),
            nightKeepAwake: c.kindly(.nightKeepAwake) ?? false,
            queuedCount: c.kindly(.queuedCount)
        )
    }
}

struct NightTaskCreateRequest: Encodable, Equatable, Sendable {
    let project: String
    let prompt: String
    var title: String?
    var source: NightTaskSource
    var sourceRef: String?
    var preferredAgent: String?
    var preferredModel: String?
    var agentMode: AgentMode
    var sandboxPolicy: SandboxPolicy
    var autoApprove: Bool

    enum CodingKeys: String, CodingKey {
        case project, prompt, title, source
        case sourceRef = "source_ref"
        case preferredAgent = "preferred_agent"
        case preferredModel = "preferred_model"
        case agentMode = "agent_mode"
        case sandboxPolicy = "sandbox_policy"
        case autoApprove = "auto_approve"
    }

    init(
        project: String,
        prompt: String,
        title: String? = nil,
        source: NightTaskSource = .composer,
        sourceRef: String? = nil,
        preferredAgent: String? = nil,
        agentMode: AgentMode = .agent,
        sandboxPolicy: SandboxPolicy = .workspace,
        autoApprove: Bool = true
    ) {
        self.project = project
        self.prompt = prompt
        self.title = title
        self.source = source
        self.sourceRef = sourceRef
        self.preferredAgent = preferredAgent
        self.agentMode = agentMode
        self.sandboxPolicy = sandboxPolicy
        self.autoApprove = autoApprove
    }

    /// From a message box. Whoever is chosen there does it, and where nobody is, the night finds somebody.
    init(project: String, prompt: String, worker: Worker?) {
        let agent = worker.flatMap { $0.isPhone || !$0.isOnThisMac ? nil : $0.agentID }
        self.init(project: project, prompt: prompt, preferredAgent: agent)
        preferredModel = worker?.chosenAgentModel
    }
}

struct NightTaskCreateResponse: Decodable, Equatable, Sendable {
    var id: String?
    var title: String?
    var state: NightTaskState

    enum CodingKeys: String, CodingKey {
        case id, title, state
    }

    init(id: String? = nil, title: String? = nil, state: NightTaskState = .queued) {
        self.id = nonEmptyTrimmed(id)
        self.title = nonEmptyTrimmed(title)
        self.state = state
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            id: c.kindly(.id),
            title: c.kindly(.title),
            state: (c.kindly(.state) as String?)
                .flatMap { NightTaskState(rawValue: $0) ?? .unknown } ?? .queued
        )
    }
}

struct NightReorderRequest: Encodable, Equatable, Sendable {
    let ids: [String]
}

struct NightStartRequest: Encodable, Equatable, Sendable {
    let planHash: String

    enum CodingKeys: String, CodingKey {
        case planHash = "plan_hash"
    }
}

struct NightMutationResponse: Decodable, Equatable, Sendable {
    var ok: Bool
    var shift: NightShift?
    var plan: NightPlanResponse?
    var nightKeepAwake: Bool?

    enum CodingKeys: String, CodingKey {
        case ok, shift, plan
        case nightKeepAwake = "night_keep_awake"
    }

    private enum FlatShiftKeys: String, CodingKey {
        case morningHour = "morning_hour"
        case diskFloorGB = "disk_floor_gb"
    }

    init(
        ok: Bool = true,
        shift: NightShift? = nil,
        plan: NightPlanResponse? = nil,
        nightKeepAwake: Bool? = nil
    ) {
        self.ok = ok
        self.shift = shift
        self.plan = plan
        self.nightKeepAwake = nightKeepAwake
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let flat = try decoder.container(keyedBy: FlatShiftKeys.self)
        let nestedShift: NightShift? = c.kindly(.shift)
        let looksLikeShift = flat.contains(.morningHour) || flat.contains(.diskFloorGB)
        let flatShift: NightShift? = (nestedShift == nil && looksLikeShift) ? (try? NightShift(from: decoder)) : nil
        self.init(
            ok: c.kindly(.ok) ?? true,
            shift: nestedShift ?? flatShift,
            plan: c.kindly(.plan),
            nightKeepAwake: c.kindly(.nightKeepAwake)
        )
    }
}

struct NightReportSeenResponse: Decodable, Equatable, Sendable {
    var ok: Bool
    var isUnread: Bool

    enum CodingKeys: String, CodingKey {
        case ok, seen
        case isUnread = "is_unread"
    }

    init(ok: Bool = true, isUnread: Bool = false) {
        self.ok = ok
        self.isUnread = isUnread
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(ok: c.kindly(.ok) ?? c.kindly(.seen) ?? true, isUnread: c.kindly(.isUnread) ?? false)
    }
}

enum NightEvent: Decodable, Equatable, Sendable {
    case nightUpdated
    case ruleOfferUpdated
    case unknown(String)

    private enum CodingKeys: String, CodingKey {
        case type
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let type = c.kindly(.type) ?? ""
        switch type {
        case "night_updated": self = .nightUpdated
        case "rule_offer_updated": self = .ruleOfferUpdated
        default: self = .unknown(type)
        }
    }
}

// MARK: - Formatting

enum NightFormatting {

    static func morningHour(_ hour: Int) -> String {
        let clamped = min(max(hour, 0), 23)
        if AppLanguage.current != "en" {
            let formatter = DateFormatter()
            formatter.timeZone = TimeZone(secondsFromGMT: 0)
            AppLanguage.format(formatter, english: "h:mm a", template: "jmm")
            return formatter.string(from: Date(timeIntervalSince1970: Double(clamped * 3600)))
        }
        let period = clamped >= 12 ? "PM" : "AM"
        let hour12 = clamped % 12 == 0 ? 12 : clamped % 12
        return "\(hour12):00 \(period)"
    }

    static func targetClock(from iso: String?, fallbackHour: Int) -> String {
        guard let iso, let date = TimestampFormatter.parse(iso) else {
            return morningHour(fallbackHour)
        }
        let formatter = DateFormatter()
        formatter.timeZone = extractTimeZone(from: iso) ?? .current
        AppLanguage.format(formatter, english: "h:mm a", template: "jmm")
        return formatter.string(from: date)
    }

    static func duration(seconds: Double) -> String {
        let clamped = min(max(0, finiteNonNegative(seconds) ?? 0).rounded(), Double(Int.max / 2))
        let total = Int(clamped)
        if total < 60 { return Copy.Screen.labelS("\(total)") }
        let hours = total / 3600
        let minutes = (total % 3600) / 60
        if hours == 0 { return Copy.Screen.labelMin("\(minutes)") }
        if minutes == 0 { return Copy.Screen.labelH("\(hours)") }
        return String(format: "%d h %02d min", locale: CountWords.english, hours, minutes)
    }

    private static func extractTimeZone(from iso: String) -> TimeZone? {
        if iso.hasSuffix("Z") || iso.hasSuffix("z") {
            return TimeZone(secondsFromGMT: 0)
        }
        guard iso.count >= 6 else { return nil }
        let suffix = String(iso.suffix(6))
        let sign: Int
        if suffix.hasPrefix("+") {
            sign = 1
        } else if suffix.hasPrefix("-") {
            sign = -1
        } else {
            return nil
        }
        let parts = suffix.dropFirst().split(separator: ":")
        guard parts.count == 2, let h = Int(parts[0]), let m = Int(parts[1]) else { return nil }
        return TimeZone(secondsFromGMT: sign * (h * 3600 + m * 60))
    }
}

// MARK: - View-free queue state

struct NightQueueState: Equatable, Sendable {
    struct Slice<Item: Equatable & Sendable>: Equatable, Sendable {
        let items: [Item]
        let total: Int
        let hiddenCount: Int
        let showsToggle: Bool
        let toggleTitle: String?
    }

    enum ContentState: Equatable, Sendable {
        case loading, unreachable, empty, ready, running, paused, stopping
    }

    enum PrimaryAction: Equatable, Sendable {
        case startNight(taskCount: Int, isEnabled: Bool)
        case pause
        case resume
        case reviewDecisions(count: Int)
        case addFromIssues
        case tryAgain
    }

    let isSupported: Bool
    let isReachable: Bool
    let isLoading: Bool
    let cachedDimmed: Bool
    let asOfLine: String?
    let canEditMacSettings: Bool
    let macOnlyNote: String?
    let contentState: ContentState
    let primaryAction: PrimaryAction
    let isPrimaryEnabled: Bool
    let statusLine: String
    let powerLine: String?
    /// Whether the night can run, or the one thing that is missing. The numbers stay behind it.
    let verdict: String?
    let cannotRun: Bool
    let notTouchedLine: String
    let topProblem: String?
    let homeUnreadLine: String?
    let lastReportLine: String?
    let queueSlice: Slice<NightPlanItem>
    let readySlice: Slice<NightReportReadyItem>
    let needsYouSlice: Slice<NightReportNeedsYouItem>
    let notDoneSlice: Slice<NightReportNotDoneItem>
    let canStart: Bool
    let shouldHoldAwake: Bool
    let stacksControls: Bool

    static func slice<Item: Equatable & Sendable>(
        _ items: [Item],
        isExpanded: Bool,
        cap: Int = NightLimits.visibleRowCap
    ) -> Slice<Item> {
        let total = items.count
        guard total > cap else {
            return Slice(items: items, total: total, hiddenCount: 0, showsToggle: false, toggleTitle: nil)
        }
        if isExpanded {
            return Slice(items: items, total: total, hiddenCount: 0, showsToggle: true, toggleTitle: Copy.Night.showFewer)
        }
        return Slice(
            items: Array(items.prefix(cap)),
            total: total,
            hiddenCount: total - cap,
            showsToggle: true,
            toggleTitle: Copy.Night.showAll(total)
        )
    }

    static func moveItem(in items: [NightPlanItem], fromID: String, offset: Int) -> [String] {
        var ids = items.map(\.id)
        guard let currentIndex = ids.firstIndex(of: fromID), offset != 0 else { return ids }
        let targetIndex = min(max(currentIndex + offset, 0), ids.count - 1)
        guard targetIndex != currentIndex else { return ids }
        let moved = ids.remove(at: currentIndex)
        ids.insert(moved, at: targetIndex)
        return ids
    }

    static func decisionQueue(report: NightReport?, from response: DecisionsResponse) -> DecisionQueue {
        guard let report else { return DecisionQueue(items: []) }
        return report.decisionQueue(from: response)
    }

    static func make(
        overview: NightOverviewResponse,
        plan: NightPlanResponse? = nil,
        report: NightReport? = nil,
        hasLoaded: Bool = true,
        isSupported: Bool = true,
        isReachable: Bool = true,
        asOf: String? = nil,
        problem: String? = nil,
        hasActiveWork: Bool = false,
        device: AgentInfo.Device = .this,
        isAccessibilitySize: Bool = false,
        queueExpanded: Bool = false,
        readyExpanded: Bool = false,
        needsYouExpanded: Bool = false,
        notDoneExpanded: Bool = false
    ) -> NightQueueState {
        let items = plan?.items ?? []
        let shiftState = overview.shift?.state ?? .draft
        let hasCached = overview.shift != nil || !items.isEmpty || report != nil || overview.lastReport != nil
        let isLoading = isSupported && isReachable && !hasLoaded
        let cachedDimmed = !isReachable && hasCached
        let asOfLine = cachedDimmed ? nonEmptyTrimmed(asOf).map(Copy.Night.asOf) : nil
        let taskCount = !items.isEmpty ? items.count : overview.queuedCount
        let targetLabel = NightFormatting.targetClock(
            from: overview.planTarget(with: plan),
            fallbackHour: overview.settings.morningHour
        )
        let powerAllowsStart = overview.power?.canStart ?? false
        let canStart = isSupported
            && isReachable
            && hasLoaded
            && !items.isEmpty
            && (plan?.hasPlanHash == true)
            && powerAllowsStart
            && shiftState == .draft

        let isLoadingPlan = isLoading && items.isEmpty && shiftState == .draft
        let contentState: ContentState
        if !isReachable && !hasCached {
            contentState = .unreachable
        } else if isLoadingPlan {
            contentState = .loading
        } else if shiftState == .running {
            contentState = .running
        } else if shiftState == .stopping {
            contentState = .stopping
        } else if shiftState == .paused {
            contentState = .paused
        } else if items.isEmpty && overview.queuedCount == 0 {
            contentState = .empty
        } else {
            contentState = .ready
        }

        let waitingCount = report.map { $0.waitingSessionIDs.count } ?? overview.lastReport?.needsYouCount ?? 0
        let primaryAction: PrimaryAction
        let isPrimaryEnabled: Bool
        if !isReachable {
            primaryAction = .tryAgain
            isPrimaryEnabled = true
        } else if isLoadingPlan {
            primaryAction = taskCount > 0 ? .startNight(taskCount: taskCount, isEnabled: false) : .addFromIssues
            isPrimaryEnabled = false
        } else if shiftState == .running {
            primaryAction = .pause
            isPrimaryEnabled = isSupported
        } else if shiftState == .stopping {
            primaryAction = .pause
            isPrimaryEnabled = false
        } else if shiftState == .paused {
            primaryAction = .resume
            isPrimaryEnabled = isSupported
        } else if shiftState == .unknown {
            primaryAction = taskCount > 0 ? .startNight(taskCount: taskCount, isEnabled: false) : .addFromIssues
            isPrimaryEnabled = false
        } else if shiftState == .stopped || shiftState == .completed {
            if waitingCount > 0 {
                primaryAction = .reviewDecisions(count: waitingCount)
                isPrimaryEnabled = isSupported
            } else if taskCount > 0 {
                primaryAction = .startNight(taskCount: taskCount, isEnabled: false)
                isPrimaryEnabled = false
            } else {
                primaryAction = .addFromIssues
                isPrimaryEnabled = isSupported
            }
        } else if taskCount > 0 {
            primaryAction = .startNight(taskCount: taskCount, isEnabled: canStart)
            isPrimaryEnabled = canStart
        } else if waitingCount > 0 {
            primaryAction = .reviewDecisions(count: waitingCount)
            isPrimaryEnabled = isSupported
        } else {
            primaryAction = .addFromIssues
            isPrimaryEnabled = isSupported
        }

        let statusLine: String
        if !isSupported {
            statusLine = Copy.Night.olderHelper
        } else if isLoadingPlan {
            statusLine = Copy.Night.buildingPlan
        } else if taskCount == 0 {
            statusLine = Copy.Night.emptyQueue
        } else {
            statusLine = Copy.Night.tonightSummary(tasks: taskCount, target: targetLabel, hour: overview.settings.morningHour)
        }

        let homeUnread = report?.homeUnreadLine ?? overview.lastReport?.homeUnreadLine
        let lastReportLine: String?
        if let report {
            let usd = report.cost.estimatedUSD > 0 ? report.cost.usdLabel : nil
            lastReportLine = Copy.Night.lastNightSummary(
                ready: report.ready.count,
                needsYou: report.needsYou.count,
                notDone: report.notDone.count,
                usd: usd
            )
        } else {
            lastReportLine = overview.lastReport?.summaryLine
        }

        let holdAwake = NightPowerPolicy.shouldHoldAwake(
            power: overview.power,
            hasActiveWork: hasActiveWork,
            nightKeepAwake: overview.nightKeepAwake,
            shiftState: overview.shift?.state
        )

        let topProblem: String?
        if !isSupported {
            topProblem = Copy.Night.olderHelper
        } else {
            topProblem = nonEmptyTrimmed(problem)
        }

        return NightQueueState(
            isSupported: isSupported,
            isReachable: isReachable,
            isLoading: isLoading,
            cachedDimmed: cachedDimmed,
            asOfLine: asOfLine,
            canEditMacSettings: isSupported && isReachable && device == .mac,
            macOnlyNote: (isSupported && isReachable && device == .phone) ? Copy.Night.changeOnMac : nil,
            contentState: contentState,
            primaryAction: primaryAction,
            isPrimaryEnabled: isPrimaryEnabled,
            statusLine: statusLine,
            powerLine: nonEmptyTrimmed(overview.power?.summary),
            verdict: overview.power.map { $0.canStart ? Copy.Night.canRun : ($0.reason ?? $0.summary) },
            cannotRun: overview.power?.canStart == false,
            notTouchedLine: Copy.Night.notTouchedNote,
            topProblem: topProblem,
            homeUnreadLine: homeUnread,
            lastReportLine: lastReportLine,
            queueSlice: slice(items, isExpanded: queueExpanded),
            readySlice: slice(report?.ready ?? [], isExpanded: readyExpanded),
            needsYouSlice: slice(report?.needsYou ?? [], isExpanded: needsYouExpanded),
            notDoneSlice: slice(report?.notDone ?? [], isExpanded: notDoneExpanded),
            canStart: canStart,
            shouldHoldAwake: holdAwake,
            stacksControls: isAccessibilitySize
        )
    }
}

private extension NightOverviewResponse {
    func planTarget(with plan: NightPlanResponse?) -> String? {
        plan?.morningTarget
    }
}
