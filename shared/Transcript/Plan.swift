import SwiftUI

/// Where it is in its plan.
struct PlanProgress: Equatable, Sendable {
    let steps: [PlanStep]
    let title: String
    /// The step under way, counted from one, or how many there are once all are done.
    let position: Int
    /// Whether it is at it now. A step can be under way in the plan and nobody works on it.
    let isWorking: Bool
    /// The title counts the done steps itself.
    private let saysHowFar: Bool

    init?(steps: [PlanStep], focus: String? = nil, isWorking: Bool = true) {
        let focus = focus?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !steps.isEmpty || !focus.isEmpty else { return nil }
        self.steps = steps
        self.isWorking = isWorking
        // A bare "3 of 3" beside a step that did not start reads as finished. Where no step is
        // under way, the line says how many are done and which one comes.
        var says = false
        func line(_ index: Int, _ words: (String, String, String) -> String) -> String {
            says = true
            let done = steps.filter { $0.status == .done }.count
            return words("\(done)", "\(steps.count)", steps[index].title)
        }
        if steps.isEmpty {
            title = focus
            position = 0
        } else if let index = steps.firstIndex(where: { $0.status == .inProgress }) {
            title = isWorking ? steps[index].title : line(index, Copy.Transcript.planUnfinished)
            position = index + 1
        } else if let index = steps.firstIndex(where: { $0.status == .pending }) {
            title = line(index, Copy.Transcript.planNext)
            position = index + 1
        } else {
            let failed = steps.filter { $0.status == .failed }.count
            title = failed > 0 ? Copy.Transcript.labelOfFailed("\(failed)", "\(trPlural("CountWords.step", steps.count, "{1} step", "{1} steps", CountWords.number(steps.count)))") : Copy.Transcript.labelPlanDone2
            position = steps.count
        }
        saysHowFar = says
    }

    /// "2 of 5", unless the title counts already.
    var count: String? {
        let isOver = !steps.contains { $0.status == .inProgress || $0.status == .pending }
        guard !saysHowFar, !steps.isEmpty, !(isOver && steps.contains { $0.status == .failed }) else { return nil }
        return Copy.Screen.labelOf2("\(position)", "\(steps.count)")
    }
}

extension PlanProgress {
    /// The answer row already says the question in full.
    func repeats(_ question: String?) -> Bool {
        guard let question else { return false }
        let words = question.split(whereSeparator: \.isWhitespace)
        guard !words.isEmpty else { return false }
        if steps.isEmpty { return title.split(whereSeparator: \.isWhitespace) == words }
        let step = steps[position - 1]
        guard step.status == .inProgress || step.status == .pending else { return false }
        return step.title.split(whereSeparator: \.isWhitespace) == words
    }

    /// Nothing is open and nothing failed, so there is nothing left to follow.
    var isDone: Bool { !steps.isEmpty && steps.allSatisfy { $0.status == .done || $0.status == .skipped } }
    /// How many steps somebody could still start.
    static func open(_ steps: [PlanStep]) -> Int { steps.filter { $0.status == .pending || $0.status == .inProgress }.count }
}

/// The plan on one line, with a segment for each step. A tap opens the whole list.
struct PlanStrip: View {
    let progress: PlanProgress
    /// On a phone: the line is as low as it can be, and the segments are the edge below it.
    var isSlim = false
    /// Set where the open steps can go to several agents. Stands below the list.
    var onSplit: (() -> Void)?
    var repeatsQuestion = false
    @State var isOpen = false
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if typeSize.isAccessibilitySize {
                // With little room one line is enough, and a tap still opens the whole list.
                ViewThatFits(in: .vertical) {
                    line(isShort: false)
                    line(isShort: true)
                }
            } else {
                line(isShort: false)
            }

