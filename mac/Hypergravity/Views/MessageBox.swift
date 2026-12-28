import Combine
import SwiftUI
import UniformTypeIdentifiers

/// The box at the bottom of a conversation and on the first screen: text, pictures, a line of
/// quiet choices and what can be done.
struct MessageBox<Choices: View, Actions: View>: View {
    let prompt: String
    @Binding var text: String
    @Binding var pictures: [String]
    /// File names are written relative to it.
    var folder: String?
    /// The project, when `folder` is a copy of it.
    var copyOf: String? = nil
    /// Only some models can look at pictures.
    var seesPictures = true
    var recall: ((Bool, Bool) -> Bool)? = nil
    var suggestion: String? = nil
    var dismissSuggestion: (() -> Void)? = nil
    var focusRequest = 0
    /// Nil until the caller connects structured message attachments (d6-4b / d6-2c).
    var attachments: Binding<[MessageAttachment]>? = nil
    /// Optional injected controller; defaults to an owned instance when `attachments` is set.
    var windowCapture: WindowCapture? = nil
    var pins: Binding<[PreviewPin]>? = nil
    /// Optional voice controls for on-device dictation and guarded audio clip recording.
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.isInFront) private var isInFront
    @Environment(WindowModel.self) private var window
    @Environment(AppModel.self) private var app: AppModel?
    @State private var hostID: ObjectIdentifier?
    @State private var sheetPresented = false
    var voice: VoiceControlsModel? = nil
    var voiceSource: DictationSource? = nil
    var acceptsAudio = false
    var isImportedPhoneSession = false
    var showAudioModePicker = true
    /// What was let go beside it, somewhere on the page.
    var dropped: DroppedThings? = nil
    /// Something is held over the page.
    var isHeld = false
    /// Where a folder says where to work. In a conversation it is a name in the text.
    var onFolder: ((URL) -> Void)? = nil
    /// Where documents go before their message. An older helper takes none, and gets their names.
    var documents: (any GivenService)? = nil
    /// What a model on this Mac gets ready for while the words are typed.
    var textOnly = false
    var coming: ComingMessage? = nil
    let onSend: () -> Void
    @ViewBuilder let choices: Choices
    @ViewBuilder let actions: Actions

    @State private var height: CGFloat = 20
    @State private var isTarget = false
    @State private var problem: String?
    @State private var ownedCapture = WindowCapture()
    @State private var draftGeneration = 0
    @State private var chipIDs = AttachmentChipIDs()

    static var mostPictures: Int { ImageEncodingHelper.mostPictures }

    private var activeCapture: WindowCapture { windowCapture ?? ownedCapture }

    private var showsVoice: Bool {
        hostID != nil && isInFront && scenePhase == .active && !window.isSearching && window.finding == nil
            && !window.isImporting && window.ask == nil && !sheetPresented
    }

    private var dictionaryTaskID: String {
        guard let voice, let voiceSource else { return "" }
        return "\(ObjectIdentifier(voice))|\(voiceSource.fallbackKey)"
    }

    @State private var isTyping = false

    var body: some View {
        // Documents stand above the words, and the hint is only about these.
        let hasNoWords = text.isEmpty || PastedDraft(text).prompt.isEmpty
        VStack(alignment: .leading, spacing: 0) {
            if let pins, !pins.wrappedValue.isEmpty {
                PinLines(pins: pins.wrappedValue, showsRules: true) { pin in
                    pins.wrappedValue.removeAll { $0.id == pin.id }
                }
                .padding(.bottom, 8)
            }
            if !pictures.isEmpty { pictureRow.padding(.bottom, 12) }
            if let attachments, !attachments.wrappedValue.isEmpty {
                attachmentRow(attachments).padding(.bottom, 12)
            }
            if let voice, voice.state.attachedClip != nil {
                AudioClipRow(voice: voice, acceptsAudio: acceptsAudio).padding(.bottom, 12)
            }
            PasteFiles(draft: $text)
            MessageField(
                text: PastedDraft.field($text),
                height: $height,
                label: prompt,
                hintKey: { tab in
                    guard let suggestion, text.isEmpty else { return false }
                    dismissSuggestion?()
                    if tab { text = suggestion }
                    return tab
                },
                recall: recall,
                focusRequest: focusRequest,
                onFocus: { isTyping = $0 },
                onSend: {
                    guard !isImportedPhoneSession else { return }
                    draftGeneration &+= 1
                    activeCapture.cancel()
                    onSend()
                },
                onPictures: { add($0) },
                onFiles: { add(files: $0) }
            )
            .frame(height: height)
            .overlay(alignment: .topLeading) {
                if hasNoWords {
                    HStack(spacing: 8) {
                        Text(suggestion ?? prompt).lineLimit(1)
                            .type(.macBody)
                        if suggestion != nil, isTyping {
                            Text(Copy.Screen.tabKey)
                                .type(.macNote)
                                .padding(.horizontal, 5)
                                .overlay { RoundedRectangle(cornerRadius: 4).strokeBorder(HG.dim.opacity(0.6)) }
                                .fixedSize()
                        }
                    }
                    .foregroundStyle(HG.dim)
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
                }
            }
            if attachments != nil, activeCapture.isArmed {
                HStack(spacing: 12) {
                    Text(Copy.Docs.captureHint)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                    Spacer(minLength: 0)
                    IconButton(.close, Copy.Docs.cancel, size: Sized.iconSmall) { activeCapture.cancel() }
                }
                .padding(.top, 8)
            }
            if let voice {
                VoiceStatusRow(voice: voice, currentDraft: $text, acceptsAudio: acceptsAudio)
                    .padding(.top, 8)
            }
            if let note {
                Text(note).type(.macNote).foregroundStyle(HG.muted).padding(.top, 8)
            }
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 18) {
                    choices
                    Spacer(minLength: 0)
                    footerActions
                }
                VStack(alignment: .leading, spacing: 10) {
                    // Who works, how and where stay on one line of their own.
                    HStack(spacing: 14) {
                        choices
                        Spacer(minLength: 0)
                    }
                    HStack(spacing: 10) {
                        Spacer(minLength: 0)
                        footerActions
                    }
                }
            }
            .padding(.top, 12)
        }
        .padding(.horizontal, 16)
        .padding(.top, 14)
        .padding(.bottom, 10)
        .raisedCard(held: isTarget || isHeld)
        .overlay {
            if isTarget || isHeld { RoundedRectangle(cornerRadius: Space.cardRadius).strokeBorder(HG.accent, lineWidth: 1.5) }
        }
        .onDrop(of: [.fileURL, .image], isTargeted: $isTarget) { drop($0) }
        .onChange(of: dropped) { _, things in
            guard let things else { return }
            add(files: things.files)
            add(things.pictures)
        }
        .onChange(of: pictures) { old, new in
            if !old.isEmpty, new.isEmpty {
                draftGeneration &+= 1
                activeCapture.cancel()
            }
            problem = nil
            activeCapture.clearProblem()
        }
        .onChange(of: text) { old, new in
            if !old.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, new.isEmpty {
                draftGeneration &+= 1
                activeCapture.cancel()
            }
            voice?.syncDraftChange(new)
        }
        .onChange(of: attachments?.wrappedValue.count ?? 0) { old, new in
            if old > 0, new == 0 {
                draftGeneration &+= 1
                activeCapture.cancel()
            }
            chipIDs.sync(count: new)
        }
        .background(WindowReader { host in
            hostID = host.map(ObjectIdentifier.init)
            sheetPresented = host?.attachedSheet != nil
        })
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.willBeginSheetNotification)) { note in
            if let host = note.object as? NSWindow, ObjectIdentifier(host) == hostID { sheetPresented = true }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didEndSheetNotification)) { note in
            if let host = note.object as? NSWindow, ObjectIdentifier(host) == hostID { sheetPresented = false }
        }
        .onChange(of: showsVoice, initial: true) { _, visible in
            window.setVoiceVisible(voice, visible)
        }
        .onChange(of: voiceSource?.identityKey) { _, _ in voice?.cancelAll() }
        .onChange(of: acceptsAudio) { _, new in
            voice?.syncCapabilities(acceptsAudio: new, isImportedPhoneSession: isImportedPhoneSession)
        }
        .onChange(of: isImportedPhoneSession) { _, new in
            voice?.syncCapabilities(acceptsAudio: acceptsAudio, isImportedPhoneSession: new)
        }
        .getsModelReady(for: coming, text: text, client: isInFront ? app?.client : nil)
        .task(id: dictionaryTaskID) {
            guard let voice, let voiceSource else { return }
            await voice.loadDictionary(for: voiceSource)
        }
        .onAppear {
            chipIDs.sync(count: attachments?.wrappedValue.count ?? 0)
            bindCaptureCallback()
            voice?.syncCapabilities(acceptsAudio: acceptsAudio, isImportedPhoneSession: isImportedPhoneSession)
        }
        .onChange(of: ObjectIdentifier(activeCapture)) { _, _ in bindCaptureCallback() }
        .onDisappear {
            activeCapture.disarm()
            window.setVoiceVisible(voice, false)
        }
        .sheet(
            isPresented: Binding(
                get: { attachments != nil && activeCapture.showsPermissionSheet },
                set: { if !$0 { activeCapture.dismissPermissionSheet() } }
            )
        ) {
            WindowCaptureSheet(
                onAllow: { activeCapture.allowPermissions() },
                onCancel: { activeCapture.dismissPermissionSheet() }
            )
        }
    }

    private var footerActions: some View {
        HStack(spacing: 4) {
            IconButton(.attach, textOnly ? Copy.Cloud.textOnly : Copy.Box.attach) {
                if textOnly { problem = Copy.Cloud.textOnly } else { chooseFiles() }
            }
            if let attachments { captureButton(attachments) }
            if let voice {
                VoiceMicControl(
                    voice: voice,
                    source: voiceSource,
                    currentDraft: $text,
                    acceptsAudio: acceptsAudio,
                    isImportedPhoneSession: isImportedPhoneSession,
                    showModeMenu: showAudioModePicker,
                    isInFront: showsVoice
                )
                .disabled(isImportedPhoneSession || (voice.state.mode == .recordAudio && voice.state.attachedClip != nil))
            }
            HStack(spacing: 10) { actions }.padding(.leading, 6)
        }
        .fixedSize()
    }

    /// The same as dropping them here.
    private func chooseFiles() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = true
        panel.prompt = Copy.Screen.labelChoose
        if let folder { panel.directoryURL = URL(fileURLWithPath: folder) }
        guard panel.runModal() == .OK else { return }
        take(panel.urls)
    }

    private var note: String? {
        if let problem { return problem }
        if attachments != nil, let captureProblem = activeCapture.problem { return captureProblem }
        if isImportedPhoneSession { return Copy.Speaking.importedPhoneNote }
        return !pictures.isEmpty && !seesPictures ? Copy.Screen.labelThisModelDoesnTSupportImagesChoose : nil
    }

    private func captureButton(_ attachments: Binding<[MessageAttachment]>) -> some View {
        IconButton(activeCapture.isArmed ? .close : .capture, activeCapture.isArmed ? Copy.Docs.cancel : Copy.Docs.captureWindow,
                   isActive: activeCapture.isArmed) {
            if activeCapture.isArmed {
                activeCapture.cancel()
            } else {
                problem = nil
                activeCapture.trigger(
                    pictureCount: pictures.count,
                    attachmentCount: attachments.wrappedValue.count
                )
            }
        }
    }

    private func attachmentRow(_ attachments: Binding<[MessageAttachment]>) -> some View {
        let items = chipIDs.items(for: attachments.wrappedValue)
        return VStack(alignment: .leading, spacing: 6) {
            ForEach(items, id: \.id) { item in
                WindowCaptureChip(attachment: item.attachment, index: item.index) {
                    guard let currentIndex = chipIDs.index(of: item.id),
                          attachments.wrappedValue.indices.contains(currentIndex) else {
                        return
                    }
                    chipIDs.remove(at: currentIndex)
                    attachments.wrappedValue.remove(at: currentIndex)
                }
            }
        }
    }

    private func bindCaptureCallback() {
        guard let attachments else {
            activeCapture.onCaptured = nil
            return
        }
        activeCapture.onCaptured = { result in
            attachCaptured(result, to: attachments)
        }
    }

    private func attachCaptured(_ result: WindowCaptureResult, to attachments: Binding<[MessageAttachment]>) {
        if let limitProblem = WindowCapturePolicy.canAttach(
            pictureCount: pictures.count,
            attachmentCount: attachments.wrappedValue.count,
            mostPictures: Self.mostPictures
        ) {
            problem = limitProblem
            return
        }
        let startGeneration = draftGeneration
        let startedText = text
        let startedPictures = pictures
        let startedAttachments = attachments.wrappedValue
        Task {
            guard let encoded = await ImageEncodingHelper.encodeJPEGDataURLOffMain(from: result.imageData) else {
                guard startGeneration == draftGeneration else { return }
                problem = Copy.Screen.labelCouldnTReadThisImage
                return
            }
            guard WindowCapturePolicy.shouldApplyCapture(
                startGeneration: startGeneration,
                currentGeneration: draftGeneration,
                startedText: startedText,
                currentText: text,
                startedPictures: startedPictures,
                currentPictures: pictures,
                startedAttachments: startedAttachments,
                currentAttachments: attachments.wrappedValue
            ) else {
                return
            }
            guard attachments.wrappedValue.count < MessageAttachment.maxCount else {
                problem = Copy.Docs.captureLimitReached
                return
            }
            if !pictures.contains(encoded) {
                guard pictures.count < Self.mostPictures else {
                    problem = Copy.Screen.labelAMessageCanIncludeAtMostImages("\(Self.mostPictures)")
                    return
                }
                pictures.append(encoded)
            }
            chipIDs.sync(count: attachments.wrappedValue.count)
            chipIDs.append()
            attachments.wrappedValue.append(result.attachment)
        }
    }

    private var pictureRow: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 10) {
                ForEach(Array(pictures.enumerated()), id: \.element) { index, picture in
                    OpenPicture(all: pictures.map(PictureSource.dataURL), index: index) { AttachedPicture(dataURL: picture, width: 76, height: 58) }
                        .overlay(alignment: .topTrailing) {
                            Button { pictures.remove(at: index) } label: {
                                RemoveMark()
                            }
                            .buttonStyle(.row)
                            .offset(x: 6, y: -6)
                            .accessibilityLabel(Copy.Screen.labelRemoveImage2("\(index + 1)"))
                        }
                }
            }
            .padding(.top, 6)
            .padding(.trailing, 8)
        }
        .scrollIndicators(.hidden)
    }

    // MARK: - Pictures and files

    private func add(_ data: [Data]) {
        guard !textOnly else { problem = Copy.Cloud.textOnly; return }
        Task {
            for picture in data {
                guard pictures.count < Self.mostPictures else {
                    problem = Copy.Screen.labelAMessageCanIncludeAtMostImages("\(Self.mostPictures)")
                    return
                }
                guard let encoded = await ImageEncodingHelper.encodeJPEGDataURLOffMain(from: picture) else {
                    problem = Copy.Screen.labelCouldnTReadThisImage
                    continue
                }
                if !pictures.contains(encoded) { pictures.append(encoded) }
            }
        }
    }

    /// Dropped here or chosen. Where a session begins, one folder is where to work.
    private func take(_ files: [URL]) {
        if let onFolder, files.count == 1, DroppedFiles.isFolder(files[0]) { onFolder(files[0]) } else { add(files: files) }
    }

    /// Pictures and documents are attached. Of a folder, and of what lies where the agent works, the name goes into the text.
    private func add(files: [URL]) {
        guard !textOnly else { problem = Copy.Cloud.textOnly; return }
        var names: [String] = [], given: [GivenFile] = []
        let room = GivenFile.most - PastedDraft(text).given.count
        problem = nil
        for file in files.map({ DroppedFiles.same($0, in: folder, copyOf: copyOf) }) {
            switch DroppedFiles.way(of: file, in: folder, takesFiles: documents != nil) {
            case .picture:
                if let data = try? Data(contentsOf: file) { add([data]) }
            case .document:
                if given.count < room { given.append(GivenFiles.shared.keep(file)) } else { problem = Copy.Given.most(GivenFile.most) }
            case .name:
                names.append(DroppedFiles.name(file.path, in: folder))
            case .inPlace:
                names.append(Copy.Docs.inPlace + " " + DroppedFiles.name(file.path, in: folder))
            }
        }
        if !given.isEmpty {
            text = PastedDraft.add(given, to: text)
            GivenFiles.shared.begin(given, through: documents)
        }
        guard !names.isEmpty else { return }
        var draft = PastedDraft(text)
        let space = draft.prompt.isEmpty || draft.prompt.last?.isWhitespace == true ? "" : " "
        draft.prompt += space + names.joined(separator: " ") + " "
        text = draft.message
    }

    private func drop(_ providers: [NSItemProvider]) -> Bool {
        DroppedFiles.read(providers) { files, pictures in
            take(files)
            add(pictures)
        }
        return !providers.isEmpty
    }
}

