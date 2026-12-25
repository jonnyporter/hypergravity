import SwiftUI

struct QuestionCardView: View {
    let question: UserQuestion
    let isSubmitting: Bool
    let onAnswer: (String) -> Void

    @State private var customReply: String = ""

    private var usableOptions: [String] {
        question.options
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
    }

    private var shouldShowCustomInput: Bool {
        question.allowCustom || usableOptions.isEmpty
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 11) {
            HStack(spacing: 8) {
                ZStack {
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .fill(HGTheme.cyanSoft)
                        .frame(width: 28, height: 28)
                    Image(systemName: "questionmark.bubble.fill")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(HGTheme.cyan)
                }

                VStack(alignment: .leading, spacing: 1) {
                    Text("AGENT QUESTION")
                        .font(.system(size: 10, weight: .bold, design: .monospaced))
                        .foregroundStyle(HGTheme.cyan)
                        .tracking(0.7)
                    Text("Reply to continue")
                        .font(.caption2)
                        .foregroundStyle(HGTheme.textSecondary)
                }

                Spacer()

                if isSubmitting {
                    ProgressView()
                        .controlSize(.small)
                        .tint(HGTheme.cyan)
                }
            }

            Text(question.question)
                .font(.system(size: 14.5, weight: .semibold))
                .foregroundStyle(HGTheme.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            if !usableOptions.isEmpty {
                VStack(spacing: 7) {
                    ForEach(Array(usableOptions.enumerated()), id: \.offset) { idx, option in
                        Button {
                            onAnswer(option)
                        } label: {
                            HStack(spacing: 9) {
                                Text("\(idx + 1)")
                                    .font(.system(size: 11, weight: .bold, design: .monospaced))
                                    .foregroundStyle(HGTheme.cyan)
                                    .frame(width: 20, height: 20)
                                    .background(HGTheme.cyanSoft)
                                    .clipShape(Circle())

                                Text(option)
                                    .font(.system(size: 13.5, weight: .medium))
                                    .foregroundStyle(HGTheme.textPrimary)
                                    .multilineTextAlignment(.leading)

                                Spacer(minLength: 4)

                                Image(systemName: "arrow.right")
                                    .font(.system(size: 11, weight: .semibold))
                                    .foregroundStyle(HGTheme.textTertiary)
                            }
                            .padding(.horizontal, 11)
                            .padding(.vertical, 9)
                            .background(HGTheme.surfaceElevated)
                            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: 10, style: .continuous)
                                    .stroke(HGTheme.borderStrong, lineWidth: 1)
                            )
                        }
                        .buttonStyle(.plain)
                        .disabled(isSubmitting)
                    }
                }
            } else if !question.allowCustom {
                HStack(spacing: 6) {
                    Image(systemName: "exclamationmark.circle.fill")
                        .font(.caption)
                        .foregroundStyle(HGTheme.warning)
                    Text("No selectable options were provided. Type a reply below to continue.")
                        .font(.caption)
                        .foregroundStyle(HGTheme.textSecondary)
                }
            }

            if shouldShowCustomInput {
                HStack(spacing: 8) {
                    TextField(
                        usableOptions.isEmpty ? "Type a reply..." : "Or type a custom reply...",
                        text: $customReply
                    )
                        .font(.system(size: 13.5))
                        .foregroundStyle(HGTheme.textPrimary)
                        .padding(.horizontal, 11)
                        .padding(.vertical, 8)
                        .background(HGTheme.codeBackground)
                        .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 9, style: .continuous)
                                .stroke(HGTheme.border, lineWidth: 1)
                        )
                        .submitLabel(.send)
                        .onSubmit { submitCustom() }

                    Button {
                        submitCustom()
                    } label: {
                        Image(systemName: "paperplane.fill")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(.black)
                            .frame(width: 34, height: 34)
                            .background(canSubmitCustom ? HGTheme.cyan : HGTheme.surfaceElevated)
                            .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
                    }
                    .disabled(!canSubmitCustom || isSubmitting)
                }
            }
        }
        .padding(13)
        .background(HGTheme.surface)
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(HGTheme.cyan.opacity(0.5), lineWidth: 1.25)
        )
    }

    private var canSubmitCustom: Bool {
        !customReply.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private func submitCustom() {
        let trimmed = customReply.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !isSubmitting else { return }
        customReply = ""
        onAnswer(trimmed)
    }
}
