import SwiftUI

/// Finds a file by its name, or words in all files, and goes there. Arrows choose, Return opens,
/// and with the Command key it opens in a window of its own.
struct FinderPanel: View {
    @Environment(WindowModel.self) private var window

    let kind: WindowModel.Finding
    let place: FilePlace
    let service: any FilesService

    @State private var name = ""
    @State private var files: Found<FoundFile>?
    @State private var lines: Found<FoundLine>?
    @State private var problem: String?
    @State private var chosen = 0
    @FocusState private var isTyping: Bool

    var body: some View {
        @Bindable var window = window
        ZStack(alignment: .top) {
            Color.black.opacity(0.5)
                .ignoresSafeArea()
                .onTapGesture { window.finding = nil }
                .accessibilityHidden(true)
            VStack(spacing: 0) {
                HStack(spacing: 6) {
                    TextField("", text: kind == .files ? $name : $window.words.words, prompt: Text(title).foregroundStyle(HG.dim))
                        .textFieldStyle(.plain)
                        .type(.lead)
                        .foregroundStyle(HG.ink)
                        .autocorrectionDisabled()
                        .focused($isTyping)
                        .accessibilityLabel(title)
                        .onSubmit { open(isAlone: false) }
                        .onKeyPress(.downArrow) { move(1) }
                        .onKeyPress(.upArrow) { move(-1) }
                        .onKeyPress(keys: [.return]) { press in
                            guard press.modifiers.contains(.command) else { return .ignored }
                            open(isAlone: true)
                            return .handled
                        }
                    if kind == .words { WordChoices(search: $window.words) }
                }
                .padding(.leading, 20)
                .padding(.trailing, 12)
                .frame(height: 54)
                Rule()
                results
            }
            .frame(width: kind == .files ? 560 : 680)
            .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.background) }
            .overlay { RoundedRectangle(cornerRadius: Space.cardRadius).strokeBorder(HG.dim, lineWidth: 1) }
            .clipShape(RoundedRectangle(cornerRadius: Space.cardRadius))
            .padding(.top, 90)
        }
        .onAppear { isTyping = true }
        .task(id: name) { if kind == .files { await findFiles() } }
        .task(id: window.words) { if kind == .words { await findWords() } }
        .onExitCommand { window.finding = nil }
        .accessibilityAddTraits(.isModal)
    }

    private var title: String { kind == .files ? Copy.Files.goToFile : Copy.Files.findWords }

    // MARK: What was found

    @ViewBuilder
    private var results: some View {
        if let problem {
            quiet(problem, HG.bad)
        } else if let files {
            if files.items.isEmpty { quiet(Copy.Files.nothing) } else {
                FoundList(chosen: chosen < files.items.count ? files.items[chosen].id : nil) {
                    ForEach(Array(files.items.enumerated()), id: \.element.id) { index, file in
                        FoundFileRow(file: file, isChosen: index == chosen) { choose(index) }.id(file.id)
                    }
                }
            }
        } else if let lines {
            if lines.items.isEmpty { quiet(Copy.Files.noWords) } else {
                FoundList(chosen: chosen < lines.items.count ? lines.items[chosen].id : nil) {
                    ForEach(FoundGroup.groups(lines.items)) { group in
                        FoundPath(path: group.id)
                        ForEach(group.lines, id: \.line.id) { index, line in
                            FoundLineRow(line: line, isChosen: index == chosen) { choose(index) }.id(line.id)
                        }
                    }
                    if lines.hasMore { quiet(Copy.Files.moreWords(lines.items.count)) }
                }
            }
        }
    }

    private func quiet(_ text: String, _ color: Color = HG.muted) -> some View {
        Text(text).type(.macRow).foregroundStyle(color).frame(maxWidth: .infinity, alignment: .leading).padding(20)
    }

    private func findFiles() async {
        do {
            let found = try await service.names(name.trimmingCharacters(in: .whitespaces), in: place, limit: 60)
            guard !Task.isCancelled else { return }
            (files, problem, chosen) = (found, nil, 0)
        } catch { fail(error) }
    }

    private func findWords() async {
        guard !window.words.words.isEmpty else { return (lines, problem) = (nil, nil) }
        // Somebody is still typing.
        try? await Task.sleep(for: .milliseconds(120))
        guard !Task.isCancelled else { return }
        do {
            let found = try await service.words(window.words, in: place, limit: 200)
            guard !Task.isCancelled else { return }
            (lines, problem, chosen) = (found, nil, 0)
        } catch { fail(error) }
    }

    private func fail(_ error: any Error) {
        guard !Task.isCancelled else { return }
        problem = error.localizedDescription
    }

    // MARK: Going there

    private func move(_ step: Int) -> KeyPress.Result {
        let count = files?.items.count ?? lines?.items.count ?? 0
        if count > 0 { chosen = min(max(chosen + step, 0), count - 1) }
        return .handled
    }

    private func choose(_ index: Int) {
        chosen = index
        open(isAlone: FileDoor.isAlone)
    }

    private func open(isAlone: Bool) {
        if let files, files.items.indices.contains(chosen) {
            window.openFile(files.items[chosen].path, isAlone: isAlone)
        } else if let lines, lines.items.indices.contains(chosen) {
            let found = lines.items[chosen]
            window.openFile(found.path, FileTarget(line: found.line, word: found.match), isAlone: isAlone)
        }
    }
}

