import ApplicationServices
import Foundation
import Testing
@testable import HandsKit

@MainActor final class TestScreen: ScreenSource, ScreenGuard, OwnerInputSink {
    var inputs: [OwnerInput.Action] = []
    var refusal: ScreenFailure?
    var releases = 0
    func release() { releases += 1 }

    func perform(_ input: OwnerInput) throws {
        if let refusal { throw refusal }
        inputs.append(try input.action(in: CGRect(x: 0, y: 0, width: 801, height: 601)))
    }

    var captureFailure: ScreenFailure? { frames.failure }
    var failure: ScreenFailure?
    var shown = false
    var began = false
    var stopped = false
    var onStop: (() -> Void)?
    var frames = Latest<Data>()
    var duringRead: (() -> Void)?

    func show(control: Bool, stop: @escaping () -> Void) throws {
        try check()
        shown = true
        onStop = stop
    }

    func check() throws { if let failure { throw failure } }
    func hide() { shown = false }
    func start() async throws {
        #expect(shown)
        began = true
    }

    func next(level: Int) async throws -> Data? {
        duringRead?()
        return try frames.take()
    }

    func stop() { stopped = true }
}

@MainActor @Suite struct ScreenOwnerTests {
    private let start = ScreenOwner.Request(id: 1, do: "start", codec: "hevc", mode: "see", level: nil)
    private let next = ScreenOwner.Request(id: 2, do: "next", codec: nil, mode: nil, level: 0)

    @Test func onlyWakeAnAuthorizedMacAndReleaseBothAssertions() async throws {
        for end in ["locked", "denied", "asleep", "lockDuringWake", "stop"] {
            var took: [DisplayPower.Purpose] = []
            var released: [UInt32] = []
            var sleeping = true
            let power = DisplayPower(take: { purpose in
                if purpose == .stayOn && end == "denied" { throw ScreenFailure.unavailable }
                took.append(purpose)
                return UInt32(took.count)
            }, release: { released.append($0) })
            do {
                try await power.start(check: {
                    if end == "locked" || end == "lockDuringWake" && !took.isEmpty { throw ScreenFailure.locked }
                }, asleep: {
                    defer { sleeping = false }
                    return end == "asleep" && sleeping
                })
                #expect(end == "asleep" || end == "stop")
                #expect(took == [.wake, .stayOn] && released.isEmpty)
                power.stop()
            } catch let failure as ScreenFailure {
                #expect(failure == (end == "denied" ? .unavailable : .locked))
            }
            if end == "locked" { #expect(took.isEmpty) }
            if end == "denied" { #expect(took == [.wake]) }
            if end == "lockDuringWake" { #expect(took == [.wake, .stayOn]) }
            power.stop()
            #expect(released == (1..<(UInt32(took.count) + 1)).reversed().map { $0 })
        }
    }

    @Test func showsOnlyChangesAndStopsBeforeReturningALockedFrame() async {
        let fake = TestScreen(), heard = Heard<Data>()
        let owner = ScreenOwner(guardAtMac: fake, make: { _ in fake }, write: heard.add)
        await owner.handle(start)
        #expect(fake.shown && fake.began)
        await owner.handle(next)
        fake.frames.put(Data([1]))
        fake.frames.put(Data([2]))
        await owner.handle(next)
        fake.frames.put(Data([3]))
        fake.duringRead = { [weak fake] in fake?.failure = .locked }
        await owner.handle(next)
        #expect(fake.stopped && !fake.shown)
        #expect(heard.all.map { String(decoding: $0, as: UTF8.self).trimmingCharacters(in: .newlines) } == [
            #"{"id":1,"ok":{"done":true}}"#, #"{"id":2,"ok":{"idle":true}}"#,
            #"{"id":2,"ok":{"frame":"Ag=="}}"#, #"{"event":"ended","reason":"locked"}"#,
        ])
    }

    @Test func cannotBeginLockedAndStopsOnLostPermissionEvenWhenIdle() async {
        let fake = TestScreen()
        fake.failure = .locked
        let denied = ScreenOwner(guardAtMac: fake, make: { _ in fake }, write: { _ in })
        await denied.handle(start)
        #expect(!fake.began && !fake.shown)
        let live = TestScreen()
        let owner = ScreenOwner(guardAtMac: live, make: { _ in live }, write: { _ in })
        await owner.handle(start)
        live.failure = .permission
        owner.poll()
        #expect(live.stopped && !live.shown)
    }

    @Test func streamFailureEndsControlWhileThePhoneIsStillDecoding() async {
        let fake = TestScreen()
        let owner = ScreenOwner(guardAtMac: fake, make: { _ in fake }, events: fake, write: { _ in })
        await owner.handle(.init(id: 1, do: "start", codec: "h264", mode: "control", level: nil))
        fake.frames.put(Data([1]))
        await owner.handle(next)
        fake.frames.fail(.permission)
        owner.poll()
        #expect(fake.stopped && !fake.shown)
        await owner.handle(.init(id: 3, do: "input", codec: nil, mode: nil, level: nil, input: OwnerInput(kind: "key", key: "return")))
        #expect(fake.inputs.isEmpty)
    }

    @Test func escapeNeedsThreeSeparatePressesAndTheMarkStopsLocally() async {
        var keys = EscapePresses()
        for i in 0..<6 {
            let ended = keys.stop(pressed: i == 0 || (2...4).contains(i), now: Double(i) / 10)
            #expect(!ended)
        }
        let third = keys.stop(pressed: true, now: 0.6)
        #expect(third)
        let fake = TestScreen()
        let owner = ScreenOwner(guardAtMac: fake, make: { _ in fake }, write: { _ in })
        await owner.handle(start)
        fake.onStop?()
        #expect(fake.stopped && !fake.shown)
    }

    @Test func textChecksEachEightLettersAndStopsAtTheNextSecureField() {
        var checked: [Int] = []
        var sent = ""
        let text = String(repeating: "é", count: 64)
        OwnerEvents.type(text, checking: { checked.append(sent.count) }) { sent += $0 }
        #expect(sent == text)
        #expect(checked == [0, 8, 16, 24, 32, 40, 48, 56])
        sent = ""
        #expect(throws: ScreenFailure.secure) {
            try OwnerEvents.type(text, checking: {
                if sent.count == 8 { throw ScreenFailure.secure }
            }) { sent += $0 }
        }
        #expect(sent.count == 8)
    }

