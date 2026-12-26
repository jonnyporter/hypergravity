import AppKit
import SwiftUI

/// Mac Preview side-panel page: address bar, viewport controls, live `WKWebView`, pointing, recording, sign-in, and standalone `ProofView`.
struct PreviewPage<Proof: View>: View {
    @Environment(AppModel.self) private var app

    let proofContent: (PreviewController) -> Proof
    let conversation: Conversation
    @ObservedObject var socket: SessionSocket
    let session: SessionSummary
    var isQuiet = false
    var macAppSecret: String? = nil
    var injectedController: PreviewController? = nil
    var onAddPin: ((PreviewPin) -> Void)? = nil
    var pinsCount = 0

    @State private var ownedController: PreviewController?
    @State private var ownedForKey: String?

    private var activeController: PreviewController? {
        injectedController ?? ownedController
    }

    private var controllerKey: String {
        "\(session.id)|\(session.effectiveProjectPath)|\(app.connectionGeneration)"
    }

    var body: some View {
        Group {
            if let controller = activeController {
                PreviewPageContent(
                    controller: controller,
                    proofContent: proofContent,
                    conversation: conversation,
                    socket: socket,
                    session: session,
                    isQuiet: isQuiet,
                    onAddPin: onAddPin,
                    pinsCount: pinsCount
                )
                .id(ObjectIdentifier(controller))
            } else if let notice = HelperNotice(app.supervisor.state) {
                VStack(spacing: 0) {
                    NoticeView(notice: notice)
                        .padding(20)
                    Spacer()
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
                .background(HG.background)
            } else {
                HStack(spacing: 10) {
                    OrbitRing(size: 16, dotSize: 4)
                    Text(Copy.Preview.looking)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                }
                .padding(20)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .background(HG.background)
            }
        }
        .task(id: controllerKey) {
            ensureController()
        }
        .onChange(of: app.client != nil) { _, hasClient in
            if hasClient { ensureController() }
        }
    }

    private func ensureController() {
        if let injectedController {
            injectedController.configurePins(onAddPin: onAddPin, countProvider: onAddPin == nil ? nil : { pinsCount })
            return
        }
        guard ownedForKey != controllerKey, let client = app.client else { return }
        let old = ownedController
        Task { await old?.detach() }

        let helperPort = app.supervisor.running?.port ?? PreviewNavigationPolicy.defaultHelperPort
        let lmStudioPort = PreviewNavigationPolicy.parsePort(from: app.settings?.lmStudioURL)
            ?? PreviewNavigationPolicy.defaultLMStudioPort
        let macApp = LivePreviewMacAppClient(apiClient: client, macAppSecret: macAppSecret)
        let created = PreviewController(
            sessionID: session.id,
            projectPath: session.effectiveProjectPath,
            previewHelper: client,
            macAppClient: macApp,
            helperPort: helperPort,
            lmStudioPort: lmStudioPort
        )
        created.configurePins(onAddPin: onAddPin, countProvider: onAddPin == nil ? nil : { pinsCount })
        created.updateCurrentTree(conversation.changes?.tree)
        ownedController = created
        ownedForKey = controllerKey
    }
}

private struct PreviewPageContent<Proof: View>: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize

    @Bindable var controller: PreviewController
    let proofContent: (PreviewController) -> Proof
    let conversation: Conversation
    @ObservedObject var socket: SessionSocket
    let session: SessionSummary
    let isQuiet: Bool
    let onAddPin: ((PreviewPin) -> Void)?
    let pinsCount: Int

    @FocusState private var isAddressFocused: Bool
    @FocusState private var isFindFocused: Bool
    @State private var lastCompletedWriteCount = 0

    private var work: Work? { socket.work ?? session.work }
    private var helperNotice: HelperNotice? { HelperNotice(app.supervisor.state) }

