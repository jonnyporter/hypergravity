import AppKit
import Testing
@testable import HandsKit

@MainActor @Suite struct PointerTests {
    private let main = CGRect(x: 0, y: 0, width: 1440, height: 900)
    private let visible = CGRect(x: 0, y: 60, width: 1440, height: 810)

    @Test func usesTheRightDisplayAndAvoidsTheDock() {
        let screen = PointerScreen(frame: main, visible: visible, top: 900)
        #expect(screen.local(CGPoint(x: 30, y: 70)) == CGPoint(x: 30, y: 830))
        let window = CGRect(x: 300, y: 210, width: 450, height: 600)
        let at = screen.beside(window)
        #expect(at.x > window.maxX && screen.visible.contains(at))
        let full = screen.beside(main)
        #expect(screen.visible.insetBy(dx: 30, dy: 30).contains(full))
        let left = CGRect(x: -1920, y: 100, width: 1920, height: 1080)
        let other = PointerScreen(frame: left, visible: left, top: 900)
        let point = CGPoint(x: -50, y: -210)
        #expect(other.frame.contains(point) && !screen.frame.contains(point))
        #expect(other.local(point) == CGPoint(x: 1870, y: 1010))
        #expect(screen.beside(left) == screen.beside(nil))
        #expect(Pointer.level < NSWindow.Level.modalPanel.rawValue)
        #expect(Pointer.level > NSWindow.Level.floating.rawValue)
    }

    @Test func motionByDistance() {
        #expect(Pointer.milliseconds(20, batch: false, reduced: false) == 123)
        #expect(Pointer.milliseconds(300, batch: false, reduced: false) == 170)
        #expect(Pointer.milliseconds(5000, batch: false, reduced: false) == 280)
        #expect(Pointer.milliseconds(5000, batch: true, reduced: false) == 22)
        #expect(Pointer.milliseconds(5000, batch: false, reduced: true) == 0)
        #expect(Pointer.milliseconds(5000, batch: true, reduced: true) == 0)
    }

    /// A new warp in any step must fail here, even if that control only exists in a real app.
    @Test func onlyTheOldShortcutCanMoveTheMouse() throws {
        let kit = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().appendingPathComponent("Sources/HandsKit")
        let files = try #require(FileManager.default.enumerator(at: kit, includingPropertiesForKeys: nil))
        var warps: [String] = [], associations: [String] = []
        for case let file as URL in files where file.pathExtension == "swift" {
            let source = try String(contentsOf: file, encoding: .utf8)
            let name = file.lastPathComponent
            for _ in source.matches(of: /CGWarpMouseCursorPosition/) { warps.append(name) }
            for _ in source.matches(of: /CGAssociateMouseAndMouseCursorPosition/) { associations.append(name) }
            #expect(!source.contains("CGDisplayMoveCursorToPoint"))
            // Screen sharing posts the owner's own events. All desk events go to a single pid.
            if name != "OwnerInput.swift" {
                #expect(!source.contains(/\.post\s*\(\s*tap\s*:|CGEventPost\s*\(/))
            }
        }
        #expect(warps == ["ShortcutPointer.swift"])
        #expect(associations == ["ShortcutPointer.swift"])
    }

    /// Same window and work in both runs. Only the live run travels and checks the mark again at the destination.
    private nonisolated static func write(_ target: CGPoint, watch: Watch, pointer: Pointer?) throws -> Bool {
        let frame = CGRect(x: 0, y: 0, width: 1440, height: 900)
        let window = Windows.Window(number: 1, element: .app(1), title: "Form", frame: frame, isModal: false, isMinimised: false, isMain: true)
        let state = WindowState(app: AppName(id: "a", name: "A"), window: 1, title: "Form", size: [1440, 900], states: [], things: [], more: 0, others: [])
        let view = Desk.View(window: window, top: .app(1), topFrame: frame, id: 1, state: state, found: [:], secrets: [], scroller: nil, silent: [])
        let before = Stage(watch: watch, mayLift: { _ in false }).now()
        let deed = Desk.Deed(mark: state.makeMark())
        var checked = false
        let grip = Desk.Grip(session: "a", view: view, before: before, watch: watch, pointer: pointer, action: "write", confirm: { mark in
            checked = state.makeMark() == mark && deed.target == target && !deed.hasBegun
        }, deed: deed)
        try watch.way("a").point(legacy: { throw Trouble(.notPossible, "Unexpected mouse movement.") }, live: {
            try grip.arrive(at: target, batch: true)
        })
        try grip.begin()
        return checked && deed.hasBegun
    }

