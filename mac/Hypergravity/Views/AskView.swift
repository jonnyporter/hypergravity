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
        VStack(alignment: .leading, spacing: 0) {
            switch ask {
            case let .rename(id): rename(id)
            case let .delete(id): delete(id)
            case let .auto(id): auto(id)
            case let .restore(id, message): RestoreView(sessionID: id, messageID: message)
            }
        }
        .padding(26)
        .frame(width: 420, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }

    private func title(_ text: String) -> some View {
        Text(text).type(.macTitle).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
    }

    private func text(_ text: String) -> some View {
        Text(text)
            .type(.macBody)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.top, 8)
    }

    private func buttons(_ yes: String, isReady: Bool = true, _ action: @escaping () -> Void) -> some View {
        HStack(spacing: 10) {
            Spacer()
            Button("Cancel") { dismiss() }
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
        title("Rename the session")
        TextField("", text: $name)
            .textFieldStyle(.plain)
            .type(.macBody)
            .foregroundStyle(HG.ink)
            .focused($isTyping)
            .padding(.horizontal, 12)
            .frame(height: 38)
            .overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(isTyping ? HG.accent : HG.dim, lineWidth: 1) }
            .accessibilityLabel("Name")
            .padding(.top, 16)
            .onAppear {
                name = app.session(id)?.title ?? ""
                isTyping = true
            }
        buttons("Rename", isReady: !trimmed.isEmpty) {
            app.choose(id, SessionChanges(title: trimmed))
        }
    }

    @ViewBuilder
    private func delete(_ id: String) -> some View {
        let session = app.session(id)
        title("Delete \"\(session?.title ?? "this session")\"?")
        text(session?.isActive == true
            ? "It is still working and will stop. The conversation is gone afterwards. \(files(session))"
            : "The conversation is gone afterwards, on your phone too. \(files(session))")
        buttons("Delete") { Task { await app.delete(id) } }
    }

    private func files(_ session: SessionSummary?) -> String {
        session?.isInCopy == true
            ? "Its own copy of the folder goes too, unless there is work in it that is nowhere else."
            : "Files it changed stay as they are."
    }

    @ViewBuilder
    private func auto(_ id: String?) -> some View {
        let session = id.flatMap(app.session)
        let policy = session?.sandboxPolicy ?? window?.new.sandbox ?? .workspace
        let folder = session?.workspacePath ?? window?.new.folder ?? app.suggestedFolder
        title("Let it work alone?")
        text(policy.autoNotice)
        if let folder {
            Text(verbatim: PathWords.short(folder)).type(.mono).foregroundStyle(HG.ink).padding(.top, 10)
        }
        buttons("Turn on Auto") {
            if let id {
                app.choose(id, SessionChanges(mode: .auto))
            } else {
                window?.new.mode = .auto
            }
        }
    }
}