    var body: some View {
        // Keep the surface alive so Save before can snapshot the same page.
        let base = ZStack {
            VStack(spacing: 0) { browserContent }
                .opacity(controller.showsProof ? 0 : 1)
                .allowsHitTesting(!controller.showsProof)
                .disabled(controller.showsProof)
                .accessibilityHidden(controller.showsProof)
            if controller.showsProof { proofScreen.background(HG.background) }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .background(HG.background)
        let withSheet = base
            .onKeyPress(keys: ["f", "F"], phases: .down) { press in
                guard press.modifiers.intersection([.command, .control, .option, .shift]) == .command else {
                    return .ignored
                }
                openFind()
                return .handled
            }
            .sheet(isPresented: signInSheetBinding) {
                PreviewSignInSheet(controller: controller)
            }
        return attachLifecycle(to: withSheet)
    }

    private var signInSheetBinding: Binding<Bool> {
        Binding(
            get: { controller.isSignInSheetOpen },
            set: { isOpen in
                if !isOpen { controller.closeSignInSheet() }
            }
        )
    }

    @ViewBuilder
    private var browserContent: some View {
        addressBar
        Rule()
        modeBar
        Rule()
        // Sizes, zoom and pointing need a page; without one the page says how to get one.
        if controller.currentURL != nil || controller.isRecording || controller.mode != PreviewController.Mode.allCases.first {
            toolRow
            Rule()
        }
        if controller.isFindOpen {
            findBar
            Rule()
        }
        banners
        surface
        if controller.showsInspector {
            Rule()
            inspectorDrawer
        }
        // Nothing loaded, nothing to say about it.
        if controller.currentURL != nil || controller.runningPort != nil || controller.consoleErrorCount > 0 || controller.failedRequestCount > 0 {
            Rule()
            statusStrip
        }
    }

    @ViewBuilder
    private var banners: some View {
        if controller.isPreviewUnsupported {
            Text(Copy.Preview.updateMac)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
            Rule()
        }
        if let notice = helperNotice {
            NoticeView(notice: notice)
                .padding(14)
            Rule()
        }
        if let problem = controller.problem {
            ProblemLine(text: problem) {
                controller.dismissProblem()
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
            Rule()
        }
        if let pinProblem = controller.pinProblem {
            ProblemLine(text: pinProblem, isProblem: false) {
                controller.dismissPinProblem()
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 6)
            Rule()
        }
        if let recordingNotice = controller.recordingNotice {
            Text(recordingNotice)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 16)
                .padding(.vertical, 6)
            Rule()
        }
    }

    private func attachLifecycle<V: View>(to content: V) -> some View {
        let helperPort = app.supervisor.running?.port
        let lmStudioURL = app.settings?.lmStudioURL
        let tree = conversation.changes?.tree
        let hasExternalPins = onAddPin != nil
        return content
            .onAppear { handleAppear() }
            .onDisappear { Task { await controller.detach() } }
            .onChange(of: conversation.previewInfo) { _, info in
                controller.acceptStatus(info)
            }
            .onChange(of: conversation.previewURL) { _, _ in
                controller.acceptStatus(conversation.previewInfo)
                openRequestedPage()
            }
            .onChange(of: app.files?.lastSave) { _, save in
                guard let save, save.place == .session(session.id) ||
                    (session.copyOf == nil && save.place == .project(session.effectiveProjectPath)) else { return }
                controller.noteFileChanged(source: .manual)
                Task { await conversation.loadChanges() }
            }
            .onChange(of: tree) { old, new in handleTreeChange(old: old, new: new) }
            .onChange(of: socket.messages) { _, messages in handleMessagesChange(messages) }
            .onChange(of: helperPort) { _, port in
                if let port { controller.updateBlockedPorts(helperPort: port) }
            }
            .onChange(of: lmStudioURL) { _, rawURL in
                if let port = PreviewNavigationPolicy.parsePort(from: rawURL) {
                    controller.updateBlockedPorts(lmStudioPort: port)
                }
            }
            .onChange(of: pinsCount) { _, _ in
                controller.configurePins(onAddPin: onAddPin, countProvider: onAddPin == nil ? nil : { pinsCount })
            }
            .onChange(of: hasExternalPins) { _, _ in
                controller.configurePins(onAddPin: onAddPin, countProvider: onAddPin == nil ? nil : { pinsCount })
            }
    }

    private func handleAppear() {
        controller.configurePins(onAddPin: onAddPin, countProvider: onAddPin == nil ? nil : { pinsCount })
        controller.updateCurrentTree(conversation.changes?.tree)
        controller.updateAccentHex(PreviewPointerScript.accentHex(from: ColorStore.shared.palette.accent))
        lastCompletedWriteCount = completedWriteCount(in: socket.messages)
        Task {
            await controller.attach(socket: socket)
            openRequestedPage()
        }
    }

    private func openRequestedPage() {
        guard let url = conversation.previewURL else { return }
        conversation.previewURL = nil
        controller.navigate(to: url)
    }

    private func handleTreeChange(old: String?, new: String?) {
        controller.updateCurrentTree(new)
        if old != nil && new != nil && old != new {
            controller.noteFileChanged(source: .agent)
        }
    }

    private func handleMessagesChange(_ messages: [ChatMessage]) {
        let count = completedWriteCount(in: messages)
        if count > lastCompletedWriteCount {
            controller.noteFileChanged(source: .agent)
        }
        lastCompletedWriteCount = count
    }

    private func completedWriteCount(in messages: [ChatMessage]) -> Int {
        messages.suffix(4).reduce(0) { total, msg in
            total + msg.toolCalls.filter { $0.status == .completed && !StepWords.isLook($0.name) }.count
        }
    }

    private func openFind() {
        controller.openFind()
        isFindFocused = true
    }

    // MARK: - Proof screen

    private var proofScreen: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                BackBarButton(title: Copy.Preview.title) { controller.closeProof() }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 16)
            .frame(minHeight: 40)
            Rule()
            proofContent(controller)
        }
    }

    // MARK: - Toolbars

    private var addressBar: some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(HStackLayout(spacing: 10))
        return layout {
            HStack(spacing: 8) {
                Button { controller.goBack() } label: {
                    Chevron(direction: .back, width: 5, lineWidth: 1.4)
                        .frame(width: 24, height: 24)
                }
                .buttonStyle(.macQuiet(controller.canGoBack ? HG.ink : HG.dim, .macNote, height: 24))
                .disabled(!controller.canGoBack)
                .accessibilityLabel(Copy.Preview.back)

                Button { controller.goForward() } label: {
                    Chevron(direction: .forward, width: 5, lineWidth: 1.4)
                        .frame(width: 24, height: 24)
                }
                .buttonStyle(.macQuiet(controller.canGoForward ? HG.ink : HG.dim, .macNote, height: 24))
                .disabled(!controller.canGoForward)
                .accessibilityLabel(Copy.Preview.forward)

                Button(Copy.Preview.reload) { controller.reload() }
                    .buttonStyle(.macQuiet(HG.muted, .macNote, height: 24))
            }
            TextField("", text: $controller.addressText, prompt: Text(Copy.Preview.enterAddress).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(.macMonoSmall)
                .foregroundStyle(HG.ink)
                .autocorrectionDisabled()
                .focused($isAddressFocused)
                .lineLimit(1)
                .truncationMode(.middle)
                .help(controller.addressText)
                .accessibilityLabel(Copy.Preview.enterAddress)
                .onSubmit { controller.submitAddress() }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 7)
    }

    private var modeBar: some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
            : AnyLayout(HStackLayout(spacing: 14))
        return layout {
            if !controller.isPreviewUnsupported {
                HStack(spacing: 12) {
                    ForEach(PreviewController.Mode.allCases) { item in
                        Button(item.label) { controller.mode = item }.disabled(controller.isRecording)
                            .buttonStyle(.macQuiet(controller.mode == item ? HG.ink : HG.muted, .macNote, height: 24))
                            .accessibilityAddTraits(controller.mode == item ? .isSelected : [])
                    }
                }
                .accessibilityElement(children: .contain)
                .accessibilityLabel(Copy.Preview.modeLabel)
            }
            if !typeSize.isAccessibilitySize { Spacer(minLength: 0) }
            MoreMenu(label: Copy.Places.moreActions) {
                Button(Copy.Preview.find) { openFind() }
                Toggle(Copy.Preview.autoReload, isOn: $controller.autoReload)
                Divider()
                Button(controller.isRecording ? Copy.Preview.stopRecording : Copy.Preview.record) {
                    Task { await controller.toggleRecording() }
                }
                Button(Copy.Preview.signIn) { controller.openSignInSheet() }
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 6)
    }

    private var toolRow: some View {
        Flow(spacing: 12, lineSpacing: 4) {
            HStack(spacing: 8) {
                ForEach(PreviewController.macSizes) { preset in
                    Button(preset.label) { controller.size = preset }
                        .buttonStyle(.macQuiet(controller.size == preset ? HG.ink : HG.muted, .macNote, height: 24))
                        .accessibilityAddTraits(controller.size == preset ? .isSelected : [])
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityLabel(Copy.Preview.sizeLabel)

            Menu(controller.zoom.label) {
                ForEach(PreviewZoom.allCases) { stop in
                    Button(stop.label) { controller.zoom = stop }
                }
            }
            .menuStyle(.borderlessButton)
            .type(.macMonoSmall)
            .foregroundStyle(HG.muted)
            .fixedSize()
            .accessibilityLabel(Copy.Preview.zoomLabel)

            Button(Copy.Preview.point) {
                controller.isPointing.toggle()
            }
            .buttonStyle(.macQuiet(controller.isPointing ? HG.accentText : HG.muted, .macNote, height: 24))
            .help(Copy.Preview.pinHint)
            .accessibilityAddTraits(controller.isPointing ? .isSelected : [])

            // While it records, the way to stop is in sight.
            if controller.isRecording {
                Button(Copy.Preview.stopRecording) {
                    Task { await controller.toggleRecording() }
                }
                .buttonStyle(.macQuiet(HG.bad, .macNote, height: 24))
            }

            if controller.isRecording, let startedAt = controller.recordingStartedAt {
                HStack(spacing: 6) {
                    Text(Copy.Preview.recording).type(.macNote).foregroundStyle(HG.bad)
                    RunningClock(since: startedAt, color: HG.bad)
                }
            }

            if !controller.isProofUnsupported || controller.showsProof {
                Button(Copy.Preview.proof) {
                    Task { await controller.openProof() }
                }
                .buttonStyle(.macQuiet(HG.muted, .macNote, height: 24))
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var findBar: some View {
        HStack(spacing: 8) {
            TextField("", text: $controller.findQuery, prompt: Text(Copy.Preview.findPlaceholder).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(.macMonoSmall)
                .foregroundStyle(HG.ink)
                .autocorrectionDisabled()
                .focused($isFindFocused)
                .onSubmit { controller.find(backwards: false) }
                .onExitCommand { controller.closeFind() }
                .onChange(of: controller.findQuery) { _, _ in controller.find(backwards: false) }
            if controller.findHasNoMatches && !controller.findQuery.isEmpty {
                Text(Copy.Preview.noMatches)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize()
            }
            Button { controller.find(backwards: true) } label: {
                Chevron(direction: .up, width: 7, lineWidth: 1.4).frame(width: 22, height: 22)
            }
            .buttonStyle(.macQuiet(HG.muted, .macNote, height: 22))
            .accessibilityLabel(Copy.Preview.previousMatch)

            Button { controller.find(backwards: false) } label: {
                Chevron(direction: .down, width: 7, lineWidth: 1.4).frame(width: 22, height: 22)
            }
            .buttonStyle(.macQuiet(HG.muted, .macNote, height: 22))
            .accessibilityLabel(Copy.Preview.nextMatch)

            CloseButton(label: Copy.Preview.closeFind) { controller.closeFind() }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 6)
    }

    // MARK: - Live surface

    @ViewBuilder
    private var surface: some View {
        if controller.mode == .simulator {
            if let api = app.client { SimulatorView(api: api, controller: controller) }
        } else if let webStore = (controller.dataStore as? WebKitPreviewDataStore)?.store {
            GeometryReader { proxy in
                let layout = PreviewViewportLayout.compute(size: controller.size, available: proxy.size)
                ZStack {
                    PreviewWebView(controller: controller, dataStore: webStore)
                        .id(controller.navigationPolicy)
                        .frame(width: layout.contentSize.width, height: layout.contentSize.height)
                        .scaleEffect(layout.scale)
                        .frame(width: layout.frameSize.width, height: layout.frameSize.height)
                        .overlay {
                            if controller.isPointerHighlightActive {
                                Rectangle().strokeBorder(HG.accent, lineWidth: 1).allowsHitTesting(false)
                            } else if controller.size != .window {
                                Rectangle().strokeBorder(HG.rule, lineWidth: 1).allowsHitTesting(false)
                            }
                        }
                        .opacity(helperNotice != nil ? 0.45 : (controller.currentURL == nil ? 0 : 1))
                        .allowsHitTesting(helperNotice == nil && controller.currentURL != nil)

                    if helperNotice != nil, let frame = controller.lastFrameImage {
                        Image(platformImage: frame)
                            .resizable()
                            .scaledToFit()
                            .opacity(0.45)
                            .allowsHitTesting(false)
                    } else if controller.currentURL == nil {
                        emptyState
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            emptyState
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    @ViewBuilder
    private var emptyState: some View {
        VStack(alignment: .leading, spacing: 12) {
            if controller.isLookingForApp {
                HStack(spacing: 10) {
                    OrbitRing(size: 16, dotSize: 4)
                    Text(Copy.Preview.looking)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                }
            } else {
                Text(Copy.Preview.empty)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                Flow(spacing: 12, lineSpacing: 6) {
                    Button(Copy.Preview.enterAddress) { isAddressFocused = true }
                        .buttonStyle(.macPill(isFilled: false, height: 28))
                    if !controller.isProofUnsupported {
                        Button(Copy.Preview.proof) { Task { await controller.openProof() } }
                            .buttonStyle(.macQuiet(HG.muted, .macNote, height: 28))
                    }
                }
            }
        }
        .padding(20)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    // MARK: - Console and network buffer drawer

    private var inspectorDrawer: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 14) {
                ForEach(PreviewController.InspectorTab.allCases) { tab in
                    Button(tab.label) { controller.inspectorTab = tab }
                        .buttonStyle(.macQuiet(controller.inspectorTab == tab ? HG.ink : HG.muted, .macNote, height: 24))
                }
                Spacer(minLength: 0)
                if controller.inspectorTab == .console {
                    bufferControls(buffer: $controller.consoleBuffer) { controller.clearConsole() }
                } else {
                    bufferControls(buffer: $controller.networkBuffer) { controller.clearNetwork() }
                }
                CloseButton(label: Copy.Preview.clear) { controller.showsInspector = false }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 4)
            Rule()
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if controller.inspectorTab == .console {
                        ForEach(controller.consoleBuffer.visible) { entry in
                            Text(verbatim: "[\(entry.level)] \(entry.text)")
                                .type(.macMonoSmall)
                                .foregroundStyle(entry.isError ? HG.bad : HG.muted)
                                .textSelection(.enabled)
                                .lineLimit(3)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.horizontal, 16)
                                .padding(.vertical, 4)
                                .overlay(alignment: .bottom) { Rule() }
                        }
                    } else {
                        ForEach(controller.networkBuffer.visible) { entry in
                            let statusText = entry.status.map(String.init) ?? (entry.error ?? "")
                            Text(verbatim: "\(entry.method) \(statusText) \(entry.url)")
                                .type(.macMonoSmall)
                                .foregroundStyle(entry.isFailure ? HG.bad : HG.muted)
                                .textSelection(.enabled)
                                .lineLimit(1)
                                .truncationMode(.middle)
                                .help(entry.url)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.horizontal, 16)
                                .padding(.vertical, 4)
                                .overlay(alignment: .bottom) { Rule() }
                        }
                    }
                }
            }
            .frame(maxHeight: 160)
        }
    }

    @ViewBuilder
    private func bufferControls<Entry: Equatable & Sendable>(
        buffer: Binding<PreviewEntryBuffer<Entry>>,
        onClear: @escaping () -> Void
    ) -> some View {
        if buffer.wrappedValue.hiddenOlderCount > 0 {
            let label = buffer.wrappedValue.showOlder ? Copy.Preview.showAll200 : Copy.Preview.showOlder
            Button(label) { buffer.wrappedValue.showOlder.toggle() }
                .buttonStyle(.macQuiet(HG.muted, .macNote, height: 24))
        }
        Button(Copy.Preview.clear, action: onClear)
            .buttonStyle(.macQuiet(HG.muted, .macNote, height: 24))
    }

    // MARK: - Status strip

    private var statusStrip: some View {
        let firstTaint = work?.outsideRead.first
        return VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 12) {
                if let port = controller.runningPort {
                    Text(Copy.Preview.runningOn(port))
                        .type(.macMonoSmall)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                }
                if let reloadNote = controller.reloadNote {
                    Text(reloadNote)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                }
                Spacer(minLength: 0)
                if let firstTaint, !firstTaint.isEmpty {
                    Text(Copy.Preview.afterReading(firstTaint))
                        .type(.macMonoSmall)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .help(firstTaint)
                }
            }
            Button {
                controller.showsInspector.toggle()
            } label: {
                Text(Copy.Preview.console(controller.consoleErrorCount, controller.failedRequestCount))
                    .type(.macMonoSmall)
                    .foregroundStyle(
                        (controller.consoleErrorCount > 0 || controller.failedRequestCount > 0) ? HG.bad : HG.dim
                    )
                    .lineLimit(1)
            }
            .buttonStyle(.row)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
    }
}

/// Mac-only confirmation sheet for in-Preview sign-in and clearing stored project sign-in data.
private struct PreviewSignInSheet: View {
    @Environment(\.dismiss) private var dismiss
    @Bindable var controller: PreviewController
    @State private var originInput = ""
    @State private var clearing: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(Copy.Preview.signIn)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)

            Text(Copy.Preview.signInNote)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)

            VStack(alignment: .leading, spacing: 6) {
                MacLabel(Copy.Preview.signInOriginLabel)
                TextField("", text: $originInput, prompt: Text(verbatim: "https://app.example.com").foregroundStyle(HG.dim))
                    .textFieldStyle(.plain)
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.ink)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 8)
                    .background(HG.code, in: RoundedRectangle(cornerRadius: 6))
                    .overlay { RoundedRectangle(cornerRadius: 6).strokeBorder(HG.rule, lineWidth: 1) }
                    .onSubmit { confirm() }
            }

            if let problem = controller.signInProblem {
                WorkProblem(text: problem)
            }

            Rule()

            VStack(alignment: .leading, spacing: 6) {
                MacLabel(Copy.Preview.signInActiveHeading)
                if controller.activeSignInOrigins.isEmpty {
                    Text(Copy.Preview.signInNoActive)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                } else {
                    ForEach(controller.activeSignInOrigins, id: \.self) { origin in
                        HStack(spacing: 12) {
                            Text(verbatim: origin)
                                .type(.macMonoSmall)
                                .foregroundStyle(HG.ink)
                                .lineLimit(1)
                                .truncationMode(.middle)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Button(Copy.Preview.clearSignIn) {
                                clearing = origin
                            }
                            .buttonStyle(.macQuiet(HG.bad, .macNote, height: 24))
                            .disabled(controller.isMutatingSignIn)
                        }
                    }
                }
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Preview.cancel) {
                    controller.closeSignInSheet()
                    dismiss()
                }
                .buttonStyle(.macPill(isFilled: false))
                .keyboardShortcut(.cancelAction)

                Button(Copy.Preview.confirmSignIn) { confirm() }
                    .buttonStyle(.macPill(isFilled: true))
                    .disabled(controller.isMutatingSignIn || originInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    .keyboardShortcut(.defaultAction)
            }
            .padding(.top, 6)
        }
        .padding(24)
        .frame(width: 440, alignment: .leading)
        .sheet(isPresented: Binding(get: { clearing != nil }, set: { if !$0 { clearing = nil } })) {
            if let origin = clearing {
                let action = Copy.Preview.clearSignIn
                SureLocal(Sure(title: Copy.Sure.question(action), action: action, facts: [origin],
                               undo: Copy.Sure.undo, reversible: false, destructive: true)) {
                    Task { await controller.clearSignIn(origin: origin) }
                }
            }
        }
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
        .onAppear {
            if originInput.isEmpty, let url = controller.currentURL,
               let parts = URLComponents(string: url),
               let scheme = parts.scheme, let host = parts.host {
                let portPart = parts.port.map { ":\($0)" } ?? ""
                originInput = PreviewOrigin.normalized("\(scheme)://\(host)\(portPart)") ?? ""
            }
        }
    }

    private func confirm() {
        Task {
            if await controller.beginSignIn(rawOrigin: originInput) {
                dismiss()
            }
        }
    }
}
