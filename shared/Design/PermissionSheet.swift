import SwiftUI

extension AccessItem {
    var title: String {
        switch self {
        case .desktop: Copy.Permissions.desktop
        case .documents: Copy.Permissions.documents
        case .downloads: Copy.Permissions.downloads
        case .drives: Copy.Permissions.drives
        case .accessibility: Copy.Permissions.accessibility
        case .screen: Copy.Permissions.screen
        case .network: Copy.Permissions.network
        case .login: Copy.Permissions.login
        case .awake: Copy.Permissions.awake
        case .notifications: Copy.Permissions.notifications
        case .microphone: Copy.Permissions.microphone
        case .speech: Copy.Permissions.speech
        case .disk: Copy.Permissions.disk
        }
    }

    var page: (Icon, String, String, String) {
        switch self {
        case .desktop, .documents, .downloads, .drives:
            (.folder, Copy.Permissions.files, Copy.Permissions.filesNote, Copy.Permissions.allow)
        case .accessibility:
            (.point, Copy.Permissions.apps, Copy.Permissions.appsNote, Copy.Permissions.settings)
        case .screen:
            (.capture, Copy.Permissions.windows, Copy.Permissions.windowsNote, Copy.Permissions.settings)
        case .network:
            (.phone, Copy.Permissions.reach, Copy.Permissions.reachNote, Copy.Permissions.allow)
        case .login:
            (.mac, Copy.Permissions.login, Copy.Permissions.loginNote, Copy.Permissions.turnOn)
        case .awake:
            (.moon, Copy.Permissions.reachable, Copy.Permissions.awakeNote, Copy.Permissions.keep)
        case .notifications:
            (.bell, Copy.Permissions.alerts, Copy.Permissions.alertsNote, Copy.Permissions.allow)
        case .microphone, .speech:
            (.dictate, Copy.Permissions.talk, Copy.Permissions.voiceNote, Copy.Permissions.allow)
        case .disk:
            (.lock, title, Copy.Permissions.diskNote, Copy.Permissions.settings)
        }
    }

    func action(in report: AccessReport) -> String {
        report.settings.contains(self) ? Copy.Permissions.settings : page.3
    }
}

struct MacPermissionNote: View {
    let report: AccessReport

    var interacted: () -> Void = {}
    @State private var expanded = false

    var summary: String {
        let missing = report.remoteMissing
        let names = missing.prefix(2).map(\.title).joined(separator: ", ")
        if missing.count > 2 { return Copy.Permissions.more(String(names), String(missing.count - 2)) }
        return Copy.Permissions.missing(String(names))
    }

