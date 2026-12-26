import SwiftUI

/// This Mac: how its memory is shared out, and its models.
struct MacView: View {
    @Environment(AppModel.self) private var app

    @AppStorage("ContextLength") private var context = 0
    @State private var search = ""
    /// Fallback when an older helper doesn't report the loaded model's length.
    @State private var isOtherAmount = false

    var body: some View {
        VStack(spacing: 0) {
            TopBar(hasRule: false) {
                Text("This Mac").type(.macBar).foregroundStyle(HG.ink)
                Spacer()
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    VStack(spacing: 18) {
                        HoleOfThisMac(size: 250, touch: .turnAndRipple)
                        if let loading = app.loading { loadingWords(loading) } else { legend }
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.bottom, 28)
                    ModelNotice().padding(.bottom, 20)
                    if let problem = app.problem {
                        ProblemLine(text: problem) { app.problem = nil }.padding(.bottom, 20)
                    }
                    ContextChooser(context: $context, scale: ContextScale(all: app.models)).padding(.bottom, 26)
                    models
                }
                .frame(maxWidth: 560)
                .padding(.horizontal, 24)
                .padding(.top, 8)
                .padding(.bottom, 40)
                .frame(maxWidth: .infinity)
            }
        }
        .onAppear { app.refresh(all: true) }
        .onChange(of: context) { _, _ in isOtherAmount = true }
        .onChange(of: app.loading) { _, _ in isOtherAmount = false }
    }

    @ViewBuilder
    private var legend: some View {
        if let share = app.memory {
            VStack(spacing: 14) {
                HStack(spacing: 20) {
                    part("Model", share.modelText, HG.accent)
                    part("Apps", MemoryWords.gigabytes(share.apps), HG.dim)
                    part("Free", MemoryWords.gigabytes(share.free), HG.rule)
                }
                .accessibilityHidden(true)
                if let note = MemoryWords.note(status: app.status, share: share) {
                    Text(note)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: 420)
                }
            }
        }
    }

    private func part(_ name: String, _ amount: String, _ color: Color) -> some View {
        HStack(spacing: 8) {
            Circle().fill(color).frame(width: 8, height: 8)
            Text(name).type(.macRow).foregroundStyle(HG.muted)
            Text(amount).type(.macMono).foregroundStyle(HG.ink)
        }
    }

    private func loadingWords(_ loading: ModelLoading) -> some View {
        VStack(spacing: 6) {
            Text("Loading \(app.modelName(loading.modelID))").type(.macTitle).foregroundStyle(HG.ink)
            Text(loading.progress > 0 ? "\(Int((loading.progress * 100).rounded()))%" : "Preparing")
                .type(.macBody)
                .foregroundStyle(HG.muted)
            Button("Cancel") { Task { await app.cancelLoading() } }
                .buttonStyle(.macPill(isFilled: false))
                .padding(.top, 8)
        }
    }

    // MARK: - Models

    private var models: some View {
        let found = app.models.filter { search.isEmpty || $0.displayName.localizedStandardContains(search) || $0.id.localizedStandardContains(search) }
        return VStack(alignment: .leading, spacing: 0) {
            HStack {
                MacLabel("Models on this Mac")
                if app.models.count > 6 {
                    TextField("", text: $search, prompt: Text("Search").foregroundStyle(HG.dim))
                        .textFieldStyle(.plain)
                        .type(.macRow)
                        .foregroundStyle(HG.ink)
                        .multilineTextAlignment(.trailing)
                        .frame(width: 160)
                        .accessibilityLabel("Search models")
                }
            }
            .padding(.bottom, 8)
            ForEach(found) { model in
                ModelRow(
                    model: model,
                    context: $context,
                    canLoadAgain: ContextChooserModel.needsReload(
                        chosen: context,
                        loaded: app.loadedContext(of: model.id),
                        automatic: model.contextAuto,
                        most: model.contextMax,
                        lastRequested: app.requestedContext(of: model.id),
                        changedHere: isOtherAmount
                    )
                )
            }
            if !app.models.isEmpty, found.isEmpty {
                Text("No matching models.").type(.macRow).foregroundStyle(HG.muted).padding(.vertical, 12)
            }
        }
    }
}

private struct ModelRow: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    let model: ModelInfo
    @Binding var context: Int
    let canLoadAgain: Bool

    private var loadedNote: String {
        app.memory?.isModelMostlyOnDisk == true ? "Loaded, mostly moved to disk" : "Loaded"
    }

    var body: some View {
        HStack(spacing: 14) {
            ChoiceMark(isOn: model.loaded, size: 15)
            MacRowText(title: model.displayName, note: model.loaded ? loadedNote : model.fitText, isStrong: model.loaded)
            if app.loading == nil {
                if model.loaded {
                    if canLoadAgain {
                        Button(Copy.Length.reload(context == 0 ? nil : ContextScale.label(context))) {
                            Task { await app.load(model.id, contextLength: context, reloading: true) }
                        }
                        .buttonStyle(.macQuiet(HG.accentText))
                    }
                    // All that are loaded go at once, so one button is enough.
                    let loaded = app.models.filter(\.loaded)
                    if loaded.first?.id == model.id {
                        Button(Copy.Unload.action(models: loaded.count)) {
                            if app.sessions.contains(where: \.usesLoadedModel) { window.ask = .unload } else { Task { await app.unloadModels() } }
                        }
                        .buttonStyle(.macQuiet(HG.accentText))
                    }
                } else if model.fitsInMemory {
                    Button("Load") { Task { await app.load(model.id, contextLength: context) } }
                        .buttonStyle(.macQuiet(HG.accentText))
                        .accessibilityLabel("Load \(model.displayName)")
                }
            }
            Text(model.sizeText).type(.macMono).foregroundStyle(HG.dim).frame(width: 58, alignment: .trailing)
        }
        .frame(minHeight: 54)
        .overlay(alignment: .top) { Rule() }
        .contentShape(Rectangle())
        .accessibilityElement(children: .contain)
    }
}
