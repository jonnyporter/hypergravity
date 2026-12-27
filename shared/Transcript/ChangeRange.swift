import SwiftUI

struct ChangeRanges: Decodable, Sendable {
    struct Choice: Decodable, Identifiable, Sendable {
        let id: String
        let title: String
        let count: Int

        var label: String { title + " · " + CountWords.files(count) }
    }

    let ranges: [String: Int]
    let commits: [Choice]

    var choices: [Choice] {
        [("session", Copy.Summary.thisSession), ("turn", Copy.Changes.thisTurn), ("pending", Copy.Project.uncommitted),
         ("main", Copy.Changes.againstMain)].compactMap { id, title in
            ranges[id].map { Choice(id: id, title: title, count: $0) }
        } + commits
    }

    /// What was chosen, or what shows something. After a commit nothing is open any more, and the work is still there.
    func selection(_ saved: String?) -> String {
        if let saved, choices.contains(where: { $0.id == saved }) { return saved }
        return ["pending", "session", "main"].first { ranges[$0, default: 0] > 0 } ?? (ranges["session"] == nil ? "pending" : "session")
    }
}

struct ChangeRange<Pending: View>: View {
    let session: SessionSummary
    let client: APIClient?
    @ViewBuilder let pending: () -> Pending
    @Environment(\.windowFit) private var fit
    @State private var choices: [ChangeRanges.Choice] = []
    @State private var selected = "pending"
    @State private var reviewingPending = false
    @State private var answer: WorkspaceChangesResponse?
    @State private var problem: String?

    private var key: String { "Changes.range." + session.id }

    var body: some View {
        VStack(spacing: 0) {
            if let choice = choices.first(where: { $0.id == selected }) {
                HStack(spacing: 16) {
                    Menu {
                        ForEach(choices) { item in
                            Button(item.label) {
                                UserDefaults.standard.set(item.id, forKey: key)
                                reviewingPending = false
                                selected = item.id
                            }
                        }
                    } label: {
                        HStack(spacing: 6) {
                            Text(choice.label).lineLimit(1)
                            Chevron(direction: .down, width: 7, lineWidth: 1.4)
                        }
                        .foregroundStyle(HG.muted)
                        .frame(minHeight: Sized.iconSide)
                        .contentShape(Rectangle())
                    }
                    .menuStyle(.button)
                    .buttonStyle(.plain)
                    .menuIndicator(.hidden)
                    Spacer(minLength: 0)
                    if selected == "pending", session.work?.isMultiRepo == true {
                        Button(reviewingPending ? Copy.Project.changes : Copy.Review.startReview) {
                            reviewingPending.toggle()
                        }
                        .buttonStyle(.quiet(HG.accentText, .small))
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.vertical, 4)
                .frame(maxWidth: fit.pageWidth ?? ScreenWidth.column)
                .frame(maxWidth: .infinity, alignment: fit.pageWidth == nil ? .center : .trailing)
            }
            if selected == "pending" && !reviewingPending {
                pending()
            } else if let client {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 8) {
                        if let problem {
                            Text(verbatim: problem).type(.small).foregroundStyle(HG.bad)
                            Button(Copy.Changes.tryAgain) { Task { await load(client) } }
                                .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
                        }
                        if let answer {
                            if answer.files.isEmpty { Text(Copy.Multi.noChanges).type(.body).foregroundStyle(HG.muted) }
                            ForEach(answer.files) { file in
                                DiffView(path: file.path, diff: FileDiff.cached(file.diff), file: file,
                                         comments: answer.comments.filter { $0.path == file.path },
                                         partActions: actions(client))
                                if let hash = file.contentHash {
                                    Button(file.isFine == true ? Copy.Changes.unmark : Copy.Changes.fine) {
                                        let scope = selected
                                        Task {
                                            do {
                                                _ = try await client.setFileFine(sessionID: session.id, path: file.path,
                                                    contentHash: hash, fine: file.isFine != true, scope: scope)
                                                if selected == scope { await load(client) }
                                            } catch { problem = error.localizedDescription }
                                        }
                                    }
                                    .buttonStyle(.quiet(file.isFine == true ? HG.muted : HG.accentText, .small, alignment: .leading))
                                    .padding(.bottom, 8)
                                }
                            }
                        } else if problem == nil {
                            ProgressView().controlSize(.small).frame(maxWidth: .infinity).padding(.top, 24)
                        }
                    }
                    .padding(.horizontal, Space.side)
                    .padding(.bottom, 24)
                    .frame(maxWidth: fit.pageWidth == nil ? ScreenWidth.column : nil)
                    .frame(maxWidth: .infinity)
                }
                .frame(maxWidth: fit.pageWidth, maxHeight: fit.below)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomTrailing)
                .id(selected)
                .task(id: selected) {
                    answer = nil
                    await load(client)
                }
            }
        }
        .task(id: session.updatedAt) {
            guard let client, let list: ChangeRanges = try? await client.send(
                method: "GET", path: "/api/sessions/\(session.id)/changes",
                queryItems: [URLQueryItem(name: "scope", value: "list")], timeout: 60
            ), !Task.isCancelled else { return }
            choices = list.choices
            let saved = list.selection(UserDefaults.standard.string(forKey: key))
            if selected == saved, selected != "pending" { await load(client) }
            selected = saved
        }
    }

    private func load(_ client: APIClient) async {
        let scope = selected
        problem = nil
        do {
            let result: WorkspaceChangesResponse = try await client.send(
                method: "GET", path: "/api/sessions/\(session.id)/changes",
                queryItems: [URLQueryItem(name: "scope", value: scope)], timeout: 60
            )
            guard !Task.isCancelled, selected == scope else { return }
            answer = result
        } catch {
            if !Task.isCancelled, selected == scope { problem = error.localizedDescription }
        }
    }

    private func actions(_ client: APIClient) -> DiffPartActions {
        DiffPartActions(onCreateComment: { anchor, body in
            do {
                let item = try await client.createLineComment(sessionID: session.id, anchor.draft(body: body))
                answer?.comments.append(item)
                return nil
            } catch { return error.localizedDescription }
        }, onUpdateComment: { item, body in
            do {
                let updated = try await client.updateLineComment(sessionID: session.id, commentID: item.id, body: body)
                if let i = answer?.comments.firstIndex(where: { $0.id == item.id }) { answer?.comments[i] = updated }
                return nil
            } catch { return error.localizedDescription }
        }, onDeleteComment: { item in
            do {
                try await client.deleteLineComment(sessionID: session.id, commentID: item.id)
                answer?.comments.removeAll { $0.id == item.id }
                return nil
            } catch { return error.localizedDescription }
        })
    }
}
