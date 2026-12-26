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
        if let text = app.login.state == .needsApproval ? Copy.Screen.labelMacosRequiresApprovalUnderLoginItems : app.login.problem {
            HStack(spacing: 12) {
                Text(text)
                    .type(.macNote)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Button(Copy.Screen.labelOpenLoginItems) { app.login.openSettings() }
                    .buttonStyle(.macPill(isFilled: false, height: 28))
            }
            .padding(.bottom, 10)
        }
    }
}

/// On the first screen, only when a phone is paired, until it is turned on or put away.
struct ReachHint: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if !app.phones.isEmpty, !app.login.isOn, !app.preferences.hidesReachHint {
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 16) {
                    Text(Copy.Screen.labelYourPhoneCanReachThisMacOnly)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if app.login.state == .off {
                        Button(MacWords.opensAtStart) { app.login.set(true) }
                            .buttonStyle(.macPill(isFilled: false))
                    }
                    CloseButton(label: Copy.Screen.labelDismiss) { app.preferences.hidesReachHint = true }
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
