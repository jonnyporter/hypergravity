import SwiftUI

/// The files of a session: the list, or one of them to read and to type in.
struct FilesPage: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let session: SessionSummary

    var body: some View {
        if let files = app.files {
            if let path = window.file {
                FilePage(work: files.work(FileKey(place: .session(session.id), path: path)), files: files, folder: session.workspacePath) {
                    window.file = nil
                }
                .id(path)
            } else {
                FileList(files: files, place: .session(session.id), folder: session.workspacePath)
            }
        }
    }
}

/// One file. One can type in it right away, and it saves by itself.
struct FilePage: View {
    @Environment(WindowModel.self) private var window: WindowModel?

    let work: FileWork
    let files: OpenFiles
    /// The folder of the place on this Mac.
    let folder: String
    /// Leads to the list. A window of its own has none.
    var onBack: (() -> Void)?

    var body: some View {
        VStack(spacing: 0) {
            FileHead(work: work, folder: folder, onBack: onBack)
            FileNotices(work: work, onClose: onBack)
            FileText.Page(work: work, folder: folder, palette: ColorStore.shared.palette)
        }
        .onAppear {
            files.show(work)
            if let target = window?.target {
                work.target = target
                window?.target = nil
            }
        }
        .onDisappear { files.hide(work) }
        .onChange(of: window?.target) { _, target in
            guard let target else { return }
            work.target = target
            window?.target = nil
        }
        .onChange(of: work.key.path) { _, path in if window?.file != nil { window?.file = path } }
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
            MoreMenu { FileActions(path: (folder as NSString).appendingPathComponent(work.key.path)) }
        }
        .padding(.leading, onBack == nil ? 20 : 10)
        .padding(.trailing, 12)
        .frame(height: 54)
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
    @ViewBuilder let content: Content

    var body: some View {
        Menu { content } label: {
            Image(nsImage: Self.dots).renderingMode(.template)
        }
        .menuStyle(.button)
        .buttonStyle(.macQuiet())
        .menuIndicator(.hidden)
        .fixedSize()
        .accessibilityLabel(Copy.Files.more)
        .help(Copy.Files.more)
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
        let folder: String
        /// Given from outside, so that other colours are seen at once.
        let palette: Palette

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
