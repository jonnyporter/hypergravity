import Foundation
import Testing
@testable import Shared

struct LiveActivityStateTests {
    @Test func phasePriorityAndVisibilityFollowCounts() {
        #expect(LiveState.phase(needsYou: 2, working: 3, ready: 4) == .needsYou)
        #expect(LiveState.phase(needsYou: 0, working: 3, ready: 4) == .working)
        #expect(LiveState.phase(needsYou: 0, working: 0, ready: 4) == .ready)
        #expect(LiveState.phase(needsYou: 0, working: 0, ready: 0) == .idle)

        let negative = LiveState(needsYou: -3, working: -1, ready: -2)
        #expect(negative.needsYou == 0)
        #expect(negative.working == 0)
        #expect(negative.ready == 0)
        #expect(negative.phase == .idle)
        #expect(!negative.isActive)
        #expect(!negative.shouldShow)

        let readyOnly = LiveState(needsYou: 0, working: 0, ready: 2)
        #expect(readyOnly.phase == .ready)
        #expect(!readyOnly.isActive)
        #expect(!readyOnly.shouldShow)

        let workingOnly = LiveState(needsYou: 0, working: 1, ready: 0)
        #expect(workingOnly.phase == .working)
        #expect(workingOnly.isActive)
        #expect(workingOnly.shouldShow)
    }

    @Test func decodesEpochISO8601AndUnknownPhaseSafely() throws {
        let fractionalFormatter = ISO8601DateFormatter()
        fractionalFormatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let expectedUpdated = try #require(fractionalFormatter.date(from: "2026-12-25T21:14:00.500Z"))
        let expectedStarted = try #require(ISO8601DateFormatter().date(from: "2026-12-25T21:13:12Z"))

        let fractional = try Made.decode(LiveState.self, [
            "needs_you": -1,
            "working": 2,
            "ready": 1,
            "phase": "unknown_future_phase",
            "updated_at": "2026-12-25T21:14:00.500Z",
            "started_at": "2026-12-25T21:13:12Z",
            "title": "Fix router clash",
            "body": "Runs `swift test`",
            "session_id": "abc-123",
        ])
        #expect(fractional.needsYou == 0)
        #expect(fractional.working == 2)
        #expect(fractional.ready == 1)
        #expect(fractional.phase == .working)
        #expect(fractional.updatedAt == expectedUpdated.timeIntervalSince1970)
        #expect(fractional.startedAt == expectedStarted.timeIntervalSince1970)
        #expect(fractional.title == "Fix router clash")
        #expect(fractional.body == "Runs `swift test`")
        #expect(fractional.sessionID == "abc-123")

        let numeric = try Made.decode(LiveState.self, [
            "needs_you": 1,
            "working": 0,
            "ready": 0,
            "updated_at": 1_766_706_000.25,
            "started_at": 1_766_705_952,
        ])
        #expect(numeric.phase == .needsYou)
        #expect(numeric.updatedAt == 1_766_706_000.25)
        #expect(numeric.startedAt == 1_766_705_952.0)
        #expect(numeric.startedDate == Date(timeIntervalSince1970: 1_766_705_952))
        #expect(numeric.updatedDate == Date(timeIntervalSince1970: 1_766_706_000.25))

        let badTimestamp = try Made.decode(LiveState.self, [
            "needs_you": 1,
            "updated_at": "not-a-date",
            "started_at": "   ",
        ])
        #expect(badTimestamp.updatedAt == 0)
        #expect(badTimestamp.startedAt == nil)
        #expect(badTimestamp.staleDate == nil)
    }

