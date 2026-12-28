import SwiftUI
import XCTest

extension PictureBookTests {
    func testSettingsOrder() {
        let links = PhoneSettingsLinks.Page.allCases.map(\.title)
        XCTAssertEqual(links, [Copy.Permissions.title, Copy.Computer.switchName, Copy.Voices.title,
                               Copy.Screen.labelColors, Copy.Limits.heading, Copy.Places.otherComputers])
        XCTAssertEqual(Array(SettingsPage.allCases.dropFirst().prefix(links.count)).map(\.title), links)
    }

    func testSettingsLinks() throws {
        guard ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] != nil else { return }
        try Self.registerFonts()
        for connected in [false, true] {
            try drawPage(connected ? "settings-online" : "settings-offline", phone: true) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        Text(Copy.Screen.labelSettings).type(.bar).frame(height: 54)
                        LinkRowLabel(title: Copy.Screen.labelYourMac, note: connected ? Copy.Screen.labelWiFi : Copy.Screen.labelNotConnected)
                        PhoneSettingsLinks(computer: connected ? Copy.Computer.nowOff : nil,
                                           voice: connected ? Copy.Voices.system : nil) { _ in }
                        LinkRowLabel(title: NotificationCopy.title)
                        LinkRowLabel(title: GlanceCopy.privacyHeading)
                    }.padding(.horizontal, Space.side)
                }
            }
        }
    }
}
