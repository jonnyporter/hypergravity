import SwiftUI

/// The Mac: its memory, and the models it has.
struct MacScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @State private var context: ContextLengthOption = .k32
    @State private var asked: ModelInfo?
    @State private var asksToUnload = false
    @State private var isUnloading = false
    @State private var problem: String?

    private var mac: String { MacWords.kind(appState.connectionConfig?.macName ?? "") }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: "Your \(mac)") {
                Button { navigator.open(.connection) } label: {
                    HStack(spacing: 8) {
                        Text(place)
                        Chevron().foregroundStyle(HG.dim)
                    }
                }
                .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
                .accessibilityLabel("Connection, \(place)")
            }
            if let issue = appState.connectionIssue, !appState.isConnected {
                OutOfReach(issue: issue)
            } else {
                page
            }
        }
        .screen()
        .task(id: scenePhase == .active && navigator.path.last == .mac) {
            guard scenePhase == .active, navigator.path.last == .mac else { return }
            await appState.refreshModelsAndStatus()
            // Memory changes all the time. Old numbers would look like current ones.
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(3500))
                guard !Task.isCancelled else { return }
                await appState.refreshLiveSilently()
            }
        }
        .sheet(item: $asked) { model in
            ModelSheet(appState: appState, model: model, context: context) { choice in
                guard choice == .load else { return }
                appState.startLoading(modelID: model.id, contextLength: context.rawValue)
                navigator.open(.loading)
            }
        }
        .confirmationDialog("Unload while a session works?", isPresented: $asksToUnload, titleVisibility: .visible) {
            Button("Unload", role: .destructive, action: unload)
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("The session stops until a model is loaded again.")
        }
    }

    private var place: String {
        guard appState.isConnected || appState.connectionIssue == nil else { return "Not connected" }
        return (appState.connectionConfig?.activeRoute ?? .lan).place
    }

    private var page: some View {
        ScreenPage {
            VStack(spacing: 0) {
                memory
                VStack(alignment: .leading, spacing: 0) {
                    ContextPicker(context: $context)
                        .padding(.top, 24)
                    if let loaded = appState.models.first(where: \.loaded), context != .k32 {
                        Button("Load \(loaded.displayName) again with \(context.label)") { asked = loaded }
                            .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                    }
                    if let load = appState.load, load.phase == .running {
                        Button { navigator.open(.loading) } label: {
                            LinkRowLabel(title: "Loading \(appState.displayName(for: load.modelID))", note: "See how far it is")
                        }
                        .buttonStyle(.row)
                        .padding(.top, 14)
                    }
                    if let problem { ProblemText(problem).padding(.top, 12) }
                    ModelList { model in
                        guard !isUnloading else { return }
                        asked = model
                    } trailing: { model in
                        if model.id == appState.models.first(where: \.loaded)?.id {
                            Button(isUnloading ? "Unloading" : (loadedCount > 1 ? "Unload all" : "Unload")) {
                                if appState.sessions.contains(where: \.isActive) { asksToUnload = true } else { unload() }
                            }
                            .buttonStyle(.quiet(HG.accentText, .label))
                            .disabled(isUnloading)
                        }
                    }
                    .padding(.top, 8)
                }
                .padding(.horizontal, Space.side)
            }
        }
        .pullForNews { await appState.refreshModelsAndStatus() }
    }

    private var loadedCount: Int { appState.models.filter(\.loaded).count }

    @ViewBuilder
    private var memory: some View {
        let share = MemoryShare(status: appState.serverStatus, models: appState.models)
        MemoryHole(
            share: share,
            state: BlackHoleState(appState.sessions.first(where: \.isActive)?.activeState ?? .idle),
            size: 250, lineWidth: 5, gap: 3,
            touch: .turnAndRipple,
            isCovered: navigator.path.last != .mac
        )
        .padding(.top, 8)
        if let share {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 18) { legends(share) }
                VStack(alignment: .leading, spacing: 6) { legends(share) }
            }
            .padding(.horizontal, Space.side)
            .padding(.top, 14)
            // The ring says the same in one sentence.
            .accessibilityHidden(true)
        }
        if let note = MemoryWords.note(status: appState.serverStatus, share: share) {
            Text(note)
                .type(.label)
                .foregroundStyle(HG.muted)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 28)
                .padding(.top, 8)
        }
    }

    @ViewBuilder
    private func legends(_ share: MemoryShare) -> some View {
        legend(HG.accent, "Model", share.modelText)
        legend(HG.dim, "Apps", MemoryWords.gigabytes(share.apps))
        legend(HG.rule, "Free", MemoryWords.gigabytes(share.free))
    }

    private func legend(_ color: Color, _ title: String, _ value: String) -> some View {
        HStack(spacing: 8) {
            Circle().fill(color).frame(width: 10, height: 10)
            Text(title).type(.label).foregroundStyle(HG.muted)
            Text(value).type(.monoSmall).foregroundStyle(HG.ink)
        }
        .fixedSize()
    }

    private func unload() {
        isUnloading = true
        problem = nil
        Task {
            do { try await appState.unloadModels() } catch { problem = appState.message(for: error) }
            isUnloading = false
        }
    }
}

