import SwiftUI
import UniformTypeIdentifiers

private let bubbleShape = UnevenRoundedRectangle(
    topLeadingRadius: 16, bottomLeadingRadius: 16, bottomTrailingRadius: 4, topTrailingRadius: 16
)

/// Display summary for one structured attachment chip in a sent message bubble.
struct AttachmentChip: Equatable, Hashable, Sendable {
    let label: String
    let source: String
    let text: String
    let sizeBytes: Int
    let sizeText: String

    init(_ attachment: MessageAttachment) {
        let bytes = attachment.text.utf8.count
        sizeBytes = bytes
        sizeText = Self.formatByteSize(bytes)
        let cleanTitle = Self.sanitizedLabel(attachment.title)
        let cleanSource = Self.sanitizedLabel(attachment.source)
        let cleanKind = Self.sanitizedLabel(attachment.kind)
        source = cleanSource
        text = attachment.text
        if attachment.knownKind == .window {
            let app = !cleanTitle.isEmpty ? cleanTitle : Self.appFallback(from: cleanSource)
            label = Copy.Docs.windowChip(app: app, size: sizeText)
        } else {
            let name = !cleanTitle.isEmpty ? cleanTitle : (!cleanSource.isEmpty ? cleanSource : cleanKind)
            label = name.isEmpty ? Copy.Screen.labelText("\(sizeText)") : Copy.Screen.labelText2("\(name)", "\(sizeText)") // words: draft
        }
    }

    var canExpand: Bool { !text.isEmpty }

    static func formatByteSize(_ bytes: Int) -> String {
        let safe = max(0, bytes)
        if safe < 1000 {
            return Copy.Screen.labelB("\(CountWords.number(safe))")
        }
        let kb = Double(safe) / 1000.0
        let number = kb.formatted(
            .number
                .precision(.fractionLength(kb < 99.95 ? 0...1 : 0...0))
                .locale(AppLanguage.locale)
        )
        return Copy.Screen.labelKb("\(number)")
    }

    private static func appFallback(from source: String) -> String {
        if source.hasPrefix("window:") {
            let rest = String(source.dropFirst("window:".count)).trimmingCharacters(in: .whitespacesAndNewlines)
            if !rest.isEmpty { return rest }
        }
        return source.isEmpty ? "App" : source
    }

