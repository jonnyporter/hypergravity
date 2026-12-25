import SwiftUI

/// Everything in the folder that is not committed yet.
struct ChangesScreen: View {
    @ObservedObject var chat: ChatModel

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator

    @State private var answer: WorkspaceChangesResponse?
    @State private var problem: String?
    @State private var openPath: String?

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: chat.session.title, isQuiet: true)
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    heading
                    if let answer {
                        ForEach(Array(answer.files.enumerated()), id: \.element.id) { index, file in
                            let isOpen = file.path == openPath
                            FileRow(
                                file: file, isOpen: isOpen,
                                hasRule: index > 0 && answer.files[index - 1].path != openPath,
                                onToggle: { openPath = isOpen ? nil : file.path },
                                onShowFile: { navigator.open(.chatFile(chat, path: file.path)) }
                            )
                        }
                        Button { navigator.open(.chatRestore(chat)) } label: {
                            LinkRowLabel(
                                title: "Put the files back", note: "To how they were before a message",
                                hasRule: !answer.files.isEmpty && answer.files.last?.path != openPath
                            )
                        }
                        .buttonStyle(.row)
                        .padding(.horizontal, Space.side)
                        .accessibilityElement(children: .combine)
                        .accessibilityAddTraits(.isButton)
                    }
                }
            } bottom: {
                if let answer, answer.isGitRepo {
                    HStack(spacing: 12) {
                        if !answer.files.isEmpty {
                            Button("Ask about them") {
                                if chat.draft.isEmpty { chat.draft = "About these changes: " }
                                chat.wantsTyping = true
                                navigator.back(to: { $0 == .chat(chat) })
                            }
                            .buttonStyle(.pill(.outlined))
                        }
                        Button(answer.files.isEmpty ? "Push or open a pull request" : "Commit") { navigator.open(.chatCommit(chat)) }
                            .buttonStyle(.pill(answer.files.isEmpty ? .outlined : .filled))
                    }
                }
            }
            .pullForNews { await load() }
        }
        .screen()
        .task { if answer == nil { await load() } }
        // Someone goes on working while this is open.
        .onChange(of: chat.work?.changes) { _, _ in Task { await load() } }
    }

    private var heading: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .type(.headline)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            Group {
                if let note { note }
                if let left = chat.work?.changes?.leftOut, left.files > 0 { Text(Copy.Changes.leftOut(left.files, left.places ?? [])) }
            }
            .type(.small)
            .foregroundStyle(HG.muted)
            if let problem {
                ProblemText(problem)
                Button("Try again") { Task { await load() } }
                    .buttonStyle(.pill(.outlined, height: 48))
                    .padding(.top, 8)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, Space.side)
        .padding(.top, 12)
        .padding(.bottom, 16)
    }

    private var title: String {
        guard let answer else { return problem == nil ? "Looking at the files" : "The changes did not load" }
        if !answer.isGitRepo { return "No Git here" }
        if answer.files.isEmpty { return "Nothing changed" }
        return "\(CountWords.files(answer.files.count)) changed"
    }

    private var note: Text? {
        guard let answer else { return nil }
        guard answer.isGitRepo else {
            return Text("Hypergravity shows changes with Git, and ")
                + Text.code(PathWords.short(chat.session.workspacePath)) + Text(" has none.")
        }
        if answer.files.isEmpty {
            guard let branch = answer.branch else { return Text("Everything is committed.") }
            return Text("Everything is committed to ") + Text.code(branch) + Text(".")
        }
        let diffs = answer.files.map { FileDiff.cached($0.diff) }
        let sum = CountWords.changes(added: diffs.reduce(0) { $0 + $1.added }, removed: diffs.reduce(0) { $0 + $1.removed })
        guard let branch = answer.branch else { return Text("Not committed yet. \(sum).") }
        return Text("Not committed to ") + Text.code(branch) + Text(" yet. \(sum).")
    }

    private func load() async {
        problem = nil
        do {
            let fresh = try await chat.client.fetchSessionChanges(sessionID: chat.session.id)
            answer = fresh
            if openPath == nil || !fresh.files.contains(where: { $0.path == openPath }) { openPath = fresh.files.first?.path }
        } catch {
            problem = appState.message(for: error)
        }
    }
}

private struct FileRow: View {
    let file: ChangedFileItem
    let isOpen: Bool
    let hasRule: Bool
    let onToggle: () -> Void
    let onShowFile: () -> Void

