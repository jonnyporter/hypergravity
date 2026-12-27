import SwiftUI

/// While nobody can work, this stands in place of the starting points: the plans that people have already, and a free
/// model. One of them is enough, and what stands in the box waits for it.
struct WaysToStart<Model: View>: View {
    let plans: [StartPage.Plan]
    let nearest: StartPage.Nearest?
    var client: APIClient?
    /// Both say what went wrong, if something did.
    let signIn: (String) async -> String?
    let stop: (String) async -> String?
    let lookAgain: () async -> Void
    /// The free model, or how far it is.
    @ViewBuilder let model: Model

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.StartPage.choice(isAskedHere: plans.contains { $0.agent.help() == .answer }))
                .type(Sized.row)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 10)
            ForEach(plans) { plan in
                WayRow(
                    plan: plan, isFilled: nearest == .plan(plan.id), client: client,
                    signIn: { await signIn(plan.id) }, stop: { await stop(plan.id) }, lookAgain: lookAgain
                )
                .overlay(alignment: .top) { Rule() }
            }
            model.overlay(alignment: .top) { Rule() }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// "ChatGPT", what is missing, and the one button that helps.
struct WayRow: View {
    let plan: StartPage.Plan
    let isFilled: Bool
    var client: APIClient?
    let signIn: () async -> String?
    let stop: () async -> String?
    let lookAgain: () async -> Void

    @State private var install = AgentInstall()
    @State private var refusal: String?
    @State private var isBusy = false
    @State private var showsOutput = false
    @State private var isAnswering = false

    /// Signing in has a page or a code of its own, or a command where its program knows no other way. What is wrong with
    /// one that is there needs more than a line, too.
    private var needsMore: Bool {
        if case .copy = plan.agent.help() { return true }
        return plan.agent.signIn != nil || [.tooOld, .problem].contains(plan.agent.state)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if needsMore {
                Text(verbatim: plan.name).type(Sized.strong).foregroundStyle(HG.ink)
                AgentSetup(agent: plan.agent, client: client, isFilled: isFilled, signIn: signIn, stop: stop, lookAgain: lookAgain)
            } else {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 16) {
                        words.frame(maxWidth: .infinity, alignment: .leading)
                        action
                    }
                    VStack(alignment: .leading, spacing: 10) {
                        words
                        action.frame(maxWidth: .infinity, alignment: .trailing)
                    }
                }
                if let problem {
                    Text(verbatim: problem)
                        .type(Sized.note)
                        .foregroundStyle(HG.bad)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if showsOutput, !install.output.isEmpty { output }
                if isAnswering, let client {
                    SignInQuestions(agent: plan.agent, client: client, lookAgain: lookAgain) { why in
                        isAnswering = false
                        refusal = why
                    }
                }
            }
        }
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .task(id: plan.agent.state == .missing) {
            guard plan.agent.state == .missing, let client else { return }
            await install.pickUp(plan.id, client, then: lookAgain)
        }
    }

    private var words: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(verbatim: plan.name).type(Sized.strong).foregroundStyle(HG.ink)
            Text(install.isRunning ? Copy.StartPage.installing(plan.agent.name) : plan.note())
                .type(Sized.note)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder
    private var action: some View {
        if install.isRunning {
            HStack(spacing: 12) {
                detailsButton
                ProgressView().controlSize(.small)
            }
            .fixedSize()
        } else {
            HStack(spacing: 12) {
                if install.hasFailed { detailsButton }
                switch plan.agent.state {
                case .missing where client != nil && plan.agent.install != nil:
                    button(install.hasFailed ? Copy.Agents.tryAgain : Copy.Install.install, about: plan.agent.name) {
                        guard let client else { return nil }
                        await install.start(plan.id, client, then: lookAgain)
                        return nil
                    }
                case .signedOut where plan.agent.help() == .signIn:
                    button(Copy.Agents.signIn, about: plan.name, signIn)
                case .signedOut where plan.agent.help() == .answer && client != nil && !isAnswering:
                    button(Copy.Agents.signIn, about: plan.name) {
                        isAnswering = true
                        return nil
                    }
                default:
                    EmptyView()
                }
            }
            .fixedSize()
        }
    }

    private func button(_ title: String, about name: String, _ act: @escaping () async -> String?) -> some View {
        Button(title) {
            isBusy = true
            Task {
                refusal = await act()
                isBusy = false
            }
        }
        .mainButton(isFilled: isFilled, size: .small)
        .disabled(isBusy)
        .accessibilityLabel(Copy.Phrase.modelAction(title, name))
    }

    private var detailsButton: some View {
        Button(showsOutput ? Copy.StartPage.hideDetails : Copy.StartPage.showDetails) { showsOutput.toggle() }
            .plainButton()
    }

    private var problem: String? {
        if let said = refusal ?? install.refusal { return said }
        return install.hasFailed ? Copy.StartPage.notInstalled(plan.agent.name, because: install.lastLine) : nil
    }

    private var output: some View {
        ScrollView {
            Text(verbatim: install.output)
                .type(Sized.mono)
                .foregroundStyle(HG.muted)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
        }
        .defaultScrollAnchor(.bottom)
        .frame(maxHeight: 180)
        .codeSurface()
        .accessibilityLabel(Copy.Terminal.title)
    }
}

/// A model that fits this Mac: its name, how large it is, how long that takes, and one button. Then how far it is.
struct FreeModel: View {
    let work: ModelsWork
    /// Why none could be looked up.
    var error: Error?
    let isFilled: Bool
    /// Every model there is.
    let more: () -> Void
    let open: (ModelInfo) -> Void
    let get: (_ repo: String, _ variant: String?) async -> Void
    let run: (ModelsWork.Offer) async -> Void
    let openPage: (URL) -> Void
    /// Where the Mac lets it read a drive.
    var openSetting: (() -> Void)?