/// Which words count as the same.
private struct WordChoices: View {
    @Binding var search: WordSearch

    var body: some View {
        HStack(spacing: 2) {
            choice(Copy.Screen.labelAa, Copy.Files.matchCase, $search.matchesCase)
            choice("ab|", Copy.Files.wholeWords, $search.isWhole)
            choice(".*", Copy.Files.pattern, $search.isPattern)
        }
    }

    private func choice(_ sign: String, _ name: String, _ isOn: Binding<Bool>) -> some View {
        Button { isOn.wrappedValue.toggle() } label: {
            Text(verbatim: sign)
                .frame(width: 30, height: 26)
                .background { RoundedRectangle(cornerRadius: 7).fill(isOn.wrappedValue ? HG.accentSoft : .clear) }
        }
        .buttonStyle(.macQuiet(isOn.wrappedValue ? HG.ink : HG.muted, .macMono))
        .accessibilityLabel(name)
        .accessibilityAddTraits(isOn.wrappedValue ? .isSelected : [])
        .help(name)
    }
}

/// The rows, as high as they need up to a limit. The chosen one stays in sight.
private struct FoundList<Rows: View>: View {
    let chosen: String?
    @ViewBuilder let rows: Rows

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) { rows }.padding(8)
            }
            .frame(maxHeight: 460)
            .fixedSize(horizontal: false, vertical: true)
            .onChange(of: chosen) { _, new in if let new { proxy.scrollTo(new) } }
        }
    }
}

/// The places of one file, each with its number in the whole list.
private struct FoundGroup: Identifiable {
    let id: String
    var lines: [(index: Int, line: FoundLine)]

    static func groups(_ lines: [FoundLine]) -> [FoundGroup] {
        var groups: [FoundGroup] = []
        for (index, line) in lines.enumerated() {
            if groups.last?.id == line.path { groups[groups.count - 1].lines.append((index, line)) } else { groups.append(FoundGroup(id: line.path, lines: [(index, line)])) }
        }
        return groups
    }
}

private struct FoundPath: View {
    let path: String

    var body: some View {
        let folder = (path as NSString).deletingLastPathComponent
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(verbatim: (path as NSString).lastPathComponent).type(.macMono).foregroundStyle(HG.ink)
            Text(verbatim: folder).type(.macNote).foregroundStyle(HG.dim).truncationMode(.head)
        }
        .lineLimit(1)
        .padding(.horizontal, 12)
        .padding(.top, 10)
        .padding(.bottom, 4)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }
}

private struct ChosenRow: ViewModifier {
    let isChosen: Bool
    @State private var isOver = false

    func body(content: Content) -> some View {
        content
            .padding(.horizontal, 12)
            .frame(maxWidth: .infinity, minHeight: 30, alignment: .leading)
            .background { RoundedRectangle(cornerRadius: 8).fill(isChosen ? HG.accentSoft : isOver ? HG.raised : .clear) }
            .onHover { isOver = $0 }
    }
}

private struct FoundFileRow: View {
    let file: FoundFile
    let isChosen: Bool
    let onOpen: () -> Void

    var body: some View {
        Button(action: onOpen) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(file.name).layoutPriority(1)
                Text(file.folder).truncationMode(.head)
                Spacer(minLength: 0)
                if file.isChanged { Text(Copy.Files.isChanged).type(.macNote).foregroundStyle(HG.accentText) }
            }
            .type(.macMono)
            .lineLimit(1)
            .modifier(ChosenRow(isChosen: isChosen))
        }
        .buttonStyle(.row)
        .accessibilityLabel(file.path)
        .accessibilityAddTraits(isChosen ? .isSelected : [])
    }
}

private struct FoundLineRow: View {
    let line: FoundLine
    let isChosen: Bool
    let onOpen: () -> Void

    var body: some View {
        Button(action: onOpen) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(verbatim: String(line.line)).foregroundStyle(HG.dim).frame(minWidth: 34, alignment: .trailing)
                Text(line.shown)
            }
            .type(.macMono)
            .lineLimit(1)
            .modifier(ChosenRow(isChosen: isChosen))
        }
        .buttonStyle(.row)
        .accessibilityLabel(Copy.Files.lineSays(line.line, line.text.trimmingCharacters(in: .whitespaces)))
        .accessibilityAddTraits(isChosen ? .isSelected : [])
    }
}
