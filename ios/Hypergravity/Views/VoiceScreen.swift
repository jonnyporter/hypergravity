import SwiftUI

/// The voice that reads aloud on this iPhone and everywhere else.
struct VoiceScreen: View {
    @EnvironmentObject private var app: AppState
    private let voices = MacVoices.shared

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Voices.title)
            ScreenPage {
                if app.isConnected {
                    VoicesPage(voices: voices).padding(.horizontal, Space.side).padding(.top, 8)
                } else {
                    SheetText(Copy.Screen.labelNotConnected).padding(.horizontal, Space.side)
                }
            } bottom: {
                if app.isConnected { VoicesFoot(voices: voices) }
            }
        }
        .screen()
    }
}
