import SwiftUI

/// Finds a session by its title or folder and goes there. Arrows choose, Return opens.
struct SearchPanel: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    @State private var search = ""
    @State private var chosen = 0
    @FocusState private var isTyping: Bool

    private var found: [SessionSummary] {
        app.groups.all.filter { SessionWords.matches($0, search) }
    }

    var body: some View {
        let found = found
        ZStack(alignment: .top) {
            Color.black.opacity(0.5)
                .ignoresSafeArea()
                .onTapGesture { window.isSearching = false }
                .accessibilityHidden(true)
            VStack(spacing: 0) {
                TextField("", text: $search, prompt: Text("Search sessions").foregroundStyle(HG.dim))
                    .textFieldStyle(.plain)
                    .type(.lead)
                    .foregroundStyle(HG.ink)
                    .focused($isTyping)
                    .padding(.horizontal, 20)
                    .frame(height: 54)
                    .accessibilityLabel("Search sessions")
                    .onSubmit { open(found) }
                    .onKeyPress(.downArrow) { move(1, found.count) }
                    .onKeyPress(.upArrow) { move(-1, found.count) }
                Rule()
                if found.isEmpty {
                    Text(app.sessions.isEmpty ? "There are no sessions yet." : "No session has these words in its title or folder.")
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(20)
                } else {
                    ScrollViewReader { proxy in
                        ScrollView {
                            LazyVStack(spacing: 0) {
                                ForEach(Array(found.enumerated()), id: \.element.id) { index, session in
                                    SessionRow(session: session, isOpen: index == chosen) { go(session) }.id(session.id)
                                }
                            }
                            .padding(10)
                        }
                        .frame(maxHeight: 48 * 7 + 20)
                        .fixedSize(horizontal: false, vertical: true)
                        .onChange(of: chosen) { _, new in
                            if found.indices.contains(new) { proxy.scrollTo(found[new].id) }
                        }
                    }
                }
            }
            .frame(width: 560)
            .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.background) }
            .overlay { RoundedRectangle(cornerRadius: Space.cardRadius).strokeBorder(HG.dim, lineWidth: 1) }
            .clipShape(RoundedRectangle(cornerRadius: Space.cardRadius))
            .padding(.top, 90)
        }
        .onAppear { isTyping = true }
        .onChange(of: search) { _, _ in chosen = 0 }
        .onExitCommand { window.isSearching = false }
        .accessibilityAddTraits(.isModal)
    }

    private func move(_ step: Int, _ count: Int) -> KeyPress.Result {
        guard count > 0 else { return .handled }
        chosen = min(max(chosen + step, 0), count - 1)
        return .handled
    }

    private func open(_ found: [SessionSummary]) {
        guard found.indices.contains(chosen) else { return }
        go(found[chosen])
    }

    private func go(_ session: SessionSummary) {
        if window.isSingle {
            window.isSearching = false
            Desk.shared.show(session.id)
        } else {
            window.show(session.id)
        }
    }
}
