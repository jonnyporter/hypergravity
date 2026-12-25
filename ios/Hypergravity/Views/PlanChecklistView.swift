import SwiftUI

/// What the agent is doing now and how far through its plan it is. Collapsed to one line
/// until tapped, so the conversation keeps the space.
struct PlanChecklistView: View {
    let focus: String?
    let steps: [PlanStep]
    let isAgentActive: Bool

    @State private var isExpanded: Bool = false

    private var completedCount: Int {
        steps.filter { $0.status == .done }.count
    }

    private var headline: String {
        if let focus, !focus.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return focus
        }
        if let active = steps.first(where: { $0.status == .inProgress }) {
            return active.title
        }
        return completedCount == steps.count ? "Plan complete" : "Plan"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button {
                withAnimation(.snappy(duration: 0.25)) { isExpanded.toggle() }
            } label: {
                HStack(spacing: 12) {
                    PlanProgressRing(
                        completed: completedCount,
                        total: steps.count,
                        isActive: isAgentActive
                    )

                    Text(headline)
                        .font(.footnote.weight(.medium))
                        .foregroundStyle(HGTheme.textPrimary)
                        .lineLimit(isExpanded ? 3 : 1)
                        .multilineTextAlignment(.leading)
                        .contentTransition(.opacity)

                    Spacer(minLength: 6)

                    if !steps.isEmpty {
                        Text("\(completedCount) of \(steps.count)")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(HGTheme.textSecondary)
                            .contentTransition(.numericText())
                        Image(systemName: "chevron.down")
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(HGTheme.textTertiary)
                            .rotationEffect(.degrees(isExpanded ? 180 : 0))
                    }
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 9)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(steps.isEmpty)

            if isExpanded && !steps.isEmpty {
                Rectangle()
                    .fill(Color.white.opacity(0.06))
                    .frame(height: 0.5)
                    .padding(.horizontal, 14)

                PlanStepList(steps: steps)
                    .background(Color.black.opacity(0.16))
                    .transition(.opacity)
            }
        }
        .overlay(alignment: .bottomLeading) {
            if !steps.isEmpty && completedCount < steps.count {
                let ratio = Double(completedCount) / Double(steps.count)
                GeometryReader { geo in
                    Rectangle()
                        .fill(HGTheme.cyan.opacity(0.75))
                        .frame(width: max(ratio > 0 ? 6 : 0, geo.size.width * ratio), height: 1.5)
                }
                .frame(height: 1.5)
                .allowsHitTesting(false)
            }
        }
        .animation(.snappy(duration: 0.25), value: completedCount)
    }
}

private struct PlanProgressRing: View {
    let completed: Int
    let total: Int
    let isActive: Bool

    private var fraction: Double {
        total == 0 ? 0 : Double(completed) / Double(total)
    }

    var body: some View {
        ZStack {
            if total == 0 {
                if isActive {
                    ProgressView().controlSize(.mini).tint(HGTheme.cyan)
                } else {
                    Image(systemName: "scope").font(.caption).foregroundStyle(HGTheme.textSecondary)
                }
            } else if completed == total {
                Image(systemName: "checkmark.circle.fill")
                    .font(.callout)
                    .foregroundStyle(HGTheme.success)
            } else {
                Circle().stroke(.white.opacity(0.12), lineWidth: 2.5)
                Circle()
                    .trim(from: 0, to: fraction)
                    .stroke(HGTheme.cyan, style: StrokeStyle(lineWidth: 2.5, lineCap: .round))
                    .rotationEffect(.degrees(-90))
            }
        }
        .frame(width: 17, height: 17)
        .accessibilityHidden(true)
    }
}

private struct PlanStepList: View {
    let steps: [PlanStep]

    @State private var contentHeight: CGFloat = 0

    var body: some View {
        // Long plans scroll inside the card, so the conversation always stays visible.
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                // Steps have no identity beyond their position in the plan.
                ForEach(Array(steps.enumerated()), id: \.offset) { _, step in
                    PlanStepRow(step: step)
                }
            }
            .padding(.horizontal, 14)
            .padding(.top, 10)
            .padding(.bottom, 12)
            .background {
                GeometryReader { proxy in
                    Color.clear
                        .onAppear { contentHeight = proxy.size.height }
                        .onChange(of: proxy.size.height) { _, height in contentHeight = height }
                }
            }
        }
        .scrollBounceBehavior(.basedOnSize)
        .frame(height: min(max(contentHeight, 1), 240))
    }
}

private struct PlanStepRow: View {
    let step: PlanStep

    private var icon: (name: String, color: Color) {
        switch step.status {
        case .done: return ("checkmark.circle.fill", HGTheme.success)
        case .inProgress: return ("circle.dotted.circle", HGTheme.cyan)
        case .failed: return ("xmark.circle.fill", HGTheme.danger)
        case .skipped: return ("minus.circle", HGTheme.textTertiary)
        case .pending: return ("circle", HGTheme.textTertiary)
        }
    }

    private var textColor: Color {
        switch step.status {
        case .inProgress: return HGTheme.textPrimary
        case .failed: return HGTheme.danger
        case .done, .pending: return HGTheme.textSecondary
        case .skipped: return HGTheme.textTertiary
        }
    }

    private var statusName: String {
        switch step.status {
        case .done: return "Done"
        case .inProgress: return "In progress"
        case .failed: return "Failed"
        case .skipped: return "Skipped"
        case .pending: return "Not started"
        }
    }

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: icon.name)
                .font(.footnote)
                .foregroundStyle(icon.color)
                .frame(width: 17)
                .accessibilityHidden(true)
            Text(step.title)
                .font(.footnote.weight(step.status == .inProgress ? .semibold : .regular))
                .foregroundStyle(textColor)
                .strikethrough(step.status == .skipped)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .accessibilityValue(statusName)
    }
}
