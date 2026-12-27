import SwiftUI

struct DecisionCards: View {
    @Bindable var model: DecisionsModel
    var close: () -> Void = {}
    @FocusState private var enteringAnswer: Bool
    @FocusState private var cardFocused: Bool
    @Environment(\.scenePhase) private var phase

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            if let problem = model.problem {
                Text(problem).foregroundStyle(HG.bad)
                Button(Copy.Screen.labelTryAgain) { Task { await model.refresh() } } // words: draft
            }
            if model.busy {
                ProgressView(Copy.Decisions.checking)
            }
            if let item = model.queue.current {
                Text(model.queue.summaryLine).foregroundStyle(HG.muted)
                Rule()
                HStack {
                    Text(verbatim: item.projectLabel)
                    Spacer()
                    if let index = model.queue.indexLabel { Text(index) }
                }.foregroundStyle(HG.muted)
                Text(item.title).type(.headline)
                // Commands in the line are set as code, not between signs.
                Text.marked(item.line, code: Sized.mono)
                if !item.proof.text.isEmpty && !item.line.contains(item.proof.text) {
                    Text(verbatim: item.proof.text).type(.monoSmall).textSelection(.enabled)
                }
                if let note = item.proof.note { Text(note).foregroundStyle(HG.muted) }
                if let reason = item.mustReadReason { Text(reason).foregroundStyle(reason == Copy.Decisions.mustReadChanges ? HG.muted : HG.bad) }
                if let prompt = model.confirmation {
                    Text(prompt)
                }
                controls(item)
                    .disabled(!model.ready || model.busy)
                if !model.queue.upNextPreview.isEmpty {
                    Rule()
                    Text(Copy.Decisions.upNext).foregroundStyle(HG.muted)
                    ForEach(model.queue.upNextPreview) { next in
                        Text(next.title).lineLimit(2)
                    }
                    if model.queue.upNextOverflowCount > 0 {
                        Text(Copy.Decisions.andMore(model.queue.upNextOverflowCount))
                    }
                }
            } else if !model.busy && model.problem == nil {
                Text(Copy.Decisions.empty)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .foregroundStyle(HG.ink)
        #if os(macOS)
        .type(.macBody)
        .buttonStyle(.macQuiet(HG.accentText))
        .focusable()
        .focused($cardFocused)
        .focusEffectDisabled()
        .onAppear { cardFocused = true }
        .onKeyPress { key in
            guard !enteringAnswer, !model.busy, key.modifiers.intersection([.control, .option, .command, .shift]).isEmpty, key.phase == .down, model.ready,
                  let item = model.queue.current else { return .ignored }
            switch key.key {
            case .escape: close()
            case .leftArrow: model.move(back: true)
            case .rightArrow: model.move()
            case .space: model.read()
            default: return letter(key.characters.lowercased(), item)
            }
            return .handled
        }
        #else
        .type(.body)
        .buttonStyle(.quiet(HG.accentText))
        #endif
        .task { await model.refresh() }
        .onDisappear { model.close() }
        .onChange(of: phase) { _, state in
            if state != .active { model.silence() }
        }
        .onChange(of: model.queue.current) { _, _ in enteringAnswer = false }
    }

    #if os(macOS)
    private func letter(_ value: String, _ item: DecisionItem) -> KeyPress.Result {
        switch value {
        case "y" where item.canDecide && item.actions.contains(where: { $0.name == "allow" }):
            model.choose("allow", on: item)
        case "n":
            guard let deny = item.actions.first(where: { ["refuse", "deny"].contains($0.name) }) else { return .ignored }
            model.choose(deny.name, on: item)
        case "l": model.choose("later", on: item)
        case "s": model.move()
        case "r": model.read()
        case "v": model.voice()
        case "1", "2", "3":
            guard let n = Int(value), item.isQuestion, item.options.indices.contains(n - 1) else {
                return .ignored
            }
            model.reply(item.options[n - 1], on: item)
        default: return .ignored
        }
        return .handled
    }
    #endif

    @ViewBuilder private func controls(_ item: DecisionItem) -> some View {
        if item.canDecide && item.isQuestion {
            ForEach(item.options.indices, id: \.self) { i in
                choice(item.options[i], filled: i == 0) { model.reply(item.options[i], on: item) }
            }
            if item.allowCustom {
                HStack(alignment: .bottom, spacing: 8) {
                    TextField(Copy.Screen.labelAnswer, text: $model.answer, axis: .vertical) // words: draft
                        .focused($enteringAnswer)
                    SendButton(isFilled: item.options.isEmpty) { model.reply(model.answer, on: item, custom: true) }
                        .disabled(model.answer.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
        } else {
            #if os(macOS)
            // What can be done stands in one row, as above the message box.
            HStack(spacing: 10) { decisions(item) }
            #else
            decisions(item)
            #endif
        }
        ViewThatFits {
            HStack(spacing: 16) { navigation(item) }
            VStack(alignment: .leading) { navigation(item) }
        }
        HStack(spacing: 16) {
            Button(model.reading ? Copy.Speaking.stopReading : Copy.Speaking.readAloud, .speak) { model.read() }
            Button(model.listening ? Copy.Speaking.listeningForAnswer : Copy.Decisions.voiceAnswer, .dictate) { model.voice() }
        }
    }

    @ViewBuilder private func decisions(_ item: DecisionItem) -> some View {
        if item.requiresReview || item.actions.isEmpty {
            choice(Copy.Decisions.review, filled: true) { model.choose("review", on: item) }
        }
        ForEach(item.actions.indices, id: \.self) { i in
            let action = item.actions[i]
            if item.canDecide || ["refuse", "deny", "stop"].contains(action.name) {
                choice(action.title, filled: item.canDecide && i == 0 && !action.isQuiet) {
                    model.choose(action.name, on: item)
                }
            }
        }
    }

    @ViewBuilder private func navigation(_ item: DecisionItem) -> some View {
        if item.sessionID != nil {
            Button(Copy.Decisions.later) { model.choose("later", on: item) }
        }
        if model.queue.count > 1 {
            Button(Copy.Decisions.putAside) { model.move() }
        }
        if item.canDecide && !item.actions.isEmpty || item.isQuestion && item.canDecide {
            Button(item.isRuleStep ? Copy.Decisions.review : Copy.Decisions.openSession) {
                model.choose("review", on: item)
            }
        }
    }

    private func choice(_ title: String, filled: Bool, action: @escaping () -> Void) -> some View {
        Button(title, action: action)
            #if os(macOS)
            .buttonStyle(.macPill(isFilled: filled))
            #else
            .buttonStyle(.pill(filled ? .filled : .outlined))
            #endif
    }
}
