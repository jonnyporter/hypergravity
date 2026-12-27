import SwiftUI

/// The voice that reads aloud on this iPhone and everywhere else.
struct VoiceScreen: View {
    private let voices = MacVoices.shared

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Voices.title)
            ScreenPage {
                VoicesPage(voices: voices).padding(.horizontal, Space.side).padding(.top, 8)
            } bottom: {
                VoicesFoot(voices: voices)
            }
        }
        .screen()
    }
}
