import SwiftUI
import XCTest

extension PictureBookTests {
    func testComputerPages() throws {
        guard ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] != nil else { return }
        try Self.registerFonts()
        let app = AppModel(preferences: Preferences(defaults: try TestDefaults.make(in: self)),
                           login: LoginItem(keeper: .init(read: { .off }, add: {}, remove: {}, openSettings: {})))
        app.setOverviewForTesting(models: [], agents: [ChooserSample.claude()])
        let name = "Computer in the downstairs office"
        let model = PlaceModel(id: "a", name: "Qwen Coder", loaded: true)
        let remote = PlaceInfo(id: "office", name: name, state: .offline, route: "lan", models: [model])
        let ssh = PlaceInfo(id: "build", name: "Build server", kind: .ssh, state: .helperMissing, host: "build")
        let other = PlaceInfo(id: "studio", name: "Studio", kind: .ssh, host: "studio", os: "macOS",
                              arch: "arm64", helperVersion: "1", models: [model])
        let many = (1...9).map { PlaceInfo(id: "\($0)", name: "Mac \($0)") }
        for scene in ["empty", "add", "offline", "search"] {
            let list = scene == "offline" ? [remote, ssh, other] : scene == "search" ? many : []
            try drawPage("computers-" + scene, phone: false) {
                PageScroll {
                    PlacesView(sample: list, adding: scene == "add", query: scene == "search" ? "unknown" : "")
                }
                .frame(width: 563, height: 560).environment(app).macLook()
            }
        }

        for phone in [false, true] {
            for scene in ["chosen", "changes", "none", "one", "several", "row", "yes", "offline"] {
                let page = try Driver.cloudScene(scene, phone: phone, app: app)
                try drawPage("cloud-" + scene, phone: phone) {
                    page.padding(.horizontal, phone ? 0 : 12).frame(maxWidth: phone ? nil : 660)
                }
            }
            for offline in [false, true] {
                let id = "far:" + String(repeating: "a", count: 43) + ":" + String(repeating: "b", count: 43)
                var borrowed = ModelInfo(id: id, displayName: "Qwen Coder", loaded: !offline, fitsInMemory: !offline,
                                         state: offline ? .unsupported : nil, line: offline ? Copy.Places.offline : nil)
                borrowed.computer = name
                let sample = ChooserSample(name: "remote", known: .init(models: [borrowed]), chosen: [Worker(modelID: id)])
                try drawPage(offline ? "borrowed-offline" : "borrowed", phone: phone) {
                    if phone {
                        ModelChooserSheet(sample.choices, dials: sample.dials, desk: sample.desk, state: sample.state) { _ in }
                    } else {
                        ModelChooser(sample.choices, dials: sample.dials, desk: sample.desk, state: sample.state,
                                     onTake: { _ in }, onClose: {}).frame(width: ModelChooser.width).macLook()
                    }
                }
            }
        }
    }
}
