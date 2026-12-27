import CryptoKit
import Foundation
import Observation
import SwiftUI

#if os(iOS)
import UIKit
#endif

/// Short SHA-256 digest used to key SwiftUI sandbox views without copying 256 KB strings into IDs.
enum SandboxContentDigest {
    static func hex(_ text: String) -> String {
        let digest = SHA256.hash(data: Data(text.utf8))
        return digest.prefix(16).map { String(format: "%02x", $0) }.joined()
    }
}

/// Reference to a verified MCP App UI resource (`ui://`) inside an assistant message.
/// The bridge is enabled only after the host fetches the descriptor from `/api/tools/mcp-app`.
struct MCPAppReference: Equatable, Hashable, Sendable {
    let serverID: String
    let uri: String
    let title: String?

    var renderKey: String {
        "\(serverID)|\(uri)|\(title ?? "")"
    }

    static func parse(from rawJSON: String) -> MCPAppReference? {
        guard rawJSON.utf8.count <= 4096,
              let data = rawJSON.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let serverID = resolveExactAlias(in: object, keys: ["server_id", "server"]),
              let uri = resolveExactAlias(in: object, keys: ["uri", "resourceUri", "resource_uri"]) else {
            return nil
        }
        guard uri.lowercased().hasPrefix("ui://"),
              uri.count > 5,
              !uri.contains("\\"),
              uri.rangeOfCharacter(from: .whitespacesAndNewlines) == nil else {
            return nil
        }
        let rawTitle = (object["title"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
        let title = (rawTitle?.isEmpty == false) ? rawTitle : nil
        return MCPAppReference(serverID: serverID, uri: uri, title: title)
    }

    private static func resolveExactAlias(in object: [String: Any], keys: [String]) -> String? {
        var resolved: String?
        for key in keys where object[key] != nil {
            guard let raw = object[key] as? String else { return nil }
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return nil }
            if let existing = resolved, existing != trimmed { return nil }
            resolved = trimmed
        }
        return resolved
    }
}

enum SandboxToolFailure: Error, Equatable, Sendable {
    case denied(String)
    case unavailable(String)

    var message: String {
        switch self {
        case let .denied(reason), let .unavailable(reason):
            return reason
        }
    }
}

/// Host callbacks wired by Mac and iPhone conversation screens for verified MCP Apps.
@MainActor
struct MCPAppHost {
    var agentMode: () -> AgentMode = { .agent }
    var currentDraft: () -> String = { "" }
    var setDraft: (String) -> Void = { _ in }
    var callTool: (SandboxToolRequest, String) async -> Result<[String: Any], SandboxToolFailure> = { _, _ in
        .failure(.unavailable(Copy.Bridge.toolCallsArentAvailableHere)) // words: draft
    }
    var loadDescriptor: ((_ serverID: String, _ uri: String) async throws -> MCPAppDescriptor)? = nil
}

extension MCPAppHost {
    /// What the app of a tool may do in a conversation.
    static func conversation(
        client: APIClient?, sessionID: String, mode: AgentMode,
        draft: @escaping () -> String, setDraft: @escaping (String) -> Void
    ) -> MCPAppHost {
        var host = MCPAppHost()
        host.agentMode = { mode }
        host.currentDraft = draft
        host.setDraft = setDraft
        if let client {
            host.loadDescriptor = { try await client.mcpApp(serverID: $0, uri: $1, sessionID: sessionID) }
            host.callTool = { request, uri in
                do {
                    let reply = try await client.callAppTool(request, uri: uri, session: sessionID)
                    if reply.status == "rejected" { return .failure(.denied(reply.output)) }
                    return .success([
                        "content": [["type": "text", "text": reply.output]],
                        "isError": reply.status != "completed"
                    ])
                } catch {
                    return .failure(.unavailable(error.localizedDescription))
                }
            }
        }
        return host
    }
}

extension EnvironmentValues {
    @Entry var mcpAppHost: MCPAppHost? = nil
}

/// Limits live `WKWebView` instances across a transcript using `SandboxMountBudget`.
@MainActor
@Observable
final class SandboxMountPool {
    static let shared = SandboxMountPool()

