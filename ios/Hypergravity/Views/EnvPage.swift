import LocalAuthentication
import SwiftUI

/// The names with values of a session's project. On the way this is the page one needs most.
struct EnvScreen: View {
    @ObservedObject var chat: ChatModel
    var only: String?

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Env.title).overlay(alignment: .bottom) { Rule() }
            EnvContent(chat: chat, only: only)
        }
        .screen()
    }
}

/// Hidden values come only after a look into the phone, and only as long as the page is open.
struct EnvContent: View {
    let chat: ChatModel
    var only: String?

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase
    @State private var face = FaceCheck()

    var body: some View {
        let files = PhoneFiles.of(chat.client), env = files.env(.session(chat.session.id))
        VStack(spacing: 0) {
            EnvNotices(env: env)
            ScrollView {
                EnvSections(env: env, only: only) { path, line in
                    Task { if (try? await face.ask()) == true { navigator.open(.chatFile(chat, path: path, line: line, isAsText: true)) } }
                }
                .frame(maxWidth: ScreenWidth.column)
                .frame(maxWidth: .infinity)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .background { EnvWatch(env: env, files: files) }
        .hiddenInPictures(true)
        .onAppear {
            env.keepsOld = false
            env.mayShow = { [face] in try await face.ask() }
            env.load()
        }
        .onDisappear(perform: { forget(env) })
        .onChange(of: scenePhase) { _, phase in if phase == .background { forget(env) } }
    }

    private func forget(_ env: EnvWork) {
        env.hide()
        face.forget()
    }
}

/// Asks for the face, the finger or the code of the phone, optionally cached while a page stays open.
@MainActor
final class FaceCheck {
    static func confirmHook() async throws -> Bool {
        try await FaceCheck(reason: NotificationCopy.faceReason, noPasscode: NotificationCopy.noPasscode,
                            cachesResult: false).ask()
    }

    private let gate: FaceCheckGate

    init(
        reason: String = Copy.Env.faceReason,
        noPasscode: String = Copy.Env.noPasscode,
        cachesResult: Bool = true
    ) {
        self.gate = FaceCheckGate(
            reason: reason,
            noPasscodeMessage: noPasscode,
            cachesResult: cachesResult,
            canEvaluate: {
                LAContext().canEvaluatePolicy(.deviceOwnerAuthentication, error: nil)
            },
            evaluate: { prompt in
                let context = LAContext()
                // Whoever puts the question away sees nothing, and needs no word about it.
                return (try? await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: prompt)) ?? false
            }
        )
    }

    func ask() async throws -> Bool { try await gate.ask() }

    func forget() { gate.forget() }
}

extension View {
    /// The system takes a picture of the app when one leaves it. There are no keys in that.
    func hiddenInPictures(_ isOn: Bool) -> some View { modifier(Hidden(isOn: isOn)) }
}

private struct Hidden: ViewModifier {
    let isOn: Bool
    @Environment(\.scenePhase) private var scenePhase

    func body(content: Content) -> some View {
        content.overlay { if isOn, scenePhase != .active { HG.background.ignoresSafeArea() } }
    }
}
