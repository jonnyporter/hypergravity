import SwiftUI

/// What a conversation without a project has made: the files in the folder of its own. The newest stand first, and what
/// somebody wants to have before what only helped to make it, such as a script.
struct MadeFiles: Equatable, Sendable {
    enum Kind: Equatable, CaseIterable, Sendable {
        case document, table, slides, pdf, picture, page, audio, video, archive, folder, other

        /// The sign in front of its name.
        var icon: Icon {
            switch self {
            case .document, .pdf: .document
            case .table: .table
            case .slides: .slides
            case .picture: .picture
            case .page: .browser
            case .audio: .speak
            case .video: .play
            case .archive: .archive
            case .folder: .folder
            case .other: .file
            }
        }
    }

    static let most = 4
    /// Folders that programs make for themselves.
    private static let aids: Set<String> = ["node_modules", "__pycache__", "venv", "env"]

    let shown: [FolderFile]
    /// So many more lie there.
    let others: Int

    /// `begun` counts once the folder has become a project, where other conversations make files too.
    init(_ entries: [FolderFile] = [], since begun: Date? = nil) {
        let made = entries
            .filter { !$0.isIgnored && $0.isGiven != true && !$0.name.hasPrefix(".") && !Self.aids.contains($0.name) }
            .filter { file in
                guard let begun, let changed = file.changedAt else { return true }
                return changed >= begun.timeIntervalSince1970.rounded(.down)
            }
            .sorted { ($0.changedAt ?? 0, $1.name) > ($1.changedAt ?? 0, $0.name) }
        let wanted = made.filter { Self.kind(of: $0) != .other }
        shown = Array((wanted.isEmpty ? made : wanted).prefix(Self.most))
        others = made.count - shown.count
    }

    /// Whether this conversation has a folder that was made for it. It is still the same one after it became a project.
    static func has(_ session: SessionSummary) -> Bool {
        session.placeID == nil && !ConversationDisplay.isQuestionFolder(session.workspacePath)
            && (session.withoutProject || WithoutProject.wasMadeForOne(session.workspacePath))
    }

    static func kind(of file: FolderFile) -> Kind {
        if file.isFolder { return .folder }
        switch (file.name as NSString).pathExtension.lowercased() {
        case "doc", "docx", "odt", "pages", "rtf", "txt", "md", "markdown", "epub": return .document
        case "xls", "xlsx", "ods", "numbers", "csv", "tsv": return .table
        case "ppt", "pptx", "odp", "key": return .slides
        case "pdf": return .pdf
        case "png", "jpg", "jpeg", "gif", "webp", "heic", "tif", "tiff", "bmp", "svg": return .picture
        case "html", "htm": return .page
        case "mp3", "m4a", "wav", "aac", "flac", "aiff", "ogg": return .audio
        case "mp4", "mov", "m4v", "webm", "mkv": return .video
        case "zip", "tar", "gz", "tgz", "7z", "dmg": return .archive
        default: return .other
        }
    }

    /// "Table, 24 KB"
    static func note(_ file: FolderFile) -> String {
        let word = switch kind(of: file) {
        case .document: Copy.Made.document
        case .table: Copy.Made.table
        case .slides: Copy.Made.slides
        case .pdf: Copy.Made.pdf
        case .picture: Copy.Made.picture
        case .page: Copy.Made.page
        case .audio: Copy.Made.audio
        case .video: Copy.Made.video
        case .archive: Copy.Made.archive
        case .folder: Copy.Made.folder
        case .other: Copy.Made.file
        }
        guard !file.isFolder, let size = file.size else { return word }
        return Copy.Made.about(word, AppLanguage.bytes(size, style: .file))
    }
}

/// Looks into the folder once a run is over.
struct LooksForMadeFiles: ViewModifier {
    let session: SessionSummary
    let service: (any FilesService)?
    /// With each there may be more.
    let messages: Int
    let isWorking: Bool
    @Binding var made: MadeFiles

    func body(content: Content) -> some View {
        content.task(id: "\(session.workspacePath)|\(messages)|\(isWorking)") {
            guard !isWorking, MadeFiles.has(session), let service else { return }
            // An empty one is not even there.
            let entries = try? await service.folder(FileKey(place: .session(session.id), path: ""))
            guard !Task.isCancelled else { return }
            made = MadeFiles(entries ?? [], since: session.withoutProject ? nil : TimestampFormatter.parse(session.createdAt))
        }
    }
}

/// The end of a conversation that has made something. Every file can be looked at with one click or tap.
struct MadeFilesList<Head: View, Action: View, Hold: ViewModifier>: View {
    let made: MadeFiles
    /// What the pointer finds on a file besides the click: a menu, and that it can be dragged away.
    let hold: (FolderFile) -> Hold
    let look: (FolderFile) -> Void
    let showAll: () -> Void
    /// What can be done with all of them, and with one.
    @ViewBuilder let head: Head
    @ViewBuilder let action: (FolderFile) -> Action

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 12) {
                Text(Copy.Files.title).type(Sized.note).foregroundStyle(HG.muted).accessibilityAddTraits(.isHeader)
                Spacer(minLength: 0)
                head
            }
            .frame(minHeight: 32)
            ForEach(made.shown) { file in
                HStack(spacing: 12) {
                    Button { look(file) } label: {
                        HStack(spacing: 12) {
                            IconView(MadeFiles.kind(of: file).icon, size: Sized.icon, color: HG.muted)
                            VStack(alignment: .leading, spacing: 1) {
                                Text(verbatim: file.name).type(Sized.strong).foregroundStyle(HG.ink).lineLimit(1).truncationMode(.middle)
                                Text(verbatim: MadeFiles.note(file)).type(Sized.note).foregroundStyle(HG.muted)
                            }
                        }
                        .frame(maxWidth: .infinity, minHeight: Sized.rowHeight, alignment: .leading)
                        .padding(.vertical, 8)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.row)
                    .accessibilityElement(children: .combine)
                    action(file)
                }
                .modifier(hold(file))
                .overlay(alignment: .top) { Rule() }
            }
            if made.others > 0 {
                Button(Copy.Made.others(made.others), action: showAll)
                    .plainButton()
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
