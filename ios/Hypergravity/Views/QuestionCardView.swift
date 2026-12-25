import SwiftUI

struct QuestionCardView: View {
    let question: UserQuestion
    let isSubmitting: Bool
    /// Returns whether the answer was delivered. A typed reply stays put if it was not.
    let onAnswer: (String) async -> Bool

    @State private var customReply: String = ""

    private var usableOptions: [String] {
        question.options
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
    }

    private var trimmedReply: String {
        customReply.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    var body: some View {
        let options = usableOptions
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 8) {
                Label("Needs your answer", systemImage: "questionmark.bubble.fill")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(HGTheme.amberGold)
                Spacer()
                if isSubmitting {
                    ProgressView()
                        .controlSize(.small)
                        .tint(HGTheme.amberGold)
                }
            }

            Text(question.question)
                .font(.callout.weight(.semibold))
                .foregroundStyle(HGTheme.textPrimary)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)

            if !options.isEmpty {
                VStack(spacing: 8) {
                    ForEach(Array(options.enumerated()), id: \.offset) { _, option in
                        QuestionOptionButton(title: option) {
                            Task { _ = await onAnswer(option) }
                        }
                    }
                }
                .disabled(isSubmitting)
            }

            if question.allowCustom || options.isEmpty {
                HStack(alignment: .bottom, spacing: 8) {
                    TextField(
                        options.isEmpty ? "Type a reply" : "Or type your own",
                        text: $customReply,
                        axis: .vertical
                    )
                    .font(.subheadline)
                    .foregroundStyle(HGTheme.textPrimary)
                    .lineLimit(1...5)
                    .padding(.horizontal, 13)
                    .padding(.vertical, 10)
                    .codeSurface(cornerRadius: 13)

                    Button {
                        submitCustom()
                    } label: {
                        Image(systemName: "arrow.up")
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(trimmedReply.isEmpty ? HGTheme.textTertiary : .black)
                            .frame(width: 38, height: 38)
                            .background(
                                trimmedReply.isEmpty ? Color.white.opacity(0.07) : HGTheme.amberGold,
                                in: Circle()
                            )
                    }
                    .buttonStyle(.plain)
                    .disabled(trimmedReply.isEmpty || isSubmitting)
                    .accessibilityLabel("Send reply")
                }
            }
        }
        .padding(16)
        .cosmicGlassCard(cornerRadius: 18, elevated: true, highlightColor: HGTheme.amberGold)
    }

    private func submitCustom() {
        let reply = trimmedReply
        guard !reply.isEmpty, !isSubmitting else { return }
        Task {
            if await onAnswer(reply) { customReply = "" }
        }
    }
}

private struct QuestionOptionButton: View {
    let title: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Text(title)
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(HGTheme.textPrimary)
                    .multilineTextAlignment(.leading)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Image(systemName: "chevron.right")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(HGTheme.textTertiary)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .background(.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 13, style: .continuous))
        }
        .buttonStyle(PressableCardStyle())
    }
}

/// Shown above the composer when the question itself is further up the conversation.
struct QuestionJumpBanner: View {
    let question: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 12) {
                Image(systemName: "questionmark.bubble.fill")
                    .foregroundStyle(HGTheme.amberGold)
                Text(question)
                    .font(.footnote.weight(.medium))
                    .foregroundStyle(HGTheme.textPrimary)
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Text("Answer")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(HGTheme.amberGold)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .cosmicGlassCard(cornerRadius: 16, elevated: true, highlightColor: HGTheme.amberGold)
        }
        .buttonStyle(PressableCardStyle())
        .accessibilityHint("Scrolls to the question")
    }
}