/// Let go once. The same files a second time are something new.
struct DroppedThings: Equatable {
    private let id = UUID()
    let files: [URL]
    let pictures: [Data]

    init(files: [URL], pictures: [Data]) { (self.files, self.pictures) = (files, pictures) }
}

enum DroppedFiles {
    /// Relative to the session's folder where it lies inside, in quotes where it has spaces.
    static func name(_ path: String, in folder: String?) -> String {
        var name = path
        if let folder {
            let root = folder.hasSuffix("/") ? folder : folder + "/"
            if path == folder { name = "." } else if path.hasPrefix(root) { name = String(path.dropFirst(root.count)) }
        }
        return name.contains(where: \.isWhitespace) ? "\"\(name)\"" : name
    }

    /// Some documents are folders too, but nobody sees them as one.
    static func isFolder(_ url: URL) -> Bool {
        let about = try? url.resourceValues(forKeys: [.isDirectoryKey, .isPackageKey])
        return about?.isDirectory == true && about?.isPackage != true
    }

    /// Whoever picks a file in the project means the same one in the copy where the agent works, as long as both say the same.
    static func same(_ url: URL, in folder: String?, copyOf: String?) -> URL {
        guard let folder, let copyOf, url.path.hasPrefix(copyOf + "/") else { return url }
        let there = URL(fileURLWithPath: folder + url.path.dropFirst(copyOf.count)), files = FileManager.default
        let isSame = isFolder(url) ? isFolder(there) : files.contentsEqual(atPath: url.path, andPath: there.path)
        return isSame ? there : url
    }

