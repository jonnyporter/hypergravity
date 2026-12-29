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
struct CodeBlock: View, Equatable {
    let language: String
    let code: String

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(language.isEmpty ? Copy.Screen.labelCode : language.lowercased())
                    .type(.monoSmall)
                    .foregroundStyle(HG.dim)
                Spacer()
                CopyButton(label: Copy.Screen.labelCopy, size: Sized.iconSmall) { Clipboard.copy(code) }
                    .atEdge(.trailing, of: Sized.iconSmall)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, Sized.codeHead)
            Rule()
            Sideways {
                Text(CodeText.colored(code, .named(language)))
                    .type(.monoSmall)
                    .textSelection(.enabled)
                    .padding(14)
            }
        }
        .codeSurface()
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
    var wraps = false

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
            let output = Text(FileSpot.linked(shown))
                .type(wraps ? .small : .monoSmall)
                .foregroundStyle(isBad ? HG.bad : HG.ink)
                .tint(isBad ? HG.bad : HG.ink)
                .textSelection(.enabled)
                .fixedSize(horizontal: !wraps, vertical: true)
                .padding(.horizontal, 14)
                .padding(.vertical, 12)
            if wraps {
                output
            } else {
                Sideways { output }.defaultScrollAnchor(.leading)
            }
        }
        .codeSurface()
        .accessibilityElement(children: .contain)
        .accessibilityLabel(isRunning ? Copy.Screen.labelOutputSoFar : Copy.Screen.labelOutput)
    }
}
