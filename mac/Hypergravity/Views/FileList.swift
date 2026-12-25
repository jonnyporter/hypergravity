import SwiftUI

/// All files of a place, folder by folder, and a field to find one by its name.
struct FileList: View {
    @Environment(WindowModel.self) private var window

    let files: OpenFiles
    let place: FilePlace
    /// The folder of the place on this Mac.
    let folder: String

    @State private var tree: FolderTree
    @State private var search = ""
    @State private var found: Found<FoundFile>?
    @State private var trashed: (name: String, id: String)?
    @State private var problem: String?

    init(files: OpenFiles, place: FilePlace, folder: String) {
        (self.files, self.place, self.folder) = (files, place, folder)
        _tree = State(initialValue: files.tree(place))
    }

    var body: some View {
        VStack(spacing: 0) {
            FindField(search: $search) { if let first = found?.items.first { open(first.path) } }
            if let problem { FileNotice(text: problem, isBad: true) { Button(Copy.Files.letGo) { self.problem = nil } } }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if let found {
                        ForEach(found.items) { file in FoundRow(file: file) { open(file.path) } }
                        if found.items.isEmpty { quiet(Copy.Files.nothing) }
                    } else if let problem = tree.problem {
                        Text(problem).type(.macRow).foregroundStyle(HG.bad).padding(.horizontal, 20).padding(.vertical, 8)
                    } else {
                        ForEach(tree.rows) { row in
                            FileRow(row: row, isOpen: tree.open.contains(row.id)) { open(row) }
                                .contextMenu { actions(row) }
                        }
                        if tree.isLoaded, tree.rows.isEmpty { quiet(Copy.Files.empty) }
                    }
                }
                .padding(.vertical, 6)
            }
            if let trashed {
                FileNotice(text: Copy.Files.trashed(trashed.name)) {
                    Button(Copy.Files.undo) { putBack(trashed.id) }
                    Button(Copy.Files.letGo) { self.trashed = nil }
                }
                .overlay(alignment: .top) { Rule() }
            }
        }
        .task { await tree.load() }
        .task(id: search) { await find() }
    }

    private func quiet(_ text: String) -> some View {
        Text(text).type(.macRow).foregroundStyle(HG.muted).padding(.horizontal, 20).padding(.vertical, 8)
    }

    private func open(_ row: FolderTree.Row) {
        if row.file.isFolder { Task { await tree.toggle(row.id) } } else { open(row.id) }
    }

    private func open(_ path: String) { window.openFile(path) }

    private func find() async {
        let words = search.trimmingCharacters(in: .whitespaces)
        guard !words.isEmpty else { return found = nil }
        guard let new = try? await files.service.names(words, in: place, limit: 60), !Task.isCancelled else { return }
        found = new
    }

    @ViewBuilder
    private func actions(_ row: FolderTree.Row) -> some View {
        let path = (folder as NSString).appendingPathComponent(row.id)
        if row.file.isFolder {
            Button(Copy.Files.showInFinder) { Outside.showInFinder(path) }
            Button(Copy.Files.copyPath) { Clipboard.copy(path) }
        } else {
            FileActions(path: path)
        }
        Divider()
        Button(Copy.Files.toTrash) { delete(row) }
    }

    private func delete(_ row: FolderTree.Row) {
        Task {
            do {
                trashed = (row.file.name, try await files.service.delete(FileKey(place: place, path: row.id)))
                await tree.load()
            } catch { problem = error.localizedDescription }
        }
    }

    private func putBack(_ id: String) {
        trashed = nil
        Task {
            do {
                try await files.service.undo(id, in: place)
                await tree.load()
            } catch { problem = error.localizedDescription }
        }
    }
}

private struct FindField: View {
    @Binding var search: String
    let onOpen: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            TextField("", text: $search, prompt: Text(Copy.Files.find).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(.macRow)
                .foregroundStyle(HG.ink)
                .onSubmit(onOpen)
                .onExitCommand { search = "" }
                .accessibilityLabel(Copy.Files.find)
        }
        .padding(.horizontal, 20)
        .frame(height: 44)
        .overlay(alignment: .bottom) { Rule() }
    }
}

private struct FileRow: View {
    let row: FolderTree.Row
    let isOpen: Bool
    let onOpen: () -> Void

    var body: some View {
        Button(action: onOpen) {
            HStack(spacing: 8) {
                ZStack {
                    if row.file.isFolder { Chevron(direction: isOpen ? .down : .forward, width: isOpen ? 8 : 4.5, lineWidth: 1.4).foregroundStyle(HG.dim) }
                }
                .frame(width: 10)
                Text(verbatim: row.file.name).type(.macMono).foregroundStyle(color).lineLimit(1).truncationMode(.middle)
                Spacer(minLength: 0)
                if let state = row.file.state {
                    Text(state == .new ? Copy.Files.isNew : Copy.Files.isChanged).type(.macNote).foregroundStyle(state == .new ? HG.added : HG.accentText)
                }
            }
            .padding(.leading, 20 + CGFloat(row.depth) * 16)
            .padding(.trailing, 20)
            .frame(height: 28)
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityHint(row.file.isFolder ? (isOpen ? "Closes the folder" : "Opens the folder") : "Opens the file")
    }

    /// What Git leaves out is seldom meant, except for the files with keys.
    private var color: Color { row.file.isIgnored && !row.file.name.hasPrefix(".env") ? HG.dim : HG.ink }
}

/// A file that was found, with the letters that matched.
private struct FoundRow: View {
    let file: FoundFile
    let onOpen: () -> Void

    var body: some View {
        Button(action: onOpen) {
            Text(words)
                .type(.macMono)
                .lineLimit(1)
                .truncationMode(.head)
                .padding(.horizontal, 20)
                .frame(maxWidth: .infinity, minHeight: 28, alignment: .leading)
        }
        .buttonStyle(.row)
        .accessibilityLabel(file.path)
    }

    private var words: AttributedString {
        var text = AttributedString(file.path)
        text.foregroundColor = HG.muted
        let letters = file.path.utf16
        for place in file.at where place < letters.count {
            let start = letters.index(letters.startIndex, offsetBy: place)
            let range = start..<letters.index(after: start)
            guard let from = AttributedString.Index(range.lowerBound, within: text), let to = AttributedString.Index(range.upperBound, within: text) else { continue }
            text[from..<to].foregroundColor = HG.ink
        }
        return text
    }
}