    @Test func countsOnlyAndDeepLinkHidePrivateTextWhenAbsent() {
        let full = LiveState(
            needsYou: 1,
            working: 2,
            ready: 3,
            phase: .needsYou,
            updatedAt: 1_766_706_000,
            startedAt: 1_766_705_952,
            title: "Rotate keys",
            body: "Deletes 4 files",
            sessionID: "550e8400-e29b-41d4-a716-446655440000"
        )
        #expect(full.deepLinkURL.absoluteString == "hypergravity://session/550e8400-e29b-41d4-a716-446655440000")

        let stripped = full.countsOnly
        #expect(stripped.needsYou == 1)
        #expect(stripped.working == 2)
        #expect(stripped.ready == 3)
        #expect(stripped.phase == .needsYou)
        #expect(stripped.updatedAt == 1_766_706_000)
        #expect(stripped.startedAt == 1_766_705_952)
        #expect(stripped.title == nil)
        #expect(stripped.body == nil)
        #expect(stripped.sessionID == nil)
        #expect(stripped.deepLinkURL.absoluteString == "hypergravity://session")

        let emptyID = LiveState(needsYou: 1, sessionID: "")
        #expect(emptyID.deepLinkURL.absoluteString == "hypergravity://session")
    }

    @Test func staleFallbackAndLabelsCoverAllPhases() {
        let base = Date(timeIntervalSince1970: 1_766_706_000)
        let working = LiveState(needsYou: 0, working: 3, ready: 1, updatedAt: base.timeIntervalSince1970, startedAt: base.timeIntervalSince1970 - 30)
        #expect(NotificationPolicy.liveHeadline(working, now: base) == "3 working")
        #expect(NotificationPolicy.liveCompactLabel(working, now: base) == "3 working")
        #expect(!working.isStale(now: base.addingTimeInterval(LiveState.staleInterval - 0.1)))
        #expect(working.isStale(now: base.addingTimeInterval(LiveState.staleInterval)))
        #expect(working.staleDate == base.addingTimeInterval(LiveState.staleInterval))
        #expect(NotificationPolicy.liveHeadline(working, now: base.addingTimeInterval(LiveState.staleInterval)) == NotificationCopy.liveStale)
        #expect(NotificationPolicy.liveCompactLabel(working, now: base.addingTimeInterval(LiveState.staleInterval)) == NotificationCopy.liveStale)

        let ready = LiveState(needsYou: 0, working: 0, ready: 2, updatedAt: base.timeIntervalSince1970)
        #expect(NotificationPolicy.liveHeadline(ready, now: base) == "2 ready")
        #expect(NotificationPolicy.liveCompactLabel(ready, now: base) == "2 ready")

        let idle = LiveState(needsYou: 0, working: 0, ready: 0, updatedAt: base.timeIntervalSince1970)
        #expect(NotificationPolicy.liveHeadline(idle, now: base) == "")
        #expect(NotificationPolicy.liveCompactLabel(idle, now: base) == NotificationCopy.appName)
    }

    @Test func reduceLivePreservesStartTimeUntilInactiveAndClearsOnIdle() {
        let t0 = Date(timeIntervalSince1970: 1_766_706_000)
        let started = NotificationPolicy.reduceLive(
            current: nil,
            needsYou: 0,
            working: 1,
            ready: 0,
            topTitle: "  Importer tests  ",
            topBody: "  Runs `pytest`  ",
            topSessionID: " s1 ",
            startedAt: nil,
            now: t0
        )
        #expect(started.phase == .working)
        #expect(started.startedAt == t0.timeIntervalSince1970)
        #expect(started.title == "Importer tests")
        #expect(started.body == "Runs `pytest`")
        #expect(started.sessionID == "s1")

        let escalated = NotificationPolicy.reduceLive(
            current: started,
            needsYou: 1,
            working: 1,
            ready: 0,
            topTitle: "Fix router clash",
            topBody: "Deletes 14 files in dist",
            topSessionID: "s2",
            startedAt: nil,
            now: t0.addingTimeInterval(45)
        )
        #expect(escalated.phase == .needsYou)
        #expect(escalated.startedAt == t0.timeIntervalSince1970)
        #expect(escalated.updatedAt == t0.addingTimeInterval(45).timeIntervalSince1970)
        #expect(escalated.title == "Fix router clash")

        let done = NotificationPolicy.reduceLive(
            current: escalated,
            needsYou: 0,
            working: 0,
            ready: 1,
            topTitle: "Fix router clash",
            topBody: "34 passed",
            topSessionID: "s2",
            startedAt: t0.timeIntervalSince1970,
            now: t0.addingTimeInterval(90)
        )
        #expect(done.phase == .ready)
        #expect(!done.shouldShow)
        #expect(done.startedAt == nil)
        #expect(done.title == nil)
        #expect(done.body == nil)
        #expect(done.sessionID == nil)
    }

