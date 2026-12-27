import SwiftUI

/// The open files of the Mac this phone is paired with.
@MainActor
enum PhoneFiles {
    private static var open: (client: APIClient, files: OpenFiles)?

    static func of(_ client: APIClient) -> OpenFiles {
        if let open, open.client === client { return open.files }
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
        let calls = FilesCalls(client)
        let files = OpenFiles(calls, calls, drafts: support.map { FileDrafts(folder: $0.appending(path: "Drafts")) }) { CodeLook.of($0.path, ColorStore.shared.palette) }
        open = (client, files)
        return files
    }
}

/// One file. It is to be read first, and "Edit" brings the keyboard to where one is.
struct FileScreen: View {
    @ObservedObject var chat: ChatModel
    let path: String
    var target: FileTarget?
    /// A file with keys as it is. Somebody has looked into the phone for that.
    var isAsText = false

    /// A table that is typed in as text. It has no keys, so it stays when the app is left.
    var isTableText = false

    var body: some View {
        OneFile(chat: chat, path: path, target: target, isAsText: isAsText, isTableText: isTableText)
    }
}

private struct OneFile: View {
    @ObservedObject var chat: ChatModel
    let path: String
    let target: FileTarget?
    let isAsText: Bool
    let isTableText: Bool

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase
    @State private var isTyping = false

    var body: some View {
        let files = PhoneFiles.of(chat.client), work = files.work(FileKey(place: .session(chat.session.id), path: path), asText: isAsText || isTableText, isTable: isTableText)
        VStack(spacing: 0) {
            ScreenHead(title: work.key.name) {
                HStack(spacing: 14) {
                    FileState(work: work)
                    if work.canType, work.text != nil, work.question == nil {
                        Button(isTyping ? Copy.Files.done : Copy.Files.edit) { isTyping.toggle() }.buttonStyle(.quiet(HG.accentText, .label))
                    }
                }
            }
            .overlay(alignment: .bottom) { Rule() }
            FileNotices(work: work) { navigator.back() }
            // Back from the text, and it could not be written: say so and lead back to it.
            if !work.isAsText, let typed = files.typed(work.key), typed.hasUnsaved {
                HStack {
                    Text(Copy.Files.notSaved).type(.small).foregroundStyle(HG.bad)
                    Spacer()
                    Button(Copy.Docs.editAsText) { navigator.open(.tableText(chat, path: work.key.path)) }
                        .buttonStyle(.quiet(HG.accentText, .small))
                }
                .padding(.horizontal, Space.side)
            }
            FileContent(chat: chat, work: work, files: files, isTyping: $isTyping) {
                navigator.open(.tableText(chat, path: work.key.path))
            }
        }
        .screen()
        .hiddenInPictures(isAsText)
        .onAppear {
            files.show(work)
            if let target, work.target?.id != target.id { work.target = target }
        }
        .onDisappear { files.hide(work) }
        .onChange(of: scenePhase) { _, phase in
            if phase != .active { work.save() }
            // Whoever comes back has to look into the phone again.
            if phase == .background, isAsText { navigator.back() }
        }
    }
}

