import SwiftUI

/// The checks of a session: which ones there are, what they print while they run, and what came
/// out, the first failure on top.
struct ChecksView: View {
    @ObservedObject var checks: ChecksWork
    let work: Work?
    /// The project's name and its folder.
    let project: String
    let path: String
    /// The filled button of the screen stands somewhere else.
    var isQuiet = false
    /// What stands on the screen already.
    var elsewhere: Set<Work.Action> = []
    /// The step that is being carried out.
    var running: Work.Action?
    let onStep: (Work.Step) -> Void

    /// The check whose output is open.
    @State private var open: String?

    var body: some View {
        let words = ChecksWords(checks.list, work: work?.checks, project: project)
        let isFirstChoice = words.stage == .choose
        let isChoosing = checks.ticked != nil || isFirstChoice
        WorkPage(scrolls: isChoosing || words.stage != .running) {
            VStack(alignment: .leading, spacing: 0) {
                if isChoosing {
                    WorkHead(
                        title: isFirstChoice ? words.title : Copy.Checks.chooseAgain,
                        note: isFirstChoice ? words.note : Copy.Checks.chooseAgainNote(project)
                    )
                    choices
                } else {
                    WorkHead(title: words.title, note: words.note, since: words.stage == .running ? since : nil)
                    if words.stage == .nothing {
                        ownCommand(isAlone: true).padding(.top, 20)
                    } else if words.stage.isUnderWay {
                        underWay(words.stage)
                    } else {
                        results(words)
                    }
                }
            }
        } foot: {
            VStack(alignment: .leading, spacing: 12) {
                if let problem = checks.problem { WorkProblem(text: problem) }
                buttons(words, isChoosing)
            }
        }
        .task { await checks.look() }
        // Each time they start, end or are out of date.
        .onChange(of: work?.checks) { _, _ in Task { await checks.look() } }
        .onDisappear { checks.stopChoosing() }
    }

    private var since: Date? { work?.checks?.at.flatMap(TimestampFormatter.parse) }

    // MARK: - What came out

