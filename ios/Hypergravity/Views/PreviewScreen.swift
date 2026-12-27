import SwiftUI
import UIKit
import WebKit

/// The app running on the Mac, shown on the phone: the page or a booted simulator, pointing at things to
/// talk about them, and the proof pictures.
struct PreviewScreen: View {
    @ObservedObject var chat: ChatModel
    @StateObject private var model: PreviewScreenModel
    @State private var showsErrors = false
    @State private var target = CGPoint(x: 0.5, y: 0.5)
    @State private var askingToBoot: SimulatorInfo?
    @Environment(\.scenePhase) private var scenePhase

    init(chat: ChatModel) {
        self.chat = chat
        _model = StateObject(wrappedValue: PreviewScreenModel(chat: chat))
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Preview.title, isQuiet: true) {
                Button(Copy.Preview.proof) { model.showsProof = true }
                    .frame(minHeight: 44)
            }
            if model.simulators != nil {
                SegmentRow(
                    label: model.isSimulator ? Copy.Preview.simulator : Copy.Preview.app,
                    options: [false, true], selection: $model.isSimulator
                ) { $0 ? Copy.Preview.simulator : Copy.Preview.app }
                    .padding(.horizontal, Space.side)
            }
            if model.isSimulator { simulatorPage } else { appPage }
            if !chat.pins.isEmpty {
                PinLines(pins: chat.pins, showsRules: true) { pin in chat.pins.removeAll { $0.id == pin.id } }
                    .padding(.horizontal, Space.side)
                    .padding(.vertical, 6)
                    .overlay(alignment: .top) { Rule() }
            }
        }
        .screen()
        .task(id: scenePhase == .active) {
            guard scenePhase == .active else { return }
            await model.look()
        }
        .onDisappear { model.close() }
        .confirmationDialog(Copy.Screen.labelBootSimulator, isPresented: Binding(
            get: { askingToBoot != nil }, set: { if !$0 { askingToBoot = nil } }
        ), presenting: askingToBoot) { sim in
            Button(sim.name) { Task { await model.boot(sim) } }
        }
        .sheet(isPresented: $showsErrors) {
            VStack {
                Button(Copy.List.done) { showsErrors = false }.frame(minHeight: 44)
                Text(Copy.Preview.consoleTitle).font(.headline)
                ScrollView {
                    ForEach(Array(model.console.recent.enumerated()), id: \.offset) { _, error in
                        Text(verbatim: error).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                        Rule()
                    }
                }
            }.padding()
        }
        .sheet(isPresented: $model.showsProof) { PreviewProofSheet(chat: chat) }
    }

    // MARK: The page

    @ViewBuilder
    private var appPage: some View {
        if case let .running(ports) = model.state, let port = model.port {
            tools(ports)
            if let line = model.line { note(line, isProblem: true) }
            GeometryReader { space in
                let width: CGFloat = model.size == .desktop ? max(1280, space.size.width) : space.size.width
                let scale = space.size.width / max(width, 1)
                PreviewPageView(model: model, port: port)
                    .frame(width: width, height: space.size.height / max(scale, 0.01))
                    .scaleEffect(scale, anchor: .topLeading)
            }
            .clipped()
            .overlay { if model.isPointing { Rectangle().strokeBorder(HG.accent, lineWidth: 1).allowsHitTesting(false) } }
            note(Copy.Preview.signInMacOnly, isProblem: false)
        } else {
            VStack(spacing: 12) {
                if let line = model.state.line {
                    Text(line).type(.small).foregroundStyle(HG.muted).multilineTextAlignment(.center)
                }
                if model.state != .looking, model.state != .updateMac {
                    Button(Copy.Preview.tryAgain) { Task { await model.look() } }
                        .buttonStyle(.quiet())
                }
            }
            .padding(Space.side)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private func tools(_ ports: [Int]) -> some View {
        VStack(spacing: 0) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 18) {
                    if ports.count > 1 {
                        Menu("\(model.port ?? 0)") {
                            ForEach(ports, id: \.self) { port in
                                Button(Copy.Preview.runningOn(port)) { model.open(port) }
                            }
                        }
                    }
                    if model.console.count > 0 {
                        Button(Copy.Preview.consoleTitle + " (\(model.console.count))") { showsErrors = true }
                            .foregroundStyle(HG.bad).frame(minHeight: 44)
                    }
                    IconButton(.refresh, Copy.Preview.reload) { Task { await model.look(reload: true) } }
                    Menu(model.size.label) {
                        ForEach([PreviewSize.fit, .phone, .desktop]) { size in
                            Button(size.label) { model.size = size }
                        }
                    }
                    .accessibilityLabel(Copy.Preview.size)
                    Menu(model.zoom.label) {
                        ForEach(PreviewZoom.allCases) { zoom in
                            Button(zoom.label) { model.zoom = zoom }
                        }
                    }
                    .accessibilityLabel(Copy.Preview.zoom)
                    IconButton(.search, Copy.Preview.find) { model.find() }
                    Button(Copy.Preview.point, .point) { model.isPointing.toggle() }
                        .foregroundStyle(model.isPointing ? HG.accentText : HG.muted)
                        .icons(model.isPointing ? HG.accentText : HG.muted)
                        .accessibilityAddTraits(model.isPointing ? .isSelected : [])
                }
                .type(.label)
                .foregroundStyle(HG.muted)
                .frame(minHeight: 44)
                .padding(.horizontal, Space.side)
            }
            Rule()
        }
    }

    private func note(_ text: String, isProblem: Bool) -> some View {
        Text(text)
            .type(.small)
            .foregroundStyle(isProblem ? HG.bad : HG.dim)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, Space.side)
            .padding(.vertical, 4)
    }

    // MARK: The simulator

    @ViewBuilder
    private var simulatorPage: some View {
        if let line = model.line { note(line, isProblem: true) }
        if model.booting { ProgressView() }
        if let choices = model.simulators, !choices.isEmpty, choices.count > 1 || model.udid == nil {
            let udid = model.udid
                Menu(model.simulators?.first { $0.udid == udid }?.name ?? Copy.Preview.simulator) {
                    ForEach(model.simulators ?? []) { sim in
                        Button(sim.name) {
                            if sim.isBooted { model.choose(sim.udid) }
                            else { askingToBoot = sim }
                        }
                    }
                }
                .type(.label)
                .foregroundStyle(HG.muted)
                .frame(minHeight: 44)
                .disabled(model.booting)
        }
        if let udid = model.udid {
            Button(Copy.Preview.point, .point) { model.isPointing.toggle() }
                .type(.label)
                .foregroundStyle(model.isPointing ? HG.accentText : HG.muted)
                .icons(model.isPointing ? HG.accentText : HG.muted)
                .frame(minHeight: 44)
                .accessibilityAddTraits(model.isPointing ? .isSelected : [])
            GeometryReader { space in
                if let frame = model.frame {
                    Image(uiImage: frame)
                        .resizable()
                        .scaledToFit()
                        .frame(width: space.size.width, height: space.size.height)
                        .contentShape(Rectangle())
                        .onTapGesture { point in model.tapped(point, in: space.size) }
                        .accessibilityRepresentation {
                            VStack {
                                Slider(value: $target.x, in: 0...1, step: 0.01) { Text(Copy.Preview.across) }
                                Slider(value: $target.y, in: 0...1, step: 0.01) { Text(Copy.Preview.down) }
                                Button(model.isPointing ? Copy.Preview.point : Copy.Preview.tapHere) {
                                    model.activate(target)
                                }
                            }
                            .accessibilityElement(children: .contain)
                            .accessibilityLabel(Copy.Preview.simulator)
                        }
                        .onChange(of: udid) { target = CGPoint(x: 0.5, y: 0.5) }
                } else {
                    Text(Copy.Preview.looking)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .frame(width: space.size.width, height: space.size.height)
                }
            }
            .overlay { if model.isPointing { Rectangle().strokeBorder(HG.accent, lineWidth: 1).allowsHitTesting(false) } }
            .task(id: "\(udid)-\(scenePhase == .active)") {
                guard scenePhase == .active else { return }
                await model.stream(udid)
            }
        } else {
            Text(Copy.Preview.noBootedSimulator)
                .type(.small)
                .foregroundStyle(HG.muted)
                .multilineTextAlignment(.center)
                .padding(Space.side)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

@MainActor
final class PreviewScreenModel: ObservableObject {
    @Published var state = PreviewPhoneState.looking
    @Published var port: Int?
    @Published var size = PreviewSize.fit
    @Published var zoom = PreviewZoom.p100 { didSet { webView?.pageZoom = zoom.scale } }
    @Published var isPointing = false { didSet { tellPointing() } }
    @Published var isSimulator = false
    @Published var line: String?
    @Published var showsProof = false
    @Published var console = PhoneConsole()
    @Published var booting = false
    /// `nil` when the Mac has no simulator to offer.
    @Published var simulators: [SimulatorInfo]?
    @Published var udid: String?
    @Published var frame: UIImage?

    let bridge: PreviewBridge
    private let chat: ChatModel
    fileprivate weak var webView: WKWebView?

    init(chat: ChatModel) {
        self.chat = chat
        bridge = PreviewBridge(client: chat.client, sessionID: chat.session.id)
        bridge.onError = { [weak self] in self?.console.record($0) }
        bridge.onPointed = { [weak self] body in self?.pointed(body) }
    }

    private var revision = 0

    func look(reload: Bool = false) async {
        revision += 1
        let started = revision
        do {
            let answer = try await chat.client.fetchPreviewStatus(sessionID: chat.session.id)
            guard started == revision, !Task.isCancelled else { return }
            state = .after(.success(answer))
        } catch {
            guard started == revision, !Task.isCancelled, !error.isCancellation else { return }
            state = .after(.failure(error))
        }
        bridge.allowedPorts = state.ports
        let next = state.selection(keeping: port)
        if next != port {
            bridge.close()
            if let next { open(next) } else { port = nil }
        } else if reload, next != nil {
            line = nil
            webView?.reload()
        }
        let found = try? await chat.client.fetchSimulatorsStatus()
        guard started == revision, !Task.isCancelled else { return }
        if let found, found.isSupported {
            let choices = (found.value ?? []).filter { $0.available(to: chat.session.id) }
            simulators = choices
            let booted = choices.filter(\.isBooted)
            if !booted.contains(where: { $0.udid == udid }) { udid = booted.first?.udid }
        }
    }

    func boot(_ sim: SimulatorInfo) async {
        guard !booting, simulators?.contains(sim) == true else { return }
        booting = true
        defer { booting = false }
        line = nil
        do {
            let result = try await chat.client.bootSimulator(.init(udid: sim.udid, confirmSecond: true))
            await look()
            let id = result.udid ?? sim.udid
            if simulators?.contains(where: { $0.udid == id && $0.isBooted }) == true { choose(id) }
            else { line = result.line ?? Copy.Preview.noBootedSimulator }
        } catch {
            if !error.isCancellation { line = error.localizedDescription }
        }
    }

    func open(_ next: Int) {
        port = next
        line = nil
        if let url = PreviewAddress.root(port: next) { webView?.load(URLRequest(url: url)) }
    }

    func find() {
        webView?.findInteraction?.presentFindNavigator(showingReplace: false)
    }

    func choose(_ next: String) {
        frame = nil
        udid = next
    }

    func close() {
        revision += 1
        bridge.close()
    }

    fileprivate func tellPointing() {
        webView?.evaluateJavaScript(
            "window.__hgPoint && window.__hgPoint(\(isPointing))", in: nil, in: .defaultClient, completionHandler: nil)
    }

    private func pointed(_ body: Any) {
        guard isPointing, let pin = PreviewPointing.pin(body, id: UUID().uuidString) else { return }
        guard chat.pins.count < PreviewPin.maxPerMessage else {
            line = Copy.Preview.pinLimit
            return
        }
        line = nil
        chat.pins.append(pin)
        guard let webView, let rect = pin.rect, rect[2] > 1, rect[3] > 1 else { return }
        let crop = WKSnapshotConfiguration()
        let zoom = webView.pageZoom
        crop.rect = CGRect(x: rect[0] * zoom, y: rect[1] * zoom, width: rect[2] * zoom, height: rect[3] * zoom)
            .intersection(webView.bounds)
        guard !crop.rect.isEmpty else { return }
        crop.snapshotWidth = NSNumber(value: Double(min(crop.rect.width, 240)))
        webView.takeSnapshot(with: crop) { [weak self] image, _ in
            guard let self, let data = image?.pngData(), data.count < 300_000,
                  let index = self.chat.pins.firstIndex(where: { $0.id == pin.id }) else { return }
            self.chat.pins[index].imageDataURL = "data:image/png;base64,\(data.base64EncodedString())"
        }
    }

    // MARK: Simulator

    func stream(_ udid: String) async {
        guard let session = try? ProjectPath.segment(chat.session.id),
              let device = try? ProjectPath.segment(udid) else { return }
        let socket = PreviewSocketLine(
            client: chat.client,
            path: "/ws/sessions/\(session)/preview/stream?udid=\(device)",
            protocols: []
        ) { [weak self] kind, _, _ in
            if kind == "close" { self?.line = Copy.Preview.lostMac }
        }
        socket.onBinary = { [weak self] data in
            if let image = UIImage(data: data) {
                self?.frame = image
                self?.line = nil
            }
        }
        socket.start()
        defer { socket.close() }
        await waitForCancellation()
    }

    func tapped(_ point: CGPoint, in space: CGSize) {
        guard let frame, let spot = PreviewPointing.fraction(of: point, picture: frame.size, in: space) else { return }
        activate(spot)
    }

    func activate(_ spot: CGPoint) {
        guard let udid, let frame, (0...1).contains(spot.x), (0...1).contains(spot.y) else { return }
        if isPointing {
            guard chat.pins.count < PreviewPin.maxPerMessage else {
                line = Copy.Preview.pinLimit
                return
            }
            let x = spot.x * frame.size.width, y = spot.y * frame.size.height
            chat.pins.append(PreviewPin(
                id: UUID().uuidString, kind: .simulator,
                label: "\(Copy.Preview.simulator) \(Int(x)), \(Int(y))", rect: [Double(x), Double(y), 1, 1]))
            return
        }
        Task {
            do {
                _ = try await chat.client.tapSimulator(udid: udid, SimulatorTapRequest(x: spot.x, y: spot.y))
            } catch {
                line = (error as? APIError)?.errorDescription ?? Copy.Preview.lostMac
            }
        }
    }
}

private struct PreviewPageView: UIViewRepresentable {
    @ObservedObject var model: PreviewScreenModel
    let port: Int

    func makeCoordinator() -> Coordinator { Coordinator(model: model) }

    func makeUIView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        configuration.setURLSchemeHandler(model.bridge, forURLScheme: PreviewAddress.scheme)
        let scripts = configuration.userContentController
        scripts.addUserScript(WKUserScript(source: PreviewSocket.script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        scripts.add(model.bridge, name: PreviewSocket.handlerName)
        scripts.add(model.bridge, name: "hgPageError")
        scripts.addUserScript(WKUserScript(source: """
        (() => {
          const send = message => {
            try { window.webkit.messageHandlers.hgPageError.postMessage(String(message).slice(0, 1000)); } catch {}
          };
          const original = console.error;
          console.error = function(...args) {
            try { send(args.map(x => String(x)).join(' ')); } catch {}
            return original.apply(this, args);
          };
          addEventListener('error', e => { if (e.message) send(e.message); });
          addEventListener('unhandledrejection', e => send(e.reason));
        })();
        """, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        scripts.addUserScript(WKUserScript(
            source: PreviewPointing.script, injectionTime: .atDocumentEnd, forMainFrameOnly: true, in: .defaultClient))
        scripts.add(model.bridge, contentWorld: .defaultClient, name: PreviewPointing.handlerName)
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = context.coordinator
        view.isFindInteractionEnabled = true
        view.isOpaque = false
        view.pageZoom = model.zoom.scale
        model.bridge.attach(view)
        model.webView = view
        if let url = PreviewAddress.root(port: port) { view.load(URLRequest(url: url)) }
        return view
    }

    func updateUIView(_ view: WKWebView, context: Context) {}

    static func dismantleUIView(_ view: WKWebView, coordinator: Coordinator) {
        let scripts = view.configuration.userContentController
        scripts.removeAllScriptMessageHandlers()
        view.stopLoading()
    }

    final class Coordinator: NSObject, WKNavigationDelegate {
        let model: PreviewScreenModel

        init(model: PreviewScreenModel) { self.model = model }

        @MainActor
        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
            guard let url = action.request.url, action.targetFrame != nil,
                  PreviewAddress.mayOpen(url, allowedPorts: model.bridge.allowedPorts) else {
                model.line = Copy.Preview.blockedPage
                return .cancel
            }
            return .allow
        }

        @MainActor
        func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
            model.console = PhoneConsole()
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            model.tellPointing()
        }

        @MainActor
        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            if (error as NSError).code != NSURLErrorCancelled { model.line = Copy.Preview.lostMac }
        }
    }
}

/// The proof pictures alone, for a session whose folder has no checks.
private struct PreviewProofSheet: View {
    @ObservedObject var chat: ChatModel
    @Environment(\.dismiss) private var dismiss
    @State private var proof: ProofSummary?
    @State private var problem: String?
    @State private var isUnsupported = false

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Proof.title, onBack: { dismiss() })
            ScrollView {
                ProofView(
                    proof: proof,
                    status: chat.work?.proof,
                    isStandalone: true,
                    isUnsupported: isUnsupported,
                    problem: problem,
                    loadMedia: chat.client.proofMediaLoader()
                )
                .padding(Space.side)
            }
        }
        .screen()
        .task(id: chat.work?.proof) {
            do {
                let answer = try await chat.client.fetchProofStatus(sessionID: chat.session.id)
                proof = answer.value
                isUnsupported = !answer.isSupported
                problem = nil
            } catch {
                if !error.isCancellation { problem = (error as? APIError)?.errorDescription ?? Copy.Preview.lostMac }
            }
        }
    }
}
