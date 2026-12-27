import SwiftUI

// What both apps show around the text of a file.

/// One quiet word: whether what was typed is on the disk.
struct FileState: View {
    let work: FileWork

    var body: some View {
        switch work.saving {
        // A picture, or a file that shows only its names.
        case _ where work.text == nil: EmptyView()
        // The question stands below, so this can stay quiet.
        case _ where work.question != nil: word(Copy.Files.notSaved, HG.muted)
        // What can't be edited has nothing to save, and a line below says why.
        case .saved where FileNotices.reason(work.file) != nil: EmptyView()
        case .saved: word(Copy.Files.saved, HG.dim)
        case .underWay where work.file?.whyNot == .alone: word(Copy.Files.edited, HG.muted)
        case .underWay: word(Copy.Files.saving, HG.dim)
        case .stopped: word(Copy.Files.notSaved, HG.bad)
        }
    }

    private func word(_ text: String, _ color: Color) -> some View {
        Text(text).type(Sized.note).foregroundStyle(color).fixedSize()
    }
}

/// Something one has to know about the file, with what can be done about it beside it.
struct FileNotice<Buttons: View>: View {
    let text: String
    var isBad = false
    /// Lines of the file that it is about.
    var lines: [String] = []
    @ViewBuilder let buttons: Buttons

    private static var most: Int { 4 }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Flow(spacing: 18) {
                Text(text)
                    .type(Sized.row)
                    .foregroundStyle(isBad ? HG.bad : HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(minHeight: Sized.rowHeight)
                HStack(spacing: 18) { buttons }.plainButton(HG.accentText, isStrong: true)
            }
            if !lines.isEmpty {
                Text(verbatim: Lines.outdented(Array(lines.prefix(Self.most))).joined(separator: "\n") + (lines.count > Self.most ? "\n…" : ""))
                    .type(Sized.mono)
                    .foregroundStyle(HG.muted)
                    .lineLimit(Self.most + 1)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 6)
        .padding(.bottom, lines.isEmpty ? 6 : 14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .bottom) { Rule() }
        .accessibilityElement(children: .contain)
    }
}

/// Everything one has to know about an open file, one line below the other. Most of the time
/// there is nothing.
struct FileNotices: View {
    let work: FileWork
    /// Leads away from a file that is gone.
    var onClose: (() -> Void)?
    @State private var discarding = false

    var body: some View {
        VStack(spacing: 0) {
            switch work.question {
            case .otherBranch(let branch):
                FileNotice(text: Copy.Files.otherBranch(branch)) {
                    Button(Copy.Files.intoBranch(branch)) { work.answerBranch(keepsMine: true) }
                    Button(Copy.Files.discard) { discarding = true }
                }
            case .replaced(let kind):
                FileNotice(text: kind == .large ? Copy.Files.tooLarge : Copy.Files.noText) {
                    Button(Copy.Files.tryAgain) { work.open() }
                    Button(Copy.Files.discard) { discarding = true }
                }
            // A file that was never read has no text to keep: the page says that it wasn’t found.
            case .gone where work.text != nil:
                FileNotice(text: Copy.Files.gone(work.key.name)) {
                    Button(Copy.Files.makeAgain) { work.makeAgain() }
                    if let onClose { Button(Copy.Files.letGo, action: onClose) }
                }
            case .gone, .clash, nil: EmptyView()
            }
            if case .stopped(let why) = work.saving {
                if work.question == nil {
                    FileNotice(text: why, isBad: true) { Button(Copy.Files.tryAgain) { work.retry() } }
                } else {
                    FileNotice(text: why, isBad: true) {}
                }
            }
            if let why = Self.reason(work.file) { FileNotice(text: why) {} }
            ForEach(work.dropped) { lines in
                let branch = work.elsewhere[lines.id]
                FileNotice(text: branch.map(Copy.Files.droppedElsewhere) ?? Copy.Files.dropped(lines.lines.count, lines.who), lines: lines.lines) {
                    if branch == nil { Button(Copy.Files.putBack) { work.putBack(lines) } }
                    Button(Copy.Files.letGo) { work.letGo(lines) }
                }
            }
        }
        .confirmationDialog(Copy.Sure.question(Copy.Files.discard), isPresented: $discarding, titleVisibility: .visible) {
            Button(Copy.Files.discard, role: .destructive) { work.discardEdits() }
            Button(Copy.Files.cancel, role: .cancel) {}
        } message: { Text(verbatim: work.key.path) }
        .onChange(of: work.question) { _, _ in discarding = false }
    }

