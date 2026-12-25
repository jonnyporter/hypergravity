import SwiftUI

struct PlanChecklistView: View {
    let focus: String?
    let steps: [PlanStep]
    let isAgentActive: Bool

    @State private var isExpanded: Bool = false

    private var completedCount: Int {
        steps.filter { $0.status == .done }.count
    }

    private var activeStep: PlanStep? {
        steps.first(where: { $0.status == .inProgress })
    }

    private var summaryText: String {
        let stepPrefix = steps.isEmpty ? nil : "\(completedCount)/\(steps.count) steps"
        let activeLabel: String? = {
            if let focus, !focus.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                return focus
            }
            return activeStep?.title
        }()

        switch (stepPrefix, activeLabel) {
        case let (prefix?, label?):
            return "\(prefix) · \(label)"
        case let (prefix?, nil):
            return "\(prefix) completed"
        case let (nil, label?):
            return label
        case (nil, nil):
            return ""
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button {
                guard !steps.isEmpty else { return }
                withAnimation(.easeInOut(duration: 0.18)) {
                    isExpanded.toggle()
                }
            } label: {
                HStack(spacing: 8) {
                    if isAgentActive || activeStep != nil {
                        ProgressView()
                            .controlSize(.mini)
                            .tint(HGTheme.cyan)
                    } else if !steps.isEmpty && completedCount == steps.count {
                        Image(systemName: "checkmark.circle.fill")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(HGTheme.success)
                    } else {
                        Image(systemName: "list.bullet.clipboard")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(HGTheme.cyan)
                    }

                    Text(summaryText)
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(HGTheme.textPrimary)
                        .lineLimit(1)

                    Spacer(minLength: 6)

                    if !steps.isEmpty {
                        miniProgressBar
                        Image(systemName: isExpanded ? "chevron.up" : "chevron.down")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(HGTheme.textTertiary)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if isExpanded && !steps.isEmpty {
                Divider()
                    .overlay(HGTheme.border)

                VStack(alignment: .leading, spacing: 7) {
                    ForEach(Array(steps.enumerated()), id: \.offset) { _, step in
                        HStack(alignment: .top, spacing: 8) {
                            stepIcon(for: step.status)
                                .frame(width: 15, height: 15)
                                .padding(.top, 1)

                            Text(step.title)
                                .font(.system(size: 12.5, weight: step.status == .inProgress ? .semibold : .regular))
                                .foregroundStyle(stepTextColor(for: step.status))
                                .strikethrough(step.status == .skipped, color: HGTheme.textTertiary)
                                .fixedSize(horizontal: false, vertical: true)

                            Spacer(minLength: 0)
                        }
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .background(HGTheme.codeBackground.opacity(0.65))
            }
        }
        .background(HGTheme.glassFillElevated)
        .overlay(alignment: .bottom) {
            Rectangle()
                .fill(HGTheme.specularBorderGradient)
                .frame(height: 0.75)
        }
    }

    private var miniProgressBar: some View {
        let ratio = steps.isEmpty ? 0 : Double(completedCount) / Double(steps.count)
        return ZStack(alignment: .leading) {
            Capsule()
                .fill(Color.white.opacity(0.08))
            Capsule()
                .fill(HGTheme.progressGradient)
                .frame(width: max(ratio > 0 ? 4 : 0, 36 * ratio))
                .shadow(color: HGTheme.cyan.opacity(0.55), radius: 3)
        }
        .frame(width: 36, height: 4.5)
    }

    @ViewBuilder
    private func stepIcon(for status: PlanStepStatus) -> some View {
        switch status {
        case .done:
            Image(systemName: "checkmark.circle.fill")
                .font(.system(size: 13))
                .foregroundStyle(HGTheme.success)
        case .inProgress:
            ProgressView()
                .controlSize(.mini)
                .tint(HGTheme.cyan)
        case .failed:
            Image(systemName: "xmark.circle.fill")
                .font(.system(size: 13))
                .foregroundStyle(HGTheme.danger)
        case .skipped:
            Image(systemName: "minus.circle")
                .font(.system(size: 13))
                .foregroundStyle(HGTheme.textTertiary)
        case .pending:
            Image(systemName: "circle")
                .font(.system(size: 12))
                .foregroundStyle(HGTheme.textTertiary)
        }
    }

    private func stepTextColor(for status: PlanStepStatus) -> Color {
        switch status {
        case .done: return HGTheme.textSecondary
        case .inProgress: return HGTheme.textPrimary
        case .failed: return HGTheme.danger
        case .skipped: return HGTheme.textTertiary
        case .pending: return HGTheme.textSecondary
        }
    }
}
