import SwiftUI

/// The switch that makes Hypergravity open with the Mac. It stands wherever the phone is the
/// subject, since the phone finds nobody while Hypergravity is closed.
struct OpenAtStartRow: View {
    @Environment(AppModel.self) private var app
    var hasRule = true

    var body: some View {
        let login = app.login
        VStack(alignment: .leading, spacing: 0) {
            SwitchRow(
                title: MacWords.opensAtStart,
                note: MacWords.opensAtStartNote,
                hasRule: hasRule,
                isOn: Binding(get: { login.isOn }, set: { login.set($0) })
            )
            LoginTrouble()
        }
        .followsLogin()
    }
}

/// What macOS still wants, with the way there.
struct LoginTrouble: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if let text = app.login.state == .needsApproval ? "macOS wants a yes from you first, under Login Items." : app.login.problem {
            HStack(spacing: 12) {
                Text(text)
                    .type(.macNote)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Button("Open Login Items") { app.login.openSettings() }
                    .buttonStyle(.macPill(isFilled: false, height: 28))
            }
            .padding(.bottom, 10)
        }
    }
}

/// On the first screen, until it is turned on or put away.
struct ReachHint: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if !app.login.isOn, !app.preferences.hidesReachHint {
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 16) {
                    Text("Your phone reaches this Mac only while Hypergravity is open here.")
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if app.login.state == .off {
                        Button(MacWords.opensAtStart) { app.login.set(true) }
                            .buttonStyle(.macPill(isFilled: false))
                    }
                    CloseButton(label: "Put away") { app.preferences.hidesReachHint = true }
                }
                LoginTrouble().padding(.top, 6)
            }
            .padding(.leading, 4)
            .followsLogin()
        }
    }
}

private struct FollowsLogin: ViewModifier {
    @Environment(AppModel.self) private var app

    func body(content: Content) -> some View {
        content
            .onAppear { app.login.look() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in app.login.look() }
    }
}

extension View {
    /// Reads the answer again when the view appears and when the app comes back to the front.
    func followsLogin() -> some View { modifier(FollowsLogin()) }
}