    var body: some View {
        if !report.remoteMissing.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                Button {
                    interacted()
                    expanded.toggle()
                } label: {
                    HStack {
                        Text(summary).type(.small).fixedSize(horizontal: false, vertical: true)
                        IconView(expanded ? .up : .down, size: 16)
                    }
                    .frame(minHeight: 44)
                }
                .buttonStyle(.plain).foregroundStyle(HG.muted)
                if expanded {
                    ForEach(report.remote, id: \.self) { item in
                        HStack {
                            Text(item.title).type(.small)
                            Spacer()
                            if report[item] {
                                IconView(.check, size: 18, color: HG.accent).accessibilityLabel(Copy.Permissions.allowed)
                            } else {
                                Text(Copy.Permissions.notAllowed).type(.label).foregroundStyle(HG.muted)
                            }
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
            }
        }
    }
}

struct PermissionRows: View {
    let guide: PermissionGuide
    var interacted: () -> Void = {}
    var only: Set<AccessItem>?
    var stopKeepingAwake: (() -> Void)?
    private var rowHeight: CGFloat { guide.report.listed.contains(.disk) ? 32 : 48 }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(guide.report.listed.filter { only?.contains($0) ?? true }, id: \.self) { item in
                HStack {
                    Text(item.title).type(.small).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 4)
                    if item == .awake, guide.report[item], let stopKeepingAwake {
                        Button(Copy.Permissions.turnOff, action: stopKeepingAwake)
                            .buttonStyle(.plain).foregroundStyle(HG.muted)
                            .accessibilityLabel(Copy.Permissions.turnOffNote)
                    } else if guide.report[item] {
                        IconView(.check, size: 18, color: HG.accent)
                            .accessibilityLabel(Copy.Permissions.allowed)
                    } else {
                        let action = item.action(in: guide.report)
                        Button {
                            interacted()
                            guide.allow([item], advance: false)
                        } label: {
                            Text(action).type(.label).multilineTextAlignment(.trailing)
                                .frame(minWidth: 44, minHeight: rowHeight, alignment: .trailing)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain).foregroundStyle(HG.accent)
                        .accessibilityLabel(action == Copy.Permissions.allow ? Copy.Permissions.allowItem(item.title) : action)
                        .disabled(guide.busy)
                    }
                }
                .frame(minHeight: rowHeight)
                .accessibilityElement(children: .combine)
                if item == .disk {
                    Text(item.page.2).type(.label).foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .foregroundStyle(HG.ink)
    }
}

struct PermissionSheet: View {
    let guide: PermissionGuide
    var mac: AccessReport = AccessReport()
    var interacted: () -> Void = {}
    var review = false
    let close: () -> Void
    private var appName: String { guide.waiting == .login ? Copy.Permissions.app : Copy.Permissions.hands }
    @AccessibilityFocusState private var focused: Bool

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Spacer()
                Button(action: finish) {
                    IconView(.close, size: 18).frame(width: 44, height: 44).contentShape(Rectangle())
                }
                .buttonStyle(.plain).accessibilityLabel(Copy.Permissions.close)
            }
            GeometryReader { space in
                ScrollView {
                    VStack(spacing: 18) {
                        if !guide.ready {
                            ProgressView()
                        } else if !review, let step = guide.remaining.first, let first = step.first {
                            let (icon, title, note, _) = first.page
                            let action = step.contains(where: guide.report.settings.contains)
                                ? Copy.Permissions.settings : first.page.3
                            IconView(icon, size: 48, color: HG.accent).accessibilityHidden(true)
                            heading(title)
                            if guide.waiting != nil {
                                HStack {
                                    #if os(macOS)
                                    if let url = Bundle(for: PermissionGuide.self).url(forResource: "AppIcon-Default", withExtension: "png"),
                                       let icon = NSImage(contentsOf: url) {
                                        Image(nsImage: icon).resizable().frame(width: 32, height: 32).accessibilityHidden(true)
                                    }
                                    #endif
                                    Text(appName).type(.rowStrong)
                                }
                            }
                            Text(guide.waiting == nil ? note : Copy.Permissions.switchOn(String(appName))).type(.body).foregroundStyle(HG.muted)
                                .multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
                            ViewThatFits(in: .horizontal) {
                                HStack(spacing: 20) { choices(step, action) }.fixedSize()
                                VStack { choices(step, action) }
                            }
                            .padding(.top, 10)
                            Text(Copy.Permissions.left(String(guide.remaining.count)))
                                .type(.label).foregroundStyle(HG.dim)
                        } else {
                            heading(Copy.Permissions.title)
                            PermissionRows(guide: guide, interacted: interacted)
                            MacPermissionNote(report: mac, interacted: interacted)
                            Button(review ? Copy.Screen.labelDone : Copy.Permissions.begin, action: finish)
                                .buttonStyle(.pill(height: 44, fillsWidth: false))
                                .keyboardShortcut(.defaultAction)
                        }
                    }
                    .padding(.horizontal, 30).padding(.bottom, 30)
                    .frame(maxWidth: .infinity, minHeight: space.size.height)
                }
                .id(review ? nil : guide.remaining.first)
            }
        }
        .background(HG.background).foregroundStyle(HG.ink)
        .onDisappear { guide.cancel() }
    }

    private func finish() {
        interacted()
        close()
    }

    private func heading(_ title: String) -> some View {
        Text(title).type(.title).multilineTextAlignment(.center)
            .accessibilityAddTraits(.isHeader).accessibilityFocused($focused)
            .onAppear { focused = true }
    }

    @ViewBuilder private func choices(_ step: [AccessItem], _ action: String) -> some View {
        Button(guide.waiting == nil ? action : Copy.Permissions.reopen) {
            interacted()
            if guide.waiting != nil { guide.reopen() }
            else { guide.allow(step, advance: true) }
        }
            .buttonStyle(.pill(height: 44, fillsWidth: false))
            .keyboardShortcut(.defaultAction).disabled(guide.busy && guide.waiting == nil)
        Button {
            interacted()
            guide.skip(step)
        } label: {
            Text(Copy.Permissions.skip).type(.small).frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
        }
            .buttonStyle(.plain).foregroundStyle(HG.muted).keyboardShortcut(.cancelAction)
    }
}
