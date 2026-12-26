import LocalAuthentication
import SwiftUI

/// The names with values of a session's project. On the way this is the page one needs most.
struct EnvScreen: View {
    @ObservedObject var chat: ChatModel

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Env.title).overlay(alignment: .bottom) { Rule() }
            EnvContent(chat: chat)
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

/// Asks for the face, the finger or the code of the phone, once for as long as a page is open.
@MainActor
final class FaceCheck {
    private struct NoCode: LocalizedError { var errorDescription: String? { Copy.Env.noPasscode } }
    private var isKnown = false

    func ask() async throws -> Bool {
        if isKnown { return true }
        let context = LAContext()
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: nil) else { throw NoCode() }
        // Whoever puts the question away sees nothing, and needs no word about it.
        isKnown = (try? await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: Copy.Env.faceReason)) ?? false
        return isKnown
    }

    func forget() { isKnown = false }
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