    private static func sanitizedLabel(_ raw: String) -> String {
        let cleaned = raw.unicodeScalars.filter { scalar in
            switch scalar.properties.generalCategory {
            case .format, .control:
                return false
            default:
                return true
            }
        }
        return String(String.UnicodeScalarView(cleaned)).trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

private struct AttachmentChipView: View {
    let chip: AttachmentChip
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var isOpen = false

    var body: some View {
        VStack(alignment: .trailing, spacing: 6) {
            if chip.canExpand {
                Button { isOpen.toggle() } label: {
                    HStack(spacing: 8) {
                        chipLabel
                        Chevron(direction: isOpen ? .up : .down, width: 7, lineWidth: 1.5)
                            .foregroundStyle(HG.dim)
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                    .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
                }
                .buttonStyle(.row)
                .accessibilityLabel(chip.label)
                .accessibilityHint(isOpen ? Copy.Asked.closes : Copy.Asked.opens)
                #if os(macOS)
                .help(chip.label)
                #endif
            } else {
                chipLabel
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                    .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
                    #if os(macOS)
                    .help(chip.label)
                    #endif
            }

            if isOpen, chip.canExpand {
                ScrollView {
                    VStack(alignment: .leading, spacing: 6) {
                        if !chip.source.isEmpty {
                            Text(verbatim: chip.source)
                                .type(.label)
                                .foregroundStyle(HG.dim)
                                .lineLimit(1)
                                .truncationMode(.middle)
                        }
                        Text(verbatim: chip.text)
                            .type(.monoSmall)
                            .foregroundStyle(HG.ink)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .padding(12)
                }
                .frame(maxHeight: 240)
                .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
            }
        }
    }

    private var chipLabel: some View {
        Text(verbatim: chip.label)
            .type(.label)
            .foregroundStyle(HG.muted)
            .lineLimit(typeSize.isAccessibilitySize ? nil : 1)
            .truncationMode(.middle)
    }
}

/// Something you wrote, at the right.
struct OwnMessage: View {
    let text: String
    var pictures: [String] = []
    var attachments: [MessageAttachment] = []
    var audio: [AudioClip] = []
    /// A quieter line below, for a message that was sent while it worked.
    var note: String?
    var maxWidth: CGFloat = 330

    var body: some View {
        let pasted = PastedDraft(text)
        VStack(alignment: .trailing, spacing: 8) {
            if !pictures.isEmpty { MessagePictures(pictures: pictures, maxWidth: maxWidth) }
            ClipLabels(clips: audio)
            let windows = attachments.filter { $0.knownKind != .file }
            if !windows.isEmpty {
                VStack(alignment: .trailing, spacing: 6) {
                    ForEach(Array(windows.enumerated()), id: \.offset) { _, attachment in
                        AttachmentChipView(chip: AttachmentChip(attachment))
                    }
                }
            }
            // On its way it still stands in the words.
            GivenRow(files: MessageAttachment.files(in: attachments) + pasted.given, alignment: .trailing)
            if let summary = pasted.groupTitle {
                DisclosureGroup(summary) { pastes(pasted.files) }
            } else {
                pastes(pasted.files)
            }
            if !pasted.prompt.isEmpty {
                SaidText(text: pasted.prompt)
                    .textSelection(.enabled)
                    .padding(.horizontal, 15)
                    .padding(.vertical, 11)
                    .background { bubbleShape.fill(HG.accentSoft) }
            }
            if let note {
                Text(note).type(.label).foregroundStyle(HG.dim)
            }
        }
        .frame(maxWidth: maxWidth, alignment: .trailing)
        .frame(maxWidth: .infinity, alignment: .trailing)
        .padding(.leading, 20)
        // Keep interactive attachment chips reachable individually in VoiceOver.
        .accessibilityElement(children: attachments.isEmpty && pictures.isEmpty && pasted.files.isEmpty && pasted.given.isEmpty
                              ? .combine : .contain)
    }

    private func pastes(_ files: [PastedDraft.File]) -> some View {
        ForEach(files) { file in
            DisclosureGroup(file.name) {
                Text(verbatim: file.text).textSelection(.enabled)
            }
        }
    }
}

/// Display details for an `AskedMessage` separator row in the transcript.
struct AskedSeparator: Equatable, Sendable {
    let line: String
    let isAutoFixRound: Bool

    init(_ asked: Asked) {
        line = asked.line
        isAutoFixRound = asked.auto && asked.step == "fix_checks"
            && (asked.round ?? 0) > 0
    }
}

/// What was sent to the agent: your own words as a bubble, or what a button wrote as one line.
struct SentMessage: View {
    let message: ChatMessage
    var note: String?
    var maxWidth: CGFloat = 330

    var body: some View {
        let byHand = message.byHand.filter { !$0.isEmpty }
        if let asked = message.wasAsked {
            let separator = AskedSeparator(asked)
            VStack(alignment: .center, spacing: 6) {
                if !byHand.isEmpty {
                    ByHandLine(paths: byHand, alignment: .center)
                }
                AskedMessage(line: separator.line, text: message.content, isAutoFixRound: separator.isAutoFixRound)
            }
        } else {
            VStack(alignment: .trailing, spacing: 6) {
                if let worker = message.worker { Text(verbatim: worker.chip).type(Sized.note).foregroundStyle(HG.muted) }
                if !message.pins.isEmpty {
                    PinLines(pins: message.pins, alignment: .trailing)
                        .padding(.leading, 20)
                }
                if !byHand.isEmpty {
                    ByHandLine(paths: byHand, alignment: .trailing)
                        .padding(.leading, 20)
                }
                OwnMessage(
                    text: message.content,
                    pictures: message.imageDataURLs,
                    attachments: message.attachments,
                    audio: message.audioClips,
                    note: note,
                    maxWidth: maxWidth
                )
            }
        }
    }
}

/// Stands across the conversation, because nobody typed it, and opens to the whole message.
struct AskedMessage: View {
    let line: String
    let text: String
    var isAutoFixRound = false
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var isOpen = false

    var body: some View {
        let hasText = !text.isEmpty
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                Rule()
                if hasText {
                    Button { isOpen.toggle() } label: {
                        HStack(spacing: 8) {
                            separatorText
                            Chevron(direction: isOpen ? .up : .down, width: 7, lineWidth: 1.5)
                        }
                    }
                    .buttonStyle(.quiet(HG.muted, .label))
                    .layoutPriority(1)
                    .accessibilityHint(isOpen ? Copy.Asked.closes : Copy.Asked.opens)
                } else {
                    separatorText
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .layoutPriority(1)
                }
                Rule()
            }
            if isOpen, hasText {
                SaidText(text: text)
                    .textSelection(.enabled)
                    .padding(14)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(HG.rule, lineWidth: 1) }
            }
        }
        .padding(.vertical, isAutoFixRound ? 4 : 0)
        .frame(maxWidth: .infinity)
    }

    private var separatorText: some View {
        Text(line)
            .multilineTextAlignment(.center)
            .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
            .fixedSize(horizontal: false, vertical: true)
    }
}

/// Your words as you wrote them. Only code between fences or backticks looks like code, for
/// example what a check printed, when an agent is asked to fix it.
struct SaidText: View {
    let text: String

