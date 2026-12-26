import SwiftUI

/// The files of a session: the list, or one of them to read and to type in.
struct FilesPage: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let session: SessionSummary

    var body: some View {
        if let files = app.files {
            if let path = window.file {
                let isAsText = window.isAsText || window.isTableText
                FilePage(work: files.work(FileKey(place: .session(session.id), path: path), asText: isAsText), files: files, folder: session.workspacePath) {
                    // From the text of a file with keys or of a table back to what was shown, from there to the list.
                    if window.isTableText { window.isTableText = false }
                    else if window.isAsText { window.isAsText = false }
                    else { window.file = nil }
                } onText: { line in
                    window.openFile(path, FileTarget(line: line), isAsText: true)
                } onTableText: {
                    window.isTableText = true
                }
                .id(isAsText ? path + "\n" : path)
            } else {
                FileList(files: files, place: .session(session.id), folder: session.workspacePath)
            }
        }
    }
}

/// One file. One can type in it right away, and it saves by itself.
struct FilePage: View {
    @Environment(AppModel.self) private var app
    @State private var history: WhyLineTarget?
    @State private var historyUnsupported = false
    @Environment(WindowModel.self) private var window: WindowModel?

    let work: FileWork
    let files: OpenFiles
    /// The folder of the place on this Mac.
    let folder: String
    /// Leads to the list. A window of its own has none.
    var onBack: (() -> Void)?
    /// Shows a file with keys as it is.
    var onText: (Int?) -> Void = { _ in }
    /// Shows a table as text to type in.
    var onTableText: () -> Void = {}

    private func showHistory(_ line: Int) {
        guard !work.hasUnsaved, !work.isAsText else { return }
        switch work.key.place {
        case let .session(id):
            guard let session = app.session(id) else { return }
            history = WhyLineTarget(path: session.copyOf ?? session.workspacePath, file: work.key.path, line: line, sessionID: id)
        case let .project(path):
            history = WhyLineTarget(path: path, file: work.key.path, line: line, sessionID: nil)
        }
    }

    /// So many letters of a line are in sight where the window has the room.
    private static let columns = 100

    var body: some View {
        VStack(spacing: 0) {
            FileHead(work: work, folder: folder, onBack: onBack)
            if work.asksForLine, let text = work.text { LineField(work: work, count: text.lines.count) }
            FileNotices(work: work, onClose: onBack)
            FileText.Page(work: work, files: files, folder: folder, palette: ColorStore.shared.palette, onText: onText, onTableText: onTableText)
                .lineHistory(enabled: app.isConnected && !historyUnsupported && !work.isAsText) { showHistory($0) }
                .popover(item: $history) { target in
                    if let client = app.client {
                        WhyLinePopover(
                            target: target, client: client,
                            onOpenMessage: { id, message in
                                history = nil
                                WhyLineNavigation.openMessage(
                                    from: window ?? Desk.shared.openMain(), targetSessionID: id, messageID: message,
                                    existingWindow: { Desk.shared.model(.session($0)) },
                                    showExisting: { Desk.shared.show($0) },
                                    openMainWindow: { Desk.shared.openMain() }
                                )
                            },
                            onUnsupported: { historyUnsupported = true },
                            onClose: { history = nil }
                        )
                    }
                }
        }
        .onAppear {
            files.show(work)
            if let target = window?.target {
                work.target = target
                window?.target = nil
            }
        }
        .onDisappear {
            files.hide(work)
            work.asksForLine = false
            window?.wantedWidth = nil
        }
        .onChange(of: work.text == nil, initial: true) { _, isNone in
            guard !isNone, let text = work.text, let window, !window.hasChosenWidth else { return }
            // Beside the letters there are the numbers, the marks and the bar for scrolling.
            window.wantedWidth = CGFloat(text.look.wraps ? 84 : text.columns(most: Self.columns)) * text.look.advance + 90
        }
        .onChange(of: window?.target) { _, target in
            guard let target else { return }
            work.target = target
            window?.target = nil
        }
        .onChange(of: work.key.path) { _, path in if window?.file != nil { window?.file = path } }
    }
}

/// A file in a window of its own.
struct FileWindow: View {
    let work: FileWork
    let files: OpenFiles
    let folder: String

    private final class Holder { weak var window: NSWindow? }
    @State private var holder = Holder()
    @State private var isAsText = false