    private(set) var budget = SandboxMountBudget(limit: WebSandboxPolicy.maxLiveViews)

    func mount(_ id: String) {
        budget.mount(id)
    }

    func unmount(_ id: String) {
        budget.unmount(id)
    }

    func isMounted(_ id: String) -> Bool {
        budget.isMounted(id)
    }
}

/// Tracks concurrent MCP App `tools/call` approvals so one completion never hides another.
struct SandboxPendingTools: Equatable, Sendable {
    struct Entry: Equatable, Identifiable, Sendable {
        let id: UUID
        let name: String
    }

    private(set) var entries: [Entry] = []

    var isEmpty: Bool { entries.isEmpty }
    var names: [String] { entries.map(\.name) }

    @discardableResult
    mutating func begin(name: String, id: UUID = UUID()) -> UUID {
        entries.append(Entry(id: id, name: name))
        return id
    }

    mutating func finish(id: UUID) {
        entries.removeAll { $0.id == id }
    }

    mutating func clear() {
        entries.removeAll()
    }
}

enum MCPAppDialogTarget: Equatable, Sendable {
    case card
    case sheet
}

enum MCPAppDialogRouting {
    static func target(isExpanded: Bool, isIOS: Bool) -> MCPAppDialogTarget {
        (isIOS && isExpanded) ? .sheet : .card
    }
}

/// Pure display constants and identity helpers for `MCPAppCard`.
enum MCPAppCardState {
    static let collapsedHeight: CGFloat = 480
    static let expandedHeight: CGFloat = 720
    static var unmountedButtonTitle: String { Copy.Docs.showPreview }

    static func height(isExpanded: Bool) -> CGFloat {
        isExpanded ? expandedHeight : collapsedHeight
    }

    static func isContentWithinLimit(_ content: String) -> Bool {
        content.utf8.count <= WebSandboxPolicy.maxHTMLBytes
    }

    static func title(for policy: WebSandboxPolicy, descriptorTitle: String? = nil) -> String {
        if let cleaned = descriptorTitle?.trimmingCharacters(in: .whitespacesAndNewlines), !cleaned.isEmpty {
            return cleaned
        }
        return Copy.Docs.interactivePreview
    }

    static func contentKey(policy: WebSandboxPolicy, content: String, title: String? = nil) -> String {
        "\(policy.viewIdentity)|\(title ?? "")|\(SandboxContentDigest.hex(content))"
    }

    static func descriptorKeys(for descriptors: [MCPAppDescriptor]) -> [String] {
        var counts: [String: Int] = [:]
        return descriptors.map { descriptor in
            let policy = WebSandboxPolicy.forMCPApp(descriptor)
            let base = contentKey(policy: policy, content: descriptor.html, title: descriptor.title)
            let occurrence = counts[base, default: 0]
            counts[base] = occurrence + 1
            return "\(base)#\(occurrence)"
        }
    }
}

/// Loads a verified MCP App descriptor from the host helper before mounting `MCPAppCard`.
struct MCPAppReferenceCard: View {
    let reference: MCPAppReference

    @Environment(\.mcpAppHost) private var host
    @State private var descriptor: MCPAppDescriptor?
    @State private var loadError = false
    @State private var showSpinner = false
    @State private var retryCount = 0

