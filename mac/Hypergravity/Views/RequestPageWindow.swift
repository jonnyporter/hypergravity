import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// All changes of a session as one page to walk through, in a window of its own beside the conversation.
struct RequestPageWindow: View {
    let title: String
    @StateObject private var page: RequestPageWork
    @State private var problem: String?

    init(sessionID: String, title: String, client: APIClient) {
        self.title = title
        _page = StateObject(wrappedValue: RequestPageWork(sessionID: sessionID, title: title, client: client))
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 14) {
                Text(verbatim: title)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .lineLimit(1)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 0)
                IconButton(.refresh, Copy.Screen.labelReload) { Task { await page.load() } }
                    .disabled(page.isLoading)
                if let file = page.file {
                    ShareLink(item: file) { IconView(.share) }
                        .buttonStyle(.icon())
                        .help(Copy.Places.share)
                        .accessibilityLabel(Copy.Places.share)
                    IconButton(.download, Copy.Files.save) { save(file) }
                }
            }
            // Room for the window's own three buttons.
            .padding(.leading, 96)
            .padding(.trailing, 16)
            .frame(minHeight: 52)
            .background { WindowDragArea() }
            .overlay(alignment: .bottom) { Rule() }
            if let problem { ProblemLine(text: problem) { self.problem = nil }.padding(20) }
            RequestPageView(page: page) { Outside.open($0) }
        }
        .frame(minWidth: 480, maxWidth: .infinity, minHeight: 400, maxHeight: .infinity)
        .ignoresSafeArea()
        .macLook()
        .task { await page.load() }
    }

    private func save(_ file: URL) {
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.html]
        panel.nameFieldStringValue = file.lastPathComponent
        panel.begin { answer in
            guard answer == .OK, let place = panel.url else { return }
            MainActor.assumeIsolated {
                do {
                    try Data(contentsOf: file).write(to: place, options: .atomic)
                    problem = nil
                } catch {
                    problem = error.localizedDescription
                }
            }
        }
    }
}
