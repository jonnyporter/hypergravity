import SwiftUI

/// Where it is in its plan.
struct PlanProgress: Equatable, Sendable {
    let steps: [PlanStep]
    let title: String
    /// The step under way, counted from one, or how many there are once all are done.
    let position: Int

    init?(steps: [PlanStep], focus: String? = nil) {
        let focus = focus?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !steps.isEmpty || !focus.isEmpty else { return nil }
        self.steps = steps
        if steps.isEmpty {
            title = focus
            position = 0
        } else if let index = steps.firstIndex(where: { $0.status == .inProgress }) {
            title = steps[index].title
            position = index + 1
        } else if let index = steps.firstIndex(where: { $0.status == .pending }) {
            title = "Next: " + steps[index].title
            position = index + 1
        } else {
            title = steps.contains { $0.status == .failed } ? "The plan is over, not everything worked" : "The plan is done"
            position = steps.count
        }
    }

    var count: String? { steps.isEmpty ? nil : "\(position) of \(steps.count)" }
}

/// The plan on one line, with a segment for each step. A tap opens the whole list.
struct PlanStrip: View {
    let progress: PlanProgress

    @State private var isOpen = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button {
                withAnimation(reduceMotion ? nil : .snappy(duration: 0.22)) { isOpen.toggle() }
            } label: {
                VStack(alignment: .leading, spacing: 9) {
                    if !progress.steps.isEmpty {
                        HStack(spacing: progress.steps.count > 12 ? 2 : 4) {
                            ForEach(Array(progress.steps.enumerated()), id: \.offset) { _, step in
                                Capsule().fill(color(for: step.status)).frame(height: 3)
                            }
                        }
                        .accessibilityHidden(true)
                    }
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        Text(progress.title)
                            .foregroundStyle(HG.ink)
                            .lineLimit(isOpen ? nil : 1)
                            .multilineTextAlignment(.leading)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        if let count = progress.count {
                            Text(count).foregroundStyle(HG.dim).fixedSize()
                        }
                    }
                    .type(.label)
                }
                .padding(.bottom, 14)
            }
            .buttonStyle(.row)
            .disabled(progress.steps.isEmpty)
            .accessibilityElement(children: .combine)
            .accessibilityHint(isOpen ? "Closes the plan" : "Opens the plan")

            if isOpen {
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(progress.steps.enumerated()), id: \.offset) { _, step in
                        PlanRow(step: step)
                    }
                }
                .padding(.bottom, 10)
                .transition(.opacity)
            }
        }
    }

    private func color(for status: PlanStepStatus) -> Color {
        switch status {
        case .done: return HG.accent
        case .inProgress: return HG.ink
        case .failed: return HG.bad
        case .pending, .skipped: return HG.rule
        }
    }
}

/// One step of the plan, with the same marks as everywhere.
struct PlanRow: View {
    let step: PlanStep

    var body: some View {
        HStack(spacing: 12) {
            switch step.status {
            case .done: ChoiceMark(isOn: true, size: 14)
            case .inProgress: OrbitRing(size: 14, dotSize: 5)
            case .failed: Circle().strokeBorder(HG.bad, lineWidth: 1.5).frame(width: 14, height: 14)
            case .pending, .skipped: ChoiceMark(isOn: false, size: 14)
            }
            Text(step.title)
                .type(.small)
                .foregroundStyle(step.status == .inProgress ? HG.ink : HG.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
            if let word {
                Text(word)
                    .type(.label)
                    .foregroundStyle(step.status == .failed ? HG.bad : HG.dim)
            }
        }
        .padding(.vertical, 5)
        .frame(minHeight: 34)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(step.title)
        .accessibilityValue(spoken)
    }

    private var word: String? {
        switch step.status {
        case .failed: return "Did not work"
        case .skipped: return "Skipped"
        case .done, .inProgress, .pending: return nil
        }
    }

    private var spoken: String {
        switch step.status {
        case .done: return "Done"
        case .inProgress: return "Under way"
        case .pending: return "To do"
        case .failed: return "Did not work"
        case .skipped: return "Skipped"
        }
    }
}
