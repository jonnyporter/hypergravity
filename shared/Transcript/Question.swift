import SwiftUI

/// A question it cannot go on without: the options to choose from and a field for one's own
/// words. Nothing is sent before the button is pressed.
struct QuestionView: View {
    let question: UserQuestion
    var isSending = false
    /// On where the view has a screen of its own and the button belongs at its end.
    var fillsHeight = false
    /// Returns whether the answer arrived. If not, everything stays as it was typed.
    let onAnswer: (String) async -> Bool

    @State private var choice: Int?
    @State private var words = ""
    @State private var didFail = false
    @FocusState private var isTyping: Bool

    private var options: [String] {
        question.options
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
    }

    private var answer: String? {
        let own = words.trimmingCharacters(in: .whitespacesAndNewlines)
        if !own.isEmpty { return own }
        guard let choice, options.indices.contains(choice) else { return nil }
        return options[choice]
    }

    var body: some View {
        let options = options
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 12) {
                StatusMark(kind: .waiting, size: 18)
                Text("It needs an answer to go on")
                    .type(.small)
                    .foregroundStyle(HG.muted)
            }
            Text(question.question)
                .type(question.question.count > 140 ? .heading : .headline)
                .foregroundStyle(HG.ink)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 16)
                .padding(.bottom, 22)
                .accessibilityAddTraits(.isHeader)

            ForEach(Array(options.enumerated()), id: \.offset) { index, option in
                ChoiceRow(title: option, isOn: choice == index && answer == option, minHeight: 60) {
                    choice = index
                    words = ""
                    isTyping = false
                }
            }

            if question.allowCustom || options.isEmpty {
                Text(options.isEmpty ? "Your answer" : "Or say it your way")
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .padding(.top, 18)
                    .padding(.bottom, 8)
                    .accessibilityHidden(true)
                TextField("", text: $words, axis: .vertical)
                    .type(.body)
                    .foregroundStyle(HG.ink)
                    .lineLimit(3...8)
                    .focused($isTyping)
                    .textFieldStyle(.plain)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 12)
                    .overlay {
                        RoundedRectangle(cornerRadius: 14)
                            .strokeBorder(isTyping ? HG.accent : HG.dim, lineWidth: 1)
                    }
                    .contentShape(Rectangle())
                    .onTapGesture { isTyping = true }
                    .accessibilityLabel(options.isEmpty ? "Your answer" : "Or say it your way")
            }

            if didFail {
                Text("The answer did not arrive. Try again.")
                    .type(.small)
                    .foregroundStyle(HG.bad)
                    .padding(.top, 14)
            }

            if fillsHeight { Spacer(minLength: 0) }

            Button("Send the answer") {
                guard let answer else { return }
                isTyping = false
                Task { didFail = await !onAnswer(answer) }
            }
            .buttonStyle(.pill())
            .disabled(answer == nil || isSending)
            .padding(.top, 24)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .id(question.id)
    }
}