    @ViewBuilder
    private func results(_ words: ChecksWords) -> some View {
        if let failure = words.firstFailure {
            VStack(alignment: .leading, spacing: 6) {
                Text((checks.list?.chosen.count ?? 0) > 1 ? Copy.Checks.firstFailure(in: failure.check) : Copy.Checks.firstFailure)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .accessibilityAddTraits(.isHeader)
                CodeLines(text: failure.text)
            }
            .padding(.horizontal, Sized.side)
            .padding(.top, 20)
        }
        if let list = checks.list, !list.chosen.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                // What failed comes first.
                ForEach(list.chosen.filter { $0.mark == .failed } + list.chosen.filter { $0.mark != .failed }) { row($0, title: words.title) }
                Rule()
                more(list)
            }
            .padding(.horizontal, Sized.side)
            .padding(.top, 20)
        }
    }

    @ViewBuilder
    private func row(_ check: Check, title: String) -> some View {
        let time = check.result?.seconds.map { DurationFormatter.short(seconds: $0) }
        VStack(alignment: .leading, spacing: 0) {
            WorkLine(
                mark: check.mark, title: check.name, note: check.words, isNoteCode: true,
                trailing: [check.outcome, check.outcome == nil ? nil : time].compactMap { $0 }.joined(separator: ", "), isStrong: true
            )
            // Not twice, where it is what the page says on top.
            if let explanation = check.result?.explanation, explanation != title {
                Text.marked(explanation, code: Sized.mono)
                    .type(Sized.note)
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.leading, WorkLine.indent)
                    .padding(.bottom, 10)
            }
            if let result = check.result, result.state == .failed, !result.failures.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(Array(result.failures.prefix(8).enumerated()), id: \.offset) { _, name in
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            StatusMark(kind: .failed, size: 10).alignmentGuide(.firstTextBaseline) { $0[.bottom] - 0.5 }
                            if let spot = FileSpot(name) {
                                FileLink(spot: spot) { Text(verbatim: name).type(Sized.mono).foregroundStyle(HG.ink) }
                            } else {
                                Text(verbatim: name).type(Sized.mono).foregroundStyle(HG.ink).textSelection(.enabled)
                            }
                        }
                    }
                    if result.failures.count > 8 {
                        Text(Copy.Checks.moreFailed(result.failures.count - 8)).type(Sized.note).foregroundStyle(HG.muted)
                    }
                }
                .padding(.leading, WorkLine.indent)
                .padding(.bottom, 6)
            }
            if let output = check.result?.output, !output.isEmpty {
                let isOpen = open == check.id
                let count = output.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline).count
                Button(isOpen ? Copy.Checks.hideOutput : Copy.Checks.showOutput(CountWords.lines(count))) { open = isOpen ? nil : check.id }
                    .plainButton()
                    .padding(.leading, WorkLine.indent)
                if isOpen {
                    OutputBox(text: output, limit: 60).padding(.bottom, 14)
                }
            }
        }
    }

    @ViewBuilder
    private func more(_ list: CheckList) -> some View {
        Toggle(isOn: Binding(get: { list.byItself }, set: { isOn in Task { await checks.runByThemselves(isOn, project: path) } })) {
            VStack(alignment: .leading, spacing: 2) {
                Text(Copy.Checks.byItself).type(Sized.row).foregroundStyle(HG.ink)
                Text(list.byItself ? Copy.Checks.byItselfOn : Copy.Checks.byItselfOff).type(Sized.note).foregroundStyle(HG.muted)
            }
            .fixedSize(horizontal: false, vertical: true)
        }
        .switchLook()
        .padding(.vertical, 8)
        Button(Copy.Checks.chooseOthers(list.checks.count - list.chosen.count)) { checks.startChoosing() }
            .plainButton()
    }

    // MARK: - While they run

    @ViewBuilder
    private func underWay(_ stage: ChecksWords.Stage) -> some View {
        let chosen = checks.list?.chosen ?? []
        if chosen.count > 1 {
            VStack(spacing: 0) {
                ForEach(chosen) { check in
                    WorkLine(mark: check.mark, title: check.name, trailing: check.outcome, hasRule: check.id != chosen.first?.id)
                }
            }
            .padding(.horizontal, Sized.side)
            .padding(.top, 12)
        }
        if stage == .running {
            let current = chosen.first { $0.result?.state == .running }
            LiveOutput(output: checks.socket.checkOutput, check: current?.id, before: CheckOutput.tidy(current?.result?.output ?? ""))
                .padding(.horizontal, Sized.side)
                .padding(.top, 16)
        }
    }

    // MARK: - Choosing

    private var choices: some View {
        VStack(spacing: 0) {
            ForEach(checks.list?.checks ?? []) { check in
                Toggle(isOn: isTicked(check.id)) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(check.name).type(Sized.strong).foregroundStyle(HG.ink)
                        Text(verbatim: check.words).type(Sized.mono).foregroundStyle(HG.muted)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                }
                .switchLook()
                .padding(.vertical, 10)
                .overlay(alignment: .top) { Rule() }
                .padding(.horizontal, Sized.side)
            }
            ownCommand(isAlone: false)
                .padding(.top, 16)
                .overlay(alignment: .top) { Rule().padding(.horizontal, Sized.side) }
        }
        .padding(.top, 20)
    }

    /// For what nobody could find in the files of the project.
    private func ownCommand(isAlone: Bool) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if !isAlone { Text(Copy.Checks.own).type(Sized.note).foregroundStyle(HG.muted).accessibilityHidden(true) }
            TextField(Copy.Checks.own, text: $checks.own, prompt: Text(verbatim: "make test").foregroundStyle(HG.dim), axis: .vertical)
                .textFieldStyle(.plain)
                .lineLimit(1...4)
                .type(Sized.mono)
                .foregroundStyle(HG.ink)
                .autocorrectionDisabled()
                #if os(iOS)
                .textInputAutocapitalization(.never)
                .keyboardType(.asciiCapable)
                #endif
                .padding(.horizontal, 14)
                .padding(.vertical, 12)
                .codeSurface()
        }
        .padding(.horizontal, Sized.side)
    }

    private func isTicked(_ id: String) -> Binding<Bool> {
        Binding {
            checks.ticked?.contains(id) == true
        } set: { isOn in
            var ticked = checks.ticked ?? []
            if isOn { ticked.insert(id) } else { ticked.remove(id) }
            checks.ticked = ticked
        }
    }

    // MARK: - What can be done

    @ViewBuilder
    private func buttons(_ words: ChecksWords, _ isChoosing: Bool) -> some View {
        if isChoosing {
            let hasChosen = checks.list?.chosen.isEmpty == false
            WorkButtons {
                if hasChosen { Button(Copy.Checks.cancel) { checks.stopChoosing() } }
            } main: {
                Button(checks.hasChoice || !hasChosen ? Copy.Checks.useThese : Copy.Checks.useNone) { Task { await checks.choose() } }
                    .mainButton(isFilled: !isQuiet)
                    .disabled(checks.isSending || !(checks.hasChoice || hasChosen))
            }
        } else {
            switch words.stage {
            case .looking, .choose:
                EmptyView()
            case .nothing:
                let again = Button(Copy.Checks.lookAgain) { Task { await checks.look() } }
                if checks.hasChoice {
                    WorkButtons { again } main: {
                        Button(Copy.Checks.useOwn) { Task { await checks.choose() } }.mainButton(isFilled: !isQuiet).disabled(checks.isSending)
                    }
                } else {
                    WorkButtons {} main: { again.mainButton(isFilled: false) }
                }
            case .waiting, .running:
                // The same word above the message box can also stop the agent.
                if work?.reason != .checking || !elsewhere.contains(.stop) {
                    WorkButtons {} main: {
                        Button(Copy.Checks.stop) { Task { await checks.stop() } }.mainButton(isFilled: false).disabled(checks.isSending)
                    }
                }
            case .notRun, .old:
                if !elsewhere.contains(.check) {
                    WorkButtons {} main: {
                        Button(Copy.Checks.run) { Task { await checks.run() } }.mainButton(isFilled: !isQuiet).disabled(checks.isSending)
                    }
                }
            case .stopped, .passed, .failed:
                if words.stage == .failed, let fix = work?.steps(on: .checks, besides: elsewhere).first {
                    WorkButtons { again } main: {
                        Button(fix.title) { onStep(fix) }.mainButton(isFilled: !isQuiet).disabled(running != nil)
                    }
                } else {
                    WorkButtons {} main: { again.mainButton(isFilled: false) }
                }
            }
        }
    }

    private var again: some View {
        Button(Copy.Checks.runAgain) { Task { await checks.run() } }.disabled(checks.isSending)
    }
}

