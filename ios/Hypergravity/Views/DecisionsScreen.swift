import SwiftUI

struct DecisionsScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @EnvironmentObject private var tipJar: TipJarManager
    @State private var model: DecisionsModel?
    @State private var remote = HeadphoneRemote()
    let sessionIDs: Set<String>?

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Decisions.title)
            if let issue = appState.connectionIssue, !appState.isConnected {
                OutOfReach(issue: issue)
            } else if let model {
                ScreenPage {
                    VStack(alignment: .leading, spacing: 20) {
                        DecisionCards(model: model)
                        if !model.queue.isEmpty {
                            Text(Copy.Decisions.headphonesHint).type(.small).foregroundStyle(HG.muted)
                        }
                    }
                    .padding(.horizontal, Space.side)
                    .padding(.vertical, 16)
                }
                .onAppear { remote.attach(model) }
                .onDisappear { remote.detach() }
                .id(ObjectIdentifier(model))
            } else {
                Text(Copy.Decisions.checking)
            }
        }
        .screen()
        .task(id: appState.pairingGeneration) {
            model?.close()
            model = nil
            guard let client = appState.apiClient else { return }
            let generation = appState.pairingGeneration
            model = DecisionsModel(client: client, sessionIDs: sessionIDs, isCurrent: {
                generation == appState.pairingGeneration && appState.isConnected
            }, review: { target in
                guard generation == appState.pairingGeneration else { return }
                switch target {
                case let .sessionApproval(id, asks?, _):
                    navigator.open(.approvalByID(sessionID: id, asksID: asks, requiresFaceID: true))
                case let .session(id, _), let .sessionApproval(id, nil, _):
                    navigator.openSession(id: id, in: appState, tipJar: tipJar)
                case let .ruleDetail(id, _, _):
                    navigator.open(.ruleDetail(id))
                }
            }, authenticate: {
                let check = FaceCheck(reason: RulesPhoneEntry.approvalFaceReason, noPasscode: RulesPhoneEntry.approvalNoPasscode, cachesResult: false)
                guard try await check.ask() else { return false }
                return appState.pairingGeneration == generation && appState.isConnected
            })
        }
    }
}
