import SwiftUI

/// The title appears immediately. Only a fresh preview can arm the button.
@MainActor @Observable
final class SurePrompt {
    typealias Preview = @Sendable () async throws -> Sure?

    private(set) var facts: Sure
    private(set) var ready = false
    private(set) var armed = false
    private(set) var revision = 0
    private(set) var error: String?
    private(set) var finished = false
    #if os(macOS)
    var beforeFirstWindow = false
    var isNotice = false

    func closeNotice() {
        guard isNotice else { return }
        finish(.success(nil))
    }

    var dismissTitle: String?
    var alternatives: [String] = []
    private(set) var choice: String?

    func choose(_ title: String) {
        guard armed, ready, !finished, alternatives.contains(title) else { return }
        choice = title
        accept()
    }
    #endif
    let client: APIClient?
    private let preview: Preview?
    private var resolve: ((Result<Sure?, Error>) -> Void)?

    init(_ draft: Sure, client: APIClient? = nil, preview: Preview? = nil) {
        self.client = client
        facts = draft
        self.preview = preview
        ready = preview == nil
    }

    func load() async {
        guard let preview, !ready, !finished else { return }
        error = nil
        do {
            guard let value = try await preview() else {
                finish(.success(nil))
                return
            }
            try Task.checkCancellation()
            edit(value)
        } catch is CancellationError {
            cancel()
        } catch {
            self.error = Copy.Sure.unavailable
        }
    }

    func edit(_ value: Sure? = nil, problem: String? = nil) {
        revision += 1
        armed = false
        ready = value != nil
        error = problem
        if let value { facts = value }
    }

    func arm() async {
        guard ready, !finished else { return }
        let before = revision
        do { try await Task.sleep(for: .milliseconds(500)) } catch { return }
        if revision == before && ready && !finished { armed = true }
    }

    func accept() {
        guard ready, armed else { return }
        finish(.success(facts))
    }

    func cancel() { finish(.failure(CancellationError())) }

    private func finish(_ result: Result<Sure?, Error>) {
        guard !finished else { return }
        finished = true
        armed = false
        let done = resolve
        resolve = nil
        done?(result)
    }

    // The apps install the presenter at launch. Background transports have no window.
    typealias Present = @MainActor @Sendable (SurePrompt) async throws -> Sure?
    static var presenter: Present?

    static func install() { presenter = { try await $0.ask() } }
    private static var active: SurePrompt?

