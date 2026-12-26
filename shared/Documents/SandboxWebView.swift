import SwiftUI
import WebKit

#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
import UIKit.UIGestureRecognizerSubclass
#endif

/// Sends host-originated JSON-RPC notifications and replies to a mounted MCP App view.
/// Buffers messages while the entry document loads and drops calls when the bridge is disabled.
@MainActor
final class SandboxBridgeChannel {
    private weak var webView: WKWebView?
    private var isBridgeEnabled = false
    private var queue = SandboxOutgoingQueue()

    init() {}

    fileprivate func attach(webView: WKWebView, bridgeEnabled: Bool) {
        if self.webView !== webView {
            queue.clear()
        }
        self.webView = webView
        self.isBridgeEnabled = bridgeEnabled
        if !bridgeEnabled {
            queue.clear()
        }
    }

    fileprivate func setReady(_ ready: Bool, for webView: WKWebView) {
        guard self.webView === webView else { return }
        guard ready, isBridgeEnabled else {
            queue.markLoading()
            return
        }
        let queued = queue.markReady()
        for json in queued {
            webView.evaluateJavaScript(WebSandboxPolicy.dispatchScript(forJSONPayload: json), completionHandler: nil)
        }
    }

    fileprivate func detach(webView: WKWebView) {
        if self.webView === webView {
            self.webView = nil
            self.isBridgeEnabled = false
            queue.clear()
        }
    }

    @discardableResult
    func sendNotification(method: String, params: [String: Any]) -> Bool {
        guard isBridgeEnabled,
              let json = WebSandboxPolicy.encodeNotification(method: method, params: params) else {
            return false
        }
        return sendOrBuffer(json)
    }

    @discardableResult
    func sendResponse(id: BridgeRequestID, result: [String: Any]) -> Bool {
        guard isBridgeEnabled,
              let json = WebSandboxPolicy.encodeResponse(id: id, result: result) else {
            return false
        }
        return sendOrBuffer(json)
    }

    @discardableResult
    func sendError(id: BridgeRequestID?, code: Int, message: String) -> Bool {
        guard isBridgeEnabled,
              let json = WebSandboxPolicy.encodeError(id: id, code: code, message: message) else {
            return false
        }
        return sendOrBuffer(json)
    }

    private func sendOrBuffer(_ json: String) -> Bool {
        guard isBridgeEnabled, let webView else { return false }
        switch queue.enqueue(json) {
        case let .sendNow(payload):
            webView.evaluateJavaScript(WebSandboxPolicy.dispatchScript(forJSONPayload: payload), completionHandler: nil)
            return true
        case .buffered:
            return true
        case .full:
            return false
        }
    }
}

/// Zero-network, non-persistent `WKWebView` serving only `hg-sandbox://app/index.html`.
/// Recreates the underlying view whenever bridge state, server identity, or CSP changes.
struct SandboxWebView: View {
    let policy: WebSandboxPolicy
    let content: String
    var agentMode: AgentMode = .agent
    var channel: SandboxBridgeChannel?
    var onEvent: ((SandboxHostEvent) -> Void)?

    var body: some View {
        SandboxWebViewRepresentable(
            policy: policy,
            content: content,
            agentMode: agentMode,
            channel: channel,
            onEvent: onEvent
        )
        .id(policy.viewIdentity)
    }
}

private final class WeakScriptMessageHandler: NSObject, WKScriptMessageHandler {
    private weak var target: (any WKScriptMessageHandler)?

    init(_ target: any WKScriptMessageHandler) {
        self.target = target
    }

    func userContentController(
        _ userContentController: WKUserContentController,
        didReceive message: WKScriptMessage
    ) {
        target?.userContentController(userContentController, didReceive: message)
    }
}

private final class SandboxSchemeHandler: NSObject, WKURLSchemeHandler {
    private var policy: WebSandboxPolicy
    private var documentData: Data?
    private var activeTasks: Set<ObjectIdentifier> = []

    init(policy: WebSandboxPolicy, documentData: Data?) {
        self.policy = policy
        self.documentData = documentData
    }

    func update(policy: WebSandboxPolicy, documentData: Data?) {
        self.policy = policy
        self.documentData = documentData
    }