    struct Part: Equatable {
        let text: String
        var isCode = false
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Array(Self.parts(text).enumerated()), id: \.offset) { _, part in
                if part.isCode {
                    Text(verbatim: part.text).type(.mono).foregroundStyle(HG.ink)
                } else {
                    Text.marked(part.text).type(.body).foregroundStyle(HG.ink)
                }
            }
        }
    }

    /// Without the fences and the empty lines around them. A fence that never closes is only text.
    static func parts(_ text: String) -> [Part] {
        guard text.contains("```") else { return [Part(text: text)] }
        var parts: [Part] = []
        var lines: [Substring] = []
        var isCode = false
        func close() {
            while let first = lines.first, first.allSatisfy(\.isWhitespace) { lines.removeFirst() }
            while let last = lines.last, last.allSatisfy(\.isWhitespace) { lines.removeLast() }
            if !lines.isEmpty { parts.append(Part(text: lines.joined(separator: "\n"), isCode: isCode)) }
            lines = []
        }
        for line in text.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline) {
            if line.drop(while: \.isWhitespace).hasPrefix("```") {
                close()
                isCode.toggle()
            } else {
                lines.append(line)
            }
        }
        guard !isCode else { return [Part(text: text)] }
        close()
        return parts
    }
}

/// Above the newest part of a long conversation.
struct EarlierMessages: View {
    let count: Int
    let onShow: () -> Void

    var body: some View {
        HStack(spacing: 12) {
            Rule()
            Button(count > TranscriptWindow.size ? Copy.Screen.labelShowEarlierMore("\(CountWords.number(count))") : Copy.Screen.labelShowEarlier("\(CountWords.number(count))"), action: onShow)
                .buttonStyle(.quiet(HG.muted, .label))
                .fixedSize()
            Rule()
        }
        .frame(maxWidth: .infinity)
    }
}

private struct ClipLabels: View {
    let clips: [AudioClip]

    var body: some View {
        ForEach(clips) { clip in
            Text(Copy.Phrase.clip("\(Copy.Speaking.clip)", "\(VoiceControlState.formattedDuration(clip.durationSeconds))"))
                .type(.label).foregroundStyle(HG.muted)
        }
    }
}

// The queue event can remove the row before the save request answers.
@Observable
final class QueueEdit {
    private(set) var original: String?
    var text: String
    var saving = false
    private var left = false

    init(_ original: String? = nil) {
        self.original = original
        text = original ?? ""
    }

    func cancel() { original = nil }

    func leave(recover: (String) -> Void) {
        left = true
        guard !saving, let original else { return }
        cancel()
        if text != original, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            recover(text)
        }
    }

    func finish(saved: Bool, submitted: String, recover: (String) -> Void) {
        saving = false
        if saved, text == submitted { cancel() }
        if left { leave(recover: recover) }
    }

    static func keeping(_ edit: String, in draft: String) -> String {
        draft.isEmpty || draft == edit ? edit : draft + "\n\n" + edit
    }
}

/// A message that waits its turn. It has a broken outline until it is on its way.
private struct QueueDrag: Codable, Transferable {
    let id: String
    let order: [String]

    static var transferRepresentation: some TransferRepresentation {
        CodableRepresentation(contentType: .json).visibility(.ownProcess)
    }
}

struct QueuePosition: View {
    @ObservedObject var socket: SessionSocket
    let item: QueuedSteer
    let place: String

