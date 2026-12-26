import SwiftUI

extension View {
    /// The darker field behind code inside a conversation.
    func codeSurface(radius: CGFloat = 10) -> some View {
        let shape = RoundedRectangle(cornerRadius: radius)
        return background { shape.fill(HG.code) }
            .clipShape(shape)
            .overlay { shape.strokeBorder(HG.rule, lineWidth: 1) }
    }
}

/// Code the model wrote, with its language and a way to copy it.
struct CodeBlock: View {
    let language: String
    let code: String

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(language.isEmpty ? Copy.Screen.labelCode : language.lowercased())
                    .type(.monoSmall)
                    .foregroundStyle(HG.dim)
                Spacer()
                CopyButton(text: code)
            }
            .padding(.horizontal, 14)
            Rule()
            ScrollView(.horizontal) {
                Text(CodeText.colored(code, .named(language)))
                    .type(.monoSmall)
                    .textSelection(.enabled)
                    .padding(14)
            }
            .scrollIndicators(.hidden)
        }
        .codeSurface()
    }
}

struct CopyButton: View {
    let text: String

    @State private var copyCount = 0
    @State private var isCopied = false

    var body: some View {
        Button(isCopied ? Copy.Screen.labelCopied : Copy.Screen.labelCopy) {
            Clipboard.copy(text)
            isCopied = true
            copyCount += 1
        }
        .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
        .sensoryFeedback(.success, trigger: copyCount)
        .task(id: copyCount) {
            guard copyCount > 0 else { return }
            try? await Task.sleep(for: .seconds(1.6))
            guard !Task.isCancelled else { return }
            isCopied = false
        }
    }
}

/// What a command printed, or what a tool was given. Follows the newest line while a command
/// runs, and says how much more there is when it is long.
struct OutputBox: View {
    let text: String
    var isRunning = false
    var isBad = false
    /// Lines shown before the button that opens the rest.
    var limit = 12

    @State private var showsAll = false

    var body: some View {
        let lines = text.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
        let isCut = !showsAll && lines.count > limit
        // The end of an output says how it went, so that part is shown first.
        let shown = isCut ? lines.suffix(limit).joined(separator: "\n") : text
        VStack(alignment: .leading, spacing: 0) {
            if isCut {
                Button(Copy.Screen.labelShowAll2("\(CountWords.lines(lines.count))")) { showsAll = true }
                    .buttonStyle(.quiet(HG.muted, .label, alignment: .leading))
                    .padding(.horizontal, 14)
                Rule()
            }
            ScrollView(.horizontal) {
                Text(FileSpot.linked(shown))
                    .type(.monoSmall)
                    .foregroundStyle(isBad ? HG.bad : HG.ink)
                    .tint(isBad ? HG.bad : HG.ink)
                    .textSelection(.enabled)
                    .fixedSize()
                    .padding(.horizontal, 14)
                    .padding(.vertical, 12)
            }
            .scrollIndicators(.hidden)
            .defaultScrollAnchor(.leading)
        }
        .codeSurface()
        .accessibilityElement(children: .contain)
        .accessibilityLabel(isRunning ? Copy.Screen.labelOutputSoFar : Copy.Screen.labelOutput)
    }
}