    @Test func workNotificationsSelectsTopSessionAndEarliestActiveStart() throws {
        let now = Date(timeIntervalSince1970: 1_766_706_000)
        let workingEarly = try Made.session(
            "w1",
            work: try Made.work("working", "writing", "Edits importer.py", ["order": 5]),
            with: ["active_started_at": "2026-12-25T21:10:00Z"]
        )
        let waitingLate = try Made.session(
            "n1",
            work: try Made.work("needs_you", "approval", "Deletes dist", ["order": 2]),
            with: ["active_started_at": "2026-12-25T21:12:00Z"]
        )
        let waitingUrgent = try Made.session(
            "n2",
            work: try Made.work("needs_you", "approval", "Runs `swift test`", ["order": 1]),
            with: ["active_started_at": "2026-12-25T21:11:00Z"]
        )
        let readySession = try Made.session(
            "r1",
            work: try Made.work("ready", "checked", "34 passed", ["order": 0]),
            with: ["active_started_at": "2026-12-25T21:00:00Z"]
        )

        let live = WorkNotifications.liveState(
            from: [readySession, workingEarly, waitingLate, waitingUrgent],
            now: now
        )
        #expect(live.needsYou == 2)
        #expect(live.working == 1)
        #expect(live.ready == 1)
        #expect(live.phase == .needsYou)
        #expect(live.sessionID == "n2")
        #expect(live.title == "n2")
        #expect(live.body == "Runs `swift test`")
        #expect(live.startedAt == TimestampFormatter.parse("2026-12-25T21:10:00Z")?.timeIntervalSince1970)

        let legacyWaiting = try Made.session("old", work: nil, with: ["has_pending_approval": true])
        let legacyLive = WorkNotifications.liveState(from: [legacyWaiting], now: now)
        #expect(legacyLive.needsYou == 1)
        #expect(legacyLive.sessionID == "old")

        let cleared = WorkNotifications.liveState(from: [readySession], previous: live, now: now.addingTimeInterval(30))
        #expect(!cleared.shouldShow)
        #expect(cleared.phase == .ready)
        #expect(cleared.startedAt == nil)
        #expect(cleared.title == nil)
    }

    @Test func appGroupPaletteDecodesSavedSettingsAndFallsBackOnCorruptData() throws {
        let suiteName = "hypergravity.tests.widgetpalette.\(UUID().uuidString)"
        let shared = try #require(UserDefaults(suiteName: suiteName))
        defer { shared.removePersistentDomain(forName: suiteName) }

        let emptyPrimaryName = "hypergravity.tests.widgetprimary.\(UUID().uuidString)"
        let primary = try #require(UserDefaults(suiteName: emptyPrimaryName))
        defer { primary.removePersistentDomain(forName: emptyPrimaryName) }

        let appPrimaryName = "hypergravity.tests.appprimary.\(UUID().uuidString)"
        let appPrimary = try #require(UserDefaults(suiteName: appPrimaryName))
        defer { appPrimary.removePersistentDomain(forName: appPrimaryName) }

        let appStore = ColorStore(defaults: appPrimary, sharedDefaults: shared)
        appStore.settings.accent = .amber
        appStore.settings.background = .black

        let widgetStore = ColorStore(defaults: primary, sharedDefaults: shared)
        #expect(widgetStore.palette == appStore.palette)
        #expect(widgetStore.palette.background == RGB(0x000000))
        #expect(widgetStore.palette.accent == RGB(0xe6b155).readable(on: [RGB(0x000000), RGB(0x111116)], ratio: 3))

        shared.set(Data("invalid".utf8), forKey: ColorStore.key)
        #expect(ColorStore(defaults: primary, sharedDefaults: shared).palette == Palette(.original))
    }
}