    var body: some View {
        let label = Text(place).type(.label).foregroundStyle(HG.dim)
        let items = socket.queuedSteers.filter { $0.queueGroup == item.queueGroup }
        if let group = item.queueGroup, items.count > 1, item.mode == .queue,
           let index = items.firstIndex(where: { $0.id == item.id }),
           index > 0 && items[index - 1].mode == .queue || index + 1 < items.count && items[index + 1].mode == .queue {
            let order = items.map(\.id)
            let busy = !socket.cancellingSteerIDs.isDisjoint(with: order)
            Menu {
                if index > 0, items[index - 1].mode == .queue {
                    Button(Copy.Screen.labelMoveUp, systemImage: "arrow.up") {
                        Task { await socket.moveSteer(item.id, to: order[index - 1], group: group, order: order) }
                    }
                }
                if index + 1 < items.count, items[index + 1].mode == .queue {
                    Button(Copy.Screen.labelMoveDown, systemImage: "arrow.down") {
                        Task { await socket.moveSteer(item.id, to: order[index + 1], group: group, order: order) }
                    }
                }
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "arrow.up.arrow.down").accessibilityHidden(true)
                    label
                }
            }
            .fixedSize()
            .accessibilityLabel("\(Copy.List.reorder), \(place)")
            .accessibilityValue(Copy.Screen.labelOf2("\(index + 1)", "\(items.count)"))
            .disabled(busy)
            .draggable(QueueDrag(id: item.id, order: order))
            .dropDestination(for: QueueDrag.self) { drops, _ in
                guard !busy, let drag = drops.first, drag.order == order,
                      drag.id != item.id, order.contains(drag.id) else { return false }
                Task { await socket.moveSteer(drag.id, to: item.id, group: group, order: order) }
                return true
            }
        } else {
            label.fixedSize()
        }
    }
}

struct QueuedMessage: View {
    let text: String
    var pictureCount = 0
    var attachments: [MessageAttachment] = []
    var audio: [AudioClip] = []
    /// "Next in line", or its place further back.
    let place: String
    var position: QueuePosition?
    var isBusy = false
    let canChange: Bool
    let onChange: (String, String?) async -> Bool
    var onRecover: (String) -> Void = { _ in }
    @State private var draft = QueueEdit()
    @FocusState private var isEditing: Bool

    let onRemove: () -> Void

    @ViewBuilder private var placeLine: some View {
        if let position, draft.original == nil { position }
        else { Text(place).type(.label).foregroundStyle(HG.dim).fixedSize() }
    }

    @ViewBuilder
    private var actions: some View {
        Group {
            if let original = draft.original {
                Button(Copy.Screen.labelCancel) { draft.cancel() }
                Button(Copy.Screen.labelSave) {
                    let submitted = draft.text
                    draft.saving = true
                    Task {
                        let saved = await onChange(original, submitted)
                        draft.finish(saved: saved, submitted: submitted, recover: onRecover)
                    }
                }
                .disabled(draft.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !KeyFinder.keys(in: draft.text).isEmpty)
            } else {
                if canChange {
                    Button(Copy.Screen.labelSendNow) { Task { _ = await onChange(text, nil) } }
                        .accessibilityValue(place)
                    IconButton(.edit, Copy.Screen.labelEdit, size: Sized.iconSmall) {
                        draft = QueueEdit(text)
                    }
                    .accessibilityValue(place)
                }
                IconButton(.close, Copy.Screen.labelRemove, size: Sized.iconSmall, action: onRemove)
                    .accessibilityValue(place)
            }
        }
        .fixedSize()
    }

    var body: some View {
        VStack(alignment: .trailing, spacing: 2) {
            VStack(alignment: .leading, spacing: 4) {
                if draft.original != nil {
                    // Edited where it stands, so the old words are not read beside the new ones.
                    TextField(Copy.Screen.labelEdit, text: $draft.text, axis: .vertical)
                        .textFieldStyle(.plain)
                        .type(.body)
                        .foregroundStyle(HG.ink)
                        .focused($isEditing)
                        .disabled(isBusy || draft.saving)
                        .onAppear { isEditing = true }
                        #if os(macOS)
                        .onExitCommand { draft.cancel() }
                        #endif
                } else if !text.isEmpty {
                    Text(text).type(.body).foregroundStyle(HG.ink)
                }
                if pictureCount > 0 {
                    Text(pictureCount == 1 ? Copy.Screen.labelImage : Copy.Screen.labelImages("\(pictureCount)"))
                        .type(.label)
                        .foregroundStyle(HG.muted)
                }
                ClipLabels(clips: audio)
                let files = MessageAttachment.files(in: attachments)
                GivenRow(files: files)
                if attachments.count > files.count {
                    Text(Copy.Docs.queuedWindows(attachments.count - files.count))
                        .type(.label)
                        .foregroundStyle(HG.muted)
                }
            }
            .padding(.horizontal, 15)
            .padding(.vertical, 11)
            .overlay {
                bubbleShape
                    .inset(by: 0.75)
                    .stroke(HG.dim, style: StrokeStyle(lineWidth: 1.5, dash: [4, 3]))
            }
            // Where the line gets narrow, its place stands above what can be done with it.
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 12) {
                    placeLine
                    actions
                }
                VStack(alignment: .trailing, spacing: 0) {
                    placeLine
                    HStack(spacing: 16) { actions }
                }
            }
            .buttonStyle(.quiet(HG.muted, .label))
            .disabled(isBusy || draft.saving)
            if draft.original != nil {
                if !KeyFinder.keys(in: draft.text).isEmpty {
                    Text(Copy.Env.keyInMessage("…", isStopped: true)).type(.label)
                }
            }
        }
        .frame(maxWidth: 290, alignment: .trailing)
        .frame(maxWidth: .infinity, alignment: .trailing)
        .padding(.leading, 40)
        .accessibilityElement(children: .contain)
        .onDisappear { draft.leave(recover: onRecover) }
    }
}


