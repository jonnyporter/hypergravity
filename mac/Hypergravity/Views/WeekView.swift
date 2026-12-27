import SwiftUI

struct WeekView: View {
    let client: APIClient
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @State private var report: WeekReportResponse?
    @State private var items: [WeekDrilldownItem] = []
    @State private var metric: String?
    @State private var expanded = false
    @State private var busy = false
    @State private var problem: String?
    @State private var allowed = false

    var body: some View {
        let state = WeekSummaryState.make(
            report: report ?? .init(), drilldown: items, hasLoaded: report != nil,
            caughtExpanded: expanded, reworkExpanded: expanded, spentExpanded: expanded, drilldownExpanded: expanded
        )
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 14) {
                if let problem {
                    Text(problem).foregroundStyle(HG.bad)
                    Button(Copy.Week.tryAgain) { load(metric) }
                } else if busy {
                    Text(metric == nil ? Copy.Week.counting : Copy.Week.loadingSessions)
                }
                if metric != nil {
                    Button(Copy.Week.title) { metric = nil; items = []; problem = nil }
                    ForEach(state.drilldownSlice.items) { item in
                        Button { if let id = item.sessionID { window.show(id) } } label: {
                            VStack(alignment: .leading) {
                                Text(item.title).lineLimit(2).help(item.title)
                                if let detail = item.detail { Text(detail).type(.macNote) }
                            }
                        }.disabled(item.deleted || item.sessionID == nil)
                    }
                    if !busy && items.isEmpty && problem == nil { Text(Copy.Week.empty) }
                    more(state.drilldownSlice.toggleTitle)
                } else if state.contentState == .empty {
                    Text(Copy.Week.empty)
                } else if state.contentState == .content {
                    heading(Copy.Week.inMainHeading, isFirst: true)
                    Button(state.inMain.line) { load("in_main") }
                    heading(Copy.Week.waitingHeading)
                    if let line = state.waiting.topBlockerLine { Button { load("waiting_you") } label: { Text.marked(line, code: Sized.mono) } }
                    if let line = state.waiting.userWaitLine { Button { load("waiting_agents") } label: { Text.marked(line, code: Sized.mono) } }
                    if let insight = state.waiting.topInsight,
                       let command = insight.command, let path = insight.projectPath, !allowed {
                        Text(verbatim: path + "\n" + command).type(.macMonoSmall).textSelection(.enabled)
                        Button(Copy.Week.alwaysHere) {
                            perform {
                                try await client.addAlwaysAllowedCommand(command, projectPath: path)
                                allowed = true
                            }
                        }
                    }
                    if !state.caughtSlice.items.isEmpty || report?.guardLines.isEmpty == false { heading(Copy.Week.caughtHeading) }
                    ForEach(state.caughtSlice.items) { row in Button(row.line) { load("check:" + row.checkName) } }
                    ForEach(Array((report?.guardLines ?? []).enumerated()), id: \.offset) { _, line in
                        Button(line) { load("guard") }
                    }
                    more(state.caughtSlice.toggleTitle)
                    if !state.reworkSlice.items.isEmpty { heading(Copy.Week.reworkHeading) }
                    ForEach(state.reworkSlice.items) { row in Button(row.line) { load("rework:" + row.agentID) } }
                    more(state.reworkSlice.toggleTitle)
                    if !state.spentSlice.items.isEmpty { heading(Copy.Week.spentHeading) }
                    ForEach(state.spentSlice.items) { row in Button(row.line) { load("spend:" + row.agentID) } }
                    more(state.spentSlice.toggleTitle)
                }
            }
            .buttonStyle(.macQuiet()).type(.macRow).disabled(busy)
            .padding(20).frame(maxWidth: 720, alignment: .leading)
        }
        .onAppear { load(nil) }
    }

    @ViewBuilder private func more(_ title: String?) -> some View {
        if let title { Button(title) { expanded.toggle() } }
    }

    @ViewBuilder private func heading(_ text: String, isFirst: Bool = false) -> some View {
        if !isFirst { Rule() }
        Text(text).type(.macRowStrong)
    }

    private func load(_ key: String?) {
        metric = key
        perform {
            if let key {
                items = try await client.fetchWeekItems(metric: key).items
            } else if let data = try await client.fetchWeekIfSupported() {
                report = data
            } else {
                app.weekUnavailable()
                window.rulesTab = .active
            }
        }
    }

    private func perform(_ work: @escaping () async throws -> Void) {
        guard !busy else { return }
        busy = true
        problem = nil
        Task {
            defer { busy = false }
            do { try await work() }
            catch { problem = NightSupport.errorMessage(for: error) }
        }
    }
}
