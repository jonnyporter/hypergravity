import AppIntents
import Foundation
import SwiftUI
import WidgetKit

/// Reversible widget button intent to snooze a session for one hour or bring it back.
struct SnoozeSessionIntent: AppIntent {
    static var title: LocalizedStringResource = "Snooze session" // words: draft
    static var openAppWhenRun = false
    static var isDiscoverable = false

    @Parameter(title: "Session ID") // words: draft
    var sessionID: String

    @Parameter(title: "Unsnooze") // words: draft
    var unsnooze: Bool

    init() {
        self.sessionID = ""
        self.unsnooze = false
    }

    init(sessionID: String, unsnooze: Bool = false) {
        self.sessionID = sessionID
        self.unsnooze = unsnooze
    }

    func perform() async throws -> some IntentResult {
        let store = GlanceSnapshotStore()
        // Keep snapshotStore nil so all cache writes run under the cross-process lock, never across awaits.
        let client = WidgetClient(
            credentialsStore: WidgetConnectionStore.shared,
            snapshotStore: nil
        )
        do {
            if unsnooze {
                try await client.unsnoozeSession(id: sessionID)
            } else {
                try await client.snoozeSessionOneHour(id: sessionID)
            }
        } catch {
            if GlanceWidgetDisplay.shouldRecordFailure(for: error, isMutation: true) {
                GlanceWidgetDisplay.withSnapshotLock {
                    store.recordFailure(at: Date())
                }
            }
            WidgetCenter.shared.reloadAllTimelines()
            throw error
        }

        do {
            let snapshot = try await client.fetchGlance()
            GlanceWidgetDisplay.withSnapshotLock {
                store.save(snapshot)
            }
        } catch {
            let isCancelled = error is CancellationError
            let failedAt = Date()
            GlanceWidgetDisplay.withSnapshotLock {
                guard var snapshot = store.load() ?? (isCancelled ? nil : .empty) else {
                    return
                }
                if !unsnooze {
                    snapshot = GlanceWidgetDisplay.applyingSnooze(to: snapshot, sessionID: sessionID)
                }
                if !isCancelled {
                    snapshot.recordRefreshFailure(at: failedAt)
                }
                store.save(snapshot)
            }
        }
        WidgetCenter.shared.reloadAllTimelines()
        return .result()
    }
}

/// Reversible widget button intent to pin or unpin a session using shared Keychain credentials.
struct PinSessionIntent: AppIntent {
    static var title: LocalizedStringResource = "Pin session" // words: draft
    static var openAppWhenRun = false
    static var isDiscoverable = false

    @Parameter(title: "Session ID") // words: draft
    var sessionID: String

    @Parameter(title: "Pinned") // words: draft
    var pinned: Bool

    init() {
        self.sessionID = ""
        self.pinned = false
    }

    init(sessionID: String, pinned: Bool) {
        self.sessionID = sessionID
        self.pinned = pinned
    }

    func perform() async throws -> some IntentResult {
        let cleanID = try WidgetClient.safeSessionID(sessionID)
        let store = GlanceSnapshotStore()
        let client = WidgetClient(
            credentialsStore: WidgetConnectionStore.shared,
            snapshotStore: nil
        )
        do {
            try await client.pinSession(id: cleanID, pinned: pinned)
            GlanceWidgetDisplay.withSnapshotLock {
                if var snapshot = store.load(), snapshot.top?.sessionID == cleanID {
                    snapshot.top?.pinned = pinned
                    store.save(snapshot)
                }
            }
            WidgetCenter.shared.reloadAllTimelines()
            return .result()
        } catch {
            if GlanceWidgetDisplay.shouldRecordFailure(for: error, isMutation: true) {
                GlanceWidgetDisplay.withSnapshotLock {
                    store.recordFailure(at: Date())
                }
            }
            WidgetCenter.shared.reloadAllTimelines()
            throw error
        }
    }
}