    var body: some View {
        Group {
            if let descriptor {
                let cardKey = MCPAppCardState.contentKey(
                    policy: WebSandboxPolicy.forMCPApp(descriptor),
                    content: descriptor.html,
                    title: descriptor.title
                )
                MCPAppCard(descriptor: descriptor, uri: reference.uri)
                    .id(cardKey)
            } else if host?.loadDescriptor == nil {
                unloadedCard(message: Copy.Docs.couldNotOpenFile, canRetry: false)
            } else if loadError {
                unloadedCard(message: Copy.Docs.couldNotOpenFile, canRetry: true)
            } else {
                VStack(alignment: .leading, spacing: 6) {
                    Rule()
                    HStack(spacing: 10) {
                        if showSpinner {
                            OrbitRing(size: 16, dotSize: 5, lineWidth: 1.4)
                        }
                        Text(Copy.Docs.loadingPreview)
                            .type(.label)
                            .foregroundStyle(HG.muted)
                    }
                    .padding(.vertical, 10)
                    Rule()
                }
                .task(id: "\(reference.renderKey)|\(retryCount)") {
                    showSpinner = false
                    let spinnerTask = Task {
                        try? await Task.sleep(for: .milliseconds(400))
                        if !Task.isCancelled { showSpinner = true }
                    }
                    defer { spinnerTask.cancel() }
                    guard let loader = host?.loadDescriptor else { return }
                    do {
                        let loaded = try await loader(reference.serverID, reference.uri)
                        guard !Task.isCancelled else { return }
                        guard MCPAppCardState.isContentWithinLimit(loaded.html) else {
                            loadError = true
                            return
                        }
                        descriptor = loaded
                    } catch {
                        guard !Task.isCancelled else { return }
                        loadError = true
                    }
                }
            }
        }
        .onChange(of: reference) { _, _ in
            descriptor = nil
            loadError = false
            showSpinner = false
            retryCount = 0
        }
    }

    private func unloadedCard(message: String, canRetry: Bool) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Rule()
            HStack(spacing: 12) {
                Text(reference.title ?? Copy.Docs.interactivePreview)
                    .type(.label)
                    .foregroundStyle(HG.ink)
                Spacer(minLength: 0)
                if canRetry {
                    Button(Copy.Docs.tryAgain) {
                        loadError = false
                        retryCount += 1
                    }
                    .buttonStyle(.quiet(HG.muted, .label))
                }
            }
            Text(message)
                .type(.label)
                .foregroundStyle(HG.muted)
            Rule()
        }
    }
}

private struct MCPAppPendingLink: Identifiable {
    let id = UUID()
    let url: URL
    let host: String
}

private struct MCPAppPendingDraft: Identifiable {
    let id = UUID()
    let existing: String
    let incoming: String
}

private struct MCPAppDialogsModifier: ViewModifier {
    let isActive: Bool
    @Binding var pendingLink: MCPAppPendingLink?
    @Binding var pendingDraft: MCPAppPendingDraft?
    let onOpenLink: (MCPAppPendingLink) -> Void
    let onApplyDraft: (MCPAppPendingDraft, SandboxDraftAction) -> Void

    func body(content: Content) -> some View {
        content
            .confirmationDialog(
                pendingLink.map { Copy.Docs.openLinkTitle($0.host) } ?? "",
                isPresented: Binding(
                    get: { isActive && pendingLink != nil },
                    set: { if !$0 { pendingLink = nil } }
                ),
                titleVisibility: .visible
            ) {
                if let link = pendingLink {
                    Button(Copy.Docs.openLink) {
                        onOpenLink(link)
                    }
                }
                Button(Copy.Docs.cancel, role: .cancel) { pendingLink = nil }
            }
            .confirmationDialog(
                Copy.Docs.replaceDraftTitle,
                isPresented: Binding(
                    get: { isActive && pendingDraft != nil },
                    set: { if !$0 { pendingDraft = nil } }
                ),
                titleVisibility: .visible
            ) {
                if let draft = pendingDraft {
                    Button(Copy.Docs.replaceDraft) {
                        onApplyDraft(draft, .replace)
                    }
                    Button(Copy.Docs.appendDraft) {
                        onApplyDraft(draft, .append)
                    }
                }
                Button(Copy.Docs.cancel, role: .cancel) { pendingDraft = nil }
            } message: {
                Text(Copy.Docs.replaceDraftNote)
            }
    }
}

#if os(iOS)
@MainActor
private final class IOSWebViewHolder {
    let hostingController: UIHostingController<AnyView>

    init(rootView: AnyView) {
        let controller = UIHostingController(rootView: rootView)
        controller.view.backgroundColor = .clear
        controller.view.translatesAutoresizingMaskIntoConstraints = false
        hostingController = controller
    }

    func update(rootView: AnyView) {
        hostingController.rootView = rootView
    }
}

/// Reparents one live `UIHostingController<AnyView>` between the inline card and the modal
/// sheet on iOS so expanding and collapsing keeps DOM and JavaScript state intact.
private struct ReparentedWebView: UIViewRepresentable {
    enum Slot { case inline, sheet }

