import SwiftUI

/// These rows stay in place while the Mac answers.
struct PhoneSettingsLinks: View {
    enum Page: CaseIterable {
        case permissions, computer, voice, colors, limits, places

        var title: String {
            switch self {
            case .permissions: Copy.Permissions.title
            case .computer: Copy.Computer.switchName
            case .voice: Copy.Voices.title
            case .colors: Copy.Screen.labelColors
            case .limits: Copy.Limits.heading
            case .places: Copy.Places.otherComputers
            }
        }
    }

    let computer: String?
    let voice: String?
    let open: (Page) -> Void

    var body: some View {
        ForEach(Page.allCases, id: \.self) { page in
            Button { open(page) } label: {
                LinkRowLabel(title: page.title, note: note(page), minHeight: 54)
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
        }
    }

    private func note(_ page: Page) -> String? {
        switch page {
        case .computer: computer
        case .voice: voice
        case .colors: Copy.Screen.labelAccentBlackHoleChangedLines
        default: nil
        }
    }
}