private struct FileContent: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @State private var history: WhyLineTarget?
    let chat: ChatModel
    let work: FileWork
    let files: OpenFiles
    @Binding var isTyping: Bool
    let onTableText: () -> Void

    @EnvironmentObject private var navigator: Navigator
    // The letters of the code grow with those of the phone.
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        switch work.phase {
        case .opening:
            HStack(spacing: 12) {
                StatusMark(kind: .working)
                Text(Copy.Files.opening).type(.small).foregroundStyle(HG.muted)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .failed(let why) where UpdateNote.isOne(why):
            UpdateNote(text: why) { work.retry() }
                .frame(maxHeight: .infinity, alignment: .top)
        case .failed(let why):
            words(why, isBad: true) { Button(Copy.Files.tryAgain) { work.retry() }.buttonStyle(.pill(.outlined, height: 48)) }
        case .open:
            if case .clash(let clash) = work.question {
                FileClashView(clash: clash) { work.decide($0) }.id(clash.version)
            } else if let text = work.text {
                CodeView(
                    file: text, look: CodeLook.of(work.key.path, ColorStore.shared.palette, typeSize), isEditable: isTyping && work.canType,
                    label: Copy.Files.textOf(work.key.name), place: work.place, target: work.target
                ) {
                    work.save()
                    // The keyboard can be put away in other ways than with the button.
                    Task { isTyping = false }
                } onClose: { work.place = $0 }
                .lineHistory(enabled: chat.isInReach && !work.isAsText) { line in
                    guard !work.hasUnsaved else { return }
                    history = WhyLineTarget(
                        path: chat.session.copyOf ?? chat.session.workspacePath,
                        file: work.key.path, line: line, sessionID: chat.session.id
                    )
                }
                .sheet(item: $history) { target in
                    WhyLineSheet(target: target, client: chat.client) { id, messageID in
                        navigator.openSession(id: id, messageID: messageID, in: appState, tipJar: tipJar)
                    }
                }
            } else if work.file?.kind == .env {
                EnvContent(chat: chat, only: work.key.path)
            } else if work.file?.kind == .secret {
                words(Copy.Env.secretFile) {
                    Button(Copy.Env.showText) {
                        Task { if (try? await FaceCheck().ask()) == true { navigator.open(.chatFile(chat, path: work.key.path, isAsText: true)) } }
                    }
                    .buttonStyle(.pill(.outlined, height: 48))
                }
            } else if work.file?.kind == .picture {
                PhonePicture(load: WorkspaceImages.loader(files.service, sessionID: chat.session.id), path: work.key.path)
                    .id(work.file?.version)
            } else if let file = work.file, let preview = FilePreview(file.kind) {
                FilePreviewView(preview: preview, file: work.key, opened: file, service: files.service, onEditAsText: onTableText)
            } else {
                words(work.file?.kind == .large ? Copy.Files.tooLarge : Copy.Files.noText) {}
            }
        }
    }

    private func words(_ text: String, isBad: Bool = false, @ViewBuilder button: () -> some View) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(text).type(.small).foregroundStyle(isBad ? HG.bad : HG.muted)
            button()
        }
        .padding(Space.side)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }
}

/// A picture of the folder, as large as there is room.
private struct PhonePicture: View {
    let load: InlineImageLoader
    let path: String
    @State private var picture: UIImage?
    @State private var isRead = false

    var body: some View {
        ZStack {
            if let picture {
                Image(uiImage: picture).resizable().scaledToFit()
                    .frame(maxWidth: picture.size.width, maxHeight: picture.size.height)
                    .accessibilityLabel(PathWords.name(path))
            } else if isRead {
                Text(Copy.Files.noPicture).type(.small).foregroundStyle(HG.muted)
            }
        }
        .padding(Space.side)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .task {
            picture = (try? await load(path)).flatMap(UIImage.init(data:))
            isRead = true
        }
    }
}

/// The files of a session, and one field that finds both names and words.
struct FilesScreen: View {
    @ObservedObject var chat: ChatModel
    @Binding var search: String
    var besideFile = false

    @EnvironmentObject private var navigator: Navigator
    @State private var names: [FoundFile]?
    @State private var lines: [FoundLine] = []
    @FocusState private var isSearching: Bool

