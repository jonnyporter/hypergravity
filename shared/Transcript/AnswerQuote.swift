import SwiftUI

/// Plain text travels with the draft and reaches workers on older helpers too.
struct AnswerQuote: Equatable {
    let id: String
    let words: String

    func appending(to draft: String) -> String {
        let lines = words.components(separatedBy: "\n").map { "> " + $0 }.joined(separator: "\n")
        var pasted = PastedDraft(draft)
        if !pasted.prompt.isEmpty { pasted.prompt += "\n\n" }
        pasted.prompt += "> [message \(id)]\n" + lines + "\n\n"
        return pasted.message
    }

    static func references(in text: String) -> [Self] {
        let prefix = "> [message "
        guard text.contains(prefix) else { return [] }
        let lines = PastedDraft(text).prompt.components(separatedBy: "\n")
        return lines.indices.compactMap { i in
            let line = lines[i]
            guard line.hasPrefix(prefix), line.hasSuffix("]"), i + 1 < lines.count,
                  lines[i + 1].hasPrefix("> ") else { return nil }
            let id = line.dropFirst(prefix.count).dropLast()
            guard !id.isEmpty, id.count <= 128,
                  id.allSatisfy({ $0.isLetter || $0.isNumber || "-_".contains($0) }) else { return nil }
            return Self(id: String(id), words: String(lines[i + 1].dropFirst(2)))
        }
    }
}

struct QuoteLinks: View {
    let text: String
    let jump: (String) -> Void

    init(text: String, socket: SessionSocket, jump: @escaping (String) -> Void) {
        self.text = text
        self.jump = { jump(socket.quotedMessage($0)) }
    }

    var body: some View {
        let links = AnswerQuote.references(in: text)
        if !links.isEmpty {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack {
                    ForEach(links.indices, id: \.self) { i in
                        Button { jump(links[i].id) } label: {
                            IconLabel(icon: .quote, title: String(links[i].words.prefix(36)), size: Sized.iconSmall)
                        }
                        .buttonStyle(.quiet(HG.accentText, .label))
                    }
                }
            }
        }
    }
}

struct QuoteSheet: View {
    let message: ChatMessage
    let insert: (AnswerQuote) -> Void
    @State private var selection = ""
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack {
            QuoteSelection(text: message.content, selection: $selection)
            HStack {
                Button(Copy.Screen.labelCancel) { dismiss() }
                Spacer()
                Button(Copy.Screen.quote) {
                    insert(AnswerQuote(id: message.id, words: selection))
                    dismiss()
                }.disabled(selection.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding()
        #if os(macOS)
        .frame(width: 500, height: 400)
        #endif
    }
}

#if os(macOS)
private struct QuoteSelection: NSViewRepresentable {
    let text: String
    @Binding var selection: String

    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSTextView.scrollableTextView()
        if let view = scroll.documentView as? NSTextView {
            view.string = text
            view.font = .systemFont(ofSize: 15)
            view.isEditable = false
            view.delegate = context.coordinator
        }
        return scroll
    }

    func updateNSView(_ view: NSScrollView, context: Context) {}
    func makeCoordinator() -> Coordinator { Coordinator { selection = $0 } }

    @MainActor final class Coordinator: NSObject, NSTextViewDelegate {
        let update: (String) -> Void
        init(_ update: @escaping (String) -> Void) { self.update = update }
        func textViewDidChangeSelection(_ notification: Notification) {
            guard let view = notification.object as? NSTextView else { return }
            update((view.string as NSString).substring(with: view.selectedRange()))
        }
    }
}
#else
private struct QuoteSelection: UIViewRepresentable {
    let text: String
    @Binding var selection: String

    func makeUIView(context: Context) -> UITextView {
        let view = UITextView()
        view.text = text
        view.font = .preferredFont(forTextStyle: .body)
        view.adjustsFontForContentSizeCategory = true
        view.isEditable = false
        view.delegate = context.coordinator
        return view
    }

    func updateUIView(_ view: UITextView, context: Context) {}
    func makeCoordinator() -> Coordinator { Coordinator { selection = $0 } }

    @MainActor final class Coordinator: NSObject, UITextViewDelegate {
        let update: (String) -> Void
        init(_ update: @escaping (String) -> Void) { self.update = update }
        func textViewDidChangeSelection(_ textView: UITextView) {
            update(textView.selectedTextRange.flatMap { textView.text(in: $0) } ?? "")
        }
    }
}
#endif