    private static func downloading(_ work: ModelsWork) -> [ModelInfo] { work.rows.filter { $0.state == .downloading } }

    private static func offer(_ work: ModelsWork, _ error: Error?) -> SuggestedModelRow? {
        if error != nil, work.settings?.runWith == .lmstudio { return nil }
        if work.suggested.isEmpty, error == nil, !work.hasLoaded || work.isLoadingSuggested { return nil }
        return SuggestedModelRow.make(offers: work.suggested, line: work.suggestedLine, error: error)
    }

    static func isComing(_ work: ModelsWork?) -> Bool { work.map { !downloading($0).isEmpty } ?? false }

    /// Whether its button is the next step for somebody without a plan.
    static func isOffered(_ work: ModelsWork?, error: Error? = nil) -> Bool {
        guard let work, downloading(work).isEmpty, case let .offer(_, _, _, _, action?) = offer(work, error), case .get = action else { return false }
        return true
    }

    var body: some View {
        let downloading = Self.downloading(work)
        // Somebody whose models lie on a drive has one already.
        let places = ModelListNotice.make(modelsCount: work.rows.count, places: work.listedPlaces, usesLMStudio: false, lmStudioOnline: true)
        VStack(alignment: .leading, spacing: 0) {
            if places.hasPlaceIssues { ModelPlacesNoticeView(notice: places, onOpenSetting: openSetting).padding(.vertical, 12) }
            if let problem = work.problem { line(problem) { work.dismissProblem() }.padding(.vertical, 12) }
            if !downloading.isEmpty {
                ForEach(downloading) { row($0) }
            } else {
                switch Self.offer(work, error) {
                case let .offer(_, name, note, _, action): offer(name, note, action)
                case let .unavailable(line): offer(nil, line, nil)
                case nil: EmptyView()
                }
            }
            if let line = StartPage.tooLarge(work.rows) {
                Text(verbatim: line).type(Sized.note).foregroundStyle(HG.dim).fixedSize(horizontal: false, vertical: true).padding(.bottom, 12)
            }
        }
    }

    private func offer(_ name: String?, _ note: String, _ action: OfferAction?) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 16) {
                    words(name, note).frame(maxWidth: .infinity, alignment: .leading)
                    buttons(name, action)
                }
                VStack(alignment: .leading, spacing: 10) {
                    words(name, note)
                    buttons(name, action).frame(maxWidth: .infinity, alignment: .trailing)
                }
            }
            if case let .get(repo, variant) = action, let problem = work.problem(forOffer: repo, variant: variant), !problem.isEmpty {
                line(problem) { work.dismissOfferProblem(for: repo, variant: variant) }
            }
        }
        .padding(.vertical, 12)
    }

    private func line(_ problem: String, dismiss: @escaping () -> Void) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(verbatim: problem)
                .type(Sized.note)
                .foregroundStyle(HG.bad)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            IconButton(.close, Copy.Agents.dismiss, size: Sized.iconSmall, action: dismiss)
                .atEdge(.trailing, of: Sized.iconSmall)
                // A cross has no line to stand on, its middle belongs to the first line of the text.
                .alignmentGuide(.firstTextBaseline) { $0[VerticalAlignment.center] + 4 }
                .padding(.vertical, -6)
        }
    }

    private func words(_ name: String?, _ note: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            if let name { Text(verbatim: name).type(Sized.strong).foregroundStyle(HG.ink) }
            Text(verbatim: note).type(Sized.note).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityElement(children: .combine)
    }

    private func buttons(_ name: String?, _ action: OfferAction?) -> some View {
        HStack(spacing: 12) {
            if work.supportsLocalModels || !work.hasLoaded {
                Button(Copy.FirstStart.moreModels, action: more).plainButton()
            }
            if let action {
                Button(action.title) {
                    switch action {
                    case let .openPage(page): openPage(page)
                    case let .get(repo, variant): Task { await get(repo, variant) }
                    }
                }
                .mainButton(isFilled: isFilled, size: .small)
                .disabled(isStarting(action))
                .accessibilityLabel(Copy.Phrase.modelAction(action.title, name ?? ""))
            }
        }
        .fixedSize()
    }

    private func isStarting(_ action: OfferAction) -> Bool {
        guard case let .get(repo, variant) = action else { return false }
        return work.startingOffers.contains(ModelsWork.offerKey(repo: repo, variant: variant))
    }

    private func row(_ model: ModelInfo) -> some View {
        let offers = work.offers(for: model).filter {
            // A setting of the Mac opens there, not on the phone.
            if case .openAccessSetting = $0 { return AgentInfo.Device.this == .mac }
            return true
        }
        // Its line says how large it is.
        var shown = model
        shown.sizeBytes = 0
        return ModelListRow(
            model: shown, download: work.download(for: model), offers: offers,
            disabledOffers: Set(offers.filter { !work.canRun($0) }), problem: work.problem(for: model), hasRule: false, nameType: Sized.strong,
            onOpen: { open(model) },
            onOffer: { offer in Task { await run(offer) } },
            onDismissProblem: { work.dismissProblem(for: model.id) }
        )
        .padding(.vertical, 3)
    }
}

/// What helps to begin leaves once somebody writes. Its place stays, so nothing jumps.
struct StepsBack: ViewModifier {
    let isBack: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func body(content: Content) -> some View {
        content
            .opacity(isBack ? 0 : 1)
            .disabled(isBack)
            .accessibilityHidden(isBack)
            .animation(reduceMotion ? nil : .easeOut(duration: 0.18), value: isBack)
    }
}
