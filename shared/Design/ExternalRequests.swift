import SwiftUI

/// One entry point on the home screen and in the sidebar, even without an open session.
struct ExternalRequests: View {
    let requests: [ExternalAgentRequest]
    let client: APIClient
    let refresh: () -> Void
    @State private var showing = false

    var body: some View {
        Button {
            showing = true
        } label: {
            Text(Copy.Screen.labelExternalAgentRequests("\(requests.count)")) // words: draft
                .type(.small).foregroundStyle(HG.accentText)
        }
        .buttonStyle(.plain)
        .sheet(isPresented: $showing) {
            VStack(spacing: 16) {
                HStack {
                    Text(Copy.Screen.labelExternalAgents).type(Sized.strong) // words: draft
                    Spacer()
                    Button(Copy.Screen.labelDone) { showing = false } // words: draft
                }
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        ForEach(requests) { request in
                            ExternalRequestRow(request: request, client: client, refresh: refresh)
                        }
                    }
                }
            }
            .padding(20)
            #if os(macOS)
            .frame(width: 460, height: 420)
            #endif
        }
    }
}

private struct ExternalRequestRow: View {
    let request: ExternalAgentRequest
    let client: APIClient
    let refresh: () -> Void
    @State private var answer = ""
    @State private var confirming = false
    @State private var sending = false
    @State private var problem: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Divider()
            Text(verbatim: request.projectPath).type(.monoSmall).foregroundStyle(.secondary)
            Text(verbatim: request.prompt)
            switch request.kind {
            case .askPerson:
                ForEach(request.options.indices, id: \.self) { index in
                    Button { answer = request.options[index] } label: {
                        Text(verbatim: request.options[index])
                    }
                }
                TextField(Copy.Screen.labelYourAnswer, text: $answer, axis: .vertical) // words: draft
                Button(Copy.Screen.labelSendAnswer) { send(.answer(answer)) } // words: draft
                    .disabled(answer.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || answer.count > 20000)
            case .bringIn:
                if let message = request.message { Text(verbatim: message).foregroundStyle(.secondary) }
                HStack {
                    Button(Copy.Screen.labelDecline) { send(.reject) } // words: draft
                    Button(Copy.Screen.labelMerge) { confirming = true } // words: draft
                        .disabled(request.sessionID?.isEmpty != false)
                        .confirmationDialog(Copy.Screen.labelMergeThisWork, isPresented: $confirming, titleVisibility: .visible) { // words: draft
                            Button(Copy.Screen.labelMerge2, role: .destructive) { send(.approve) } // words: draft
                        } message: {
                            Text(verbatim: request.projectPath + "\n" + request.prompt)
                        }
                }
            }
            if let problem { Text(verbatim: problem).foregroundStyle(HG.bad) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .disabled(sending)
    }

    private func send(_ reply: ExternalAgentRequest.Reply) {
        guard !sending else { return }
        sending = true
        problem = nil
        Task {
            do {
                try await client.resolveExternal(request, with: reply)
            } catch {
                problem = error.localizedDescription
                sending = false
            }
            refresh()
        }
    }
}