    @Test func unknownTargetsAreAllowedUnlessSomethingElseProtectsThem() {
        #expect(!OwnerEvents.protected(secureInput: false, app: nil, subrole: nil))
        #expect(!OwnerEvents.protected(secureInput: false, app: "canvas", subrole: ""))
        #expect(OwnerEvents.protected(secureInput: true, app: nil, subrole: nil))
        #expect(OwnerEvents.protected(secureInput: false, app: "browser", subrole: kAXSecureTextFieldSubrole))
        for app in ["com.apple.SecurityAgent", "com.apple.LocalAuthentication.UIAgent", "com.apple.TCCUIService"] {
            #expect(OwnerEvents.protected(secureInput: false, app: app, subrole: nil))
        }
    }

    @Test func secureInputAndALateCancelLeaveTheSessionOpen() async {
        let fake = TestScreen(), heard = Heard<Data>()
        let owner = ScreenOwner(guardAtMac: fake, make: { _ in fake }, events: fake, write: heard.add)
        await owner.handle(.init(id: 1, do: "start", codec: "h264", mode: "control", level: nil))
        fake.frames.put(Data([1]))
        await owner.handle(next)
        let tap = ScreenOwner.Request(id: 3, do: "input", codec: nil, mode: nil, level: nil,
                                      input: OwnerInput(kind: "tap", at: [0, 0]))
        fake.refusal = .secure
        await owner.handle(tap)
        #expect(fake.inputs.isEmpty && fake.shown)
        #expect(String(decoding: heard.all.last ?? Data(), as: UTF8.self).contains(#""refused":"secure""#))
        await owner.handle(.init(id: 3, do: "cancel", codec: nil, mode: nil, level: nil))
        fake.refusal = nil
        await owner.handle(tap)
        #expect(fake.inputs.count == 1 && !fake.stopped)
        fake.onStop?()
    }