    var body: some View {
        FilePage(work: isAsText ? files.work(work.key, asText: true) : work, files: files, folder: folder, onBack: isAsText ? { isAsText = false } : nil) { line in
            files.work(work.key, asText: true).target = FileTarget(line: line)
            isAsText = true
        } onTableText: {
            isAsText = true
        }
            .id(isAsText)
            .frame(minWidth: 420, maxWidth: .infinity, minHeight: 260, maxHeight: .infinity)
            .ignoresSafeArea()
            .windowLife { [holder] in holder.window = $0 }
            .macLook()
            .opensFiles(nil)
            // The menu of windows says it too.
            .onChange(of: work.key.name) { _, name in holder.window?.title = name }
    }
}

/// Asks for the number of a line and goes there.
private struct LineField: View {
    let work: FileWork
    let count: Int

    @State private var number = ""
    @FocusState private var isTyping: Bool

    var body: some View {
        HStack(spacing: 10) {
            Text(Copy.Files.goToLine).type(.macRow).foregroundStyle(HG.muted)
            TextField("", text: $number, prompt: Text(verbatim: "1–\(count)").foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(.macMono)
                .foregroundStyle(HG.ink)
                .focused($isTyping)
                .accessibilityLabel(Copy.Files.goToLine)
                .onSubmit(go)
                .onExitCommand(perform: close)
        }
        .padding(.horizontal, 20)
        .frame(height: 44)
        .overlay(alignment: .bottom) { Rule() }
        .onAppear { isTyping = true }
        .onChange(of: isTyping) { was, isOn in if was, !isOn { work.asksForLine = false } }
    }

    private func go() {
        // "120:4" is written by many tools.
        guard let line = number.split(whereSeparator: { !$0.isNumber }).first.flatMap({ Int($0) }) else { return close() }
        work.target = FileTarget(line: min(max(line, 1), count))
        work.asksForLine = false
    }

    /// Back to where the cursor was.
    private func close() {
        work.asksForLine = false
        work.target = FileTarget()
    }
}

/// The name of the file, where it lies, and how it stands.
private struct FileHead: View {
    let work: FileWork
    let folder: String
    let onBack: (() -> Void)?

    var body: some View {
        HStack(spacing: 8) {
            if let onBack {
                Button(action: onBack) { Chevron(direction: .back, width: 5, lineWidth: 1.4).frame(width: 24, height: 32) }
                    .buttonStyle(.macQuiet())
                    .accessibilityLabel(Copy.Files.back)
                    .help(Copy.Files.back)
            }
            VStack(alignment: .leading, spacing: 1) {
                Text(verbatim: work.key.name).type(.monoSmall).foregroundStyle(HG.ink).lineLimit(1).truncationMode(.middle)
                Text(place).type(.macNote).foregroundStyle(HG.muted).lineLimit(1).truncationMode(.head)
            }
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isHeader)
            Spacer(minLength: 8)
            if work.text != nil {
                FileState(work: work)
                if work.file?.whyNot == .alone, work.hasUnsaved {
                    Button(Copy.Files.save) { work.save(isAsked: true) }.buttonStyle(.macPill(height: 26))
                }
            }
            MoreMenu {
                if onBack != nil {
                    Button(Copy.Files.ownWindow) { Desk.shared.openFile(work.key) }
                    Divider()
                }
                FileActions(path: (folder as NSString).appendingPathComponent(work.key.path))
            }
        }
        // A window of its own has its three buttons here.
        .padding(.leading, onBack == nil ? 96 : 10)
        .padding(.trailing, 12)
        .frame(height: 54)
        .background { if onBack == nil { WindowDragArea() } }
        .overlay(alignment: .bottom) { Rule() }
    }

    private var place: String {
        let folder = (work.key.path as NSString).deletingLastPathComponent
        if work.file?.whyNot == .alone { return Copy.Files.alone(PathWords.short(self.folder)) }
        guard let file = work.file else { return folder }
        return Copy.Files.place(folder, isInCopy: file.isInCopy)
    }
}

/// What other apps can do with the file.
struct FileActions: View {
    let path: String

    var body: some View {
        Button(Copy.Files.openOutside) { Outside.openInEditor(path) }
        Button(Copy.Files.showInFinder) { Outside.showInFinder(path) }
        Button(Copy.Files.copyPath) { Clipboard.copy(path) }
    }
}

/// Three dots that open a menu.
struct MoreMenu<Content: View>: View {
    var label = Copy.Files.more
    @ViewBuilder let content: Content

