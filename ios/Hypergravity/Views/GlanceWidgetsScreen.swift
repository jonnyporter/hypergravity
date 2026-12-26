import SwiftUI
import WidgetKit

/// Lists agent-updated widget slots, handles removal, and optionally shows the Lock Screen privacy switch.
struct GlanceWidgetsScreen: View {
    var showsPrivacyToggle = true

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @State private var showTitlesLocked = GlanceSnapshotStore().showTitlesLocked
    @State private var isLoading = false
    @State private var problem: String?
    @State private var widgetToRemove: AgentWidget?
    @State private var removingSlots: Set<String> = []

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                BackButton { dismiss() }
                Text(showsPrivacyToggle ? GlanceCopy.privacyHeading : GlanceCopy.customTitle)
                    .type(.bar)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 0)
            }
            .padding(.leading, 12)
            .padding(.trailing, Space.side)
            .frame(minHeight: 44)
            .frame(maxWidth: ScreenWidth.column)

            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if showsPrivacyToggle {
                        Toggle(isOn: privacyBinding) {
                            RowText(title: GlanceCopy.privacyToggle, note: GlanceCopy.privacyNote)
                        }
                        .toggleStyle(SwitchStyle())
                        .padding(.vertical, 12)
                        .padding(.top, 4)
                        Rule()
                    }

                    if !appState.widgetsUnsupported {
                        HStack(alignment: .firstTextBaseline, spacing: 12) {
                            SectionLabel(GlanceCopy.customTitle)
                            Spacer(minLength: 8)
                            if !appState.agentWidgets.isEmpty {
                                Text(GlanceCopy.customCount(appState.agentWidgets.count))
                                    .type(.monoSmall)
                                    .foregroundStyle(HG.dim)
                            }
                        }
                        .padding(.top, showsPrivacyToggle ? 20 : 12)
                        .padding(.bottom, 8)

                        if let problem {
                            NoticeLine(text: problem, isProblem: true) {
                                self.problem = nil
                            }
                            .padding(.bottom, 8)
                        }

                        if isLoading && appState.agentWidgets.isEmpty {
                            HStack(spacing: 12) {
                                OrbitRing(size: 18)
                                Text(GlanceCopy.starting)
                                    .type(.small)
                                    .foregroundStyle(HG.muted)
                            }
                            .padding(.vertical, 14)
                        } else if appState.agentWidgets.isEmpty {
                            Text(GlanceCopy.noCustomSaved)
                                .type(.small)
                                .foregroundStyle(HG.muted)
                                .fixedSize(horizontal: false, vertical: true)
                                .padding(.vertical, 14)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .overlay(alignment: .top) { Rule() }
                                .overlay(alignment: .bottom) { Rule() }
                        } else {
                            LazyVStack(alignment: .leading, spacing: 0) {
                                ForEach(Array(appState.agentWidgets.enumerated()), id: \.element.slot) { index, widget in
                                    widgetRow(widget, hasRule: index > 0)
                                }
                                Rule()
                            }
                        }
                    }
                }
                .padding(.horizontal, Space.side)
            }
            .pullForNews {
                await reload()
            }
        }
        .screen()
        .task {
            showTitlesLocked = GlanceSnapshotStore().showTitlesLocked
            await reload()
        }
        .confirmationDialog(
            GlanceCopy.removeWidgetAsk(widgetToRemove?.slot ?? ""),
            isPresented: Binding(
                get: { widgetToRemove != nil },
                set: { if !$0 { widgetToRemove = nil } }
            ),
            titleVisibility: .visible,
            presenting: widgetToRemove
        ) { widget in
            Button(GlanceCopy.removeButton, role: .destructive) {
                remove(widget)
            }
            Button(Copy.Screen.labelCancel, role: .cancel) {} // words: draft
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

    private func widgetRow(_ widget: AgentWidget, hasRule: Bool) -> some View {
        let isRemoving = removingSlots.contains(widget.slot)
        let preview = widget.previewLine
        let meta = metadataLine(for: widget)

        return HStack(alignment: .top, spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(verbatim: widget.slot)
                        .type(.monoSmall)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Text(verbatim: widget.form.rawValue)
                        .type(.label)
                        .foregroundStyle(HG.dim)
                        .fixedSize()
                }
                if !preview.isEmpty {
                    Text(verbatim: preview)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                        .truncationMode(.tail)
                }
                if !meta.isEmpty {
                    Text(verbatim: meta)
                        .type(.monoSmall)
                        .foregroundStyle(widget.isExpired() ? HG.bad : HG.dim)
                        .lineLimit(1)
                        .minimumScaleFactor(0.8)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            Button(GlanceCopy.removeButton) {
                widgetToRemove = widget
            }
            .buttonStyle(.quiet(HG.bad, .small, alignment: .trailing))
            .disabled(isRemoving)
            .frame(minHeight: 44, alignment: .topTrailing)
        }
        .padding(.vertical, 10)
        .opacity(isRemoving ? 0.5 : 1)
        .overlay(alignment: .top) {
            if hasRule { Rule() }
        }
    }

    private func metadataLine(for widget: AgentWidget) -> String {
        let time = widget.updatedDate.map(GlanceSnapshot.defaultTimeString)
        if widget.isExpired(), let time {
            return GlanceCopy.outOfDate(time)
        }
        if let by = widget.by, let time {
            return GlanceCopy.updatedBy(by, time)
        }
        return time.map(GlanceCopy.updated) ?? ""
    }

    private func reload() async {
        guard appState.isPaired else { return }
        isLoading = true
        defer { isLoading = false }
        await appState.refreshAgentWidgets()
    }

    private func remove(_ widget: AgentWidget) {
        let slot = widget.slot
        guard !removingSlots.contains(slot) else { return }
        removingSlots.insert(slot)
        problem = nil
        Task {
            defer { removingSlots.remove(slot) }
            if let message = await appState.removeAgentWidget(slot: slot) {
                problem = message
            }
        }
    }
}
