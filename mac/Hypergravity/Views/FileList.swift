import SwiftUI

/// All files of a place, folder by folder, and a field to find one by its name. Arrows walk
/// through it, Return opens.
struct FileList: View {
    @Environment(WindowModel.self) private var window

    let files: OpenFiles
    let place: FilePlace
    /// The folder of the place on this Mac.
    let folder: String

    private enum Focus { case search, list }

    @State private var tree: FolderTree
    @State private var search = ""
    @State private var lookup: FileLookup?
    @State private var retry = false
    private var words: String { search.trimmingCharacters(in: .whitespaces) }
    @State private var chosen: String?
    @State private var naming: Naming?
    @State private var trashed: (name: String, id: String)?
    @State private var problem: String?
    @FocusState private var focus: Focus?

    init(files: OpenFiles, place: FilePlace, folder: String) {
        (self.files, self.place, self.folder) = (files, place, folder)
        _tree = State(initialValue: files.tree(place))
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 0) {
                TextField("", text: $search, prompt: Text(Copy.Files.find).foregroundStyle(HG.dim))
                    .textFieldStyle(.plain)
                    .type(.macRow)
                    .foregroundStyle(HG.ink)
                    .autocorrectionDisabled()
                    .focused($focus, equals: .search)
                    .onSubmit { if let path = lookup?.selection(for: words, chosen: chosen) { open(path) } }
                    .onKeyPress(.downArrow) { move(1) }
                    .onKeyPress(.upArrow) { move(-1) }
                    .onExitCommand { search = "" }
                    .accessibilityLabel(Copy.Files.find)
                Button(Copy.Files.newFile) { naming = Naming(kind: .file, path: "") }.buttonStyle(.macQuiet())
            }
            .padding(.leading, 20)
            .padding(.trailing, 12)
            .frame(height: 44)
            .overlay(alignment: .bottom) { Rule() }
            if let naming { NameField(naming: naming) { finish(naming, $0) } onCancel: { self.naming = nil }.id(naming) }
            if let problem { FileNotice(text: problem, isBad: true) { CloseButton(label: Copy.Files.letGo) { self.problem = nil } } }
            ForEach(files.dropped[place] ?? []) { lines in
                if let path = lines.path {
                    FileNotice(text: Copy.Files.dropped(lines.lines.count, lines.who, in: (path as NSString).lastPathComponent)) {
                        Button(Copy.Files.look) { open(path) }
                    }
                }
            }
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        if !words.isEmpty {
                            if let lookup, lookup.query == words {
                                ForEach(lookup.names) { file in FoundRow(file: file, isChosen: file.id == chosen) { open(file.path) } }
                                if let issue = lookup.problem {
                                    quiet(issue)
                                    Button(Copy.Files.tryAgain) { retry.toggle() }.buttonStyle(.macQuiet()).padding(.horizontal, 20)
                                } else if lookup.loading { quiet(Copy.Models.loading) }
                                else if lookup.names.isEmpty { quiet(Copy.Files.nothing) }
                            }
                        } else if let problem = tree.problem {
                            Text(problem).type(.macRow).foregroundStyle(HG.bad).padding(.horizontal, 20).padding(.vertical, 8)
                            Button(Copy.Files.tryAgain) { Task { await tree.load() } }
                                .buttonStyle(.macQuiet())
                                .padding(.horizontal, 20)
                        } else {
                            ForEach(tree.rows) { row in
                                FileRow(row: row, isOpen: tree.open.contains(row.id), isChosen: focus == .list && row.id == chosen) { open(row) }
                                    .contextMenu { actions(row) }
                            }
                            if tree.isLoaded, tree.rows.isEmpty { quiet(Copy.Files.empty) }
                            if !tree.isLoaded { quiet(Copy.Models.loading) }
                        }
                    }
                    .padding(.vertical, 6)
                }
                .focusable()
                .focused($focus, equals: .list)
                .onKeyPress(keys: [.upArrow, .downArrow, .leftArrow, .rightArrow, .return], action: walk)
                .onChange(of: chosen) { _, new in if let new { proxy.scrollTo(new) } }
            }
            if let trashed {
                FileNotice(text: Copy.Files.trashed(trashed.name)) {
                    Button(Copy.Files.undo, .undo) { putBack(trashed.id) }
                    CloseButton(label: Copy.Files.letGo) { self.trashed = nil }
                }
                .overlay(alignment: .top) { Rule() }
            }
        }
        .task {
            files.lookForDropped(in: place)
            await tree.load()
        }
        .task(id: [words, String(retry)]) {
            chosen = nil
            guard !words.isEmpty else { return lookup = nil }
            let next = FileLookup(words)
            lookup = next
            await next.load(files.service, in: place, contents: false)
        }
    }

    private func quiet(_ text: String) -> some View {
        Text(text).type(.macRow).foregroundStyle(HG.muted).padding(.horizontal, 20).padding(.vertical, 8)
    }

    // MARK: Opening

    private func open(_ row: FolderTree.Row) {
        if row.file.isFolder { Task { await tree.toggle(row.id) } } else { open(row.id) }
    }

    private func open(_ path: String) { window.openFile(path, isAlone: FileDoor.isAlone) }

    // MARK: With the keys

    @discardableResult
    private func move(_ step: Int) -> KeyPress.Result {
        let ids = words.isEmpty ? tree.rows.map(\.id) : (lookup?.names.map(\.id) ?? [])
        guard !ids.isEmpty else { return .handled }
        if words.isEmpty { focus = .list }
        guard let chosen, let index = ids.firstIndex(of: chosen) else {
            chosen = step > 0 ? ids.first : ids.last
            return .handled
        }
        self.chosen = ids[min(max(index + step, 0), ids.count - 1)]
        return .handled
    }

    private func walk(_ press: KeyPress) -> KeyPress.Result {
        switch press.key {
        case .downArrow: return move(1)
        case .upArrow: return move(-1)
        default: break
        }
        if !words.isEmpty {
            if press.key == .return, let path = lookup?.selection(for: words, chosen: chosen) { open(path) }
            return .handled
        }
        guard let row = tree.rows.first(where: { $0.id == chosen }) else { return .ignored }
        let isOpen = tree.open.contains(row.id)
        switch press.key {
        case .rightArrow where row.file.isFolder && !isOpen, .leftArrow where row.file.isFolder && isOpen, .return: open(row)
        // From a file to its folder.
        case .leftArrow: if let up = tree.rows.last(where: { $0.file.isFolder && row.id.hasPrefix($0.id + "/") }) { chosen = up.id }
        default: return .ignored
        }
        return .handled
    }

    // MARK: Making, naming, deleting

    @ViewBuilder
    private func actions(_ row: FolderTree.Row) -> some View {
        let path = (folder as NSString).appendingPathComponent(row.id)
        if row.file.isFolder {
            Button(Copy.Files.newFile + "…") { naming = Naming(kind: .file, path: row.id + "/") }
            Button(Copy.Files.newFolder + "…") { naming = Naming(kind: .folder, path: row.id + "/") }
            Divider()
            Button(Copy.Files.showInFinder) { Outside.showInFinder(path) }
            Button(Copy.Files.copyPath) { Clipboard.copy(path) }
        } else {
            Button(Copy.Files.ownWindow) { window.openFile(row.id, isAlone: true) }
            FileActions(path: path)
        }
        Divider()
        Button(Copy.Files.renameOne) { naming = Naming(kind: .rename, path: row.id) }
        Button(Copy.Files.toTrash) { delete(row) }
    }

    private func attempt(_ work: @escaping () async throws -> Void) {
        problem = nil
        Task {
            do { try await work() } catch { problem = error.localizedDescription }
            await tree.load()
        }
    }

    private func finish(_ naming: Naming, _ path: String) {
        attempt {
            switch naming.kind {
            case .file:
                let made = try await files.service.make(FileKey(place: place, path: path), text: "", isFolder: false)
                self.naming = nil
                open(made)
            case .folder:
                let made = try await files.service.make(FileKey(place: place, path: path), text: "", isFolder: true)
                self.naming = nil
                await tree.reveal(made + "/.")
            case .rename:
                let new = try await files.service.rename(FileKey(place: place, path: naming.path), to: path)
                self.naming = nil
                chosen = new
            }
        }
    }

    private func delete(_ row: FolderTree.Row) {
        attempt { trashed = (row.file.name, try await files.service.delete(FileKey(place: place, path: row.id))) }
    }

    private func putBack(_ id: String) {
        trashed = nil
        attempt { _ = try await files.service.undo(id, in: place) }
    }
}

