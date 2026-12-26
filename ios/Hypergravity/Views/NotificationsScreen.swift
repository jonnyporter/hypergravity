import SwiftUI
import UIKit
import WidgetKit

/// Notification preference, closed-app relay status, and Lock Screen Live Activity note.
struct NotificationsScreen: View {
    @EnvironmentObject private var appState: AppState
    @Environment(\.scenePhase) private var scenePhase
    @State private var showTitlesLocked = GlanceSnapshotStore().showTitlesLocked
    @State private var showsWidgets = false

    private var choiceBinding: Binding<NotificationChoice> {
        Binding(
            get: { appState.notificationChoice },
            set: { appState.setNotificationChoice($0) }
        )
    }

    private var closedStatus: PushClosedAppStatus {
        appState.closedAppPushStatus
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: NotificationCopy.title)
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    SectionLabel(NotificationCopy.alertMe)
                        .padding(.top, 12)
                        .padding(.bottom, 10)
                    SegmentRow(
                        label: NotificationCopy.alertMe,
                        options: NotificationChoice.allCases,
                        selection: choiceBinding
                    ) { NotificationPolicy.title(for: $0) }
                    Text(NotificationPolicy.note(for: appState.notificationChoice))
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 10)

                    Rule().padding(.vertical, 20)

                    SectionLabel(NotificationCopy.closedHeading)
                        .padding(.bottom, 6)
                    Text(closedStatus.note)
                        .type(.small)
                        .foregroundStyle(isFailed ? HG.bad : HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                    if isFailed {
                        Button(Copy.Screen.labelTryAgain) { // words: draft
                            Task { await appState.retryPushRegistration() }
                        }
                        .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
                        .disabled(appState.isSyncingPush)
                    }

                    Rule().padding(.vertical, 20)

                    SectionLabel(NotificationCopy.lockHeading)
                        .padding(.bottom, 6)
                    Text(NotificationCopy.lockNote)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)

                    Rule().padding(.vertical, 20)

                    SectionLabel(GlanceCopy.privacyHeading)
                        .padding(.bottom, 8)
                    Toggle(isOn: privacyBinding) {
                        RowText(title: GlanceCopy.privacyToggle, note: GlanceCopy.privacyNote)
                    }
                    .toggleStyle(SwitchStyle())
                    .padding(.vertical, 6)
                    if !appState.widgetsUnsupported {
                        Button { showsWidgets = true } label: {
                            LinkRowLabel(
                                title: GlanceCopy.customTitle,
                                note: GlanceCopy.customCount(appState.agentWidgets.count),
                                minHeight: 54
                            )
                        }
                        .buttonStyle(.row)
                        .padding(.top, 8)
                        .accessibilityElement(children: .combine)
                        .accessibilityAddTraits(.isButton)
                    }
                }
                .padding(.horizontal, Space.side)
            } bottom: {
                permissionBottom
            }
        }
        .screen()
        .task {
            showTitlesLocked = GlanceSnapshotStore().showTitlesLocked
            await appState.refreshNotificationPermission()
            if appState.isPaired {
                await appState.refreshAgentWidgets()
                if appState.notificationChoice != .off {
                    await appState.syncPushRegistration(fullSnapshot: true)
                }
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                showTitlesLocked = GlanceSnapshotStore().showTitlesLocked
                Task { await appState.refreshNotificationPermission() }
            }
        }
        .onChange(of: showsWidgets) { _, isShowing in
            if !isShowing {
                showTitlesLocked = GlanceSnapshotStore().showTitlesLocked
            }
        }
        .fullScreenCover(isPresented: $showsWidgets) {
            GlanceWidgetsScreen(showsPrivacyToggle: false)
                .environmentObject(appState)
        }
    }

    private var privacyBinding: Binding<Bool> {
        Binding(
            get: { showTitlesLocked },
            set: { next in
                showTitlesLocked = next
                GlanceSnapshotStore().showTitlesLocked = next
                WidgetCenter.shared.reloadAllTimelines()
            }
        )
    }

    private var isFailed: Bool {
        if case .failed = closedStatus { return true }
        return false
    }

    @ViewBuilder
    private var permissionBottom: some View {
        if appState.notificationChoice != .off {
            switch appState.notificationPermission {
            case .denied:
                VStack(alignment: .leading, spacing: 12) {
                    Text(NotificationCopy.osOff)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Button(NotificationCopy.openSettings, action: openSettings)
                        .buttonStyle(.pill())
                }
            case .notDetermined:
                Button(NotificationCopy.enable) {
                    Task { _ = await appState.requestNotificationPermission() }
                }
                .buttonStyle(.pill())
            case .authorized, .unknown:
                EmptyView()
            }
        }
    }

    private func openSettings() {
        guard let url = URL(string: UIApplication.openSettingsURLString) else { return }
        UIApplication.shared.open(url)
    }
}