/// Refreshes the cached `GlanceSnapshot` via `GET /api/glance`, preserving `updatedAt` on failure.
struct RefreshGlanceIntent: AppIntent {
    static var title: LocalizedStringResource = "Refresh Hypergravity" // words: draft
    static var openAppWhenRun = false
    static var isDiscoverable = false

    init() {}

    func perform() async throws -> some IntentResult {
        let store = GlanceSnapshotStore()
        let client = WidgetClient(
            credentialsStore: WidgetConnectionStore.shared,
            snapshotStore: nil
        )
        do {
            let snapshot = try await client.fetchGlance()
            GlanceWidgetDisplay.withSnapshotLock {
                store.save(snapshot)
            }
            WidgetCenter.shared.reloadAllTimelines()
            return .result()
        } catch {
            if GlanceWidgetDisplay.shouldRecordFailure(for: error, isMutation: false) {
                GlanceWidgetDisplay.withSnapshotLock {
                    store.recordFailure(at: Date())
                }
            }
            WidgetCenter.shared.reloadAllTimelines()
            throw error
        }
    }
}

/// Selectable agent widget slot for `CustomAgentWidget`'s `AppIntentConfiguration`.
struct AgentWidgetSlotEntity: AppEntity {
    static var typeDisplayRepresentation: TypeDisplayRepresentation = "Agent widget" // words: draft
    static var defaultQuery = AgentWidgetSlotQuery()

    let id: String
    let title: String

    var displayRepresentation: DisplayRepresentation {
        DisplayRepresentation(title: "\(title)")
    }
}

struct AgentWidgetSlotQuery: EntityQuery {
    func entities(for identifiers: [AgentWidgetSlotEntity.ID]) async throws -> [AgentWidgetSlotEntity] {
        let widgets = GlanceSnapshotStore().load()?.widgets ?? []
        let lookup = Dictionary(widgets.map { ($0.slot, $0) }, uniquingKeysWith: { first, _ in first })
        return identifiers.compactMap { id in
            guard let widget = lookup[id] else { return nil }
            return AgentWidgetSlotEntity(id: widget.slot, title: label(for: widget))
        }
    }

    func suggestedEntities() async throws -> [AgentWidgetSlotEntity] {
        let widgets = GlanceSnapshotStore().load()?.widgets ?? []
        return widgets.map { AgentWidgetSlotEntity(id: $0.slot, title: label(for: $0)) }
    }

    func defaultResult() async -> AgentWidgetSlotEntity? {
        guard let first = GlanceSnapshotStore().load()?.widgets.first else { return nil }
        return AgentWidgetSlotEntity(id: first.slot, title: label(for: first))
    }

    private func label(for widget: AgentWidget) -> String {
        widget.title.isEmpty ? widget.slot : widget.title
    }
}

struct CustomAgentWidgetConfigurationIntent: WidgetConfigurationIntent {
    static var title: LocalizedStringResource = "Agent widget" // words: draft
    static var description: IntentDescription? = IntentDescription("Show a widget slot updated by an agent.") // words: draft

    @Parameter(title: "Slot") // words: draft
    var slot: AgentWidgetSlotEntity?

    init() {}

    init(slot: AgentWidgetSlotEntity?) {
        self.slot = slot
    }
}

/// Reads the latest App Group color settings without mutating `ColorStore.shared`.
enum GlanceWidgetPalette {
    static func current(from defaults: UserDefaults? = ColorStore.defaultSharedDefaults) -> Palette {
        guard let data = defaults?.data(forKey: ColorStore.key),
              let settings = try? JSONDecoder().decode(ColorSettings.self, from: data) else {
            return Palette(.original)
        }
        return Palette(settings)
    }
}

/// Shared layout, redaction, formatting, and timeline helpers for the iOS widgets.
enum GlanceWidgetDisplay {
    static let activeReloadInterval: TimeInterval = 15 * 60
    static let idleReloadInterval: TimeInterval = 45 * 60
    static let headerBrand = TypeStyle(face: .serif, size: 19, lineHeight: 1.1, tracking: -0.28)
    static let smallBrand = TypeStyle(face: .serif, size: 17, lineHeight: 1.1, tracking: -0.24)