/// What is about to get a name.
private struct Naming: Hashable {
    enum Kind { case file, folder, rename }

    let kind: Kind
    /// The folder it goes into, or the file as it is called now.
    let path: String

    var title: String {
        switch kind {
        case .file: Copy.Files.newFile
        case .folder: Copy.Files.newFolder
        case .rename: Copy.Files.rename
        }
    }
}

/// A line for a name with its path, so that a file can go into another folder too.
private struct NameField: View {
    let naming: Naming
    let onDone: (String) -> Void
    let onCancel: () -> Void

    @State private var path: String
    @FocusState private var isTyping: Bool

    init(naming: Naming, onDone: @escaping (String) -> Void, onCancel: @escaping () -> Void) {
        (self.naming, self.onDone, self.onCancel) = (naming, onDone, onCancel)
        _path = State(initialValue: naming.path)
    }

    private var isReady: Bool {
        let path = path.trimmingCharacters(in: .whitespaces)
        return !path.isEmpty && !path.hasSuffix("/") && path != naming.path
    }

    var body: some View {
        HStack(spacing: 10) {
            Text(naming.title).type(.macNote).foregroundStyle(HG.muted).fixedSize()
            TextField("", text: $path)
                .textFieldStyle(.plain)
                .type(.macMono)
                .foregroundStyle(HG.ink)
                .autocorrectionDisabled()
                .focused($isTyping)
                .accessibilityLabel(naming.title)
                .onSubmit { if isReady { onDone(path.trimmingCharacters(in: .whitespaces)) } }
                .onExitCommand(perform: onCancel)
            Button(Copy.Files.cancel, action: onCancel).buttonStyle(.macQuiet())
            Button(naming.kind == .rename ? Copy.Files.rename : Copy.Files.make) { onDone(path.trimmingCharacters(in: .whitespaces)) }
                .buttonStyle(.macPill(height: 26))
                .disabled(!isReady)
        }
        .padding(.leading, 20)
        .padding(.trailing, 12)
        .frame(height: 44)
        .background(HG.raised)
        .overlay(alignment: .bottom) { Rule() }
        .onAppear { isTyping = true }
    }
}

