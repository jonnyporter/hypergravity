import SwiftUI
import WebKit
#if os(macOS)
import AppKit
#else
import UIKit
#endif

/// The page that walks through everything a session changed. The Mac writes it as one file that loads nothing
/// from outside and holds no key, so it can be kept, sent on and read in any browser.
@MainActor
final class RequestPageWork: ObservableObject {
    @Published private(set) var file: URL?
    @Published private(set) var problem: String?
    @Published private(set) var isLoading = false

    private static let mostBytes: Int64 = 48 * 1024 * 1024
    private let name: String
    private let fetch: () async throws -> URL
    private var folder: URL?
    private let temporaryDirectory: URL

    init(title: String, temporaryDirectory: URL = FileManager.default.temporaryDirectory, fetch: @escaping () async throws -> URL) {
        name = Self.fileName(title)
        self.fetch = fetch
        self.temporaryDirectory = temporaryDirectory
    }

    convenience init(sessionID: String, title: String, client: APIClient) {
        self.init(title: title) {
            try await client.downloadFile(path: "/api/sessions/\(sessionID)/page", fileExtension: "html", maxBytes: Self.mostBytes)
        }
    }

    deinit {
        if let folder { try? FileManager.default.removeItem(at: folder) }
    }

    func load() async {
        guard !isLoading else { return }
        isLoading = true
        defer { isLoading = false }
        do {
            let fetched = try await fetch()
            let place = temporaryDirectory.appendingPathComponent("hg-page-\(UUID().uuidString)", isDirectory: true)
            try FileManager.default.createDirectory(at: place, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
            let kept = place.appendingPathComponent(name)
            do {
                try FileManager.default.moveItem(at: fetched, to: kept)
            } catch {
                try? FileManager.default.removeItem(at: place)
                throw error
            }
            let before = folder
            folder = place
            file = kept
            problem = nil
            if let before { try? FileManager.default.removeItem(at: before) }
        } catch {
            guard !error.isCancellation else { return }
            let isMissing = (error as? APIError)?.isMissingRoute == true
            problem = isMissing ? Copy.PullRequest.noDetails : error.localizedDescription
        }
    }

    func failedToDraw(_ url: URL) {
        guard file == url, problem == nil else { return }
        problem = Copy.Docs.previewNotShown
    }

    /// What somebody sees who gets the file. Letters and digits of any language stay.
    nonisolated static func fileName(_ title: String) -> String {
        let parts = title.split { !$0.isLetter && !$0.isNumber }
        var name = ""
        for part in parts {
            guard name.count + part.count < 60 else { break }
            name += (name.isEmpty ? "" : "-") + part
        }
        return (name.isEmpty ? "changes" : name) + ".html"
    }
}

/// Which addresses the page may go to: itself, and a safe link that somebody touched, in the browser.
enum RequestPageAddress {
    static let scheme = "hg-page"
    static let page = URL(string: "hg-page://page/")!

    enum Way: Equatable { case stay, outside(URL), nowhere }

    static func way(to url: URL?, isTouched: Bool, isMainFrame: Bool) -> Way {
        guard let url else { return .nowhere }
        if url.scheme == scheme { return isMainFrame && url.host == page.host && url.path == page.path ? .stay : .nowhere }
        return isTouched && url.scheme?.lowercased() == "https" && url.host?.isEmpty == false && url.user == nil ? .outside(url) : .nowhere
    }
}

struct RequestPageView: View {
    @ObservedObject var page: RequestPageWork
    let openURL: (URL) -> Void

    @State private var isDrawn = false

