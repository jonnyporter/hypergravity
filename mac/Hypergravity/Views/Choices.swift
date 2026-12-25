import SwiftUI

/// How far it may go alone, in the message box.
struct ModeChoice: View {
    let mode: AgentMode
    let onChoose: (AgentMode) -> Void

    var body: some View {
        ChoiceButton(title: mode.label, label: "How far it may go alone") { close in
            VStack(alignment: .leading, spacing: 10) {
                MacLabel("How far it may go alone")
                ReachPicker(mode: mode) { chosen in
                    // Auto asks first, and the question needs the room.
                    if chosen == .auto { close() }
                    onChoose(chosen)
                }
                Text(mode.explanation)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

struct ModelChoice: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let modelID: String?
    let onChoose: (ModelInfo) -> Void

    var body: some View {
        ChoiceButton(title: modelID.map(app.modelName) ?? "No model", label: "Model") { close in
            VStack(alignment: .leading, spacing: 8) {
                MacLabel("Models on this Mac")
                if app.models.isEmpty {
                    Text("LM Studio has no models here yet.").type(.macRow).foregroundStyle(HG.muted)
                } else {
                    ScrollView {
                        VStack(spacing: 0) {
                            ForEach(app.models) { model in
                                MacChoiceRow(
                                    title: model.displayName,
                                    note: model.loaded ? "Loaded, ready at once" : model.fitText,
                                    isOn: model.id == modelID,
                                    trailing: model.sizeText
                                ) {
                                    onChoose(model)
                                    close()
                                }
                                .disabled(!model.fitsInMemory && !model.loaded)
                            }
                        }
                    }
                    .frame(maxHeight: 320)
                    .scrollBounceBehavior(.basedOnSize)
                }
                if !window.isSingle {
                    Rule()
                    Button("Models and memory") {
                        close()
                        window.showMac()
                    }
                    .buttonStyle(.macQuiet())
                }
            }
        }
    }
}

/// The folder for a session that is not there yet.
struct FolderChoice: View {
    @Environment(AppModel.self) private var app

    let folder: String?
    let onChoose: (String) -> Void

    var body: some View {
        ChoiceButton(title: folder.map(PathWords.name) ?? "Choose a folder", label: "Folder") { close in
            VStack(alignment: .leading, spacing: 8) {
                MacLabel("Folder on this Mac")
                VStack(spacing: 0) {
                    ForEach(app.folders.prefix(6), id: \.self) { path in
                        MacChoiceRow(title: PathWords.name(path), note: PathWords.short(path), isOn: path == folder) {
                            onChoose(path)
                            close()
                        }
                    }
                }
                Rule()
                Button("Choose another folder") {
                    close()
                    FolderPanel.choose(from: folder, onChoose)
                }
                .buttonStyle(.macQuiet())
            }
        }
    }
}

/// Where commands may write, how long it thinks, and how much it keeps in mind.
struct MoreChoices: View {
    @Environment(AppModel.self) private var app

    @Binding var sandbox: SandboxPolicy
    @Binding var effort: ReasoningEffort
    @Binding var context: Int
    @Binding var approvesAll: Bool

    var body: some View {
        ChoiceButton(title: "More", label: "More choices", width: 380) { _ in
            VStack(alignment: .leading, spacing: 20) {
                VStack(alignment: .leading, spacing: 6) {
                    MacLabel("Where shell commands may write")
                    VStack(spacing: 0) {
                        ForEach(SandboxPolicy.allCases) { policy in
                            MacChoiceRow(title: policy.title, note: policy.note, isOn: sandbox == policy, hasRule: policy != .workspace) {
                                sandbox = policy
                            }
                        }
                    }
                }
                VStack(alignment: .leading, spacing: 8) {
                    MacLabel("How long it thinks")
                    SegmentRow(label: "How long it thinks", options: ReasoningEffort.allCases, selection: $effort) { $0.word }
                }
                ContextChoice(context: $context)
                Toggle(isOn: $approvesAll) {
                    MacRowText(title: "Approve everything", note: "It won't ask before it edits files or runs commands.")
                }
                .toggleStyle(MacSwitchStyle())
            }
        }
    }
}

/// How much of the conversation fits into the model's memory at once.
struct ContextChoice: View {
    @Binding var context: Int

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            MacLabel("How much it can keep in mind", trailing: "tokens")
            SegmentRow(
                label: "How much it can keep in mind",
                options: ContextLengthOption.allCases,
                selection: Binding(
                    get: { ContextLengthOption.nearest(to: context) },
                    set: { context = $0.rawValue }
                ),
                isMono: true
            ) { $0.label }
        }
    }
}

enum FolderPanel {
    @MainActor
    static func choose(from start: String? = nil, _ then: @escaping (String) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        panel.prompt = "Choose"
        panel.message = "Choose the folder it should work in."
        if let start { panel.directoryURL = URL(fileURLWithPath: start).deletingLastPathComponent() }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        then(url.path)
    }
}