    static var sampleSnapshot: GlanceSnapshot {
        GlanceSnapshot(
            updatedAt: 1_798_233_240,
            lastFailedAt: nil,
            counts: GlanceCounts(needsYou: 1, working: 2, ready: 1),
            phase: .needsYou,
            startedAt: 1_798_233_192,
            top: GlanceTopSession(
                sessionID: "550e8400-e29b-41d4-a716-446655440000",
                title: GlanceCopy.fixRouterClash,
                project: "harbor-api",
                line: GlanceCopy.waitingToRunNpmTest,
                state: "needs_you",
                why: "approval",
                pinned: false,
                atStake: false,
                fitsBanner: true,
                startedAt: 1_798_233_192
            ),
            limits: [
                WidgetLimit(
                    agentID: "claude",
                    name: "Claude Code",
                    left: 0.08,
                    resetsAt: 1_798_240_800,
                    seenAt: 1_798_233_180,
                    pace: "saving"
                ),
                WidgetLimit(
                    agentID: "codex",
                    name: "Codex",
                    left: 0.71,
                    resetsAt: 1_798_498_800,
                    seenAt: 1_798_233_180,
                    pace: "plenty"
                ),
            ],
            widgets: [
                AgentWidget(
                    slot: "route-migration",
                    form: .progress,
                    title: GlanceCopy.routeMigration,
                    value: GlanceCopy.sampleProgress,
                    progress: 0.67,
                    note: GlanceCopy.remainingInApi,
                    by: "Codex",
                    updatedAt: 1_798_233_240,
                    expiresAt: 1_798_254_840
                ),
            ],
            supportsPinLater: true
        )
    }

    static func isAccessory(_ family: WidgetFamily) -> Bool {
        switch family {
        #if os(iOS)
        case .accessoryInline, .accessoryCircular, .accessoryRectangular:
            return true
        #endif
        default:
            return false
        }
    }

    static func isLockedOrStandBy(
        family: WidgetFamily,
        redactionReasons: RedactionReasons,
        showsContainerBackground: Bool
    ) -> Bool {
        if isAccessory(family) {
            return true
        }
        return redactionReasons.contains(.privacy) || !showsContainerBackground
    }

    static func timelineDates(for snapshot: GlanceSnapshot?, now: Date = Date()) -> [Date] {
        var dates: [Date] = [now]
        if let snapshot, let staleDate = snapshot.staleDate, staleDate > now {
            dates.append(staleDate)
        }
        return Array(Set(dates)).sorted()
    }

    static func nextReloadDate(for snapshot: GlanceSnapshot?, now: Date = Date()) -> Date {
        let isActive = (snapshot?.counts.needsYou ?? 0) > 0 || (snapshot?.counts.working ?? 0) > 0
        return now.addingTimeInterval(isActive ? activeReloadInterval : idleReloadInterval)
    }

    private static let snapshotLock = NSLock()
    private static let snapshotLockURL: URL = {
        let base = FileManager.default.containerURL(
            forSecurityApplicationGroupIdentifier: GlanceSnapshotStore.defaultAppGroup
        ) ?? FileManager.default.temporaryDirectory
        return base.appendingPathComponent("glance.snapshot.lock")
    }()

    /// Serializes snapshot read-modify-write sequences across threads and extension processes.
    static func withSnapshotLock<T>(_ body: () -> T) -> T {
        snapshotLock.lock()
        defer { snapshotLock.unlock() }
        var coordError: NSError?
        var result: T?
        let coordinator = NSFileCoordinator(filePresenter: nil)
        coordinator.coordinate(writingItemAt: snapshotLockURL, options: [], error: &coordError) { _ in
            result = body()
        }
        if let result {
            return result
        }
        return body()
    }

    static func shouldRecordFailure(for error: Error, isMutation: Bool) -> Bool {
        if error is CancellationError {
            return false
        }
        if isMutation,
           let status = (error as? WidgetClientError)?.statusCode,
           (400...499).contains(status),
           status != 401,
           status != 403 {
            return false
        }
        return true
    }