    func webView(_ webView: WKWebView, start urlSchemeTask: any WKURLSchemeTask) {
        let taskID = ObjectIdentifier(urlSchemeTask)
        activeTasks.insert(taskID)
        defer { activeTasks.remove(taskID) }

        let requestURL = urlSchemeTask.request.url
        let response = policy.schemeResponse(
            for: requestURL,
            method: urlSchemeTask.request.httpMethod,
            documentData: documentData
        )
        let responseURL = requestURL ?? WebSandboxPolicy.entryURL
        guard let httpResponse = HTTPURLResponse(
            url: responseURL,
            statusCode: response.statusCode,
            httpVersion: "HTTP/1.1",
            headerFields: response.headers
        ) else {
            urlSchemeTask.didFailWithError(URLError(.cannotLoadFromNetwork))
            return
        }
        guard activeTasks.contains(taskID) else { return }
        urlSchemeTask.didReceive(httpResponse)
        if !response.body.isEmpty {
            guard activeTasks.contains(taskID) else { return }
            urlSchemeTask.didReceive(response.body)
        }
        guard activeTasks.contains(taskID) else { return }
        urlSchemeTask.didFinish()
    }

    func webView(_ webView: WKWebView, stop urlSchemeTask: any WKURLSchemeTask) {
        activeTasks.remove(ObjectIdentifier(urlSchemeTask))
    }
}