    func ask() async throws -> Sure? {
        try Task.checkCancellation()
        guard Self.active == nil else { throw CancellationError() }
        Self.active = self
        defer { Self.active = nil }
        #if os(iOS)
        // A link can arrive before the first window on a cold launch.
        for _ in 0..<40 {
            if UIApplication.shared.connectedScenes.contains(where: { scene in
                scene.activationState == .foregroundActive && (scene as? UIWindowScene)?.keyWindow != nil
            }) { break }
            try await Task.sleep(for: .milliseconds(50))
        }
        #endif
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                present { continuation.resume(with: $0) }
            }
        } onCancel: {
            Task { @MainActor in self.cancel() }
        }
    }

    #if os(macOS)
    func makeWindow(over base: NSWindow?) -> NSWindow {
        // AppKit opens at the minimum while the preview is pending. Pin only
        // this window. The same content also appears in narrower SwiftUI sheets.
        let controller = NSHostingController(rootView: SureSheet(prompt: self)
            .frame(width: SureSheet.windowWidth)
            .environment(\.confirmationPage, ConfirmationPage.find(base)))
        controller.safeAreaRegions = []
        let sheet = NSWindow(contentViewController: controller)
        sheet.styleMask = [.titled, .fullSizeContentView]
        sheet.titlebarAppearsTransparent = true
        sheet.titleVisibility = .hidden
        sheet.isReleasedWhenClosed = false
        return sheet
    }
    #endif

    private func present(_ done: @escaping (Result<Sure?, Error>) -> Void) {
        resolve = done
        #if os(macOS)
        let parent = beforeFirstWindow ? nil : (NSApp.keyWindow ?? NSApp.mainWindow)
        var base = parent
        while let previous = base?.sheetParent { base = previous }
        let sheet = makeWindow(over: base)
        if beforeFirstWindow {
            resolve = { result in
                sheet.close()
                done(result)
            }
            sheet.center()
            NSApp.activate()
            sheet.makeKeyAndOrderFront(nil)
            return
        }
        guard var host = parent, host.isVisible else {
            cancel()
            return
        }
        while let next = host.attachedSheet { host = next }
        resolve = { result in
            host.endSheet(sheet)
            done(result)
        }
        host.beginSheet(sheet) { [weak self] _ in self?.cancel() }
        #else
        guard let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene })
            .first(where: { $0.activationState == .foregroundActive }),
              var host = scene.keyWindow?.rootViewController else {
            cancel()
            return
        }
        while let next = host.presentedViewController { host = next }
        guard !host.isBeingDismissed, host.viewIfLoaded?.window != nil else {
            cancel()
            return
        }
        let sheet = UIHostingController(rootView: SureSheet(prompt: self)
            .environment(\.confirmationPage, ConfirmationPage.find(host.viewIfLoaded?.window)))
        sheet.modalPresentationStyle = .pageSheet
        let large = host.traitCollection.preferredContentSizeCategory.isAccessibilityCategory
        sheet.sheetPresentationController?.detents = large ? [.large()] : [.medium(), .large()]
        sheet.sheetPresentationController?.prefersGrabberVisible = true
        resolve = { [weak sheet] result in
            guard let sheet, sheet.presentingViewController != nil, !sheet.isBeingDismissed else {
                done(result)
                return
            }
            sheet.dismiss(animated: true) { done(result) }
        }
        host.present(sheet, animated: true)
        #endif
    }
}

struct SureSheet: View {
    #if os(macOS)
    static let windowWidth: CGFloat = 456
    #endif
    let prompt: SurePrompt
    var editor: AnyView?
    var working = false
    var allowed = true
    var submit: (() -> Void)?
    var cancel: (() -> Void)?
    var retry: (() -> Void)?
    @State private var changes: Sure.Item?
    @State private var reviewing = false
    @State private var sheetID = UUID()
    @Environment(\.confirmationPage) private var page
    @Environment(\.dynamicTypeSize) private var size
    @FocusState private var cancelFocused: Bool
    @AccessibilityFocusState private var reading: Bool

