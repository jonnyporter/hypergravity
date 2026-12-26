import ActivityKit
import Combine
import Foundation

/// Empty attributes type matched by the relay's `attributes-type` for remote starts.
///
/// Mirrors `ios/HypergravityWidgets/HypergravityActivityAttributes.swift` because the app and
/// widget extension build as separate modules.
struct HypergravityActivityAttributes: ActivityAttributes, Hashable, Sendable {
    typealias ContentState = LiveState
}

/// Lock-protected storage so `deinit` can cancel tasks without touching `@MainActor` state.
private final class ActivityTaskStore: @unchecked Sendable {
    enum Slot {
        case activityUpdates
        case pushToken
        case activityState
        case pushToStart
    }

    private let lock = NSLock()
    private var slots: [Slot: Task<Void, Never>] = [:]
    private var cleanupTasks: [UUID: Task<Void, Never>] = [:]

    func replace(_ slot: Slot, with task: Task<Void, Never>?) {
        lock.lock()
        let previous = slots[slot]
        if let task {
            slots[slot] = task
        } else {
            slots.removeValue(forKey: slot)
        }
        lock.unlock()
        previous?.cancel()
    }

    func has(_ slot: Slot) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return slots[slot] != nil
    }

    func addCleanup(id: UUID, task: Task<Void, Never>) {
        lock.lock()
        cleanupTasks[id] = task
        lock.unlock()
    }

    func removeCleanup(id: UUID) {
        lock.lock()
        cleanupTasks.removeValue(forKey: id)
        lock.unlock()
    }

    func cancelAll() {
        lock.lock()
        let toCancel = Array(slots.values) + Array(cleanupTasks.values)
        slots.removeAll()
        cleanupTasks.removeAll()
        lock.unlock()
        for task in toCancel {
            task.cancel()
        }
    }
}

/// Manages the active Lock Screen Live Activity and reports ActivityKit push tokens.
@MainActor
final class LiveActivityController: ObservableObject {
    @Published private(set) var pushToken: String?
    @Published private(set) var pushToStartToken: String?
    @Published private(set) var isActive = false

    var onPushToken: ((String?) -> Void)?
    var onPushToStartToken: ((String?) -> Void)?

    private var currentActivity: Activity<HypergravityActivityAttributes>?
    private var activityGeneration: UInt64 = 0
    private var endingActivityIDs: Set<String> = []
    private let tasks = ActivityTaskStore()
    private var isStarted = false

    deinit {
        tasks.cancelAll()
    }

