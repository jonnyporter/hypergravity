import SwiftUI

/// All changes of a session as one page to walk through.
struct RequestPageScreen: View {
    let title: String
    @StateObject private var page: RequestPageWork
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL

    init(sessionID: String, title: String, client: APIClient) {
        self.title = title
        _page = StateObject(wrappedValue: RequestPageWork(sessionID: sessionID, title: title, client: client))
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: title, isQuiet: true, onBack: { dismiss() }) {
                HStack(spacing: 0) {
                    IconButton(.refresh, Copy.Screen.labelReload) { Task { await page.load() } }
                        .disabled(page.isLoading)
                    if let file = page.file {
                        ShareLink(item: file) { IconView(.share) }
                            .buttonStyle(.icon())
                            .accessibilityLabel(Copy.Places.share)
                    }
                }
            }
            RequestPageView(page: page) { openURL($0) }
                .ignoresSafeArea(edges: .bottom)
        }
        .screen()
        .task { await page.load() }
    }
}
