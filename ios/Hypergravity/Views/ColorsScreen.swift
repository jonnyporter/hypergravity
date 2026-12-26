import SwiftUI

struct ColorsScreen: View {
    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Screen.labelColors)
            ScreenPage {
                ColorPreview()
                    .padding(.top, 6)
                ColorChoices()
                    .padding(.horizontal, Space.side)
                    .padding(.top, 22)
                OriginalColorsButton()
                    .padding(.top, 8)
            }
        }
        .screen()
    }
}