/// In place of anything that needs the Mac to answer.
struct OutOfReach: View {
    let issue: ConnectionIssue

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        ScreenPage {
            VStack(spacing: 10) {
                QuietHole(size: 200).padding(.top, 40).padding(.bottom, 24)
                Text(issue.title).type(.title).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
                Text(issue.message).type(.body).foregroundStyle(HG.muted)
            }
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 28)
        } bottom: {
            if issue.isFixedByPairing {
                Button(issue.pairingActionTitle) { navigator.open(.pairAgain) }.buttonStyle(.pill())
            } else {
                Button(appState.isRefreshing ? "Trying" : "Try again") { Task { await appState.refreshAll() } }
                    .buttonStyle(.pill())
                    .disabled(appState.isRefreshing)
            }
        }
    }
}

/// How many tokens a model keeps in mind.
struct ContextPicker: View {
    @Binding var context: ContextLengthOption

    var body: some View {
        VStack(spacing: 6) {
            SectionLabel("How much it can keep in mind", trailing: "tokens")
            SegmentRow(
                label: "How much it can keep in mind, in tokens",
                options: ContextLengthOption.allCases, selection: $context, isMono: true
            ) { $0.label }
        }
    }
}

// MARK: - The list

/// All models on the Mac, with a search and a quiet filter.
struct ModelList<Trailing: View>: View {
    enum Filter: String, CaseIterable, Identifiable {
        case all, loaded, pictures, abliterated
        var id: String { rawValue }

        var title: String {
            switch self {
            case .all: return "All"
            case .loaded: return "Loaded"
            case .pictures: return "Can see pictures"
            case .abliterated: return "Abliterated"
            }
        }

        var heading: String {
            switch self {
            case .all: return "Models on this Mac"
            case .loaded: return "Loaded models"
            case .pictures: return "Models that can see pictures"
            case .abliterated: return "Abliterated models"
            }
        }

        func takes(_ model: ModelInfo) -> Bool {
            switch self {
            case .all: return true
            case .loaded: return model.loaded
            case .pictures: return model.isVision
            case .abliterated: return model.isAbliterated
            }
        }
    }

    /// The one that is chosen here, where that is not the loaded one.
    var selectedID: String?
    let onChoose: (ModelInfo) -> Void
    @ViewBuilder let trailing: (ModelInfo) -> Trailing

    @EnvironmentObject private var appState: AppState
    @State private var filter: Filter = .all
    @State private var search = ""
    @State private var isSearching = false
    @FocusState private var searchHasFocus: Bool

    private var models: [ModelInfo] {
        let words = search.trimmingCharacters(in: .whitespacesAndNewlines)
        return appState.models
            .filter { model in
                filter.takes(model) && (words.isEmpty
                    || [model.displayName, model.id, model.architecture, model.paramsLabel, model.quantFormat]
                        .contains { $0.localizedCaseInsensitiveContains(words) })
            }
            // Loaded first, too large last, otherwise as the Mac lists them.
            .enumerated()
            .sorted { rank($0.element) == rank($1.element) ? $0.offset < $1.offset : rank($0.element) < rank($1.element) }
            .map(\.element)
    }

