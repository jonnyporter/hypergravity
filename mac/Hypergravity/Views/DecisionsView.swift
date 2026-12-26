import SwiftUI

struct DecisionsView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @State private var model: DecisionsModel
    @Observable final class Review {
        var rule: RuleDetailModel?
    }
    @State private var detail: Review

    init(client: APIClient, sessionIDs: Set<String>?, window: WindowModel, app: AppModel) {
        let detail = Review()
        _detail = State(initialValue: detail)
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
                detail.rule = RuleDetailModel(client: client, ruleID: id, device: .mac)
            }
        }, authenticate: { true }))
    }

    var body: some View {
        VStack(spacing: 0) {
            TopBar(hasRule: true) {
                Text(Copy.Decisions.title).type(.macBar)
                Spacer()
                Button("Close") { window.closeDecisions() } // words: draft
                    .buttonStyle(.macQuiet())
            }
            if let rule = detail.rule {
                RuleDetailView(
                    model: rule, onBack: { detail.rule = nil },
                    onEdit: { showFile($0.filePath) }, onOpenFile: showFile,
                    onOpenProject: { window.showProject($0) },
                    onDeleted: { detail.rule = nil }
                )
            } else {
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
        }
        .onDisappear { app.refresh() }
    }

    private func showFile(_ path: String) {
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
    }
}