    let holder: IOSWebViewHolder
    let rootView: AnyView
    let slot: Slot
    let activeSlot: Slot

    func makeUIView(context: Context) -> UIView {
        let container = UIView()
        container.backgroundColor = .clear
        container.clipsToBounds = true
        return container
    }

    func updateUIView(_ container: UIView, context: Context) {
        guard slot == activeSlot else { return }
        holder.update(rootView: rootView)
        guard let hosted = holder.hostingController.view else { return }
        guard hosted.superview !== container else { return }
        hosted.removeFromSuperview()
        container.addSubview(hosted)
        let guide = container.safeAreaLayoutGuide
        NSLayoutConstraint.activate([
            hosted.topAnchor.constraint(equalTo: guide.topAnchor),
            hosted.bottomAnchor.constraint(equalTo: guide.bottomAnchor),
            hosted.leadingAnchor.constraint(equalTo: guide.leadingAnchor),
            hosted.trailingAnchor.constraint(equalTo: guide.trailingAnchor),
        ])
    }

    static func dismantleUIView(_ container: UIView, coordinator: ()) {
        container.subviews.forEach { $0.removeFromSuperview() }
    }
}
#endif

/// Framed zero-network sandbox for `html-preview`/`svg` fences and verified MCP Apps.
struct MCPAppCard: View {
    let policy: WebSandboxPolicy
    let content: String
    let title: String

    @Environment(\.mcpAppHost) private var host
    @Environment(\.openURL) private var openURL

    @State private var mountID = UUID().uuidString
    @State private var channel: SandboxBridgeChannel?
    @State private var isExpanded = false
    @State private var documentError: String?
    @State private var pendingTools = SandboxPendingTools()
    @State private var toolTasks: [UUID: Task<Void, Never>] = [:]
    @State private var toolError: String?
    @State private var pendingLink: MCPAppPendingLink?
    @State private var pendingDraft: MCPAppPendingDraft?
    #if os(iOS)
    @State private var webHolder: IOSWebViewHolder?
    #endif

    init(policy: WebSandboxPolicy, content: String, title: String? = nil) {
        self.policy = policy
        self.content = content
        self.title = MCPAppCardState.title(for: policy, descriptorTitle: title)
    }

    private var resourceURI: String?

    init(descriptor: MCPAppDescriptor, uri: String? = nil) {
        resourceURI = uri
        let policy = WebSandboxPolicy.forMCPApp(descriptor)
        self.policy = policy
        self.content = descriptor.html
        self.title = MCPAppCardState.title(for: policy, descriptorTitle: descriptor.title)
    }

