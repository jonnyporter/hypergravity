import SwiftUI

struct WeekScreen: View {
    @EnvironmentObject private var appState: AppState
    @State private var report: WeekReportResponse?
    @State private var problem: String?
    @State private var retry = 0

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Week.title)
            if let issue = appState.connectionIssue, !appState.isConnected {
                OutOfReach(issue: issue)
            } else {
                ScreenPage {
                    VStack(alignment: .leading, spacing: 16) {
                        if let problem {
                            Text(problem).type(.small).foregroundStyle(HG.bad)
                            Button(Copy.Week.tryAgain) { retry += 1 }.buttonStyle(.quiet())
                        } else if let report {
                            if report.isEmpty {
                                Text(Copy.Week.empty).type(.body)
                            } else {
                                ForEach(WeekMetric.allCases, id: \.self) { metric in
                                    WeekSection(metric: metric, links: report.links(for: metric),
                                                macOnly: metric == .waiting && report.waiting.topInsight?.canAlwaysAllow == true)
                                }
                            }
                        } else {
                            Text(Copy.Week.counting).type(.small)
                        }
                    }
                    .padding(.horizontal, Space.side)
                    .padding(.vertical, 16)
                }
            }
        }
        .screen()
        .task(id: "\(appState.networkGeneration)-\(appState.isConnected)-\(retry)") {
            guard appState.isConnected, let client = appState.apiClient else { return }
            problem = nil
            do {
                let loaded = try await client.fetchWeekIfSupported()
                try Task.checkCancellation()
                report = loaded
                if loaded == nil { problem = Copy.Week.olderHelper }
            } catch {
                if !error.isCancellation { problem = NightSupport.errorMessage(for: error) }
            }
        }
    }
}

private struct WeekSection: View {
    @EnvironmentObject private var appState: AppState
    let metric: WeekMetric
    let links: [WeekLink]
    let macOnly: Bool
    @State private var selected: WeekLink?
    @State private var sessions: [WeekDrilldownItem]?
    @State private var problem: String?
    @State private var retry = 0

    private var heading: String {
        switch metric {
        case .inMain: Copy.Week.inMainHeading
        case .waiting: Copy.Week.waitingHeading
        case .caughtByChecks: Copy.Week.caughtHeading
        case .reworkByAgent: Copy.Week.reworkHeading
        case .spent: Copy.Week.spentHeading
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if links.isEmpty {
                SectionLabel(heading)
                Text("None this week.").type(.small).foregroundStyle(HG.muted) // words: draft
            } else {
                ReportGroup(title: heading, items: links) { link in
                    Button { selected = selected == link ? nil : link } label: {
                        LinkRowLabel(title: link.line, minHeight: 44)
                    }
                    .buttonStyle(.row)
                }
            }
            if macOnly {
                Text(Copy.Night.changeOnMac).type(.small).foregroundStyle(HG.muted)
            }
            if let current = selected {
                Text(current.line).type(.small).foregroundStyle(HG.muted)
                if let problem {
                    Text(problem).type(.small).foregroundStyle(HG.bad)
                    Button(Copy.Week.tryAgain) { retry += 1 }.buttonStyle(.quiet())
                } else if let sessions {
                    if sessions.isEmpty {
                        Text("No sessions for this count.").type(.small) // words: draft
                    }
                    ReportGroup(title: "", items: sessions) { item in
                        ReportRow(title: item.title, detail: item.detail, sessionID: item.deleted ? nil : item.sessionID)
                    }
                } else {
                    Text(Copy.Week.loadingSessions).type(.small)
                }
                Button(Copy.Week.showFewer) { selected = nil }.buttonStyle(.quiet())
            }
        }
        .task(id: "\(selected?.metric ?? "")-\(retry)-\(appState.networkGeneration)") {
            guard let selected, let client = appState.apiClient else { return }
            problem = nil
            sessions = nil
            do {
                let result = try await client.fetchWeekItems(metric: selected.metric)
                try Task.checkCancellation()
                sessions = result.items
            } catch {
                if !error.isCancellation { problem = NightSupport.errorMessage(for: error) }
            }
        }
    }
}