    @Test func movesBeforeActingAndShortensTheEntirePlan() async throws {
        let senses = FakeSenses(), screen = PointerScreen(frame: main, visible: visible, top: 900)
        let canvas = CALayer()
        canvas.frame = main
        let art = PointerArt(on: canvas, scale: 2)
        let pointer = Pointer(senses: senses, surfaces: [.init(screen: screen, art: art, panel: nil)])
        let watch = Watch(senses: senses, tell: { _ in })
        let targets = (0..<20).map { CGPoint(x: $0.isMultiple(of: 2) ? 30 : 1340, y: 44 + $0 * 21) }
        watch.begin("a")
        let baseline = ContinuousClock.now
        for target in targets {
            let checked = try await Task.detached { try Self.write(target, watch: watch, pointer: nil) }.value
            #expect(!checked)
        }
        let ordinary = (ContinuousClock.now - baseline) / .milliseconds(1) / Double(targets.count)
        watch.begin("a", live: true)
        pointer.show("a", idle: true)
        let start = ContinuousClock.now
        for target in targets {
            let checked = try await Task.detached { try Self.write(target, watch: watch, pointer: pointer) }.value
            #expect(checked)
            #expect(art.arrow.position == screen.local(target))
            #expect(art.arrow.animation(forKey: "move") == nil)
            #expect(!art.writing.isHidden)
            pointer.rest("a")
            #expect(art.writing.isHidden && art.glow.animationKeys() == nil)
        }
        let elapsed = (ContinuousClock.now - start) / .milliseconds(1)
        let average = elapsed / Double(targets.count)
        print("Live pointer, \(targets.count) steps without a window, \(average) ms per step, baseline \(ordinary) ms, extra \(average - ordinary) ms")
        #expect(average >= Double(Pointer.milliseconds(1310, batch: true, reduced: false)) && average <= 60)
        #expect(average - ordinary <= 60)
        let began = ContinuousClock.now
        try await Task.detached {
            try pointer.travel(to: targets[0], batch: false, session: "a", watch: watch)
        }.value
        #expect(ContinuousClock.now - began >= .milliseconds(280))
        CATransaction.begin()
        try pointer.action("press", at: targets[0], session: "a")
        #expect(art.ring.position == art.arrow.position)
        #expect(art.ring.animation(forKey: "expand") != nil)
        #expect(art.ring.animation(forKey: "fade") != nil)
        CATransaction.commit()
        pointer.show("a", idle: true)
        #expect(art.arrow.position == screen.local(screen.beside(nil)))
        pointer.hide("a")
    }

    @Test func unpluggingTheTargetDisplayCancelsThePress() async throws {
        let senses = FakeSenses(), screen = PointerScreen(frame: main, visible: visible, top: 900)
        let left = main.offsetBy(dx: -main.width, dy: 80)
        let other = PointerScreen(frame: left, visible: left, top: 900)
        let canvas = CALayer(), extra = CALayer()
        let art = PointerArt(on: canvas, scale: 2), second = PointerArt(on: extra, scale: 1)
        let first = Pointer.Surface(screen: screen, art: art, panel: nil)
        let pointer = Pointer(senses: senses, surfaces: [first, .init(screen: other, art: second, panel: nil)], reduced: true)
        let watch = Watch(senses: senses, tell: { _ in })
        watch.begin("a", live: true)
        let window = CGRect(x: -900, y: 60, width: 480, height: 680)
        senses.set {
            $0.front = 2
            $0.windows = [ScreenWindow(id: 10, pid: 2, level: 0, frame: window)]
        }
        pointer.show("a", idle: true)
        #expect(second.arrow.position == other.local(other.beside(window)))
        let target = CGPoint(x: -660, y: 120)
        try await Task.detached {
            try pointer.travel(to: target, batch: false, session: "a", watch: watch)
        }.value
        #expect(second.arrow.position == other.local(target))
        pointer.replaceScreens([first])
        #expect(art.arrow.position == screen.local(screen.beside(nil)))
        #expect(throws: Trouble.self) { try pointer.action("press", at: target, session: "a") }
        #expect(throws: Trouble.self) { try pointer.drag(to: target, session: "a") }
        pointer.hide("a")
    }

    @Test func aStopInFlightPreventsTheAction() async throws {
        let senses = FakeSenses(), screen = PointerScreen(frame: main, visible: visible, top: 900)
        let canvas = CALayer(), art = PointerArt(on: canvas, scale: 2)
        let pointer = Pointer(senses: senses, surfaces: [.init(screen: screen, art: art, panel: nil)])
        let watch = Watch(senses: senses, tell: { _ in })
        watch.begin("a", live: true)
        pointer.show("a", idle: true)
        let target = CGPoint(x: 20, y: 420)
        let step = Task.detached {
            try pointer.travel(to: target, batch: false, session: "a", watch: watch)
            try await pointer.action("write", at: target, session: "a")
        }
        let deadline = ContinuousClock.now + .seconds(1)
        while art.arrow.position != screen.local(target), ContinuousClock.now < deadline {
            try await Task.sleep(for: .milliseconds(5))
        }
        #expect(art.arrow.position == screen.local(target))
        watch.stop(nil, by: "key")
        await #expect(throws: Trouble(.stopped, "The work was stopped.")) { try await step.value }
        #expect(art.writing.isHidden)
        pointer.hide("a")
    }

