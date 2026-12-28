import SwiftUI
import XCTest

extension PictureBookTests {
    func testReviewPages() async throws {
        guard ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] != nil else { return }
        try Self.registerFonts()
        let request = RequestPageWork(title: "Review") { throw APIError.serverError(statusCode: 404, message: "") }
        for scene in ["loading", "missing"] {
            if scene == "missing" { await request.load() }
            for phone in [false, true] {
                try drawPage("request-" + scene, phone: phone) { RequestPageView(page: request) { _ in } }
            }
        }
    }

    func testScreenSizes() throws {
        guard ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] != nil else { return }
        try Self.registerFonts()
        for scene in ["check", "locked", "unknown", "missing", "view", "control", "typing"] {
            let waiting = scene == "check" || scene == "locked"
            let facts = MacFacts(locked: scene == "unknown" ? nil : scene == "locked", battery: false,
                                 lidClosed: false, question: false, recording: scene != "missing",
                                 accessibility: true, lowDisk: false, busy: waiting,
                                 waiting: waiting ? [.init(session: "1", agent: "Codex", why: "Which date should I keep?")] : [],
                                 mode: "control", prepared: true)
            try drawPage("screen-" + scene, phone: true) {
                VStack(spacing: 8) {
                    if ["view", "control", "typing"].contains(scene) {
                        HG.background
                        ScreenControls(ready: true, control: scene != "view", notice: nil, keyboard: .constant(scene == "typing"),
                                       tapKeys: .constant(["cmd"]), stop: {}) {
                            ScrollView(.horizontal) { ScreenKeys(modifiers: .constant([]), key: { _ in }) }
                        }
                        if scene == "typing" { HG.raised.frame(height: 210) }
                    } else {
                        ScrollView { MacCheckDetails(facts: facts, problem: nil, notice: nil, open: { _ in }) }
                        MacCheckActions(facts: facts, retry: false, preparing: false,
                                        open: { _ in }, start: { _ in }, prepare: {}, refresh: {})
                            .padding(.horizontal, Space.side)
                    }
                }.padding(.vertical, 12).background(HG.background)
            }
        }
        try drawPage("screen-options", phone: false) {
            ScreenOptions(access: ScreenAccess(decision: nil, prepared: true, mode: "control"),
                          missing: ["screen"], persistent: true, busy: false, failed: false, unavailable: false,
                          change: { _ in }, ask: { _ in }).frame(width: 500)
        }
    }
}