    private func rank(_ model: ModelInfo) -> Int { model.loaded ? 0 : (model.fitsInMemory ? 1 : 2) }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 0) {
                SectionLabel(filter.heading)
                Menu {
                    Picker("Show", selection: $filter) {
                        ForEach(Filter.allCases) { Text($0.title).tag($0) }
                    }
                } label: {
                    FilterMark()
                        .stroke(filter == .all ? HG.muted : HG.accentText, style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
                        .frame(width: 18, height: 11)
                        .frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                }
                .accessibilityLabel("Filter the models")
                .accessibilityValue(filter.title)
                Button {
                    isSearching.toggle()
                    search = ""
                    searchHasFocus = isSearching
                } label: {
                    SearchMark()
                        .stroke(isSearching ? HG.accentText : HG.muted, lineWidth: 1.6)
                        .frame(width: 18, height: 18)
                        .frame(width: 44, height: 44)
                }
                .buttonStyle(.row)
                .accessibilityLabel(isSearching ? "Close the search" : "Search the models")
                .padding(.trailing, -12)
            }
            if isSearching {
                TextField("", text: $search, prompt: Text("Name, size or kind").foregroundStyle(HG.dim))
                    .type(.body)
                    .foregroundStyle(HG.ink)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .focused($searchHasFocus)
                    .submitLabel(.done)
                    .frame(minHeight: 44)
                    .overlay(alignment: .top) { Rule() }
                    .accessibilityLabel("Search the models")
            }
            let models = models
            ForEach(models) { model in
                row(model)
            }
            if models.isEmpty {
                Text(emptyText)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .frame(maxWidth: .infinity, minHeight: 62, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
            }
        }
    }

    private var emptyText: String {
        if !appState.models.isEmpty { return "No model matches." }
        if appState.serverStatus?.lmStudioOnline == false { return "LM Studio is not open on your Mac." }
        return "There is no model yet. Get one in LM Studio on your Mac."
    }

    private var loadedNote: String {
        MemoryShare(status: appState.serverStatus, models: appState.models)?.isModelMostlyOnDisk == true
            ? "Loaded, mostly on the disk now" : "Loaded"
    }

    private func row(_ model: ModelInfo) -> some View {
        HStack(spacing: 14) {
            Button { onChoose(model) } label: {
                HStack(spacing: 14) {
                    ChoiceMark(isOn: selectedID.map { $0 == model.id } ?? model.loaded)
                    RowText(title: model.displayName, note: model.loaded ? loadedNote : model.fitText, isStrong: true)
                }
                .padding(.vertical, 8)
                .frame(minHeight: 62)
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(selectedID == model.id ? [.isButton, .isSelected] : .isButton)
            .accessibilityValue(model.sizeText)
            trailing(model)
            Text(model.sizeText)
                .type(.monoSmall)
                .foregroundStyle(HG.muted)
                .fixedSize()
                .accessibilityHidden(true)
        }
        .overlay(alignment: .top) { Rule() }
    }
}

private struct SearchMark: Shape {
    func path(in rect: CGRect) -> Path {
        let unit = rect.width / 18
        var path = Path(ellipseIn: CGRect(x: 2 * unit, y: 2 * unit, width: 11 * unit, height: 11 * unit))
        path.move(to: CGPoint(x: 11.7 * unit, y: 11.7 * unit))
        path.addLine(to: CGPoint(x: 16.5 * unit, y: 16.5 * unit))
        return path
    }
}

private struct FilterMark: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path()
        for (index, inset) in [0, 3.5, 7].enumerated() {
            let y = rect.minY + rect.height * CGFloat(index) / 2
            path.move(to: CGPoint(x: rect.minX + inset, y: y))
            path.addLine(to: CGPoint(x: rect.maxX - inset, y: y))
        }
        return path
    }
}

// MARK: - One model

/// What a model is and whether it fits, before anything is loaded. One that is too large
/// needs a clear yes.
struct ModelSheet: View {
    /// Given along, since a sheet does not always inherit what its screen has.
    @ObservedObject var appState: AppState
    enum Choice { case load, useWithoutLoading }