/// Each window shows one notice, even when several requests fail together.
struct DiskSpaceBanner: View {
    let client: APIClient?
    @State private var line: String?

    var body: some View {
        VStack(spacing: 0) {
            if let line {
                Text(line)
                    .font(.callout)
                    .foregroundStyle(HG.bad)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8)
                Rule()
            }
        }
        .task(id: client.map(ObjectIdentifier.init)) {
            line = nil
            guard let client else { return }
            for await notice in await client.diskNotices() {
                guard !Task.isCancelled else { return }
                line = notice
            }
        }
    }
}

/// Keep files in the draft itself so recall, offline storage, secret checks and older helpers
/// see all the text. A unique closing delimiter allows pasted Markdown to contain fences.
struct PastedDraft {
    struct File: Identifiable {
        var id = UUID()
        var text: String
        var offset: Int?
        var name: String { "Paste-\(id.uuidString.prefix(6)).txt" }
        var block: String {
            let position = offset.map { ":\($0)" } ?? ""
            return "~~~Paste-\(id).txt\(position)\n\(text)\n~~~End-\(id)"
        }
    }
    var prompt: String
    var files: [File] = []
    var groupTitle: String? { files.count > 1 ? CountWords.files(files.count) : nil }
    /// Documents, which go with the message and are no part of its words.
    var given: [GivenFile] = []

    init(_ content: String) {
        prompt = content
        while let file = GivenFile.take(from: &prompt) { given.append(file) }
        while prompt.utf8.count >= 43 {
            let end = prompt.suffix(43)
            guard end.hasPrefix("~~~End-"), let id = UUID(uuidString: String(end.suffix(36))),
                  let start = prompt.range(of: "~~~Paste-\(id).txt", options: .backwards),
                  prompt[..<start.lowerBound].isEmpty || prompt[..<start.lowerBound].hasSuffix("\n\n"),
                  start.upperBound < end.startIndex, prompt[..<end.startIndex].hasSuffix("\n"),
                  let line = prompt[start.upperBound..<end.startIndex].firstIndex(of: "\n"),
                  prompt.index(after: line) < end.startIndex,
                  !files.contains(where: { $0.id == id }) else { break }
            let position = prompt[start.upperBound..<line]
            var offset: Int?
            if !position.isEmpty {
                guard position.first == ":", let value = Int(position.dropFirst()), value >= 0 else { break }
                offset = value
            }
            let text = String(prompt[prompt.index(after: line)..<end.startIndex].dropLast())
            files.insert(File(id: id, text: text, offset: offset), at: 0)
            prompt = String(prompt[..<start.lowerBound].dropLast(2))
        }
    }

    var message: String {
        ((prompt.isEmpty ? [] : [prompt]) + files.map(\.block) + given.map(\.block)).joined(separator: "\n\n")
    }

    mutating func change(_ next: String) {
        guard next.utf8.count >= 200 else { prompt = next; return }
        let front = prompt.commonPrefix(with: next, options: .literal)
        let tail = zip(prompt.dropFirst(front.count).reversed(), next.dropFirst(front.count).reversed())
            .prefix { $0 == $1 }.count
        let added = next.dropFirst(front.count).dropLast(tail)
        guard added.utf8.count > 20 * 1024 || added.lazy.filter(\.isNewline).prefix(200).count == 200 else {
            prompt = next
            return
        }
        // A single paste can go back exactly where it came from.
        files.append(File(text: String(added), offset: files.isEmpty ? front.count : nil))
        prompt = front + next.suffix(tail)
    }