/// What a running check prints. It stays at its end until someone scrolls up.
private struct LiveOutput: View {
    @ObservedObject var output: CheckOutput
    let check: String?
    /// What it had printed before this page was opened.
    let before: String

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var end = PageEnd()

    var body: some View {
        let blocks = (check ?? output.latest).flatMap { output.blocks[$0] } ?? []
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                if blocks.isEmpty {
                    line(before.isEmpty ? Copy.Checks.printsNothing : before, before.isEmpty ? HG.dim : HG.ink)
                }
                ForEach(blocks) { line($0.text, HG.ink) }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .standsAt(end)
        }
        .keeps(end)
        .frame(maxWidth: .infinity, minHeight: 120, maxHeight: .infinity)
        .overlay(alignment: .bottom) {
            if !end.isAtEnd {
                Button(Copy.Checks.toEnd) { end.go(animated: !reduceMotion) }
                    .mainButton(isFilled: false, size: .small)
                    .background { Capsule(style: .circular).fill(HG.background) }
                    .padding(.bottom, 10)
            }
        }
        .codeSurface()
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Checks.output)
    }

    private func line(_ text: String, _ color: Color) -> some View {
        Text(verbatim: text.isEmpty ? " " : text)
            .type(.monoSmall)
            .foregroundStyle(color)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}