    var body: some View {
        let diff = FileDiff.cached(file.diff)
        VStack(spacing: 0) {
            Button(action: onToggle) {
                HStack(spacing: 14) {
                    VStack(alignment: .leading, spacing: 0) {
                        Text(verbatim: file.fileName)
                            .type(.mono)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        if !isOpen {
                            Text(note(diff)).type(.label).foregroundStyle(HG.muted).lineLimit(1)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    ChangeCounts(added: diff.added, removed: diff.removed)
                }
                .frame(minHeight: isOpen ? 48 : 58)
                .overlay(alignment: .top) { if hasRule, !isOpen { Rule() } }
                .padding(.horizontal, Space.side)
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityHint(isOpen ? "Closes the lines" : "Opens the lines")
            if isOpen { OpenFile(file: file, diff: diff, onShowFile: onShowFile) }
        }
        .background { if isOpen { HG.code } }
        .overlay(alignment: .top) { if isOpen { Rule() } }
        .overlay(alignment: .bottom) { if isOpen { Rule() } }
    }

    private func note(_ diff: FileDiff) -> String {
        var what: String
        let status = file.status.trimmingCharacters(in: .whitespaces)
        if status == "??" || status.contains("A") {
            what = "New"
        } else if status.contains("D") {
            what = "Deleted"
        } else if status.contains("R") {
            what = "Renamed"
        } else {
            what = diff.stops.count > 1 ? "Changed in \(diff.stops.count) places" : "Changed"
        }
        if file.isOwn == false { what = Copy.Changes.byOthers(what) }
        return file.parentDir.isEmpty ? what : "\(what), in \(file.parentDir)"
    }
}

/// The lines of the open file, one place at a time.
private struct OpenFile: View {
    let file: ChangedFileItem
    let diff: FileDiff
    let onShowFile: () -> Void

    @State private var index = 0
    @State private var showsAll = false

    private let limit = 24

    var body: some View {
        let place = diff.stops.indices.contains(index) ? diff.stops[index] : nil
        VStack(alignment: .leading, spacing: 0) {
            if let place {
                let isCut = !showsAll && place.lines.count > limit + 4
                DiffLines(places: [place], limit: isCut ? limit : nil)
                    .id("\(index) \(showsAll)")
                    .padding(.top, 2)
                    .padding(.bottom, isCut ? 0 : 14)
                if isCut {
                    Button("Show \(place.lines.count - limit) more lines") { showsAll = true }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                        .padding(.horizontal, Space.side)
                }
            } else {
                Text("There are no lines to show. The file is empty, or not text.")
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .padding(.horizontal, Space.side)
                    .padding(.bottom, 14)
            }
            let hasFile = !file.status.contains("D")
            if hasFile || diff.stops.count > 1 {
                HStack(spacing: 14) {
                    if hasFile {
                        Button("Show the whole file", action: onShowFile).buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    }
                    Spacer(minLength: 0)
                    if diff.stops.count > 1 {
                        Button {
                            index = (index + 1) % diff.stops.count
                            showsAll = false
                        } label: {
                            HStack(spacing: 8) {
                                Text("\(index + 1) of \(diff.stops.count) places")
                                Chevron().foregroundStyle(HG.dim)
                            }
                        }
                        .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
                        .accessibilityHint("Goes to the next place")
                    }
                }
                .padding(.horizontal, Space.side)
                .frame(minHeight: 46)
                .overlay(alignment: .top) { Rule() }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// A whole file as it is on the Mac now.
struct FileScreen: View {
    @ObservedObject var chat: ChatModel
    let path: String

    @EnvironmentObject private var appState: AppState
    @State private var file: WorkspaceFileContent?
    @State private var problem: String?

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: PathWords.name(path)) {
                if let file { Text(CountWords.lines(file.lineCount)) }
            }
            if let file {
                GeometryReader { proxy in
                    ScrollView([.horizontal, .vertical]) {
                        LazyVStack(alignment: .leading, spacing: 0) {
                            ForEach(FileBlock.blocks(file.content)) { block in
                                Text(verbatim: block.text)
                                    .type(.monoSmall)
                                    .lineSpacing(4)
                                    .foregroundStyle(HG.ink)
                                    .fixedSize()
                                    .textSelection(.enabled)
                                    .padding(.bottom, 4)
                            }
                        }
                        .padding(.horizontal, Space.side)
                        .padding(.vertical, 14)
                        .frame(minWidth: proxy.size.width, minHeight: proxy.size.height, alignment: .topLeading)
                    }
                }
                .background(HG.code.ignoresSafeArea())
            } else if let problem {
                VStack(spacing: 16) {
                    ProblemText(problem)
                    Button("Try again") { Task { await load() } }.buttonStyle(.pill(.outlined, height: 48))
                }
                .padding(Space.side)
            } else {
                HStack(spacing: 12) {
                    StatusMark(kind: .working)
                    Text("Getting the file").type(.small).foregroundStyle(HG.muted)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .screen()
        .task { await load() }
    }

    private func load() async {
        problem = nil
        do {
            file = try await chat.client.fetchSessionFile(sessionID: chat.session.id, relativePath: path)
        } catch {
            problem = appState.message(for: error)
        }
    }

    /// A long file in pieces, so only what is on screen is laid out.
    private struct FileBlock: Identifiable {
        let id: Int
        let text: String

        static func blocks(_ content: String) -> [FileBlock] {
            let lines = content.replacingOccurrences(of: "\t", with: "    ").components(separatedBy: "\n")
            return stride(from: 0, to: lines.count, by: 80).map { start in
                FileBlock(id: start, text: lines[start..<min(start + 80, lines.count)].joined(separator: "\n"))
            }
        }
    }
}