    /// Why nobody can type in a text that is shown.
    static func reason(_ file: OpenedFile?) -> String? {
        guard let file, !file.canWrite else { return nil }
        switch file.whyNot {
        case .large: return Copy.Files.large
        case .encoding: return Copy.Files.encoding
        case .readOnly: return Copy.Files.readOnly
        case .binary, .alone, nil: return nil
        }
    }
}

// MARK: - The same lines

/// Both versions of the lines that two have changed, and which one is to stay. It looks like the
/// page about a clash with `main`. With one place a click at the foot decides, with more places
/// each has its choice and there is one button.
struct FileClashView: View {
    let clash: FileClash
    let onDecide: ([Int: FileClash.Choice]) -> Void

    @State private var chosen: [Int: FileClash.Choice] = [:]

    private var isOne: Bool { clash.merge.places.count == 1 }

    var body: some View {
        WorkPage {
            VStack(alignment: .leading, spacing: 0) {
                WorkHead(title: Copy.Files.clash(clash.who), note: Copy.Files.clashNote(clash.merge.places.count))
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(clash.shown) { place in
                        if place.id != clash.shown.first?.id { Rule() }
                        ClashPlace(place: place, ourName: Copy.Files.you, otherName: clash.who ?? Copy.Files.onDisk)
                            .padding(.top, 10)
                            .padding(.bottom, isOne ? 10 : 0)
                        if !isOne {
                            ClashChoices(chosen: chosen[place.id], who: clash.who) { chosen[place.id] = $0 }
                                .padding(.horizontal, Sized.side)
                                .padding(.top, 2)
                                .padding(.bottom, 14)
                        }
                    }
                }
                .background(HG.code)
                .overlay(alignment: .top) { Rule() }
                .overlay(alignment: .bottom) { Rule() }
                .padding(.top, 20)
            }
        } foot: {
            if isOne, let place = clash.merge.places.first {
                Flow(spacing: 10) {
                    ForEach(FileClash.Choice.allCases, id: \.self) { choice in
                        Button(choice.title(clash.who)) { onDecide([place.id: choice]) }.mainButton(isFilled: false, size: .row)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                WorkButtons {} main: {
                    Button(Copy.Files.save) { onDecide(chosen) }.mainButton().disabled(chosen.count < clash.merge.places.count)
                }
            }
        }
    }
}

private struct ClashChoices: View {
    let chosen: FileClash.Choice?
    let who: String?
    let onChoose: (FileClash.Choice) -> Void

    var body: some View {
        Flow(spacing: 18) {
            ForEach(FileClash.Choice.allCases, id: \.self) { choice in
                let isChosen = chosen == choice
                Button { onChoose(choice) } label: {
                    HStack(spacing: 8) {
                        ChoiceMark(isOn: isChosen, size: 14)
                        Text(choice.title(who))
                    }
                }
                .plainButton(isChosen ? HG.ink : HG.muted, isStrong: isChosen)
                .accessibilityAddTraits(isChosen ? .isSelected : [])
            }
        }
        .accessibilityElement(children: .contain)
    }
}

extension FileClash.Choice: CaseIterable {
    static let allCases: [FileClash.Choice] = [.mine, .theirs, .both]

    func title(_ who: String?) -> String {
        switch self {
        case .mine: return Copy.Files.keepMine
        case .theirs: return Copy.Files.useTheirs(who)
        case .both: return Copy.Files.keepBoth
        }
    }
}

extension FileClash {
    /// The places as the page about a clash shows them, with a few lines around each.
    var shown: [ClashWords.Place] {
        merge.places.map { place in
            let above = max(0, place.mine.lowerBound - 3)..<place.mine.lowerBound
            let below = place.mine.upperBound..<min(merge.mine.count, place.mine.upperBound + 3)
            return ClashWords.read(
                ClashDetail.Place(
                    id: place.id, path: "", before: Array(merge.mine[above]), base: Array(merge.base[place.base]), ours: Array(merge.mine[place.mine]),
                    theirs: Array(merge.theirs[place.theirs]), after: Array(merge.mine[below]),
                    ourStart: above.lowerBound + 1, theirStart: max(0, place.theirs.lowerBound - above.count) + 1
                ),
                id: place.id
            )
        }
    }
}

// MARK: - The list of files

/// A new search owns its results, even if the previous one answers last.
@MainActor @Observable
final class FileLookup {
    let query: String
    private(set) var names: [FoundFile] = []
    private(set) var lines: [FoundLine] = []
    private(set) var problem: String?
    private(set) var loading = true

