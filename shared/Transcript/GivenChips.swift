import SwiftUI

/// A document that goes along with a message: what it is, its name, and how far it is on its way.
struct GivenChip: View {
    let file: GivenFile
    var state: GivenFiles.State?
    var onRemove: (() -> Void)?
    /// One that arrives at once doesn't count up first.
    @State private var isSlow = false

    private var isSending: Bool { if case .sending = state { true } else { false } }
    private var isFailed: Bool { if case .failed = state { true } else { false } }

    var body: some View {
        let note = file.note(isSending && !isSlow ? nil : state)
        HStack(spacing: 4) {
            HStack(spacing: 10) {
                IconView(file.icon, size: Sized.icon, color: HG.muted)
                VStack(alignment: .leading, spacing: 1) {
                    Text(verbatim: file.name).foregroundStyle(HG.ink).truncationMode(.middle)
                    Text(verbatim: note).foregroundStyle(isFailed ? HG.bad : HG.muted).monospacedDigit()
                }
                .type(Sized.note)
                .lineLimit(1)
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(Copy.Made.about(file.name, note))
            if let onRemove { IconButton(.close, Copy.Given.remove(file.name), size: Sized.iconTiny, action: onRemove) }
        }
        .padding(.leading, 10)
        .padding(.trailing, onRemove == nil ? 12 : 2)
        .padding(.vertical, 6)
        .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(isFailed ? HG.bad : HG.rule, lineWidth: 1) }
        .frame(maxWidth: 300, alignment: .leading)
        #if os(macOS)
        .help(file.name)
        #endif
        .task(id: isSending) {
            isSlow = false
            guard isSending, (try? await Task.sleep(for: .milliseconds(400))) != nil else { return }
            isSlow = true
        }
    }
}

/// All of a message side by side, and why one of them doesn't get there.
struct GivenRow: View {
    let files: [GivenFile]
    var alignment = HorizontalAlignment.leading
    var onRemove: ((GivenFile) -> Void)?
    private var given: GivenFiles { .shared }

    var body: some View {
        if !files.isEmpty {
            VStack(alignment: alignment, spacing: 8) {
                #if os(iOS)
                if onRemove == nil { chips } else { line }
                #else
                chips
                #endif
                if let problem = given.problem(of: files) {
                    Text(verbatim: problem).type(Sized.note).foregroundStyle(HG.bad).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private var chips: some View {
        Flow(spacing: 8, lineSpacing: 8, isTrailing: alignment == .trailing) {
            ForEach(files) { file in
                GivenChip(file: file, state: given.states[file.id], onRemove: onRemove.map { remove in { remove(file) } })
            }
        }
    }

    /// In the box the keyboard leaves room for one line of them. It goes on sideways, and the edge of the box shows that there is more.
    private var line: some View {
        ScrollViewReader { reader in
            ScrollView(.horizontal) { chips }
                .scrollIndicators(.hidden)
                .scrollClipDisabled()
                .scrollBounceBehavior(.basedOnSize, axes: .horizontal)
                .onChange(of: files) { before, files in
                    guard files.count > before.count, let last = files.last else { return }
                    withAnimation { reader.scrollTo(last.id) }
                }
        }
    }
}

extension MessageAttachment {
    /// The documents among them, as a message that has arrived names them.
    static func files(in attachments: [MessageAttachment]) -> [GivenFile] {
        attachments.enumerated().filter { $1.knownKind == .file }.map { index, file in
            GivenFile(id: UUID(uuid: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, UInt8(clamping: index))),
                      name: file.title, size: file.size ?? 0)
        }
    }
}
