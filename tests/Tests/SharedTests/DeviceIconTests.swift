import XCTest
@testable import Shared

final class DeviceIconTests: XCTestCase {
    func testDeviceChoices() {
        XCTAssertEqual(DeviceIcon.allCases.map(\.rawValue), ["AppIcon", "AppIconLens", "AppIconWaves"])
        XCTAssertEqual(DeviceIcon(stored: nil), .original)
        XCTAssertEqual(DeviceIcon(stored: "OldIcon"), .original)
        for icon in DeviceIcon.allCases {
            XCTAssertEqual(DeviceIcon(stored: icon.rawValue), icon)
        }
    }

    func testBothAppsShipEachPicture() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        for platform in ["mac", "ios"] {
            let app = root.appendingPathComponent(platform)
            let project = try String(contentsOf: app.appendingPathComponent("Hypergravity.xcodeproj/project.pbxproj"), encoding: .utf8)
            for icon in DeviceIcon.allCases {
                if platform == "ios" || icon == .original {
                    XCTAssertTrue(project.contains("\(icon.rawValue).icon in Resources"))
                }
                for dark in [false, true] {
                    let file = icon.picture(dark: dark) + ".png"
                    let url = app.appendingPathComponent("Hypergravity/IconPictures/\(file)")
                    XCTAssertTrue(project.contains("\(file) in Resources"))
                    XCTAssertTrue(try Data(contentsOf: url).starts(with: [137, 80, 78, 71]))
                }
            }
        }
    }
}