private struct FileRow: View {
    let row: FolderTree.Row
    let isOpen: Bool
    let isChosen: Bool
    let onOpen: () -> Void

    var body: some View {
        Button(action: onOpen) {
            HStack(spacing: 8) {
                ZStack {
                    if row.file.isFolder { Chevron(direction: isOpen ? .down : .forward, width: isOpen ? 8 : 4.5, lineWidth: 1.4).foregroundStyle(HG.dim) }
                }
                .frame(width: 10)
                IconView(MadeFiles.kind(of: row.file).icon, size: Sized.iconSmall, color: HG.dim)
                Text(verbatim: row.file.name).type(.macMono).foregroundStyle(color).lineLimit(1).truncationMode(.middle)
                Spacer(minLength: 0)
                if let state = row.file.state {
                    Text(state == .new ? Copy.Files.isNew : Copy.Files.isChanged).type(.macNote).foregroundStyle(state == .new ? HG.added : HG.accentText)
                }
            }
            .padding(.leading, 20 + CGFloat(row.depth) * 16)
            .padding(.trailing, 20)
            .frame(height: 28)
            .background { if isChosen { HG.accentSoft } }
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityHint(row.file.isFolder ? (isOpen ? Copy.Screen.labelClosesTheFolder : Copy.Screen.labelOpensTheFolder) : Copy.Screen.labelOpensTheFile)
    }

    /// What Git leaves out is seldom meant, except for the files with keys.
    private var color: Color { row.file.isIgnored && !row.file.name.hasPrefix(".env") ? HG.dim : HG.ink }
}

/// A file that was found, with the letters that matched.
private struct FoundRow: View {
    let file: FoundFile
    let isChosen: Bool
    let onOpen: () -> Void

    var body: some View {
        Button(action: onOpen) {
            Text(file.words)
                .type(.macMono)
                .lineLimit(1)
                .truncationMode(.head)
                .padding(.horizontal, 20)
                .frame(maxWidth: .infinity, minHeight: 28, alignment: .leading)
                .background { if isChosen { HG.accentSoft } }
        }
        .buttonStyle(.row)
        .accessibilityLabel(file.path)
        .accessibilityAddTraits(isChosen ? .isSelected : [])
    }
}
