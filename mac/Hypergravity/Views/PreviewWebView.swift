import AppKit
import SwiftUI
import WebKit

/// Computes viewport dimensions and fit scale so Tablet/Phone resize the layout without recreating `WKWebView`.
struct PreviewViewportLayout: Equatable, Sendable {
    let size: PreviewSize
    let contentSize: CGSize
    let scale: CGFloat
    let frameSize: CGSize

    static func compute(size: PreviewSize, available: CGSize) -> PreviewViewportLayout {
        let safeW = max(1, available.width.isFinite ? available.width : 1)
        let safeH = max(1, available.height.isFinite ? available.height : 1)
        guard let target = size.viewportSize else {
            let fill = CGSize(width: safeW, height: safeH)
            return PreviewViewportLayout(size: size, contentSize: fill, scale: 1, frameSize: fill)
        }
        let scale = min(1, min(safeW / target.width, safeH / target.height))
        let fitted = CGSize(width: (target.width * scale).rounded(), height: (target.height * scale).rounded())
        return PreviewViewportLayout(size: size, contentSize: target, scale: scale, frameSize: fitted)
    }
}

/// Breaks the retain cycle caused by `WKUserContentController.add(_:name:)` retaining its handler strongly.
private final class WeakScriptMessageHandler: NSObject, WKScriptMessageHandler {
    weak var delegate: (any WKScriptMessageHandler)?

    init(delegate: any WKScriptMessageHandler) {
        self.delegate = delegate
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        delegate?.userContentController(userContentController, didReceive: message)
    }
}

/// Live Mac `WKWebView` isolated to the project's `WKWebsiteDataStore(forIdentifier:)`.
struct PreviewWebView: NSViewRepresentable {
    private static let world = WKContentWorld.world(name: "Preview controls")
    let controller: PreviewController
    let dataStore: WKWebsiteDataStore

    func makeCoordinator() -> Coordinator {
        Coordinator(controller: controller)
    }

    func makeNSView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = dataStore
        configuration.allowsAirPlayForMediaPlayback = false
        configuration.defaultWebpagePreferences.allowsContentJavaScript = true

        let userContent = WKUserContentController()
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
        userContent.addUserScript(WKUserScript(source: PreviewPointerScript.restrictPage,
                                               injectionTime: .atDocumentStart, forMainFrameOnly: false))
        userContent.addUserScript(WKUserScript(source: controller.scriptSource(), injectionTime: .atDocumentStart,
                                               forMainFrameOnly: true, in: Self.world))
        userContent.addUserScript(WKUserScript(source: PreviewPointerScript.diagnostics,
                                               injectionTime: .atDocumentStart, forMainFrameOnly: true))
        let handler = WeakScriptMessageHandler(delegate: context.coordinator)
        userContent.add(handler, contentWorld: Self.world, name: PreviewPointerScript.messageHandlerName)
        userContent.add(handler, name: "hgDiagnostics")
        configuration.userContentController = userContent

        let webView = WKWebView(frame: .zero, configuration: configuration)
        webView.navigationDelegate = context.coordinator
        webView.uiDelegate = context.coordinator
        webView.allowsBackForwardNavigationGestures = true

