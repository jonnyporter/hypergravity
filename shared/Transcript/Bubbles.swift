import SwiftUI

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
        VStack(alignment: .trailing, spacing: 8) {
            if !pictures.isEmpty {
                HStack(spacing: 8) {
                    ForEach(Array(pictures.enumerated()), id: \.offset) { _, picture in
                        AttachedPicture(dataURL: picture, width: 92, height: 72)
                    }
                }
            }
            ClipLabels(clips: audio)
            if !attachments.isEmpty {
                VStack(alignment: .trailing, spacing: 6) {
                    ForEach(Array(attachments.enumerated()), id: \.offset) { _, attachment in
                        AttachmentChipView(chip: AttachmentChip(attachment))
                    }
                }
            }
            if !text.isEmpty {
                SaidText(text: text)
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
        .accessibilityElement(children: attachments.isEmpty ? .combine : .contain)
    }
}

/// Display details for an `AskedMessage` separator row in the transcript.
struct AskedSeparator: Equatable, Sendable {
    let line: String
    let isAutoFixRound: Bool

    init(_ asked: Asked) {
        line = asked.line
        isAutoFixRound = asked.auto && asked.step == "fix_checks"
            && (asked.round ?? 0) > 0 && (asked.ofRounds ?? 0) > 0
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

/// A message that waits its turn. It has a broken outline until it is on its way.
struct QueuedMessage: View {
    let text: String
    var pictureCount = 0
    var attachmentCount = 0
    var audio: [AudioClip] = []
    /// "Next in line", or its place further back.
    let place: String
    var isBusy = false
    let canChange: Bool
    let onChange: (String, String?) async -> Bool
    @State private var original: String?
    @State private var edit = ""

    let onRemove: () -> Void

    var body: some View {
        VStack(alignment: .trailing, spacing: 2) {
            VStack(alignment: .leading, spacing: 4) {
                if !text.isEmpty {
                    Text(text).type(.body).foregroundStyle(HG.ink)
                }
                if pictureCount > 0 {
                    Text(pictureCount == 1 ? Copy.Screen.labelImage : Copy.Screen.labelImages("\(pictureCount)"))
                        .type(.label)
                        .foregroundStyle(HG.muted)
                }
                ClipLabels(clips: audio)
                if attachmentCount > 0 {
                    Text(Copy.Docs.queuedWindows(attachmentCount))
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
            HStack(spacing: 12) {
                Text(place).type(.label).foregroundStyle(HG.dim)
                if let original {
                    Button(Copy.Screen.labelCancel) { self.original = nil }
                    Button(Copy.Screen.labelSave) {
                        Task {
                            if await onChange(original, edit) { self.original = nil }
                        }
                    }
                    .disabled(edit.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !KeyFinder.keys(in: edit).isEmpty)
                } else {
                    if canChange {
                        Button(Copy.Screen.labelEdit) {
                            edit = text
                            original = text
                        }
                        Button(Copy.Screen.labelSendNow) { Task { _ = await onChange(text, nil) } }
                    }
                    Button(Copy.Screen.labelRemove, action: onRemove)
                }
            }
            .buttonStyle(.quiet(HG.muted, .label))
            .disabled(isBusy)
            if original != nil {
                TextField(Copy.Screen.labelEdit, text: $edit, axis: .vertical)
                    .disabled(isBusy)
                if !KeyFinder.keys(in: edit).isEmpty {
                    Text(Copy.Env.keyInMessage("…", isStopped: true)).type(.label)
                }
            }
        }
        .frame(maxWidth: 290, alignment: .trailing)
        .frame(maxWidth: .infinity, alignment: .trailing)
        .padding(.leading, 40)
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