    init(_ query: String) { self.query = query }

    func selection(for words: String, chosen: String?) -> String? {
        guard query == words else { return nil }
        return names.first(where: { $0.path == chosen })?.path ?? names.first?.path
    }

    func load(_ service: any FilesService, in place: FilePlace, contents: Bool) async {
        defer { loading = false }
        do {
            names = try await service.names(query, in: place, limit: contents ? 20 : 60).items
        } catch {
            problem = error.localizedDescription
        }
        guard contents, query.count > 1, !Task.isCancelled else { return }
        do {
            lines = try await service.words(WordSearch(words: query), in: place, limit: 60).items
        } catch {
            problem = error.localizedDescription
        }
    }
}

/// The files of a place, folder by folder. A folder is read when it is opened.
@MainActor @Observable
final class FolderTree {
    struct Row: Identifiable, Equatable {
        let file: FolderFile
        let depth: Int
        var id: String { file.path }
    }

    let place: FilePlace
    private(set) var rows: [Row] = []
    private(set) var isLoaded = false
    private(set) var problem: String?
    private(set) var open: Set<String> = []

    @ObservationIgnored private let service: any FilesService
    @ObservationIgnored private var entries: [String: [FolderFile]] = [:]

    init(_ place: FilePlace, _ service: any FilesService) { (self.place, self.service) = (place, service) }

    /// Reads all open folders again.
    func load() async {
        do {
            entries[""] = try await service.folder(FileKey(place: place, path: ""))
            problem = nil
        } catch {
            guard !error.isCancellation else { return }
            if entries[""] == nil {
                problem = (error as? APIError)?.isMissingRoute == true ? Copy.Docs.updateMacForFiles : error.localizedDescription
            }
        }
        for folder in open.sorted() {
            do {
                entries[folder] = try await service.folder(FileKey(place: place, path: folder))
            } catch where (error as? APIError)?.statusCode == 404 {
                // It is gone, or has another name now.
                open.remove(folder)
            } catch {}
        }
        isLoaded = true
        show()
    }

    func toggle(_ folder: String) async {
        if open.remove(folder) == nil {
            open.insert(folder)
            entries[folder] = try? await service.folder(FileKey(place: place, path: folder))
        }
        show()
    }

    /// Opens the folders on the way to a file.
    func reveal(_ path: String) async {
        let parts = path.split(separator: "/").dropLast()
        for count in parts.indices {
            let folder = parts[...count].joined(separator: "/")
            guard !open.contains(folder) else { continue }
            open.insert(folder)
            entries[folder] = try? await service.folder(FileKey(place: place, path: folder))
        }
        show()
    }

    private func show() {
        var new: [Row] = []
        func add(_ folder: String, _ depth: Int) {
            for file in entries[folder] ?? [] {
                new.append(Row(file: file, depth: depth))
                if file.isFolder, open.contains(file.path) { add(file.path, depth + 1) }
            }
        }
        add("", 0)
        if new != rows { rows = new }
    }
}

/// What an agent did to the lines and values of a person. It stands above the message box at the
/// end of a run.
struct RunNotices: View {
    let files: OpenFiles
    let place: FilePlace
    let onOpen: (String) -> Void

    var body: some View {
        let env = files.env(place), dropped = (files.dropped[place] ?? []).filter { $0.path != nil }
        if !dropped.isEmpty || !env.news.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(dropped) { lines in
                    let path = lines.path ?? ""
                    line(Copy.Files.dropped(lines.lines.count, lines.who, in: (path as NSString).lastPathComponent)) {
                        Button(Copy.Files.putBack) {
                            files.work(FileKey(place: place, path: path)).putBack(lines)
                            onOpen(path)
                        }
                        Button(Copy.Files.look) { onOpen(path) }
                    }
                }
                ForEach(env.news) { old in
                    line(Copy.Env.changed(old.names, old.who, isGone: old.isGone)) {
                        Button(Copy.Env.restore) { env.putBack(old) }
                        Button(Copy.Files.letGo) { env.forgetNews() }
                    }
                }
            }
        }
    }

    private func line(_ text: String, @ViewBuilder buttons: () -> some View) -> some View {
        Flow(spacing: 16) {
            Text(text).type(Sized.row).foregroundStyle(HG.ink).frame(minHeight: Sized.rowHeight)
            HStack(spacing: 16) { buttons() }.plainButton(HG.accentText, isStrong: true)
        }
        .accessibilityElement(children: .contain)
    }
}
