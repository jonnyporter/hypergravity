import SwiftUI

private let bubbleShape = UnevenRoundedRectangle(
    topLeadingRadius: 16, bottomLeadingRadius: 16, bottomTrailingRadius: 4, topTrailingRadius: 16
)

/// Something you wrote, at the right.
struct OwnMessage: View {
    let text: String
    var pictures: [String] = []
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
        .accessibilityElement(children: .combine)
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
                if !byHand.isEmpty {
                    ByHandLine(paths: byHand, alignment: .trailing)
                        .padding(.leading, 20)
                }
                OwnMessage(text: message.content, pictures: message.imageDataURLs, note: note, maxWidth: maxWidth)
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
            Button(count > TranscriptWindow.size ? "Show earlier, \(CountWords.number(count)) more" : "Show \(CountWords.number(count)) earlier", action: onShow)
                .buttonStyle(.quiet(HG.muted, .label))
                .fixedSize()
            Rule()
        }
        .frame(maxWidth: .infinity)
    }
}

/// A message that waits its turn. It has a broken outline until it is on its way.
struct QueuedMessage: View {
    let text: String
    var pictureCount = 0
    /// "Next in line", or its place further back.
    let place: String
    var isBusy = false
    let onSendNow: () -> Void
    let onRemove: () -> Void

    var body: some View {
        VStack(alignment: .trailing, spacing: 2) {
            VStack(alignment: .leading, spacing: 4) {
                if !text.isEmpty {
                    Text(text).type(.body).foregroundStyle(HG.ink)
                }
                if pictureCount > 0 {
                    Text(pictureCount == 1 ? "1 image" : "\(pictureCount) images")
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
                Button("Send now", action: onSendNow).buttonStyle(.quiet(HG.muted, .label))
                Button("Remove", action: onRemove).buttonStyle(.quiet(HG.muted, .label))
            }
            .disabled(isBusy)
        }
        .frame(maxWidth: 290, alignment: .trailing)
        .frame(maxWidth: .infinity, alignment: .trailing)
        .padding(.leading, 40)
    }
}