    mutating func inline(_ id: UUID) {
        guard let index = files.firstIndex(where: { $0.id == id }) else { return }
        let file = files.remove(at: index)
        if files.isEmpty, let offset = file.offset {
            prompt.insert(contentsOf: file.text, at: prompt.index(prompt.startIndex, offsetBy: min(offset, prompt.count)))
        } else {
            prompt += (prompt.isEmpty ? "" : "\n") + file.text
        }
    }

    static func useInPlace(bytes: Int?) -> Bool {
        guard let bytes else { return true }
        return bytes >= AudioPayload.maxFrameBytes
    }

    static func field(_ draft: Binding<String>) -> Binding<String> {
        Binding(get: { PastedDraft(draft.wrappedValue).prompt }, set: { next in
            var value = PastedDraft(draft.wrappedValue)
            value.change(next)
            draft.wrappedValue = value.message
        })
    }
}

struct PasteFiles: View {
    @Binding var draft: String
    @State private var editing: PastedDraft.File?

    private func update(_ body: (inout PastedDraft) -> Void) {
        var value = PastedDraft(draft)
        body(&value)
        draft = value.message
    }

    var body: some View {
        let parts = PastedDraft(draft)
        if !parts.given.isEmpty {
            GivenRow(files: parts.given) { file in
                update { $0.given.removeAll { $0.id == file.id } }
                GivenFiles.shared.remove(file)
            }
            .padding(.bottom, 12)
        }
        ForEach(parts.files) { file in
            HStack {
                Button { editing = file } label: {
                    IconLabel(icon: .file, title: file.name, size: Sized.iconSmall)
                }
                Button(Copy.Env.asText) { update { $0.inline(file.id) } }
                IconButton(.close, Copy.Env.remove, size: Sized.iconSmall) { update { $0.files.removeAll { $0.id == file.id } } }
            }
            .buttonStyle(.plain).font(.callout).padding(.bottom, 6)
        }
        .sheet(item: $editing) { file in
            VStack {
                HStack {
                    Text(file.name)
                    Spacer()
                    Button(Copy.List.done) { editing = nil }
                }
                TextEditor(text: Binding(get: {
                    PastedDraft(draft).files.first { $0.id == file.id }?.text ?? ""
                }, set: { next in
                    update { value in
                        if let index = value.files.firstIndex(where: { $0.id == file.id }) {
                            value.files[index].text = next
                        }
                    }
                })).font(.system(.body, design: .monospaced))
            }.padding().frame(minWidth: 300, minHeight: 320)
        }
    }
}

struct SideQuestion: Identifiable {
    let id = UUID()
    var text = ""

    static func keyName(in question: String) -> String? {
        KeyFinder.keys(in: question).first?.name
    }

    static func command(_ draft: String) -> Self? {
        let words = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard words.prefix(while: { !$0.isWhitespace }).lowercased() == "/side" else { return nil }
        return Self(text: String(words.dropFirst(5)).trimmingCharacters(in: .whitespacesAndNewlines))
    }
}

struct SideQuestionSheet: View {
    let client: APIClient
    let sessionID: String
    @State var question: String
    @Environment(\.dismiss) private var dismiss
    @State private var request: String?
    @State private var answer = ""
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text(Copy.Screen.sideQuestion).font(.headline)
                Spacer()
                IconButton(.close, Copy.Screen.labelClose) { dismiss() }
            }
            Text(Copy.Screen.sideHint).foregroundStyle(HG.muted)
            HStack(alignment: .bottom, spacing: 8) {
                TextField(Copy.Screen.sideQuestion, text: $question, axis: .vertical)
                    .lineLimit(1...6).textFieldStyle(.roundedBorder).disabled(request != nil)
                if request != nil {
                    ProgressView().controlSize(.small).frame(width: Sized.round, height: Sized.round)
                } else {
                    SendButton {
                        answer = ""
                        error = nil
                        if let name = SideQuestion.keyName(in: question) {
                            error = Copy.Env.keyInMessage(name, isStopped: true)
                            return
                        }
                        request = question
                    }
                    .disabled(question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            if let error { Text(error).foregroundStyle(HG.muted) }
            ScrollView {
                Text(verbatim: answer).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .padding(20).frame(minWidth: 300, idealWidth: 480, minHeight: 320, idealHeight: 460)
        .task(id: request) {
            guard let request else { return }
            defer { self.request = nil }
            do { answer = try await client.askSide(sessionID: sessionID, question: request) }
            catch { self.error = error.localizedDescription }
        }
    }
}
