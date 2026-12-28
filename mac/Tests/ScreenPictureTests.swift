import SwiftUI
import XCTest

/// Layout review with made-up data. No window, screen capture, authentication or OS input.
@MainActor final class ScreenPictureTests: XCTestCase {
    private let width: CGFloat = 340
    private let height: CGFloat = 580

    func testIncompleteChecksNeverSayEverythingLooksGood() {
        XCTAssertTrue(facts("control").allClear)
        XCTAssertFalse(facts("control", waiting: true).allClear)
        XCTAssertFalse(facts("control", warning: true).allClear)
        XCTAssertFalse(facts("control", locked: true).allClear)
        XCTAssertFalse(facts("control", accessibility: false).allClear)
        let unknown = facts("control", locked: nil)
        XCTAssertFalse(unknown.canSee || unknown.canControl || unknown.canPrepare || unknown.allClear)
        XCTAssertTrue(unknown.offersRetry)
        XCTAssertTrue(facts("see", recording: false).offersRetry)
        XCTAssertFalse(facts("off", prepared: false).offersRetry)
    }

    func testPhoneAndMac() throws {
        guard let path = ProcessInfo.processInfo.environment["HG_SCREEN_PICTURES"] else { return }
        let folder = URL(fileURLWithPath: path)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let fonts = URL(fileURLWithPath: FileManager.default.currentDirectoryPath).appendingPathComponent("shared/Fonts")
        for name in ["Geist-Regular.ttf", "GeistMono-Regular.ttf"] {
            CTFontManagerRegisterFontsForURL(fonts.appendingPathComponent(name) as CFURL, .process, nil)
        }
        func sheet(_ name: String, _ rows: [[AnyView]]) throws {
            let book = VStack(alignment: .leading, spacing: 10) {
                ForEach(rows.indices, id: \.self) { row in
                    HStack(alignment: .top, spacing: 10) {
                        ForEach(rows[row].indices, id: \.self) { column in rows[row][column].fixedSize() }
                    }
                }
            }
            .padding(10).background(HG.raised).environment(\.colorScheme, .dark)
            let picture = try XCTUnwrap(ImageRenderer(content: book).cgImage)
            let data = try XCTUnwrap(NSBitmapImageRep(cgImage: picture).representation(using: .png, properties: [:]))
            try data.write(to: folder.appendingPathComponent(name + ".png"))
        }

        let setup = facts("off", prepared: false)
        let ready = facts("control")
        let locked = facts("control", locked: true, waiting: true)
        try sheet("setup", [
            [page(nil), page(setup), page(setup, preparing: true)],
            [page(facts("off")), page(facts("see", recording: false)), page(facts("control", accessibility: false))],
        ])
        try sheet("check", [
            [page(facts("see")), page(ready), page(facts("control", waiting: true, warning: true))],
            [page(locked), page(facts("off", locked: true, prepared: false)), page(facts("see", locked: nil))],
        ])
        try sheet("unavailable", [
            [page(nil, problem: ScreenWords.offline), page(nil, problem: ScreenWords.update), page(nil, problem: ScreenWords.denied)],
            [page(setup, notice: ScreenWords.failed), page(ready, notice: ScreenWords.busyScreen),
             page(facts("see", recording: false), notice: ScreenWords.permissions)],
        ])
        try sheet("ended", [
            [page(ready, notice: ScreenWords.stopped), page(ready, notice: ScreenWords.expired), page(ready, notice: ScreenWords.away)],
            [page(locked, notice: ScreenWords.locked), page(ready, notice: ScreenWords.failed), page(ready, notice: ScreenWords.secure)],
        ])
        try sheet("viewer", [
            [viewer(ready: false), viewer(ready: false, verified: true), viewer(control: false)],
            [viewer(), viewer(keys: ["cmd"]), viewer(keys: ["cmd", "shift"])],
        ])
        try sheet("input", [
            [viewer(notice: ScreenWords.secure), viewer(notice: ScreenWords.unresponsive), viewer(typing: true)],
            [viewer(wide: true), viewer(typing: true, notice: ScreenWords.secure)],
        ])
        try sheet("settings", [
            [options("off", prepared: false), options("off"), options("off", persistent: false)],
            [options("see"), options("control"), options("control", persistent: false)],
            [options("see", missing: ["screen"]), options("control", missing: ["screen", "accessibility"]),
             options("control", missing: ["accessibility"])],
            [options("off", busy: true), options("see", failed: true), options("control", unavailable: true)],
            [options("loading")],
        ])
        try sheet("decision", [[decision(false), decision(true)]])
    }