    private var pool: SandboxMountPool { SandboxMountPool.shared }
    private var isMounted: Bool { pool.isMounted(mountID) }
    private var isWithinLimit: Bool { MCPAppCardState.isContentWithinLimit(content) }
    private var contentKey: String { MCPAppCardState.contentKey(policy: policy, content: content, title: title) }
    private var dialogTarget: MCPAppDialogTarget {
        #if os(iOS)
        MCPAppDialogRouting.target(isExpanded: isExpanded, isIOS: true)
        #else
        MCPAppDialogRouting.target(isExpanded: isExpanded, isIOS: false)
        #endif
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Rule()
            header
            statusLines
            sandboxBody
            Rule()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .onAppear {
            if policy.bridgeEnabled, channel == nil {
                channel = SandboxBridgeChannel()
            }
            pool.mount(mountID)
            #if os(iOS)
            ensureWebHolder()
            #endif
        }
        .onDisappear {
            if !isExpanded {
                teardownRuntime()
            }
        }
        .onChange(of: isMounted) { _, mounted in
            if mounted {
                if policy.bridgeEnabled, channel == nil {
                    channel = SandboxBridgeChannel()
                }
                #if os(iOS)
                ensureWebHolder()
                #endif
            } else {
                cancelActiveToolCalls()
                #if os(iOS)
                webHolder = nil
                #endif
            }
        }
        .onChange(of: contentKey) { _, _ in
            cancelActiveToolCalls()
            documentError = nil
            toolError = nil
            pendingLink = nil
            pendingDraft = nil
            isExpanded = false
            channel = policy.bridgeEnabled ? SandboxBridgeChannel() : nil
            #if os(iOS)
            webHolder = nil
            if isMounted {
                ensureWebHolder()
            }
            #endif
        }
        .modifier(MCPAppDialogsModifier(
            isActive: dialogTarget == .card,
            pendingLink: $pendingLink,
            pendingDraft: $pendingDraft,
            onOpenLink: openConfirmedLink,
            onApplyDraft: applyDraft
        ))
        #if os(iOS)
        .sheet(isPresented: $isExpanded) {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(verbatim: title)
                            .type(.bar)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Text(Copy.Docs.sandboxCaption)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                    }
                    Spacer(minLength: 12)
                    Button(Copy.Docs.collapse) { isExpanded = false }
                        .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 12)
                Rule()
                if let webHolder {
                    ReparentedWebView(
                        holder: webHolder,
                        rootView: AnyView(webView),
                        slot: .sheet,
                        activeSlot: isExpanded ? .sheet : .inline
                    )
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if !isMounted {
                    Button(MCPAppCardState.unmountedButtonTitle) {
                        if policy.bridgeEnabled, channel == nil {
                            channel = SandboxBridgeChannel()
                        }
                        pool.mount(mountID)
                        ensureWebHolder()
                    }
                    .buttonStyle(.quiet(HG.muted, .label, alignment: .leading))
                    .padding(Space.side)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                }
            }
            .background(HG.background)
            .modifier(MCPAppDialogsModifier(
                isActive: dialogTarget == .sheet,
                pendingLink: $pendingLink,
                pendingDraft: $pendingDraft,
                onOpenLink: openConfirmedLink,
                onApplyDraft: applyDraft
            ))
        }
        #endif
    }

    private var header: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: title)
                    .type(.label)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .truncationMode(.middle)
                Text(Copy.Docs.sandboxCaption)
                    .type(.label)
                    .foregroundStyle(HG.dim)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if isWithinLimit, documentError == nil {
                Button(isExpanded ? Copy.Docs.collapse : Copy.Docs.expand) {
                    if !isMounted { pool.mount(mountID) }
                    if policy.bridgeEnabled, channel == nil {
                        channel = SandboxBridgeChannel()
                    }
                    #if os(iOS)
                    ensureWebHolder()
                    #endif
                    isExpanded.toggle()
                }
                .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
            }
        }
    }

    @ViewBuilder
    private var statusLines: some View {
        ForEach(pendingTools.entries) { entry in
            Text(Copy.Phrase.approval("\(Copy.Docs.waitingForApproval)", "\(entry.name)"))
                .type(.label)
                .foregroundStyle(HG.muted)
        }
        if let toolError {
            Text(verbatim: toolError)
                .type(.label)
                .foregroundStyle(HG.bad)
        }
    }

    @ViewBuilder
    private var sandboxBody: some View {
        if !isWithinLimit {
            Text(Copy.Docs.previewTooLarge)
                .type(.label)
                .foregroundStyle(HG.bad)
                .padding(.vertical, 8)
        } else if let documentError {
            Text(verbatim: documentError)
                .type(.label)
                .foregroundStyle(HG.bad)
                .padding(.vertical, 8)
        } else if !isMounted {
            Button(MCPAppCardState.unmountedButtonTitle) {
                if policy.bridgeEnabled, channel == nil {
                    channel = SandboxBridgeChannel()
                }
                pool.mount(mountID)
                #if os(iOS)
                ensureWebHolder()
                #endif
            }
            .buttonStyle(.quiet(HG.muted, .label, alignment: .leading))
            .padding(.vertical, 8)
        } else if policy.bridgeEnabled && channel == nil {
            Text(Copy.Docs.loadingPreview)
                .type(.label)
                .foregroundStyle(HG.muted)
                .padding(.vertical, 8)
        } else {
            #if os(iOS)
            if let webHolder {
                ReparentedWebView(
                    holder: webHolder,
                    rootView: AnyView(webView),
                    slot: .inline,
                    activeSlot: isExpanded ? .sheet : .inline
                )
                .frame(maxWidth: .infinity)
                .frame(height: MCPAppCardState.collapsedHeight)
                .clipped()
            } else {
                Text(Copy.Docs.loadingPreview)
                    .type(.label)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 8)
            }
            #else
            webView
                .frame(maxWidth: .infinity)
                .frame(height: MCPAppCardState.height(isExpanded: isExpanded))
                .clipped()
            #endif
        }
    }

    private var webView: some View {
        SandboxWebView(
            policy: policy,
            content: content,
            agentMode: host?.agentMode() ?? .agent,
            channel: policy.bridgeEnabled ? channel : nil,
            onEvent: handleEvent
        )
    }

    #if os(iOS)
    @MainActor
    private func ensureWebHolder() {
        guard isWithinLimit, documentError == nil, isMounted else { return }
        if policy.bridgeEnabled && channel == nil {
            channel = SandboxBridgeChannel()
        }
        if webHolder == nil {
            webHolder = IOSWebViewHolder(rootView: AnyView(webView))
        } else {
            webHolder?.update(rootView: AnyView(webView))
        }
    }
    #endif

    @MainActor
    private func teardownRuntime() {
        cancelActiveToolCalls()
        #if os(iOS)
        webHolder = nil
        #endif
        pool.unmount(mountID)
    }

    @MainActor
    private func cancelActiveToolCalls() {
        for task in toolTasks.values {
            task.cancel()
        }
        toolTasks.removeAll()
        pendingTools.clear()
    }

    @MainActor
    private func openConfirmedLink(_ link: MCPAppPendingLink) {
        openURL(link.url)
        pendingLink = nil
    }

    @MainActor
    private func handleEvent(_ event: SandboxHostEvent) {
        switch event {
        case let .documentRejected(reason):
            documentError = reason == .payloadTooLarge ? Copy.Docs.previewTooLarge : Copy.Docs.couldNotOpenFile
            #if os(iOS)
            webHolder = nil
            #endif
        case let .openLink(url, host):
            guard policy.bridgeEnabled else { return }
            pendingLink = MCPAppPendingLink(url: url, host: host)
        case let .draftMessage(text):
            guard policy.bridgeEnabled, let host else { return }
            switch WebSandboxPolicy.resolveDraft(existing: host.currentDraft(), incoming: text) {
            case let .placeImmediately(clean):
                host.setDraft(clean)
            case let .needsConfirmation(existing, incoming):
                pendingDraft = MCPAppPendingDraft(existing: existing, incoming: incoming)
            case .unchanged:
                break
            }
        case let .toolCall(request):
            guard policy.bridgeEnabled else { return }
            runToolCall(request)
        }
    }

    @MainActor
    private func applyDraft(_ pending: MCPAppPendingDraft, action: SandboxDraftAction) {
        defer { pendingDraft = nil }
        guard let host else { return }
        let updated = WebSandboxPolicy.applyDraft(
            existing: host.currentDraft(),
            incoming: pending.incoming,
            action: action
        )
        host.setDraft(updated)
    }

    @MainActor
    private func runToolCall(_ request: SandboxToolRequest) {
        let activeChannel = channel
        guard let host, let resourceURI else {
            if let reqID = request.requestID {
                activeChannel?.sendError(id: reqID, code: -32001, message: Copy.Bridge.toolCallsArentAvailableHere) // words: draft
            }
            return
        }
        toolError = nil
        let capturedKey = contentKey
        let callID = pendingTools.begin(name: request.toolName)
        let task = Task {
            let outcome = await host.callTool(request, resourceURI)
            toolTasks.removeValue(forKey: callID)
            pendingTools.finish(id: callID)
            guard !Task.isCancelled, contentKey == capturedKey else { return }
            switch outcome {
            case let .success(result):
                if let reqID = request.requestID {
                    activeChannel?.sendResponse(id: reqID, result: result)
                }
            case let .failure(failure):
                toolError = failure.message
                if let reqID = request.requestID {
                    activeChannel?.sendError(id: reqID, code: -32001, message: failure.message)
                }
            }
        }
        toolTasks[callID] = task
    }
}
