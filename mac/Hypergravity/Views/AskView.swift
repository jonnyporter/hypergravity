import SwiftUI

/// Rename, delete, or let it work alone: one question, two answers.
struct AskView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @Environment(WindowModel.self) private var window: WindowModel?

    let ask: WindowModel.Ask
    @State private var name = ""
    @FocusState private var isTyping: Bool

    var body: some View {
        switch ask {
        case let .auto(id): auto(id)
        case .unload: unload
        case let .delete(id): delete(id)
        case .rename, .restore:
            VStack(alignment: .leading, spacing: 0) {
                if case let .rename(id) = ask { rename(id) }
                if case let .restore(id, message) = ask { RestoreView(sessionID: id, messageID: message) }
            }
            .padding(26)
            .frame(width: 420, alignment: .leading)
            .background(HG.raised)
            .preferredColorScheme(.dark)
            .tint(HG.accent)
        }
    }

    private func title(_ text: String) -> some View {
        Text(text).type(.macTitle).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
    }

    private func buttons(_ yes: String, isReady: Bool = true, _ action: @escaping () -> Void) -> some View {
        HStack(spacing: 10) {
            Spacer()
            Button(Copy.Screen.labelCancel) { dismiss() }
                .buttonStyle(.macPill(isFilled: false))
                .keyboardShortcut(.cancelAction)
            Button(yes) {
                action()
                dismiss()
            }
            .buttonStyle(.macPill())
            .keyboardShortcut(.defaultAction)
            .disabled(!isReady)
        }
        .padding(.top, 22)
    }

    @ViewBuilder
    private func rename(_ id: String) -> some View {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        title(Copy.Screen.labelRenameSession)
        TextField("", text: $name)
            .textFieldStyle(.plain)
            .type(.macBody)
            .foregroundStyle(HG.ink)
            .focused($isTyping)
            .padding(.horizontal, 12)
            .frame(height: 38)
            .overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(isTyping ? HG.accent : HG.dim, lineWidth: 1) }
            .accessibilityLabel(Copy.Screen.labelSessionName)
            .padding(.top, 16)
            .onAppear {
                name = app.session(id)?.title ?? ""
                isTyping = true
            }
        buttons(Copy.Screen.labelRename2, isReady: !trimmed.isEmpty) {
            app.choose(id, SessionChanges(title: trimmed))
        }
    }

    private func delete(_ id: String) -> some View {
        ProgressView().task {
            await app.delete(id)
            dismiss()
        }
    }

    @ViewBuilder
    private var unload: some View {
        let count = app.sessions.filter(\.usesLoadedModel).count
        SureLocal(Sure(title: Copy.Unload.question(sessions: count),
                       action: Copy.Unload.action(models: app.models.filter(\.loaded).count),
                       facts: [Copy.Unload.note(sessions: count)], undo: Copy.Sure.loadAgain,
                       reversible: false, destructive: false)) {
            Task { await app.unloadModels() }
        }
    }

    @ViewBuilder
    private func auto(_ id: String?) -> some View {
        let session = id.flatMap(app.session)
        let policy = session?.sandboxPolicy ?? window?.new.sandbox ?? .workspace
        let folder = session?.workspacePath ?? window?.new.folder ?? app.suggestedFolder
        SureLocal(Sure(title: Copy.Screen.labelTurnOnAuto, action: Copy.Screen.labelTurnOnAuto2,
                       facts: [policy.autoNotice, folder.map { PathWords.short($0) }].compactMap { $0 },
                       undo: Copy.Sure.changeBack, reversible: false, destructive: false)) {
            if let id {
                app.choose(id, SessionChanges(mode: .auto))
            } else {
                window?.new.mode = .auto
            }
        }
    }
}