    func start() {
        guard !isStarted else { return }
        isStarted = true

        attachToExistingActivities()

        let task = Task { [weak self] in
            for await activity in Activity<HypergravityActivityAttributes>.activityUpdates {
                guard !Task.isCancelled, let self else { break }
                self.observe(activity)
            }
        }
        tasks.replace(.activityUpdates, with: task)

        if #available(iOS 17.2, *) {
            observePushToStartToken()
        }
    }

    func stop() {
        isStarted = false
        tasks.cancelAll()
    }

    /// Redraw existing activities even if all counts stayed the same.
    func refreshLanguage() async {
        for activity in Activity<HypergravityActivityAttributes>.activities where Self.isLive(activity.activityState) {
            await activity.update(activity.content)
        }
    }

    func sync(with state: LiveState) async {
        if !state.shouldShow {
            await end()
            return
        }

        guard ActivityAuthorizationInfo().areActivitiesEnabled else {
            return
        }

        let content = ActivityContent(state: state, staleDate: state.staleDate)
        if let existing = liveActivity() {
            if currentActivity?.id != existing.id {
                observe(existing)
            }
            if existing.content.state == state && existing.content.staleDate == content.staleDate {
                return
            }
            await existing.update(content)
            return
        }

        do {
            let activity = try Activity.request(
                attributes: HypergravityActivityAttributes(),
                content: content,
                pushType: .token
            )
            observe(activity)
        } catch {
            // ActivityKit rejects foreground-only requests in background or when disabled by policy.
        }
    }

    func end() async {
        var targets = Activity<HypergravityActivityAttributes>.activities
        if let currentActivity, !targets.contains(where: { $0.id == currentActivity.id }) {
            targets.append(currentActivity)
        }

        let endedIDs = Set(targets.map(\.id))
        let startGeneration = activityGeneration
        endingActivityIDs.formUnion(endedIDs)
        defer { endingActivityIDs.subtract(endedIDs) }

        let finalContent = ActivityContent(state: LiveState.empty, staleDate: nil)
        for activity in targets where Self.isLive(activity.activityState) {
            await activity.end(finalContent, dismissalPolicy: .immediate)
        }

        if let current = currentActivity,
           activityGeneration != startGeneration || (!endedIDs.contains(current.id) && Self.isLive(current.activityState)) {
            return
        }
        clearCurrentActivity()
    }

    private func attachToExistingActivities() {
        let live = Activity<HypergravityActivityAttributes>.activities.filter {
            Self.isLive($0.activityState) && !endingActivityIDs.contains($0.id)
        }
        guard let keeper = live.max(by: Self.isLowerPriority) else {
            clearCurrentActivity()
            return
        }
        let extras = live.filter { $0.id != keeper.id }
        observe(keeper)
        if !extras.isEmpty {
            endDuplicates(extras)
        }
    }

    private func liveActivity() -> Activity<HypergravityActivityAttributes>? {
        if let currentActivity,
           Self.isLive(currentActivity.activityState),
           !endingActivityIDs.contains(currentActivity.id) {
            return currentActivity
        }
        return Activity<HypergravityActivityAttributes>.activities
            .filter { Self.isLive($0.activityState) && !endingActivityIDs.contains($0.id) }
            .max(by: Self.isLowerPriority)
    }

    private func observe(_ activity: Activity<HypergravityActivityAttributes>) {
        guard Self.isLive(activity.activityState), !endingActivityIDs.contains(activity.id) else {
            return
        }

        if currentActivity?.id == activity.id, tasks.has(.pushToken), tasks.has(.activityState) {
            if let existing = activity.pushToken {
                recordPushToken(Self.hexString(existing))
            }
            return
        }

        let previous = currentActivity
        if let previous,
           previous.id != activity.id,
           Self.isLive(previous.activityState),
           !endingActivityIDs.contains(previous.id),
           Self.isLowerPriority(activity, than: previous) {
            endDuplicates([activity])
            return
        }

        activityGeneration &+= 1
        currentActivity = activity
        isActive = true
        let activityID = activity.id

        let tokenTask = Task { [weak self] in
            for await tokenData in activity.pushTokenUpdates {
                guard !Task.isCancelled, let self, self.currentActivity?.id == activityID else { break }
                self.recordPushToken(Self.hexString(tokenData))
            }
        }
        tasks.replace(.pushToken, with: tokenTask)

        let stateTask = Task { [weak self] in
            for await state in activity.activityStateUpdates {
                guard !Task.isCancelled, let self, self.currentActivity?.id == activityID else { break }
                if Self.isLive(state) {
                    self.isActive = true
                } else {
                    self.clearCurrentActivity()
                    break
                }
            }
        }
        tasks.replace(.activityState, with: stateTask)

        if let previous, previous.id != activity.id, Self.isLive(previous.activityState) {
            endDuplicates([previous])
        }
        recordPushToken(activity.pushToken.map(Self.hexString))
    }

    private func endDuplicates(_ extras: [Activity<HypergravityActivityAttributes>]) {
        let toEnd = extras.filter { Self.isLive($0.activityState) && !endingActivityIDs.contains($0.id) }
        guard !toEnd.isEmpty else { return }
        let ids = Set(toEnd.map(\.id))
        endingActivityIDs.formUnion(ids)
        let cleanupID = UUID()
        let finalContent = ActivityContent(state: LiveState.empty, staleDate: nil)
        let task = Task { [weak self] in
            defer {
                self?.endingActivityIDs.subtract(ids)
                self?.tasks.removeCleanup(id: cleanupID)
            }
            for extra in toEnd where Self.isLive(extra.activityState) {
                if Task.isCancelled { break }
                await extra.end(finalContent, dismissalPolicy: .immediate)
            }
        }
        tasks.addCleanup(id: cleanupID, task: task)
    }

    @available(iOS 17.2, *)
    private func observePushToStartToken() {
        if let existing = Activity<HypergravityActivityAttributes>.pushToStartToken {
            recordPushToStartToken(Self.hexString(existing))
        }
        let task = Task { [weak self] in
            for await tokenData in Activity<HypergravityActivityAttributes>.pushToStartTokenUpdates {
                guard !Task.isCancelled, let self else { break }
                self.recordPushToStartToken(Self.hexString(tokenData))
            }
        }
        tasks.replace(.pushToStart, with: task)
    }

    private func clearCurrentActivity() {
        tasks.replace(.pushToken, with: nil)
        tasks.replace(.activityState, with: nil)
        currentActivity = nil
        isActive = false
        recordPushToken(nil)
    }

    private func recordPushToken(_ hex: String?) {
        guard pushToken != hex else { return }
        pushToken = hex
        onPushToken?(hex)
    }

    private func recordPushToStartToken(_ hex: String?) {
        guard pushToStartToken != hex else { return }
        pushToStartToken = hex
        onPushToStartToken?(hex)
    }

    private static func isLive(_ state: ActivityState) -> Bool {
        state == .active || state == .stale
    }

    private static func isLowerPriority(
        _ lhs: Activity<HypergravityActivityAttributes>,
        than rhs: Activity<HypergravityActivityAttributes>
    ) -> Bool {
        let lhsActive = lhs.activityState == .active
        let rhsActive = rhs.activityState == .active
        if lhsActive != rhsActive { return !lhsActive && rhsActive }
        let lhsUpdated = lhs.content.state.updatedAt
        let rhsUpdated = rhs.content.state.updatedAt
        if lhsUpdated != rhsUpdated { return lhsUpdated < rhsUpdated }
        let lhsHasToken = lhs.pushToken != nil
        let rhsHasToken = rhs.pushToken != nil
        if lhsHasToken != rhsHasToken { return !lhsHasToken && rhsHasToken }
        return false
    }

    private static func hexString(_ data: Data) -> String {
        data.map { String(format: "%02x", $0) }.joined()
    }
}