    @Test func reducedMotionAndStop() async throws {
        let senses = FakeSenses(), screen = PointerScreen(frame: main, visible: visible, top: 900)
        let canvas = CALayer(), target = CGPoint(x: 128, y: 80)
        let art = PointerArt(on: canvas, scale: 2)
        let pointer = Pointer(senses: senses, surfaces: [.init(screen: screen, art: art, panel: nil)], reduced: true)
        let watch = Watch(senses: senses, tell: { _ in })
        watch.begin("a", live: true)
        pointer.show("a", idle: true)
        try await Task.detached {
            try pointer.travel(to: target, batch: false, session: "a", watch: watch)
        }.value
        #expect(art.arrow.position == screen.local(target))
        #expect(art.glow.animationKeys() == nil)
        CATransaction.begin()
        try pointer.action("press", at: target, session: "a")
        #expect(art.ring.animation(forKey: "expand") == nil)
        #expect(art.ring.animation(forKey: "fade") != nil)
        CATransaction.commit()
        watch.stop("a", by: "key")
        let stopped = Task.detached {
            try pointer.travel(to: CGPoint(x: 700, y: 600), batch: true, session: "a", watch: watch)
        }
        await #expect(throws: Trouble.self) { try await stopped.value }
        #expect(art.arrow.position == screen.local(target))
        pointer.hide("a")
    }

    @Test func workDoesNotRestartBreathAnimation() {
        let canvas = CALayer()
        canvas.frame = main
        let art = PointerArt(on: canvas, scale: 2)
        art.work(reduced: false)
        let first = art.glow.animation(forKey: "breath")
        #expect(first != nil)
        art.writing.isHidden = false
        art.work(reduced: false)
        #expect(art.glow.animation(forKey: "breath") === first)
        #expect(art.writing.isHidden)
    }

    /// Set POINTER_PICTURES to a directory to keep every pose and a contact sheet at each scale.
    @Test func pictures() throws {
        let folder = ProcessInfo.processInfo.environment["POINTER_PICTURES"].map { URL(fileURLWithPath: $0) }
        let size = 96
        let poses = ["resting", "moving", "pressing", "writing"]
        for scale in [1, 2, 3] {
            let side = size * scale
            let context = try #require(CGContext(
                data: nil, width: side * poses.count, height: side * 2, bitsPerComponent: 8, bytesPerRow: 0,
                space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
            ))
            context.scaleBy(x: CGFloat(scale), y: CGFloat(scale))
            for row in 0...1 {
                let y = (1 - row) * size
                context.setFillColor(CGColor(gray: row == 0 ? 0.98 : 0.075, alpha: 1))
                context.fill(CGRect(x: 0, y: y, width: size * poses.count, height: size))
                for (i, pose) in poses.enumerated() {
                    CATransaction.begin()
                    CATransaction.setDisableActions(true)
                    let canvas = CALayer()
                    canvas.frame = CGRect(x: 0, y: 0, width: size, height: size)
                    let art = PointerArt(on: canvas, scale: CGFloat(scale))
                    art.arrow.position = CGPoint(x: 39, y: 59)
                    if pose != "resting" { art.work(reduced: true) }
                    if pose == "pressing" {
                        art.press(reduced: true)
                        art.ring.opacity = 0.8
                    }
                    art.writing.isHidden = pose != "writing"
                    CATransaction.commit()
                    context.saveGState()
                    context.translateBy(x: CGFloat(i * size), y: CGFloat(y))
                    canvas.render(in: context)
                    context.restoreGState()
                }
            }
            let sheet = try #require(context.makeImage())
            func save(_ image: CGImage, _ name: String) throws {
                guard let folder else { return }
                let data = try #require(NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]))
                try data.write(to: folder.appendingPathComponent("\(name)@\(scale)x.png"))
            }
            try save(sheet, "pointer")
            var pictures: Set<Data> = []
            for (row, theme) in ["light", "dark"].enumerated() {
                for (i, pose) in poses.enumerated() {
                    let rect = CGRect(x: i * side, y: row * side, width: side, height: side)
                    let picture = try #require(sheet.cropping(to: rect))
                    try save(picture, "\(theme)-\(pose)")
                    pictures.insert(try #require(NSBitmapImageRep(cgImage: picture).representation(using: .png, properties: [:])))
                }
            }
            #expect(pictures.count == 8)
        }
    }
}