    var body: some View {
        Menu { content } label: {
            Image(nsImage: Self.dots).renderingMode(.template)
        }
        .menuStyle(.button)
        .buttonStyle(.macQuiet())
        .menuIndicator(.hidden)
        .fixedSize()
        .accessibilityLabel(label)
        .help(label)
    }

    private static var dots: NSImage {
        let image = NSImage(size: NSSize(width: 28, height: 28), flipped: false) { _ in
            NSColor.black.setFill()
            for index in 0..<3 { NSBezierPath(ovalIn: NSRect(x: 7.4 + Double(index) * 5.2, y: 12.7, width: 2.6, height: 2.6)).fill() }
            return true
        }
        image.isTemplate = true
        return image
    }
}

extension FileText {
    /// The text itself, or why there is none.
    struct Page: View {
        let work: FileWork
        let files: OpenFiles
        let folder: String
        /// Given from outside, so that other colours are seen at once.
        let palette: Palette
        /// Shows a file with keys as it is.
        let onText: (Int?) -> Void
        let onTableText: () -> Void

        var body: some View {
            switch work.phase {
            case .opening: Opening()
            case .failed(let why):
                Words(text: why, isBad: true) { Button(Copy.Files.tryAgain) { work.retry() } }
            case .open:
                if case .clash(let clash) = work.question {
                    FileClashView(clash: clash) { work.decide($0) }.id(clash.version)
                } else if let text = work.text {
                    CodeView(
                        file: text, look: CodeLook.of(work.key.path, palette), isEditable: work.canType, label: Copy.Files.textOf(work.key.name),
                        place: work.place, target: work.target
                    ) { work.save() } onClose: { work.place = $0 }
                } else if work.file?.kind == .env {
                    EnvPage(env: files.env(work.key.place), files: files, only: work.key.path) { _, line in onText(line) }
                } else if work.file?.kind == .secret {
                    Words(text: Copy.Env.secretFile) { Button(Copy.Env.showText) { onText(nil) } }
                } else if work.file?.kind == .picture {
                    Picture(path: (folder as NSString).appendingPathComponent(work.key.path))
                } else if let file = work.file, let preview = FilePreview(file.kind) {
                    let path = (folder as NSString).appendingPathComponent(work.key.path)
                    FilePreviewView(
                        preview: preview, file: work.key, opened: file, service: files.service,
                        localURL: FileManager.default.fileExists(atPath: path) ? URL(fileURLWithPath: path) : nil,
                        onOpenOutside: { Outside.openInEditor(path) }, onEditAsText: onTableText
                    )
                } else {
                    let path = (folder as NSString).appendingPathComponent(work.key.path)
                    Words(text: work.file?.kind == .large ? Copy.Files.tooLarge : Copy.Files.noText) {
                        Button(Copy.Files.openOutside) { Outside.openInEditor(path) }
                        Button(Copy.Files.showInFinder) { Outside.showInFinder(path) }
                    }
                }
            }
        }
    }

    /// Nothing at first, since most files are there at once.
    private struct Opening: View {
        @State private var isLate = false

        var body: some View {
            Text(isLate ? Copy.Files.opening : "")
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .padding(20)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .task {
                    try? await Task.sleep(for: .milliseconds(400))
                    isLate = true
                }
        }
    }

    /// A picture in its own size, or as large as there is room.
    private struct Picture: View {
        let path: String
        @State private var picture: NSImage?
        @State private var isRead = false

        var body: some View {
            ZStack {
                if let picture {
                    VStack(spacing: 12) {
                        Image(nsImage: picture).resizable().scaledToFit().frame(maxWidth: picture.size.width, maxHeight: picture.size.height)
                        Text(Copy.Files.size(picture.representations.first.map { ($0.pixelsWide, $0.pixelsHigh) } ?? (0, 0))).type(.macNote).foregroundStyle(HG.muted)
                    }
                    .accessibilityElement(children: .combine)
                    .padding(20)
                } else if isRead {
                    Words(text: Copy.Files.noPicture) { Button(Copy.Files.openOutside) { Outside.openInEditor(path) } }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(HG.code)
            .task {
                let path = path
                picture = await Task.detached { NSImage(contentsOfFile: path) }.value
                isRead = true
            }
        }
    }

    private struct Words<Buttons: View>: View {
        let text: String
        var isBad = false
        @ViewBuilder let buttons: Buttons

        var body: some View {
            VStack(alignment: .leading, spacing: 8) {
                Text(text).type(.macRow).foregroundStyle(isBad ? HG.bad : HG.ink).fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 18) { buttons }.buttonStyle(.macQuiet())
            }
            .padding(20)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
    }
}