    var body: some View {
        VStack(spacing: 0) {
            if let problem = page.problem {
                VStack(alignment: .leading, spacing: 12) {
                    WorkProblem(text: problem)
                    Button(Copy.Files.tryAgain) { Task { await page.load() } }
                        .disabled(page.isLoading)
                        .plainButton(HG.accentText, isStrong: true)
                }
                .padding(Space.side)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            ZStack(alignment: .topLeading) {
                if let file = page.file {
                    RequestPageWeb(file: file, isDrawn: $isDrawn, openURL: openURL, onFailure: page.failedToDraw)
                        .opacity(isDrawn ? 1 : 0)
                        .task(id: file) {
                            do { try await Task.sleep(for: .seconds(30)) } catch { return }
                            if !isDrawn { page.failedToDraw(file) }
                        }
                }
                if page.problem == nil, page.file == nil || !isDrawn {
                    HStack(spacing: 12) {
                        TurningArc(size: 16, lineWidth: 1.8)
                        Text(Copy.Docs.loadingPreview).type(.row).foregroundStyle(HG.muted)
                    }
                    .padding(Space.side)
                    .accessibilityElement(children: .combine)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .background(HG.background)
    }
}

/// Shows the file and nothing else. What was marked as read stays, in a store that only these pages have.
private struct RequestPageWeb {
    let file: URL
    @Binding var isDrawn: Bool
    let openURL: (URL) -> Void
    let onFailure: (URL) -> Void

    private static let store = UUID(uuidString: "6C0C4D3B-9A5E-4B0E-8D59-3A6D1E0F7B21")!

    @MainActor
    func makeCoordinator() -> Coordinator { Coordinator(file: file, isDrawn: $isDrawn, openURL: openURL, onFailure: onFailure) }

    @MainActor
    fileprivate func make(_ coordinator: Coordinator) -> WKWebView {
        let settings = WKWebViewConfiguration()
        settings.websiteDataStore = WKWebsiteDataStore(forIdentifier: Self.store)
        settings.setURLSchemeHandler(coordinator, forURLScheme: RequestPageAddress.scheme)
        settings.preferences.javaScriptCanOpenWindowsAutomatically = false
        let view = WKWebView(frame: .zero, configuration: settings)
        view.navigationDelegate = coordinator
        view.allowsLinkPreview = false
        view.allowsBackForwardNavigationGestures = false
        #if os(macOS)
        view.underPageBackgroundColor = NSColor(HG.background)
        view.allowsMagnification = true
        #else
        view.isOpaque = false
        view.backgroundColor = UIColor(HG.background)
        view.underPageBackgroundColor = UIColor(HG.background)
        view.isFindInteractionEnabled = true
        #endif
        coordinator.load(view)
        return view
    }

    @MainActor
    fileprivate func update(_ view: WKWebView, _ coordinator: Coordinator) {
        coordinator.openURL = openURL
        guard coordinator.file != file else { return }
        coordinator.file = file
        coordinator.load(view)
    }

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKURLSchemeHandler {
        var file: URL
        var openURL: (URL) -> Void
        private let isDrawn: Binding<Bool>
        private let onFailure: (URL) -> Void
        private var loading: WKNavigation?

        init(file: URL, isDrawn: Binding<Bool>, openURL: @escaping (URL) -> Void, onFailure: @escaping (URL) -> Void) {
            self.file = file
            self.isDrawn = isDrawn
            self.openURL = openURL
            self.onFailure = onFailure
        }

        func load(_ view: WKWebView) {
            loading = view.load(URLRequest(url: RequestPageAddress.page))
        }

        func webView(_ webView: WKWebView, start task: any WKURLSchemeTask) {
            guard let url = task.request.url,
                  RequestPageAddress.way(to: url, isTouched: false, isMainFrame: true) == .stay,
                  let data = try? Data(contentsOf: file, options: .mappedIfSafe),
                  let answer = HTTPURLResponse(url: url, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: [
                      "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                  ]) else {
                task.didFailWithError(URLError(.unsupportedURL))
                return
            }
            task.didReceive(answer)
            task.didReceive(data)
            task.didFinish()
        }

        func webView(_ webView: WKWebView, stop task: any WKURLSchemeTask) {}

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
            switch RequestPageAddress.way(
                to: action.request.url, isTouched: action.navigationType == .linkActivated, isMainFrame: action.targetFrame?.isMainFrame == true
            ) {
            case .stay: return .allow
            case .outside(let url): openURL(url)
            case .nowhere: break
            }
            return .cancel
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            guard navigation === loading else { return }
            loading = nil
            isDrawn.wrappedValue = true
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            self.webView(webView, didFail: navigation, withError: error)
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            guard navigation === loading, !error.isCancellation else { return }
            loading = nil
            onFailure(file)
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            if loading != nil { onFailure(file) } else { load(webView) }
        }
    }
}

#if os(macOS)
extension RequestPageWeb: NSViewRepresentable {
    func makeNSView(context: Context) -> WKWebView { make(context.coordinator) }
    func updateNSView(_ view: WKWebView, context: Context) { update(view, context.coordinator) }
}
#else
extension RequestPageWeb: UIViewRepresentable {
    func makeUIView(context: Context) -> WKWebView { make(context.coordinator) }
    func updateUIView(_ view: WKWebView, context: Context) { update(view, context.coordinator) }
}
#endif