@MainActor
private final class SandboxCoordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    let initialBridgeEnabled: Bool
    let schemeHandler: SandboxSchemeHandler
    private var policy: WebSandboxPolicy
    private var agentMode: AgentMode
    private var channel: SandboxBridgeChannel?
    private var onEvent: ((SandboxHostEvent) -> Void)?
    private var gate = SandboxInteractionGate()
    private var lastLoadSignature: String?
    private var hasValidDocument = false
    private weak var webView: WKWebView?

    init(
        policy: WebSandboxPolicy,
        agentMode: AgentMode,
        channel: SandboxBridgeChannel?,
        onEvent: ((SandboxHostEvent) -> Void)?
    ) {
        self.initialBridgeEnabled = policy.bridgeEnabled
        self.policy = policy
        self.agentMode = agentMode
        self.channel = channel
        self.onEvent = onEvent
        self.schemeHandler = SandboxSchemeHandler(policy: policy, documentData: nil)
    }

    func makeWebView() -> WKWebView {
        let controller = WKUserContentController()
        if initialBridgeEnabled {
            controller.add(WeakScriptMessageHandler(self), name: WebSandboxPolicy.bridgeMessageHandlerName)
            let script = WKUserScript(
                source: WebSandboxPolicy.bridgeScript,
                injectionTime: .atDocumentStart,
                forMainFrameOnly: true
            )
            controller.addUserScript(script)
        }

        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController = controller
        config.defaultWebpagePreferences.allowsContentJavaScript = true
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.setURLSchemeHandler(schemeHandler, forURLScheme: WebSandboxPolicy.scheme)

        #if os(macOS)
        config.preferences.isElementFullscreenEnabled = false
        let created = SandboxMacWKWebView(frame: .zero, configuration: config)
        created.onUserGesture = { [weak self] in
            self?.recordUserGesture()
        }
        created.underPageBackgroundColor = .clear
        #elseif os(iOS)
        config.allowsInlineMediaPlayback = false
        config.allowsAirPlayForMediaPlayback = false
        config.allowsPictureInPictureMediaPlayback = false
        let created = SandboxIOSWKWebView(frame: .zero, configuration: config)
        created.onUserGesture = { [weak self] in
            self?.recordUserGesture()
        }
        created.isOpaque = false
        created.backgroundColor = .clear
        created.scrollView.backgroundColor = .clear
        created.allowsLinkPreview = false
        created.addGestureRecognizer(TouchObserverGesture { [weak self] in
            self?.recordUserGesture()
        })
        #endif

        created.allowsBackForwardNavigationGestures = false
        created.navigationDelegate = self
        created.uiDelegate = self
        webView = created
        return created
    }

    @MainActor
    func update(
        webView: WKWebView,
        policy: WebSandboxPolicy,
        content: String,
        agentMode: AgentMode,
        channel: SandboxBridgeChannel?,
        onEvent: ((SandboxHostEvent) -> Void)?
    ) {
        self.policy = policy
        self.agentMode = agentMode
        self.onEvent = onEvent
        if self.channel !== channel {
            self.channel?.detach(webView: webView)
            self.channel = channel
        }
        let signature = "\(policy.kind.rawValue)|\(policy.csp)|\(content)"
        guard signature != lastLoadSignature else {
            self.channel?.attach(
                webView: webView,
                bridgeEnabled: initialBridgeEnabled && policy.bridgeEnabled && hasValidDocument
            )
            return
        }
        lastLoadSignature = signature

        switch policy.prepareDocument(content) {
        case let .success(data):
            hasValidDocument = true
            self.channel?.attach(webView: webView, bridgeEnabled: initialBridgeEnabled && policy.bridgeEnabled)
            self.channel?.setReady(false, for: webView)
            schemeHandler.update(policy: policy, documentData: data)
            webView.load(URLRequest(url: WebSandboxPolicy.entryURL))
        case let .failure(reason):
            hasValidDocument = false
            self.channel?.attach(webView: webView, bridgeEnabled: false)
            schemeHandler.update(policy: policy, documentData: nil)
            webView.stopLoading()
            // Commit the empty 403 entry response so any previously loaded DOM and JS context are torn down.
            webView.load(URLRequest(url: WebSandboxPolicy.entryURL))
            DispatchQueue.main.async { [weak self] in
                guard let self, self.webView != nil else { return }
                self.onEvent?(.documentRejected(reason))
            }
        }
    }

    func teardown(webView: WKWebView) {
        hasValidDocument = false
        self.webView = nil
        channel?.detach(webView: webView)
        webView.stopLoading()
        webView.navigationDelegate = nil
        webView.uiDelegate = nil
        if initialBridgeEnabled {
            webView.configuration.userContentController.removeScriptMessageHandler(
                forName: WebSandboxPolicy.bridgeMessageHandlerName
            )
            webView.configuration.userContentController.removeAllUserScripts()
        }
    }

    private func recordUserGesture() {
        gate.recordUserGesture(at: ProcessInfo.processInfo.systemUptime)
    }

    private func dispatchJSON(_ json: String) {
        guard initialBridgeEnabled, policy.bridgeEnabled, let webView else { return }
        webView.evaluateJavaScript(WebSandboxPolicy.dispatchScript(forJSONPayload: json), completionHandler: nil)
    }

    // MARK: - WKScriptMessageHandler

    func userContentController(
        _ userContentController: WKUserContentController,
        didReceive message: WKScriptMessage
    ) {
        guard hasValidDocument, initialBridgeEnabled, policy.bridgeEnabled else { return }
        let origin = message.frameInfo.securityOrigin
        guard message.frameInfo.isMainFrame,
              origin.`protocol`.lowercased() == WebSandboxPolicy.scheme,
              origin.host.lowercased() == WebSandboxPolicy.host,
              origin.port == 0 else {
            return
        }

        let decision = policy.evaluateBridgeMessage(
            body: message.body,
            agentMode: agentMode,
            gate: &gate,
            now: ProcessInfo.processInfo.systemUptime
        )
        switch decision {
        case let .initialize(requestID):
            if let requestID,
               let json = WebSandboxPolicy.encodeResponse(
                   id: requestID,
                   result: policy.initializeResult(agentMode: agentMode)
               ) {
                dispatchJSON(json)
            }
        case let .openLink(url, host):
            onEvent?(.openLink(url: url, host: host))
        case let .draftMessage(text):
            onEvent?(.draftMessage(text: text))
        case let .requiresApproval(request):
            onEvent?(.toolCall(request))
        case let .rejected(requestID, reason):
            switch reason {
            case .missingUserGesture, .cooldownActive, .insecureURL, .emptyDraft:
                break
            case .invalidServer, .toolNotAllowed, .blockedInMode, .invalidPayload,
                 .unsupportedMethod, .payloadTooLarge, .bridgeDisabled, .rateLimited:
                if let requestID,
                   let json = WebSandboxPolicy.encodeError(
                       id: requestID,
                       code: reason.errorCode,
                       message: reason.message
                   ) {
                    dispatchJSON(json)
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
        let isMainFrame = navigationAction.targetFrame?.isMainFrame ?? false
        let isForm = navigationAction.navigationType == .formSubmitted
            || navigationAction.navigationType == .formResubmitted
        let allowed = policy.allowsNavigation(
            to: navigationAction.request.url,
            isMainFrame: isMainFrame,
            isFormSubmission: isForm
        )
        decisionHandler(allowed ? .allow : .cancel)
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationResponse: WKNavigationResponse,
        decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
    ) {
        let allowed = navigationResponse.isForMainFrame
            && policy.allowsNavigation(to: navigationResponse.response.url, isMainFrame: true)
        decisionHandler(allowed ? .allow : .cancel)
    }

    func webView(
        _ webView: WKWebView,
        didStartProvisionalNavigation navigation: WKNavigation!
    ) {
        channel?.setReady(false, for: webView)
    }

    func webView(
        _ webView: WKWebView,
        didFinish navigation: WKNavigation!
    ) {
        guard hasValidDocument,
              initialBridgeEnabled,
              policy.bridgeEnabled,
              policy.allowsNavigation(to: webView.url, isMainFrame: true) else {
            channel?.setReady(false, for: webView)
            return
        }
        channel?.setReady(true, for: webView)
    }

    func webView(
        _ webView: WKWebView,
        didFail navigation: WKNavigation!,
        withError error: any Error
    ) {
        channel?.setReady(false, for: webView)
    }

    func webView(
        _ webView: WKWebView,
        didFailProvisionalNavigation navigation: WKNavigation!,
        withError error: any Error
    ) {
        channel?.setReady(false, for: webView)
    }

    func webView(
        _ webView: WKWebView,
        didReceive challenge: URLAuthenticationChallenge,
        completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
    ) {
        completionHandler(.cancelAuthenticationChallenge, nil)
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

    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping () -> Void
    ) {
        completionHandler()
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (Bool) -> Void
    ) {
        completionHandler(false)
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptTextInputPanelWithPrompt prompt: String,
        defaultText: String?,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (String?) -> Void
    ) {
        completionHandler(nil)
    }
}

#if os(macOS)
private struct SandboxWebViewRepresentable: NSViewRepresentable {
    let policy: WebSandboxPolicy
    let content: String
    let agentMode: AgentMode
    let channel: SandboxBridgeChannel?
    let onEvent: ((SandboxHostEvent) -> Void)?

    func makeCoordinator() -> SandboxCoordinator {
        SandboxCoordinator(policy: policy, agentMode: agentMode, channel: channel, onEvent: onEvent)
    }

    func makeNSView(context: Context) -> WKWebView {
        let webView = context.coordinator.makeWebView()
        context.coordinator.update(
            webView: webView,
            policy: policy,
            content: content,
            agentMode: agentMode,
            channel: channel,
            onEvent: onEvent
        )
        return webView
    }

    func updateNSView(_ webView: WKWebView, context: Context) {
        context.coordinator.update(
            webView: webView,
            policy: policy,
            content: content,
            agentMode: agentMode,
            channel: channel,
            onEvent: onEvent
        )
    }

    static func dismantleNSView(_ webView: WKWebView, coordinator: SandboxCoordinator) {
        coordinator.teardown(webView: webView)
    }
}

private final class SandboxMacWKWebView: WKWebView {
    var onUserGesture: (() -> Void)?
    private var mouseDownPoint: NSPoint?

    override func mouseDown(with event: NSEvent) {
        mouseDownPoint = event.modifierFlags.contains(.control)
            ? nil
            : convert(event.locationInWindow, from: nil)
        super.mouseDown(with: event)
    }

    override func mouseUp(with event: NSEvent) {
        if let start = mouseDownPoint {
            let end = convert(event.locationInWindow, from: nil)
            if hypot(end.x - start.x, end.y - start.y) <= 8 {
                onUserGesture?()
            }
        }
        mouseDownPoint = nil
        super.mouseUp(with: event)
    }

    override func keyDown(with event: NSEvent) {
        let hasShortcutModifier = !event.modifierFlags
            .intersection([.command, .control, .option])
            .isEmpty
        if !event.isARepeat,
           !hasShortcutModifier,
           event.keyCode == 36 || event.keyCode == 49 || event.keyCode == 76 {
            onUserGesture?()
        }
        super.keyDown(with: event)
    }
}
#elseif os(iOS)
private struct SandboxWebViewRepresentable: UIViewRepresentable {
    let policy: WebSandboxPolicy
    let content: String
    let agentMode: AgentMode
    let channel: SandboxBridgeChannel?
    let onEvent: ((SandboxHostEvent) -> Void)?

    func makeCoordinator() -> SandboxCoordinator {
        SandboxCoordinator(policy: policy, agentMode: agentMode, channel: channel, onEvent: onEvent)
    }

    func makeUIView(context: Context) -> WKWebView {
        let webView = context.coordinator.makeWebView()
        context.coordinator.update(
            webView: webView,
            policy: policy,
            content: content,
            agentMode: agentMode,
            channel: channel,
            onEvent: onEvent
        )
        return webView
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        context.coordinator.update(
            webView: webView,
            policy: policy,
            content: content,
            agentMode: agentMode,
            channel: channel,
            onEvent: onEvent
        )
    }

    static func dismantleUIView(_ webView: WKWebView, coordinator: SandboxCoordinator) {
        coordinator.teardown(webView: webView)
    }
}

private final class SandboxIOSWKWebView: WKWebView {
    var onUserGesture: (() -> Void)?
    private var activeKeyCodes: Set<UIKeyboardHIDUsage> = []

    override func didMoveToWindow() {
        super.didMoveToWindow()
        if window == nil {
            activeKeyCodes.removeAll()
        }
    }

    override func pressesBegan(_ presses: Set<UIPress>, with event: UIPressesEvent?) {
        for press in presses {
            guard let key = press.key else { continue }
            let code = key.keyCode
            guard code == .keyboardReturnOrEnter || code == .keyboardSpacebar else { continue }
            let hasShortcutModifier = !key.modifierFlags
                .intersection([.command, .control, .alternate])
                .isEmpty
            if !hasShortcutModifier, activeKeyCodes.insert(code).inserted {
                onUserGesture?()
            }
        }
        super.pressesBegan(presses, with: event)
    }

    override func pressesEnded(_ presses: Set<UIPress>, with event: UIPressesEvent?) {
        for press in presses {
            if let code = press.key?.keyCode {
                activeKeyCodes.remove(code)
            }
        }
        super.pressesEnded(presses, with: event)
    }

    override func pressesCancelled(_ presses: Set<UIPress>, with event: UIPressesEvent?) {
        for press in presses {
            if let code = press.key?.keyCode {
                activeKeyCodes.remove(code)
            }
        }
        super.pressesCancelled(presses, with: event)
    }
}

private final class TouchObserverGesture: UIGestureRecognizer, UIGestureRecognizerDelegate {
    private let onTap: () -> Void
    private weak var trackedTouch: UITouch?
    private var startPoint: CGPoint = .zero
    private var moved = false

    init(onTap: @escaping () -> Void) {
        self.onTap = onTap
        super.init(target: nil, action: nil)
        cancelsTouchesInView = false
        delaysTouchesBegan = false
        delaysTouchesEnded = false
        delegate = self
    }

    override func reset() {
        super.reset()
        trackedTouch = nil
        startPoint = .zero
        moved = false
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent) {
        if trackedTouch != nil || touches.count != 1 {
            // Multitouch drags and pinches must not authorize bridge actions.
            moved = true
            return
        }
        guard let touch = touches.first else {
            state = .failed
            return
        }
        trackedTouch = touch
        startPoint = touch.location(in: view)
        moved = false
    }

    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent) {
        guard let touch = trackedTouch, touches.contains(touch) else { return }
        let point = touch.location(in: view)
        if hypot(point.x - startPoint.x, point.y - startPoint.y) > 12 {
            moved = true
        }
    }

    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent) {
        guard let touch = trackedTouch else {
            state = .failed
            return
        }
        if !touches.contains(touch) {
            moved = true
            return
        }
        // Record before WebKit delivers the click message over IPC, ignoring drags and multitouch.
        if !moved, touches.count == 1 {
            onTap()
        }
        trackedTouch = nil
        state = .failed
    }

    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent) {
        trackedTouch = nil
        moved = true
        state = .failed
    }

    func gestureRecognizer(
        _ gestureRecognizer: UIGestureRecognizer,
        shouldRecognizeSimultaneouslyWith otherGestureRecognizer: UIGestureRecognizer
    ) -> Bool {
        true
    }
}
#endif