        context.coordinator.attach(webView: webView)
        controller.bindBridge(context.coordinator)
        return webView
    }

    func updateNSView(_ webView: WKWebView, context: Context) {
        context.coordinator.updateController(controller)
    }

    static func dismantleNSView(_ webView: WKWebView, coordinator: Coordinator) {
        coordinator.detach(webView: webView)
    }

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, PreviewWebViewBridge {
        private var controller: PreviewController
        private weak var webView: WKWebView?
        private var flagsMonitor: Any?
        private var consumedPress = false
        private var activeRuleList: WKContentRuleList?
        private var isCompilingRules = false
        private var rulesReady = false
        private var ruleGeneration: UInt64 = 0
        private var pendingLoadURL: URL?

        init(controller: PreviewController) {
            self.controller = controller
            super.init()
        }

        var boundsSize: CGSize {
            webView?.bounds.size ?? .zero
        }

        func attach(webView: WKWebView) {
            self.webView = webView
            installFlagsMonitor()
        }

        func updateController(_ next: PreviewController) {
            guard controller !== next else { return }
            controller.unbindBridge(self)
            controller = next
            controller.bindBridge(self)
        }

        func detach(webView: WKWebView) {
            removeFlagsMonitor()
            webView.configuration.userContentController.removeScriptMessageHandler(
                forName: PreviewPointerScript.messageHandlerName, contentWorld: PreviewWebView.world
            )
            webView.configuration.userContentController.removeScriptMessageHandler(forName: "hgDiagnostics")
            webView.stopLoading()
            webView.navigationDelegate = nil
            webView.uiDelegate = nil
            controller.unbindBridge(self)
            self.webView = nil
            activeRuleList = nil
            pendingLoadURL = nil
            rulesReady = false
        }

        private func installFlagsMonitor() {
            removeFlagsMonitor()
            flagsMonitor = NSEvent.addLocalMonitorForEvents(
                matching: [.flagsChanged, .leftMouseDown, .leftMouseUp, .leftMouseDragged]
            ) { [weak self] event in
                MainActor.assumeIsolated { self?.filter(event) == true } ? nil : event
            }
        }

        // Intercept the press before any page, including an embedded frame, can act on it.
        private func filter(_ event: NSEvent) -> Bool {
            let option = event.modifierFlags.contains(.option)
            if event.type == .flagsChanged {
                controller.isOptionHeld = option
                return false
            }
            if event.type == .leftMouseUp {
                defer { consumedPress = false }
                return consumedPress
            }
            if event.type == .leftMouseDragged { return consumedPress }
            consumedPress = false
            guard option || controller.isPointing, let webView, let window = webView.window,
                  event.window === window, let content = window.contentView,
                  let hit = content.hitTest(content.superview?.convert(event.locationInWindow, from: nil) ?? event.locationInWindow),
                  hit === webView || hit.isDescendant(of: webView) else { return false }
            consumedPress = true
            let point = webView.convert(event.locationInWindow, from: nil)
            let y = webView.isFlipped ? point.y : webView.bounds.height - point.y
            let scale = webView.pageZoom
            webView.callAsyncJavaScript("window.__hgPreview?.pointAt(x, y)",
                arguments: ["x": point.x / scale, "y": y / scale], in: nil,
                in: PreviewWebView.world, completionHandler: nil)
            return true
        }

        private func removeFlagsMonitor() {
            if let flagsMonitor {
                NSEvent.removeMonitor(flagsMonitor)
                self.flagsMonitor = nil
            }
        }

        // MARK: - PreviewWebViewBridge

        func load(url: URL) {
            guard controller.navigationPolicy.allows(url: url, isMainFrame: true) else {
                controller.noteNavigationBlocked()
                return
            }
            guard rulesReady && !isCompilingRules else {
                // Hold navigation until the latest default-deny content rule list is installed.
                pendingLoadURL = url
                return
            }
            webView?.load(URLRequest(url: url))
        }

        func reload() {
            webView?.reload()
        }

        func goBack() {
            if webView?.canGoBack == true { webView?.goBack() }
        }

        func goForward() {
            if webView?.canGoForward == true { webView?.goForward() }
        }

        func applyZoom(_ zoom: PreviewZoom) {
            webView?.pageZoom = zoom.scale
        }

        func setPointing(_ isOn: Bool) {
            let js = "window.__hgPreview && window.__hgPreview.setPointing(\(isOn ? "true" : "false"))"
            webView?.evaluateJavaScript(js, in: nil, in: PreviewWebView.world, completionHandler: nil)
        }

        func setOptionHeld(_ isOn: Bool) {
            let js = "window.__hgPreview && window.__hgPreview.setOptionHeld(\(isOn ? "true" : "false"))"
            webView?.evaluateJavaScript(js, in: nil, in: PreviewWebView.world, completionHandler: nil)
        }

        func find(_ query: String, backwards: Bool, completion: @escaping @MainActor (Bool) -> Void) {
            guard let webView else {
                completion(false)
                return
            }
            let configuration = WKFindConfiguration()
            configuration.backwards = backwards
            configuration.caseSensitive = false
            configuration.wraps = true
            webView.find(query, configuration: configuration) { result in
                let matched = result.matchFound
                Task { @MainActor in
                    completion(matched)
                }
            }
        }

        func clearFind() {
            webView?.evaluateJavaScript(Copy.Screen.labelWindowGetselectionWindowGetselectionRemoveallranges, completionHandler: nil)
        }

        func evaluateJavaScript(_ script: String) async throws -> Any? {
            guard let webView else {
                throw APIError.networkError(Copy.Preview.openMacView)
            }
            guard rulesReady, !isCompilingRules, !webView.isLoading, let url = webView.url,
                  controller.navigationPolicy.allows(url: url) else {
                throw APIError.networkError(Copy.Preview.portRefused)
            }
            return try await withCheckedThrowingContinuation { continuation in
                webView.evaluateJavaScript(script, in: nil, in: PreviewWebView.world) { result in
                    switch result {
                    case .success(let value): continuation.resume(returning: value)
                    case .failure(let error): continuation.resume(throwing: error)
                    }
                }
            }
        }

        func takeSnapshot(rect: CGRect?, maxWidth: CGFloat?) async -> NSImage? {
            guard let webView else { return nil }
            let configuration = WKSnapshotConfiguration()
            if let rect { configuration.rect = rect }
            if let maxWidth, maxWidth > 0 {
                configuration.snapshotWidth = NSNumber(value: Double(maxWidth))
            }
            configuration.afterScreenUpdates = false
            return await withCheckedContinuation { continuation in
                webView.takeSnapshot(with: configuration) { image, _ in
                    continuation.resume(returning: image)
                }
            }
        }

        func applyContentRules(json: String, identifier: String) {
            ruleGeneration &+= 1
            let generation = ruleGeneration
            isCompilingRules = true
            WKContentRuleListStore.default().compileContentRuleList(
                forIdentifier: identifier,
                encodedContentRuleList: json
            ) { [weak self] list, error in
                Task { @MainActor [weak self] in
                    guard let self, self.ruleGeneration == generation, let webView = self.webView else { return }
                    self.isCompilingRules = false
                    guard let list, error == nil else {
                        self.rulesReady = false
                        self.pendingLoadURL = nil
                        self.controller.noteNavigationBlocked()
                        return
                    }
                    if let previous = self.activeRuleList {
                        webView.configuration.userContentController.remove(previous)
                    }
                    webView.configuration.userContentController.add(list)
                    self.activeRuleList = list
                    self.rulesReady = true
                    if let pending = self.pendingLoadURL {
                        self.pendingLoadURL = nil
                        if self.controller.navigationPolicy.allows(url: pending, isMainFrame: true) {
                            webView.load(URLRequest(url: pending))
                        } else {
                            self.controller.noteNavigationBlocked()
                        }
                    }
                }
            }
        }

        // MARK: - WKNavigationDelegate

        func webView(
            _ webView: WKWebView,
            decidePolicyFor navigationAction: WKNavigationAction,
            decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
        ) {
            guard rulesReady, !isCompilingRules, navigationAction.targetFrame != nil,
                  !navigationAction.shouldPerformDownload, let url = navigationAction.request.url else {
                decisionHandler(.cancel)
                return
            }
            let isMainFrame = navigationAction.targetFrame?.isMainFrame ?? true
            guard controller.navigationPolicy.allows(url: url, isMainFrame: isMainFrame) else {
                if isMainFrame {
                    controller.noteNavigationBlocked()
                }
                decisionHandler(.cancel)
                return
            }
            decisionHandler(.allow)
        }

        func webView(
            _ webView: WKWebView,
            decidePolicyFor navigationResponse: WKNavigationResponse,
            decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
        ) {
            guard rulesReady, !isCompilingRules, navigationResponse.canShowMIMEType, let url = navigationResponse.response.url else {
                decisionHandler(.cancel)
                return
            }
            guard controller.navigationPolicy.allows(url: url, isMainFrame: navigationResponse.isForMainFrame) else {
                if navigationResponse.isForMainFrame {
                    controller.noteNavigationBlocked()
                }
                decisionHandler(.cancel)
                return
            }
            decisionHandler(.allow)
        }

        func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            controller.noteNavigationStarted()
        }

        func webView(_ webView: WKWebView, didReceiveServerRedirectForProvisionalNavigation navigation: WKNavigation!) {
            if let url = webView.url, !controller.navigationPolicy.allows(url: url, isMainFrame: true) {
                webView.stopLoading()
                controller.noteNavigationBlocked()
            }
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            controller.noteNavigationFinished(
                url: webView.url,
                canGoBack: webView.canGoBack,
                canGoForward: webView.canGoForward
            )
            setPointing(controller.isPointing)
            setOptionHeld(controller.isOptionHeld)
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            controller.noteNavigationFailed(error)
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            controller.noteNavigationFailed(error)
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            controller.noteNavigationFailed(APIError.networkError(Copy.Preview.connectionRefused))
        }

        // MARK: - WKUIDelegate

        func webView(
            _ webView: WKWebView,
            createWebViewWith configuration: WKWebViewConfiguration,
            for navigationAction: WKNavigationAction,
            windowFeatures: WKWindowFeatures
        ) -> WKWebView? {
            nil
        }

        func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
            completionHandler(nil)
        }

        func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                     initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                     decisionHandler: @escaping (WKPermissionDecision) -> Void) {
            decisionHandler(.deny)
        }

        // MARK: - WKScriptMessageHandler

        func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.webView === webView, rulesReady, !isCompilingRules, message.frameInfo.isMainFrame,
                  let body = message.body as? [String: Any], let kind = body["kind"] as? String,
                  (message.world == PreviewWebView.world && message.name == PreviewPointerScript.messageHandlerName && kind == "pin") ||
                  (message.name == "hgDiagnostics" && ["console", "network", "hmr"].contains(kind)) else { return }
            let isMainFrame = message.frameInfo.isMainFrame
            let origin = message.frameInfo.securityOrigin
            let proto = origin.`protocol`.lowercased()
            let sourceURL: URL?
            if (proto == "http" || proto == "https"), !origin.host.isEmpty {
                let portPart = origin.port > 0 ? ":\(origin.port)" : ""
                sourceURL = URL(string: "\(proto)://\(origin.host)\(portPart)")
            } else {
                sourceURL = nil
            }
            guard let sourceURL, controller.navigationPolicy.allows(url: sourceURL),
                  let page = webView?.url, page.scheme == sourceURL.scheme, page.host == sourceURL.host,
                  (page.port ?? (proto == "https" ? 443 : 80)) == (sourceURL.port ?? (proto == "https" ? 443 : 80))
            else { return }
            Task { @MainActor [weak self] in
                await self?.controller.handleScriptMessage(body, isMainFrame: isMainFrame, sourceURL: sourceURL)
            }
        }
    }
}