    static func applyingSnooze(to snapshot: GlanceSnapshot, sessionID: String) -> GlanceSnapshot {
        let cleanID = sessionID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanID.isEmpty, let top = snapshot.top, top.sessionID == cleanID else {
            return snapshot
        }
        var next = snapshot
        switch top.state.trimmingCharacters(in: .whitespacesAndNewlines) {
        case "needs_you":
            next.counts.needsYou = max(0, next.counts.needsYou - 1)
        case "working":
            next.counts.working = max(0, next.counts.working - 1)
        case "ready":
            next.counts.ready = max(0, next.counts.ready - 1)
        default:
            break
        }
        next.top = nil
        next.phase = next.counts.phase
        if next.counts.needsYou == 0 && next.counts.working == 0 {
            next.startedAt = nil
        }
        return next
    }

    static func selectWidget(from snapshot: GlanceSnapshot?, slotID: String?) -> AgentWidget? {
        guard let widgets = snapshot?.widgets, !widgets.isEmpty else { return nil }
        if let slotID, !slotID.isEmpty {
            return widgets.first(where: { $0.slot == slotID })
        }
        return widgets.first
    }

    static func inlineSummary(_ counts: GlanceCounts) -> String {
        var parts: [String] = []
        if counts.needsYou > 0 { parts.append(GlanceCopy.needsYou(counts.needsYou)) }
        if counts.working > 0 { parts.append(GlanceCopy.working(counts.working)) }
        if parts.isEmpty, counts.ready > 0 {
            parts.append(GlanceCopy.ready(counts.ready))
        }
        return parts.isEmpty ? GlanceCopy.noSessions : parts.joined(separator: ", ")
    }

    static func primaryCount(_ counts: GlanceCounts) -> Int? {
        if counts.needsYou > 0 { return counts.needsYou }
        if counts.working > 0 { return counts.working }
        if counts.ready > 0 { return counts.ready }
        return nil
    }

    static func livePhase(for status: AgentWidgetStatus?) -> LiveState.Phase {
        switch status {
        case .waiting: return .needsYou
        case .ready: return .ready
        case .working: return .working
        case .done, .failed, .none: return .idle
        }
    }

    static func formatTime(_ date: Date) -> String {
        GlanceSnapshot.defaultTimeString(date)
    }

    static func formatReset(_ date: Date, now: Date = Date()) -> String {
        if Calendar.current.isDate(date, inSameDayAs: now) || date.timeIntervalSince(now) < 18 * 3600 {
            return formatTime(date)
        }
        let formatter = DateFormatter()
        formatter.locale = AppLanguage.locale
        formatter.dateFormat = "EEEE"
        return formatter.string(from: date)
    }

    static func formatCompactReset(_ date: Date, now: Date = Date()) -> String {
        if Calendar.current.isDate(date, inSameDayAs: now) || date.timeIntervalSince(now) < 18 * 3600 {
            return formatTime(date)
        }
        let formatter = DateFormatter()
        formatter.locale = AppLanguage.locale
        formatter.dateFormat = "EEE"
        return formatter.string(from: date)
    }

    static func compactLimitLine(_ limit: WidgetLimit, now: Date = Date()) -> String {
        let base = "\(limit.name) \(limit.percentLeft)%"
        guard let resetsDate = limit.resetsDate else { return base }
        return "\(base) (\(formatCompactReset(resetsDate, now: now)))"
    }
}

/// Outlined button label matching the app's quiet button style inside widgets.
struct WidgetOutlineLabel: View {
    let title: String
    let palette: Palette

    var body: some View {
        Text(verbatim: title)
            .type(.monoSmall)
            .foregroundStyle(palette.ink.color)
            .lineLimit(1)
            .minimumScaleFactor(0.8)
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .overlay(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .strokeBorder(palette.rule.color, lineWidth: 1)
            )
    }
}