    let model: ModelInfo
    let context: ContextLengthOption
    /// In a session the model is also chosen for it.
    var isForSession = false
    /// For a session that does not exist yet nothing loads now.
    var isForNew = false
    let onChoose: (Choice) -> Void

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        BottomSheet(title: title) {
            SheetText(text)
            if !details.isEmpty {
                Text(details)
                    .type(.mono)
                    .foregroundStyle(HG.muted)
                    .padding(.top, 14)
            }
            VStack(spacing: 12) {
                if model.fitsInMemory {
                    Button(loadTitle) { choose(.load) }.buttonStyle(.pill())
                    if isForSession, !model.loaded {
                        Button("Use it, load it later") { choose(.useWithoutLoading) }.buttonStyle(.pill(.outlined))
                    } else {
                        Button("Cancel") { dismiss() }.buttonStyle(.pill(.outlined))
                    }
                } else {
                    Button("Cancel") { dismiss() }.buttonStyle(.pill())
                    Button(isForNew ? "Use it anyway" : "Load it anyway") { choose(.load) }.buttonStyle(.pill(.outlined))
                }
            }
            .padding(.top, 26)
        }
    }

    private func choose(_ choice: Choice) {
        dismiss()
        onChoose(choice)
    }

    private var mac: String { MacWords.kind(appState.connectionConfig?.macName ?? "") }

    private var title: String {
        if !model.fitsInMemory { return "\(model.displayName) will not fit" }
        if model.loaded { return isForSession ? "Use \(model.displayName)?" : model.displayName }
        return "Load \(model.displayName)?"
    }

    private var text: String {
        if !model.fitsInMemory {
            let total = appState.serverStatus.map(\.memoryTotalGB) ?? 0
            let has = total > 0 ? "It needs \(model.sizeText) and your \(mac) has \(MemoryWords.gigabytes(total))." : "It needs \(model.sizeText)."
            return has + " Loading it can slow the whole Mac down or fail."
        }
        if model.loaded {
            return isForSession
                ? "It is loaded. This session goes on with it."
                : "It is loaded. Loading it again changes how much it can keep in mind to \(context.label)."
        }
        let others = appState.models.filter(\.loaded).map(\.displayName)
        let room = others.isEmpty ? "" : " \(others.formatted(.list(type: .and))) will be unloaded first to make room."
        let size = model.sizeText.isEmpty ? "Your \(mac) does not say how large it is. It" : "It takes \(model.sizeText) and"
        return "\(size) keeps \(context.label) tokens in mind.\(room)"
    }

    private var loadTitle: String {
        guard model.loaded else { return isForSession ? "Load it and use it" : "Load it" }
        return isForSession ? "Use it" : "Load it again"
    }

    private var details: String {
        [model.paramsLabel, model.quantFormat, model.architecture, model.isAbliterated ? "abliterated" : ""]
            .filter { !$0.isEmpty }
            .joined(separator: ", ")
    }
}

// MARK: - Loading

/// A model on its way into memory, for the Mac screen and for a session.
struct LoadingPage: View {
    let title: String
    let note: String
    let progress: Double?
    var problem: String?
    var isCovered = false
    let button: String
    let action: () -> Void

    var body: some View {
        ScreenPage {
            Group {
                if problem == nil {
                    LoadingHole(progress: progress, size: 300, isCovered: isCovered)
                } else {
                    QuietHole(size: 300)
                }
            }
            .padding(.top, 34)
            VStack(spacing: 10) {
                Text(title).type(.title).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
                Text(problem ?? note).type(.body).foregroundStyle(problem == nil ? HG.muted : HG.bad)
            }
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 28)
            .padding(.top, 34)
        } bottom: {
            Button(button, action: action).buttonStyle(.pill(.outlined))
        }
    }

    /// "9 of 14 GB." once the Mac has said how far it is.
    static func amount(_ progress: Double?, of model: ModelInfo?) -> String {
        guard let progress, let model, model.sizeBytes > 0 else { return "" }
        return "\(MemoryWords.number(model.sizeGB * progress)) of \(model.sizeText). "
    }
}

struct LoadingScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @State private var isStopping = false

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: "Your \(MacWords.kind(appState.connectionConfig?.macName ?? ""))") {
                Text((appState.connectionConfig?.activeRoute ?? .lan).place)
            }
            if let load = appState.load { page(load) }
        }
        .screen()
        .onChange(of: appState.load?.phase) { _, phase in
            // Loaded or stopped: nothing left to say here.
            if phase == .done || phase == .stopped { close() }
        }
        .onAppear {
            if appState.load == nil || appState.load?.phase == .done { close() }
        }
        .onDisappear {
            if appState.load?.phase != .running { appState.forgetLoad() }
        }
    }

    private func page(_ load: ModelLoad) -> some View {
        let name = appState.displayName(for: load.modelID)
        var problem: String?
        if case let .failed(text) = load.phase { problem = text }
        let room = load.makesRoom.isEmpty ? ""
            : "\(load.makesRoom.formatted(.list(type: .and))) \(load.makesRoom.count == 1 ? "was" : "were") unloaded first to make room."
        let amount = LoadingPage.amount(load.progress, of: appState.models.first { $0.id == load.modelID })
        var note = (amount + room).trimmingCharacters(in: .whitespaces)
        if note.isEmpty { note = "This can take a minute." }
        if !load.canStop, problem == nil { note += " You can leave, it goes on." }
        return LoadingPage(
            title: problem == nil ? "Loading \(name)" : "\(name) did not load",
            note: note,
            progress: load.progress,
            problem: problem,
            isCovered: navigator.path.last != .loading,
            button: problem == nil && load.canStop ? (isStopping ? "Stopping" : "Cancel") : "Back"
        ) {
            guard problem == nil, load.canStop else { return close() }
            isStopping = true
            Task {
                await appState.stopLoading()
                isStopping = false
            }
        }
    }

    private func close() {
        if navigator.path.last == .loading { navigator.back() }
    }
}