    /// What a file becomes in a message.
    enum Way: Equatable { case picture, document, name, inPlace }

    static func way(of url: URL, in folder: String?, takesFiles: Bool) -> Way {
        let isLarge = PastedDraft.useInPlace(bytes: try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize)
        if !isLarge, GivenFile.isPicture(url) { return .picture }
        let lies = folder.map { url.path.hasPrefix($0.hasSuffix("/") ? $0 : $0 + "/") } == true
        if takesFiles, !lies, !isFolder(url) { return .document }
        return isLarge ? .inPlace : .name
    }

    /// Files as they lie on the disk, and pictures that come from an app without a file.
    static func read(_ providers: [NSItemProvider], then: @escaping @MainActor ([URL], [Data]) -> Void) {
        Task {
            var files: [URL] = []
            var pictures: [Data] = []
            for provider in providers {
                if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                    if let url = await url(provider) { files.append(url) }
                } else if let data = await picture(provider) {
                    pictures.append(data)
                }
            }
            await then(files, pictures)
        }
    }

    private static func url(_ provider: NSItemProvider) async -> URL? {
        await withCheckedContinuation { continuation in
            _ = provider.loadObject(ofClass: URL.self) { url, _ in
                continuation.resume(returning: url?.isFileURL == true ? url?.standardizedFileURL : nil)
            }
        }
    }

    private static func picture(_ provider: NSItemProvider) async -> Data? {
        await withCheckedContinuation { continuation in
            _ = provider.loadDataRepresentation(for: .image) { data, _ in continuation.resume(returning: data) }
        }
    }
}
