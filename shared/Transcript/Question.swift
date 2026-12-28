import SwiftUI

/// An answer that is being put together: one of the options, or one's own words.
@MainActor
final class AnswerDraft: ObservableObject {
    @Published var choice: Int?
    @Published var words = ""
    @Published var didFail = false
    private var questionID: String?

    /// Starts over when it is about another question.
    func turn(to question: UserQuestion) {
        guard question.id != questionID else { return }
        questionID = question.id
        // With one button to press nothing has to be chosen first.
        (choice, words, didFail) = (question.onlyAnswer == nil ? nil : 0, "", false)
    }

    /// What would be sent, or `nil` while there is nothing yet.
    func answer(to question: UserQuestion) -> String? {
        guard question.id == questionID else { return nil }
        let own = words.trimmingCharacters(in: .whitespacesAndNewlines)
        if !own.isEmpty { return own }
        guard let choice, question.choices.indices.contains(choice) else { return nil }
        return question.choices[choice]
    }
}

extension UserQuestion {
    /// The options that say something.
    var choices: [String] {
        options.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
    }

    /// The one thing that can be said to it. The button says it by itself, with nothing to choose before.
    var onlyAnswer: String? { !allowCustom && choices.count == 1 ? choices[0] : nil }
}

/// A question it cannot go on without, on a screen of its own. Nothing is sent before the
/// button is pressed.
struct QuestionView: View {
    let question: UserQuestion
    var isSending = false
    /// On where the view has a screen of its own and the button belongs at its end.
    var fillsHeight = false
    /// Returns whether the answer arrived. If not, everything stays as it was typed.
    let onAnswer: (String) async -> Bool

    @StateObject private var draft = AnswerDraft()

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            QuestionForm(question: question, draft: draft)
            if fillsHeight { Spacer(minLength: 0) }
            Button(question.onlyAnswer ?? Copy.Screen.labelSendAnswer) {
                guard let answer = draft.answer(to: question) else { return }
                Task { draft.didFail = await !onAnswer(answer) }
            }
            .buttonStyle(.pill())
            .disabled(draft.answer(to: question) == nil || isSending)
            .padding(.top, 24)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// The question with its options and a field for one's own words. What becomes of the answer is
/// up to the button, which may stand somewhere else.
struct QuestionForm: View {
    let question: UserQuestion
    @ObservedObject var draft: AnswerDraft
    /// Raised to lead to the field, from a button that stands somewhere else.
    var focusRequest = 0
    /// Only what there is to choose or type, where the question itself already stands above.
    var isCompact = false

    @FocusState private var isTyping: Bool
    #if os(macOS)
    /// It stands in the conversation, where the question should stay in sight above it.
    private static let smallestAnswer = 1
    #else
    private static let smallestAnswer = 3
    #endif

    var body: some View {
        let options = question.choices
        VStack(alignment: .leading, spacing: 0) {
            if !isCompact {
                HStack(spacing: 12) {
                    StatusMark(kind: .waiting, size: 18)
                    Text(Copy.Screen.labelWaitingForYourAnswer)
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
            }

            ForEach(Array((question.onlyAnswer == nil ? options : []).enumerated()), id: \.offset) { index, option in
                ChoiceRow(title: option, isOn: draft.choice == index && draft.words.isEmpty, minHeight: isCompact ? 36 : 60) {
                    draft.choice = index
                    draft.words = ""
                    isTyping = false
                }
            }

            if question.allowCustom || options.isEmpty {
                Text(options.isEmpty ? Copy.Screen.labelYourAnswer : Copy.Screen.labelOrTypeAnAnswer)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .padding(.top, isCompact ? 6 : 18)
                    .padding(.bottom, isCompact ? 4 : 8)
                    .accessibilityHidden(true)
                TextField("", text: $draft.words, axis: .vertical)
                    .type(.body)
                    .foregroundStyle(HG.ink)
                    .lineLimit(Self.smallestAnswer...8)
                    .focused($isTyping)
                    .textFieldStyle(.plain)
                    .padding(.horizontal, 14)
                    .padding(.vertical, isCompact ? 8 : 12)
                    .overlay {
                        RoundedRectangle(cornerRadius: 14)
                            .strokeBorder(isTyping ? HG.accent : HG.dim, lineWidth: 1)
                    }
                    .contentShape(Rectangle())
                    .onTapGesture { isTyping = true }
                    .accessibilityLabel(options.isEmpty ? Copy.Screen.labelYourAnswer : Copy.Screen.labelOrTypeAnAnswer)
            }

            if draft.didFail {
                Text(Copy.Screen.labelCouldnTSendAnswerTryAgain)
                    .type(.small)
                    .foregroundStyle(HG.bad)
                    .padding(.top, 14)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .onChange(of: question.id, initial: true) { _, _ in draft.turn(to: question) }
        .onChange(of: focusRequest) { _, _ in isTyping = question.allowCustom || options.isEmpty }
    }
}
