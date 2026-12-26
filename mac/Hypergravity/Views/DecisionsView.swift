import SwiftUI

struct DecisionsView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @State private var model: DecisionsModel

    init(client: APIClient, sessionIDs: Set<String>?, window: WindowModel, app: AppModel) {
        let generation = app.connectionGeneration
        _model = State(initialValue: DecisionsModel(client: client, sessionIDs: sessionIDs, isCurrent: {
            generation == app.connectionGeneration && app.isConnected
        }, review: { target in
            guard generation == app.connectionGeneration else { return }
            switch target {
            case let .sessionApproval(id, asks, _):
                window.show(id)
                if let approval = app.approval(for: id), approval.id == asks {
                    window.look(at: approval)
                }
            case let .session(id, _):
                window.show(id)
            case let .ruleDetail(id, _, _):
                window.showRules(id)
            }
        }, authenticate: { true }))
    }

    var body: some View {
        VStack(spacing: 0) {
            TopBar(hasRule: true) {
                Text(Copy.Decisions.title).type(.macBar)
                Spacer()
                Button(Copy.Screen.labelClose) { window.closeDecisions() } // words: draft
                    .buttonStyle(.macQuiet())
            }
            ScrollView {
                DecisionCards(model: model, close: window.closeDecisions)
                    .onAppear {
                        MacSpeechPlayback.shared.stop()
                        window.decisionModel = model
                    }
                    .onDisappear { if window.decisionModel === model { window.decisionModel = nil } }
                    .frame(maxWidth: 620)
                    .padding(24)
            }
        }
        .onDisappear { app.refresh() }
    }
}
