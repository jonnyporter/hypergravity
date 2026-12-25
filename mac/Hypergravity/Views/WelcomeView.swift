import SwiftUI

/// Shown once, before anything else: what the Mac does, what the phone does, and what makes
/// the two find each other. Nothing here is taken before one of the buttons is clicked.
struct WelcomeView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.holesRest) private var rests
    let onDone: (_ pairs: Bool) -> Void

    /// On from the beginning, as it is what most people need. It takes effect with the button.
    @State private var opensAtStart = true
    @State private var staysInMenuBar = true

    var body: some View {
        let hasPhone = !app.phones.isEmpty
        HStack(spacing: 52) {
            PhoneInOrbit().frame(width: 330, height: 330)
            VStack(alignment: .leading, spacing: 0) {
                Text("Made to be used with your phone")
                    .type(TypeStyle(face: .serif, size: 42, lineHeight: 1.08, tracking: -0.84))
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
                Text("This Mac does the work. From your phone you tell it what to do, follow it and approve what it wants to change. Your phone finds it only while Hypergravity is open here.")
                    .type(.macBody)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 12)
                    .padding(.bottom, 18)
                SwitchRow(title: MacWords.opensAtStart, note: MacWords.opensAtStartNote, isOn: $opensAtStart)
                SwitchRow(title: MacWords.staysInMenuBar, note: MacWords.staysInMenuBarNote, isOn: $staysInMenuBar)
                Rule()
                HStack(spacing: 10) {
                    if hasPhone {
                        Button("Done") { finish(pairs: false) }.buttonStyle(.macPill(height: 36)).keyboardShortcut(.defaultAction)
                        Button("Pair another phone") { finish(pairs: true) }.buttonStyle(.macPill(isFilled: false, height: 36))
                    } else {
                        Button("Pair your phone") { finish(pairs: true) }.buttonStyle(.macPill(height: 36)).keyboardShortcut(.defaultAction)
                        Button("Later") { finish(pairs: false) }.buttonStyle(.macPill(isFilled: false, height: 36))
                    }
                }
                .padding(.top, 20)
                Text("Both switches are in the settings too.")
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                    .padding(.top, 12)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.leading, 56)
        .padding(.trailing, 60)
        .padding(.top, 54)
        .padding(.bottom, 44)
        .frame(width: 920)
        .background(alignment: .leading) {
            WelcomeHole(rests: rests)
        }
        .clipped()
        .ignoresSafeArea()
        .windowLife()
        .macLook()
        .onAppear { staysInMenuBar = app.preferences.showsMenuBarItem }
    }

    private func finish(pairs: Bool) {
        // Nothing is taken away here from someone who has turned it on before.
        if opensAtStart != app.login.isOn { app.login.set(opensAtStart) }
        app.preferences.showsMenuBarItem = staysInMenuBar
        onDone(pairs)
    }
}

/// A phone going round the Mac's black hole.
private struct PhoneInOrbit: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var phase
    @Environment(\.holesRest) private var rests

    var body: some View {
        GeometryReader { proxy in
            let radius = min(proxy.size.width, proxy.size.height) / 2 - 22
            TimelineView(.animation(minimumInterval: 1 / 30, paused: reduceMotion || phase != .active || rests)) { context in
                // It stands at the upper right at first, and goes round once in 40 seconds.
                let turn = reduceMotion ? 0 : context.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 40) / 40
                let angle = (turn * 360 - 42) * .pi / 180
                ZStack {
                    Circle().strokeBorder(HG.dim, lineWidth: 1.5).frame(width: radius * 2, height: radius * 2)
                    PhoneMark().offset(x: cos(angle) * radius, y: sin(angle) * radius)
                }
                .frame(width: proxy.size.width, height: proxy.size.height)
            }
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

private struct PhoneMark: View {
    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 7, style: .continuous).fill(HG.background)
            RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(HG.ink, lineWidth: 2)
            Circle().fill(HG.dot).frame(width: 9, height: 9)
        }
        .frame(width: 25, height: 44)
    }
}

/// The black hole behind the welcome. Its light ends before the words begin.
struct WelcomeHole: View {
    var rests = false

    var body: some View {
        BlackHoleView(state: .opening, size: 520, framing: .open, touch: .turnAndRipple, isCovered: rests)
            .offset(x: -39)
            .mask(alignment: .leading) {
                LinearGradient(stops: [.init(color: .black, location: 0.66), .init(color: .clear, location: 0.97)], startPoint: .leading, endPoint: .trailing)
                    .frame(width: 436)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
    }
}