    var body: some View {
        let files = PhoneFiles.of(chat.client), place = FilePlace.session(chat.session.id), tree = files.tree(place)
        VStack(spacing: 0) {
            if besideFile {
                Text(Copy.Files.title).type(.bar).frame(minHeight: 50).accessibilityAddTraits(.isHeader)
            } else {
                ScreenHead(title: Copy.Files.title)
            }
            TextField("", text: $search, prompt: Text(Copy.Files.searchBoth).foregroundStyle(HG.dim))
                .type(.body)
                .foregroundStyle(HG.ink)
                .autocorrectionDisabled()
                .textInputAutocapitalization(.never)
                .submitLabel(.search)
                .focused($isSearching)
                .padding(.horizontal, 14)
                .frame(minHeight: 46)
                .background { RoundedRectangle(cornerRadius: 12).fill(HG.raised) }
                .padding(.horizontal, Space.side)
                .padding(.vertical, 8)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if let names, !search.isEmpty {
                        ForEach(names) { file in line(PathWords.name(file.path), (file.path as NSString).deletingLastPathComponent) { open(file.path) } }
                        ForEach(lines) { found in
                            line(found.text.trimmingCharacters(in: .whitespaces), "\(PathWords.name(found.path)):\(found.line)", isCode: true) { open(found.path, found.line) }
                        }
                        if names.isEmpty, lines.isEmpty { quiet(Copy.Files.nothing) }
                    } else {
                        line(Copy.Env.title, Copy.Env.whatItIs) { navigator.open(.chatEnv(chat)) }
                        Rule().padding(.horizontal, Space.side)
                        if let problem = tree.problem, UpdateNote.isOne(problem) { UpdateNote(text: problem) { Task { await tree.load() } } }
                        else if let problem = tree.problem { quiet(problem) } else if tree.isLoaded, tree.rows.isEmpty { quiet(Copy.Files.empty) }
                        ForEach(tree.rows) { row in
                            TreeLine(row: row, isOpen: tree.open.contains(row.file.path)) {
                                if row.file.isFolder { Task { await tree.toggle(row.file.path) } } else { open(row.file.path) }
                            }
                        }
                    }
                }
                .frame(maxWidth: ScreenWidth.column)
                .frame(maxWidth: .infinity)
            }
            .scrollDismissesKeyboard(.immediately)
        }
        .screen()
        .task { await tree.load() }
        .task(id: search) {
            let words = search.trimmingCharacters(in: .whitespaces)
            guard !words.isEmpty else { return names = nil }
            try? await Task.sleep(for: .milliseconds(180))
            guard !Task.isCancelled else { return }
            let found = try? await files.service.names(words, in: place, limit: 20)
            // Names stand above the words, and don't move any more when those come.
            guard !Task.isCancelled else { return }
            (names, lines) = (found?.items ?? [], [])
            guard words.count > 1, let more = try? await files.service.words(WordSearch(words: words), in: place, limit: 60), !Task.isCancelled else { return }
            lines = more.items
        }
    }

    private func open(_ path: String, _ line: Int? = nil) {
        let route = Route.chatFile(chat, path: path, line: line, word: line == nil ? nil : search.trimmingCharacters(in: .whitespaces))
        if besideFile { navigator.replaceTop(with: route) } else { navigator.open(route) }
    }

    private func line(_ title: String, _ note: String, isCode: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: title).type(isCode ? Sized.mono : .body).foregroundStyle(HG.ink).lineLimit(1)
                if !note.isEmpty { Text(verbatim: note).type(.small).foregroundStyle(HG.muted).lineLimit(1).truncationMode(.head) }
            }
            .padding(.horizontal, Space.side)
            .frame(maxWidth: .infinity, minHeight: 56, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
    }

    private func quiet(_ text: String) -> some View { Text(text).type(.small).foregroundStyle(HG.muted).padding(Space.side) }
}

private struct TreeLine: View {
    let row: FolderTree.Row
    let isOpen: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Chevron().rotationEffect(.degrees(isOpen ? 90 : 0)).foregroundStyle(HG.dim).opacity(row.file.isFolder ? 1 : 0).accessibilityHidden(true)
                Text(verbatim: row.file.name).type(.body).foregroundStyle(row.file.isIgnored && !row.file.name.hasPrefix(".env") ? HG.dim : HG.ink).lineLimit(1).truncationMode(.middle)
                Spacer(minLength: 0)
            }
            .padding(.leading, Space.side + CGFloat(row.depth) * 18)
            .padding(.trailing, Space.side)
            .frame(minHeight: 46)
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .accessibilityValue(row.file.isFolder ? (isOpen ? Copy.Files.isOpen : Copy.Files.isClosed) : "")
    }
}

/// A page with lines: leads to the files.
struct FilesSign: View {
    var body: some View {
        Path { path in
            path.move(to: CGPoint(x: 9, y: 0))
            path.addLine(to: CGPoint(x: 0, y: 0))
            path.addLine(to: CGPoint(x: 0, y: 17))
            path.addLine(to: CGPoint(x: 14, y: 17))
            path.addLine(to: CGPoint(x: 14, y: 5))
            path.addLine(to: CGPoint(x: 9, y: 0))
            path.addLine(to: CGPoint(x: 9, y: 5))
            path.addLine(to: CGPoint(x: 14, y: 5))
            path.move(to: CGPoint(x: 3.5, y: 9))
            path.addLine(to: CGPoint(x: 10.5, y: 9))
            path.move(to: CGPoint(x: 3.5, y: 12.5))
            path.addLine(to: CGPoint(x: 8.5, y: 12.5))
        }
        .stroke(style: StrokeStyle(lineWidth: 1.4, lineCap: .round, lineJoin: .round))
        .frame(width: 14, height: 17)
    }
}