    private var facts: Sure { prompt.facts }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            ViewThatFits(in: .vertical) {
                details.fixedSize(horizontal: false, vertical: true)
                ScrollView { details }
            }
            #if os(macOS)
            if !prompt.alternatives.isEmpty {
                HStack(spacing: 18) {
                    ForEach(prompt.alternatives, id: \.self) { title in
                        Button(title) { prompt.choose(title) }
                            .buttonStyle(.plain)
                            .disabled(!prompt.armed || working)
                    }
                }.foregroundStyle(HG.muted)
            }
            if prompt.isNotice {
                HStack {
                    Spacer(minLength: 0)
                    Button(facts.button) { prompt.closeNotice() }
                        .buttonStyle(.macPill())
                        .keyboardShortcut(.defaultAction)
                        .focused($cancelFocused)
                }
                .onExitCommand { prompt.closeNotice() }
            } else {
                buttons
            }
            #else
            buttons
            #endif
        }
        #if os(macOS)
        .padding(26)
        #else
        .padding(.horizontal, 20)
        .padding(.vertical, 24)
        #endif
        #if os(macOS)
        .frame(minWidth: 320, idealWidth: Self.windowWidth, maxWidth: Self.windowWidth, alignment: .leading)
        .frame(maxHeight: 510)
        .fixedSize(horizontal: false, vertical: true)
        #else
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        #endif
        .background { SheetBacking().ignoresSafeArea() }
        .foregroundStyle(HG.ink)
        .tint(HG.accent)
        .preferredColorScheme(.dark)
        .task { await prompt.load() }
        .task(id: prompt.revision) {
            if editor == nil {
                cancelFocused = true
                reading = true
            }
            await prompt.arm()
        }
        .onAppear {
            page?.show(sheetID)
            cancelFocused = true
            reading = true
        }
        .sheet(isPresented: $reviewing) {
            VStack(alignment: .leading) {
                IconButton(.back, Copy.Sure.back, color: HG.ink) { reviewing = false }.atEdge(.leading).keyboardShortcut(.cancelAction)
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 16) {
                        ForEach(Array((facts.comparison ?? []).enumerated()), id: \.offset) { _, finding in
                            TestComparison(finding: finding, full: true)
                        }
                    }
                }
            }
            .padding(20)
            #if os(macOS)
            .frame(width: 560, height: 490)
            #endif
            .background { SheetBacking().ignoresSafeArea() }
        }
        .sheet(item: $changes) { item in
            SureChanges(item: item, client: prompt.client)
        }
        .onDisappear {
            page?.close(sheetID)
            if editor == nil && changes == nil && !reviewing { prompt.cancel() }
        }
    }

    private var details: some View {
        VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 8) {
                Text(verbatim: facts.title)
                    #if os(macOS)
                    .type(.macTitle)
                    #else
                    .type(.sheetTitle)
                    #endif
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
                if let warning = facts.warning {
                    Text(verbatim: warning).foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                        .task(id: facts.code) {
                            for item in facts.tasks ?? [] {
                                if let ids = item.tests { await prompt.client?.sawTests(ids, sessionID: item.id) }
                            }
                        }
                }
                if let consequence = facts.consequence {
                    Text(verbatim: consequence)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .accessibilityElement(children: .combine)
            .accessibilitySortPriority(2)
            .accessibilityFocused($reading)
            if let findings = facts.comparison, let first = findings.first {
                VStack(alignment: .leading, spacing: 0) {
                    TestComparison(finding: first)
                    if findings.count > 1 {
                        let same = findings.allSatisfy { $0.path == first.path && $0.name == first.name }
                        Button(same ? Copy.Sure.moreInTest(findings.count - 1) : Copy.Checks.showMoreFindings(findings.count - 1)) {
                            reviewing = true
                        }
                        .plainButton(HG.muted)
                        .frame(minHeight: 44)
                    }
                }
                .accessibilitySortPriority(1)
            }
            Grid(alignment: .leadingFirstTextBaseline, horizontalSpacing: 18, verticalSpacing: 10) {
                let tasks = facts.tasks ?? []
                let sameProject = Set(tasks.map(\.project)).count == 1
                ForEach(tasks) { item in
                    if let count = item.files {
                        row(Copy.Sure.changes) {
                            Button { changes = item } label: {
                                ButtonPair(spacing: 8) {
                                    Text(CountWords.files(count)).underline()
                                    ChangeCounts(added: item.added ?? 0, removed: item.removed ?? 0)
                                }
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    if tasks.count > 1 || !facts.title.contains(item.title) {
                        row(Copy.Sure.task) { SureName(text: item.title) }
                    }
                    if (!sameProject || tasks.first?.id == item.id), !item.project.isEmpty {
                        row(Copy.Sure.projectLabel) { SureName(text: item.project) }
                    }
                    if let branch = item.branch, !branch.isEmpty, !facts.title.contains(branch) {
                        row(Copy.Sure.branch) { Text(verbatim: branch).foregroundStyle(HG.muted) }
                    }
                }
                if !facts.context.isEmpty {
                    row(Copy.Sure.detail) {
                        VStack(alignment: .leading, spacing: 4) {
                            ForEach(Array(facts.context.enumerated()), id: \.offset) { index, fact in
                                if facts.consequence != nil && facts.context.count == 2 && index == 1 {
                                    SureName(text: fact)
                                } else {
                                    Text(verbatim: fact).foregroundStyle(HG.muted)
                                }
                            }
                        }
                    }
                }
                if let checks = facts.checks {
                    row(Copy.Sure.checks) { result(checks) }
                }
                if let after = facts.afterwards {
                    row(Copy.Sure.afterwards) { Text(verbatim: after) }
                }
                if prompt.ready {
                    row(Copy.Sure.undoLabel) { Text(verbatim: facts.undo) }
                }
            }
            if let editor { editor.disabled(working) }
            if let error = prompt.error {
                Text(verbatim: error).foregroundStyle(HG.bad)
            } else if !prompt.ready {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text(Copy.Sure.look)
                }
                .foregroundStyle(HG.muted)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        #if os(macOS)
        .type(.macRow)
        #else
        .type(.row)
        #endif
    }

    @ViewBuilder private func row(_ label: String, @ViewBuilder value: () -> some View) -> some View {
        if size.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 3) {
                Text(label).foregroundStyle(HG.muted)
                value()
            }
            .gridCellColumns(2)
        } else {
            GridRow {
                Text(label).foregroundStyle(HG.muted).fixedSize()
                value()
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    private func result(_ checks: Sure.Checks) -> some View {
        let passed = checks.state == "passed"
        let failed = checks.state == "failed"
        let color = passed ? HG.added : failed ? HG.bad : HG.muted
        let text = passed ? Copy.Sure.passed : failed ? Copy.Sure.failed : checks.text
        return HStack(alignment: .firstTextBaseline, spacing: 6) {
            Circle().fill(color).frame(width: 7, height: 7).accessibilityHidden(true)
            if let at = checks.at, let date = Self.date(at) {
                TimelineView(.periodic(from: .now, by: 60)) { time in
                    let age = RelativeDateTimeFormatter().localizedString(for: date, relativeTo: time.date)
                    Text(verbatim: "\(text) \(age)")
                }
            } else {
                Text(verbatim: text)
            }
        }
        .foregroundStyle(color)
        .accessibilityElement(children: .combine)
    }

    private static func date(_ raw: String) -> Date? {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions.insert(.withFractionalSeconds)
        return formatter.date(from: raw) ?? ISO8601DateFormatter().date(from: raw)
    }

    private var cancelTitle: String {
        #if os(macOS)
        prompt.dismissTitle ?? Copy.Sure.cancel
        #else
        Copy.Sure.cancel
        #endif
    }

    private var buttons: some View {
        ButtonPair {
            #if os(macOS)
            Spacer(minLength: 0)
            #endif
            Button(cancelTitle) {
                if let cancel { cancel() } else { prompt.cancel() }
            }
                .disabled(working)
                .keyboardShortcut(.cancelAction)
                .focused($cancelFocused)
                #if os(macOS)
                .buttonStyle(.macPill(isFilled: false))
                #else
                .buttonStyle(PillButtonStyle(kind: .outlined))
                #endif
            if prompt.error != nil {
                Button(Copy.Sure.retry) {
                    if let retry { retry() } else { Task { await prompt.load() } }
                }
                #if os(macOS)
                .buttonStyle(.macPill())
                #endif
            } else {
                Button(facts.button) {
                    guard prompt.armed else { return }
                    if let submit { submit() } else { prompt.accept() }
                }
                .keyboardShortcut(facts.acceptsReturn ? .defaultAction : nil)
                .disabled(!prompt.armed || !allowed || working)
                #if os(macOS)
                .buttonStyle(.macPill(removes: facts.destructive))
                #else
                .buttonStyle(PillButtonStyle(kind: facts.destructive ? .removing : .filled))
                #endif
            }
        }
    }
}

private struct SureChanges: View {
    let item: Sure.Item
    let client: APIClient?
    @Environment(\.dismiss) private var dismiss
    @State private var value: MultiRepoChangesResponse?
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            IconButton(.back, Copy.Sure.back, color: HG.ink) { dismiss() }
                .atEdge(.leading)
                .keyboardShortcut(.cancelAction)
            Text(verbatim: item.title).type(.sheetTitle)
            if let value {
                ScrollView {
                    LazyVStack(alignment: .leading) {
                        if value.isMultiRepo, let repos = value.repos {
                            ForEach(repos) { repo in
                                Text(verbatim: repo.name)
                                files(repo.files)
                            }
                        } else {
                            files(value.files)
                        }
                    }
                }
            } else if failed {
                Text(Copy.Sure.unavailable)
            } else {
                ProgressView()
            }
        }
        .padding(20)
        #if os(macOS)
        .frame(width: 560, height: 490, alignment: .topLeading)
        #else
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        #endif
        .background { SheetBacking().ignoresSafeArea() }
        .foregroundStyle(HG.ink)
        .task {
            value = try? await client?.fetchMultiRepoChanges(sessionID: item.id)
            failed = value == nil
        }
    }

    @ViewBuilder private func files(_ files: [ChangedFileItem]) -> some View {
        if files.isEmpty { Text(Copy.Sure.noChanges) }
        ForEach(files) { file in
            DiffView(path: file.path, diff: .cached(file.diff), file: file)
        }
    }
}

/// A decision that never goes over the connection.
struct SureLocal: View {
    @Environment(\.dismiss) private var dismiss
    @State private var prompt: SurePrompt
    let cancel: (() -> Void)?
    let submit: () -> Void

    init(_ question: Sure, cancel: (() -> Void)? = nil, submit: @escaping () -> Void) {
        _prompt = State(initialValue: SurePrompt(question))
        self.cancel = cancel
        self.submit = submit
    }

    var body: some View {
        SureSheet(prompt: prompt, submit: {
            guard prompt.armed, !prompt.finished else { return }
            prompt.accept()
            dismiss()
            submit()
        }, cancel: { if let cancel { cancel() } else { dismiss() } })
    }
}

/// Editing a message or the selection retires the previous decision.
@MainActor
struct SureForm<Body: Encodable & Equatable & Sendable, Editor: View>: View {
    let client: APIClient?
    let path: String
    let request: Body
    let working: Bool
    let allowed: Bool
    @ViewBuilder let editor: () -> Editor
    let submit: () async -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var approved: Sure.Decision?
    @State private var shown: Body?
    @State private var busy = false
    @State private var retry = 0
    @State private var prompt: SurePrompt

    init(client: APIClient?, path: String, request: Body, title: String, action: String,
         working: Bool, allowed: Bool, @ViewBuilder editor: @escaping () -> Editor,
         submit: @escaping () async -> Void) {
        self.client = client
        self.path = path
        self.request = request
        self.working = working
        self.allowed = allowed
        self.editor = editor
        self.submit = submit
        _prompt = State(initialValue: SurePrompt(Sure(title: title, action: action, facts: [],
                                                     undo: Copy.Sure.undo, reversible: false, destructive: false), client: client))
    }

    var body: some View {
        SureSheet(prompt: prompt, editor: AnyView(editor()), working: working || busy,
                  allowed: allowed && shown == request && approved != nil,
                  submit: send, cancel: { dismiss() }, retry: { retry += 1 })
            .interactiveDismissDisabled(working || busy)
            .task(id: Reload(request: request, path: path, retry: retry)) {
                approved = nil
                prompt.edit()
                do {
                    try await Task.sleep(for: .milliseconds(180))
                    guard let answer = try await client?.prepare(path: path, body: request) else {
                        throw APIError.notConfigured
                    }
                    try Task.checkCancellation()
                    approved = answer
                    shown = request
                    prompt.edit(answer.facts)
                } catch {
                    if !Task.isCancelled { prompt.edit(problem: Copy.Sure.unavailable) }
                }
            }
    }

    private struct Reload: Equatable {
        let request: Body
        let path: String
        let retry: Int
    }

    private func send() {
        guard !busy, !working, allowed, shown == request, let approved, prompt.armed else { return }
        busy = true
        Task {
            let update = Sure.Update()
            await Sure.$update.withValue(update) {
                await Sure.$approval.withValue(approved) { await submit() }
            }
            busy = false
            if let fresh = update.facts, shown == request {
                self.approved = approved.replacing(fresh)
                prompt.edit(fresh)
            } else {
                retry += 1
            }
        }
    }
}

/// Full names remain available when two similar names differ only at the end.
private struct SureName: View {
    let text: String
    @State private var expanded = false

    var body: some View {
        Text(verbatim: text)
            .foregroundStyle(HG.muted)
            .lineLimit(expanded ? nil : 2)
            .truncationMode(.middle)
            .fixedSize(horizontal: false, vertical: true)
            .help(text)
            .onTapGesture { expanded.toggle() }
            // VoiceOver reads the complete name without having to expand it.
            .accessibilityRepresentation { Text(verbatim: text) }
    }
}

/// Keep the changed words, trimming only shared context.
struct TestComparison: View {
    let finding: GuardFinding
    var full = false
    @Environment(\.dynamicTypeSize) private var size

    static func parts(_ text: String, against other: String, full: Bool) -> [(String, Bool)] {
        func words(_ line: String) -> [String] {
            line.matches(of: #/\w+|\W/#).map { String($0.output) }
        }
        let tokens = words(text)
        let reference = words(other)
        // Bound the cost on generated or minified input.
        guard max(tokens.count, reference.count) <= 500 else { return [(text, true)] }
        let changed = Set(tokens.difference(from: reference).insertions.compactMap { edit -> Int? in
            if case let .insert(offset, _, _) = edit { return offset }
            return nil
        })
        var runs: [(String, Bool)] = []
        for (i, token) in tokens.enumerated() {
            let mark = changed.contains(i)
            if runs.last?.1 == mark { runs[runs.count - 1].0 += token }
            else { runs.append((token, mark)) }
        }
        guard !full, !changed.isEmpty else { return runs }
        return runs.map { part, mark in
            if !mark && part.count > 36 { return (String(part.prefix(15)) + "…" + part.suffix(15), false) }
            return (part, mark)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(verbatim: [finding.path, finding.name].filter { !$0.isEmpty }.joined(separator: "  "))
                .type(.monoSmall).foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true).padding(.bottom, 6)
            line(finding.before, against: finding.after, added: false)
            line(finding.after, against: finding.before, added: true)
        }
        .multilineTextAlignment(.leading)
    }

    @ViewBuilder private func line(_ text: String, against other: String, added: Bool) -> some View {
        let code = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if !code.isEmpty {
            let color = added ? HG.added : HG.removed
            let parts = Self.parts(code, against: other.trimmingCharacters(in: .whitespacesAndNewlines),
                                   full: full || size.isAccessibilitySize)
            let value = parts.reduce(into: AttributedString()) { result, part in
                var run = AttributedString(part.0)
                if part.1 { run.backgroundColor = color.opacity(0.32) }
                result.append(run)
            }
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(verbatim: added ? "+" : "-").foregroundStyle(color)
                Text(value).foregroundStyle(HG.ink).fixedSize(horizontal: false, vertical: true)
            }
            .type(.monoSmall)
            .padding(7).frame(maxWidth: .infinity, alignment: .leading)
            .background(added ? HG.addedBack : HG.removedBack)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(Text(verbatim: (added ? Copy.Checks.guardAfter : Copy.Checks.guardBefore) + " " + code))
        }
    }
}