            if isOpen {
                // The conversation keeps most of the screen, however long the plan is.
                ViewThatFits(in: .vertical) {
                    rows
                    ScrollView { rows }
                }
                .frame(maxHeight: 210)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, onSplit == nil ? 10 : 0)
                .transition(.opacity)
                if let onSplit {
                    Button(Copy.Workers.splitPlan, action: onSplit)
                        .buttonStyle(.quiet(HG.accentText, .label))
                        .padding(.bottom, 4)
                }
            }
        }
        #if os(macOS)
        .onKeyPress(.escape) {
            guard isOpen else { return .ignored }
            isOpen = false
            return .handled
        }
        #endif
        .onChange(of: progress.isWorking) { _, isWorking in
            if !isWorking { isOpen = false }
        }
    }

    @ViewBuilder
    private func line(isShort: Bool) -> some View {
        if progress.steps.isEmpty {
            heading(isShort: isShort)
                .accessibilityElement(children: .combine)
        } else {
            Button {
                withAnimation(reduceMotion ? nil : .snappy(duration: 0.22)) { isOpen.toggle() }
            } label: {
                heading(isShort: isShort)
            }
            .buttonStyle(.row)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityLabel(isOpen || repeatsQuestion ? Copy.Screen.labelPlan : progress.title)
            .accessibilityValue([progress.count, isOpen ? Copy.Files.isOpen : Copy.Files.isClosed]
                .compactMap { $0 }.joined(separator: ", "))
            .accessibilityHint(isOpen ? Copy.Screen.labelHidesThePlan : Copy.Screen.labelShowsThePlan)
        }
    }

    private func heading(isShort: Bool) -> some View {
        VStack(alignment: .leading, spacing: isSlim ? 7 : 9) {
            if !isSlim { segments }
            let isLarge = typeSize.isAccessibilitySize && !isShort
            let layout = isLarge
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
            layout {
                // Open, the list below names the step itself.
                Text(isOpen || repeatsQuestion ? Copy.Screen.labelPlan : progress.title)
                    .foregroundStyle(isOpen ? HG.muted : HG.ink)
                    .lineLimit(isLarge ? nil : 1)
                    .multilineTextAlignment(.leading)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if !isShort, let count = progress.count {
                    Text(count).foregroundStyle(HG.dim).fixedSize()
                }
            }
            .type(.label)
            if isSlim { segments }
        }
        .padding(.top, isSlim ? 6 : 0)
        .padding(.bottom, isSlim ? (isOpen ? 8 : 0) : 14)
        .contentShape(Rectangle())
    }

    @ViewBuilder
    private var segments: some View {
        if !progress.steps.isEmpty {
            HStack(spacing: progress.steps.count > 12 ? 2 : 4) {
                ForEach(Array(progress.steps.enumerated()), id: \.offset) { _, step in
                    Capsule().fill(color(for: step.status)).frame(height: 3)
                }
            }
            .accessibilityHidden(true)
        }
    }

    private var rows: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(progress.steps.enumerated()), id: \.offset) { _, step in
                PlanRow(step: step, isWorking: progress.isWorking)
            }
        }
    }

    private func color(for status: PlanStepStatus) -> Color {
        switch status {
        case .done: return HG.accent
        case .inProgress: return progress.isWorking ? HG.ink : HG.dim
        case .failed: return HG.bad
        case .pending, .skipped: return HG.rule
        }
    }
}

/// One step of the plan, with the same marks as everywhere.
struct PlanRow: View {
    let step: PlanStep
    /// The mark goes round only while it really works.
    let isWorking: Bool

    var body: some View {
        HStack(spacing: 12) {
            switch step.status {
            case .done: ChoiceMark(isOn: true, size: 14)
            case .inProgress:
                StatusMark(kind: isWorking ? .working : .unfinished, size: 14)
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
        case .failed: return Copy.Screen.labelFailed
        case .skipped: return Copy.Screen.labelSkipped
        case .inProgress: return isWorking ? nil : Copy.Transcript.labelNotFinished2
        case .done, .pending: return nil
        }
    }

    private var spoken: String {
        switch step.status {
        case .done: return Copy.Screen.labelDone
        case .inProgress: return isWorking ? Copy.Transcript.labelWorking : Copy.Transcript.labelNotFinished2
        case .pending: return Copy.Screen.labelToDo
        case .failed: return Copy.Screen.labelFailed
        case .skipped: return Copy.Screen.labelSkipped
        }
    }
}