    private func facts(_ mode: String, locked: Bool? = false, prepared: Bool = true, recording: Bool = true,
                       accessibility: Bool = true, waiting: Bool = false, warning: Bool = false) -> MacFacts {
        MacFacts(locked: locked, battery: warning, lidClosed: warning, question: locked == false ? warning : nil,
                 recording: recording, accessibility: accessibility, lowDisk: warning, busy: waiting,
                 waiting: waiting ? [.init(session: "1", agent: "Codex", why: "Which version should I keep?"),
                                     .init(session: "2", agent: "Claude Code", why: "May I run the tests?")] : [],
                 mode: mode, prepared: prepared)
    }

    private func page(_ facts: MacFacts?, problem: String? = nil, notice: String? = nil, preparing: Bool = false) -> AnyView {
        AnyView(VStack(spacing: 0) {
            HStack(spacing: 8) {
                IconButton(.back, Copy.Screen.labelBack, color: HG.ink) {}
                Text(ScreenWords.check).type(.bar).foregroundStyle(HG.ink)
                Spacer()
                IconButton(.refresh, ScreenWords.retry, color: HG.muted) {}
            }
            .frame(minHeight: 44).padding(.top, 3).padding(.leading, 12).padding(.trailing, Space.side)
            MacCheckDetails(facts: facts, problem: problem, notice: notice, open: { _ in })
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 10)
            MacCheckActions(facts: facts, retry: problem != nil, preparing: preparing,
                            open: { _ in }, start: { _ in }, prepare: {}, refresh: {})
                .padding(.horizontal, Space.side).padding(.bottom, 12)
        }.frame(width: width).frame(minHeight: height).background(HG.background))
    }

    private func viewer(ready: Bool = true, verified: Bool = false, control: Bool = true, keys: Set<String> = [],
                        typing: Bool = false, notice: String? = nil, wide: Bool = false) -> AnyView {
        let w = wide ? 690 : width
        return AnyView(VStack(spacing: 8) {
            if ready {
                ZStack {
                    HG.raised
                    VStack(spacing: 6) {
                        Text(control ? "Your phone controls this Mac     Stop" : "Your phone sees this Mac     Stop")
                            .font(.system(size: 8)).padding(5).background(HG.background)
                        Spacer()
                        VStack(alignment: .leading) {
                            Text("Notes").type(.smallStrong)
                            ForEach(0..<3) { n in
                                Capsule().fill(HG.dim).frame(width: CGFloat(125 - n * 23), height: 3)
                            }
                        }
                        .padding(16).background(HG.background, in: RoundedRectangle(cornerRadius: 8))
                        Spacer()
                    }
                    .foregroundStyle(HG.ink)
                }
                .aspectRatio(1.6, contentMode: .fit).frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScreenConnecting(verified: verified)
            }
            ScreenControls(ready: ready, control: control, notice: notice, keyboard: .constant(typing),
                           tapKeys: .constant(keys), stop: {}) {
                ScreenKeys(modifiers: .constant(["cmd"]), key: { _ in }).fixedSize().frame(width: w, alignment: .leading).clipped()
            }
            if typing { HG.raised.frame(height: 210) }
        }.frame(width: w, height: wide ? 325 : height).background(HG.background))
    }

    private func options(_ mode: String, prepared: Bool = true, persistent: Bool = true, missing: [String] = [],
                         busy: Bool = false, failed: Bool = false, unavailable: Bool = false) -> AnyView {
        let access = mode == "loading" ? nil : ScreenAccess(decision: nil, prepared: prepared, mode: mode)
        return AnyView(ScreenOptions(access: access, missing: Set(missing), persistent: persistent,
                                     busy: busy, failed: failed, unavailable: unavailable, change: { _ in }, ask: { _ in })
            .padding(16).frame(width: 380).background(HG.background))
    }

    private func decision(_ control: Bool) -> AnyView {
        let result = control ? "It can see your screen, type and click as you, including in Terminal."
            : "It can see everything on the main screen while this Mac is unlocked."
        let question = Sure(title: "Allow screen access for “My iPhone”?", action: ScreenWords.allow,
                            facts: ["My iPhone", "Studio", result], undo: "Turn access off here at any time.",
                            reversible: false, destructive: false)
        return AnyView(SureSheet(prompt: SurePrompt(question)).padding(24).frame(width: 440).background(HG.background))
    }
}
