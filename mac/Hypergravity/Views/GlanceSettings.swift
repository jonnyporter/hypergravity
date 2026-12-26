import SwiftUI
import WidgetKit

struct GlanceSettings: View {
    @Environment(AppModel.self) private var app
    private let store = GlanceSnapshotStore()
    @State private var showTitles = GlanceSnapshotStore().showTitlesLocked
    @State private var slots: [AgentWidget]?
    @State private var selected: AgentWidget?
    @State private var problem: String?
    @State private var deleting = false

    var body: some View {
        MacLabel(GlanceCopy.privacyHeading).padding(.top, 24).padding(.bottom, 6)
        SwitchRow(title: GlanceCopy.privacyToggle, note: GlanceCopy.privacyNote, isOn: $showTitles)
            .onChange(of: showTitles) { _, value in
                store.showTitlesLocked = value
                WidgetCenter.shared.reloadAllTimelines()
            }
            .task(id: app.connectionGeneration) { await load() }
        if let slots {
            MacLabel(GlanceCopy.customTitle).padding(.top, 16)
            if slots.isEmpty { Text(GlanceCopy.noCustomSaved).foregroundStyle(HG.muted) }
            ForEach(slots) { slot in
                HStack {
                    VStack(alignment: .leading) {
                        Text(slot.slot + " · " + slot.form.rawValue).type(.macRow)
                        Text(slot.previewLine).lineLimit(2)
                        HStack {
                            if let by = slot.by { Text(by) }
                            if let date = slot.updatedDate { Text(date, style: .relative) }
                        }.foregroundStyle(HG.muted)
                    }
                    Spacer()
                    Button(GlanceCopy.removeButton) { selected = slot }
                        .buttonStyle(.macQuiet(HG.bad))
                        .disabled(deleting)
                }
            }
            .confirmationDialog(GlanceCopy.removeWidgetAsk(selected?.slot ?? ""), isPresented: Binding(
                get: { selected != nil }, set: { if !$0 { selected = nil } }
            ), titleVisibility: .visible, presenting: selected) { slot in
                Button(GlanceCopy.removeButton, role: .destructive) {
                    let generation = app.connectionGeneration
                    Task { await remove(slot, generation: generation) }
                }
            }
        }
        if let problem {
            Text(problem).foregroundStyle(HG.bad)
            Button(Copy.Screen.labelTryAgain) { Task { await load() } }.buttonStyle(.macQuiet()) // words: draft
        }
    }

    private func load() async {
        let generation = app.connectionGeneration
        problem = nil
        slots = nil
        selected = nil
        guard let client = app.client else { return }
        do {
            let response: AgentWidgetsResponse = try await client.send(method: "GET", path: "/api/widgets")
            guard generation == app.connectionGeneration else { return }
            slots = response.widgets.filter { AgentWidget.isValidSlotID($0.slot) }
        } catch {
            guard generation == app.connectionGeneration, (error as? APIError)?.statusCode != 404 else { return }
            problem = GlanceCopy.intentRequestFailed
        }
    }

    private struct Removed: Decodable { let deleted: Bool }

    private func remove(_ slot: AgentWidget, generation: Int) async {
        guard generation == app.connectionGeneration, let client = app.client, !deleting,
              slots?.contains(slot) == true, AgentWidget.isValidSlotID(slot.slot) else { return }
        deleting = true
        defer { deleting = false }
        do {
            let result: Removed = try await client.send(method: "DELETE", path: "/api/widgets/\(slot.slot)")
            guard generation == app.connectionGeneration else { return }
            if !result.deleted { problem = GlanceCopy.removeFailed; return }
        } catch {
            guard generation == app.connectionGeneration else { return }
            if (error as? APIError)?.statusCode != 404 { problem = GlanceCopy.removeFailed; return }
        }
        slots?.removeAll { $0.slot == slot.slot }
        #if HYPERGRAVITY_WIDGETS
        app.glanceWriter.update(force: true)
        #endif
        WidgetCenter.shared.reloadAllTimelines()
    }
}