    @Test func dragFollowsTheFingerAndAlwaysReleases() async {
        for end in ["finger", "secure", "cancel", "stop", "locked", "pipe", "idle", "other"] {
            let fake = TestScreen()
            let owner = ScreenOwner(guardAtMac: fake, make: { _ in fake }, events: fake, write: { _ in })
            await owner.handle(.init(id: 1, do: "start", codec: "hevc", mode: "control", level: nil))
            fake.frames.put(Data([1]))
            await owner.handle(next)
            func input(_ kind: String, _ point: [Double]) async {
                await owner.handle(.init(id: 3, do: "input", codec: nil, mode: nil, level: nil,
                                         input: OwnerInput(kind: kind, at: point)))
            }
            await input("dragMove", [1, 1])
            await input("dragStart", [0, 0])
            await input("dragMove", [0.25, 1])
            #expect(fake.inputs == [.dragStart(.zero), .dragMove(CGPoint(x: 200, y: 600))])
            #expect(fake.releases == 0)
            switch end {
            case "finger":
                await input("dragEnd", [1, 0])
                #expect(fake.inputs.last == .dragEnd(CGPoint(x: 800, y: 0)))
            case "secure":
                fake.refusal = .secure
                await input("dragMove", [1, 1])
                fake.refusal = nil
                #expect(fake.shown)
            case "cancel": await owner.handle(.init(id: 3, do: "cancel", codec: nil, mode: nil, level: nil))
            case "stop": fake.onStop?()
            case "locked":
                fake.failure = .locked
                owner.poll()
            case "pipe": owner.close()
            case "idle":
                owner.poll(now: .now + .seconds(5))
                #expect(fake.shown)
            default: await input("double", [0, 0])
            }
            #expect(fake.releases == 1)
            let count = fake.inputs.count
            await input("dragEnd", [0.5, 0.5])
            owner.close()
            #expect(fake.inputs.count == count && fake.releases == 1)
        }
    }

    @Test func ownerInputNeedsControlAVisiblePictureAndAnUnlockedDesktop() async {
        for mode in ["see", "control"] {
            let fake = TestScreen()
            let owner = ScreenOwner(guardAtMac: fake, make: { _ in fake }, events: fake, write: { _ in })
            await owner.handle(.init(id: 1, do: "start", codec: "h264", mode: mode, level: nil))
            fake.frames.put(Data([1]))
            await owner.handle(next)
            let press = ScreenOwner.Request(id: 3, do: "input", codec: nil, mode: nil, level: nil,
                                            input: OwnerInput(kind: "right", at: [0.25, 1]))
            await owner.handle(press)
            fake.failure = .locked
            await owner.handle(press)
            #expect(fake.stopped)
            let expected: [OwnerInput.Action] = mode == "see" ? [] : [.tap(CGPoint(x: 200, y: 600), right: true)]
            #expect(fake.inputs == expected)
        }
    }

    @Test func inputIsBoundedToTheDisplayedDesktop() throws {
        let area = CGRect(x: 0, y: 0, width: 101, height: 51)
        let double = OwnerInput(kind: "double", at: [0, 0], modifiers: ["shift", "cmd"])
        #expect(try double.action(in: area) == .tap(.zero, right: false, count: 2, flags: [.maskCommand, .maskShift]))
        #expect(try OwnerInput(kind: "tap", at: [0, 0]).action(in: area) == .tap(.zero, right: false))
        let drag = OwnerInput(kind: "drag", at: [0, 0], to: [0.75, 0.5])
        #expect(try drag.action(in: area) == .drag(.zero, CGPoint(x: 75, y: 25)))
        #expect(try OwnerInput(kind: "scroll", at: [0, 0], dy: -12).action(in: area) == .scroll(.zero, -12))
        #expect(try OwnerInput(kind: "text", text: "hé").action(in: area) == .type("hé"))
        let button = try Key(name: "shift+tab")
        #expect(try OwnerInput(kind: "key", key: "shift+tab").action(in: area) == .key(button))
        for bad in [OwnerInput(kind: "tap", at: [0, 0], modifiers: ["cmd", "cmd"]),
                    OwnerInput(kind: "dragMove", at: [0, 0], modifiers: ["shift"]),
                    OwnerInput(kind: "double", at: [0, 0], modifiers: ["ctrl"]),
                    OwnerInput(kind: "tap", at: [-1, 0]), OwnerInput(kind: "scroll", at: [0, 0], dy: .max),
                    OwnerInput(kind: "drag", at: [1, 0], to: [0, .nan]), OwnerInput(kind: "key", key: "return return"),
                    OwnerInput(kind: "text", text: "first\nsecond"), OwnerInput(kind: "press")] {
            #expect(throws: ScreenFailure.self) { try bad.action(in: area) }
        }
        #expect(OwnerEvents.marker != Events.mark)
    }

    @Test func lowerRateAndSizeTogether() {
        let levels = ScreenQuality.levels
        #expect(levels.map { $0.size(5120, 2880).0 } == [1920, 1280, 800])
        #expect(levels.map { $0.size(5120, 2880).1 } == [1080, 720, 450])
        #expect(levels.map { $0.fps } == [30, 18, 9])
        #expect(levels[0].rate > levels[1].rate && levels[1].rate > levels[2].rate)
    }
}
