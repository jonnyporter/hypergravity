import SwiftUI

struct MorningLink: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @State private var summary: NightReportSummary?
    let active: Bool
    let unreadOnly: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let summary, let title = unreadOnly ? summary.homeUnreadLine : summary.summaryLine {
                Button { navigator.open(.nightReport(summary.shiftID)) } label: {
                    LinkRowLabel(title: title, minHeight: 44)
                }
                .buttonStyle(.row)
            }
        }
        .onChange(of: appState.pairingGeneration) { _, _ in summary = nil }
        .task(id: "\(appState.pairingGeneration)-\(appState.networkGeneration)-\(active)-\(appState.isConnected)") {
            guard active, appState.isConnected, let client = appState.apiClient else { return }
            while !Task.isCancelled {
                do {
                    let result = try await client.fetchNightOverviewIfSupported()
                    guard !Task.isCancelled, appState.apiClient === client else { return }
                    summary = result?.lastReport
                    guard result != nil else { return }
                } catch {
                    if error.isCancellation { return }
                }
                try? await Task.sleep(for: .seconds(60))
            }
        }
    }
}

struct NightReportScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @State private var report: NightReport?
    @State private var problem: String?
    @State private var retry = 0
    let shiftID: String

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Night.lastNight)
            if let issue = appState.connectionIssue, !appState.isConnected {
                OutOfReach(issue: issue)
            } else {
                ScreenPage {
                    VStack(alignment: .leading, spacing: 12) {
                        if let problem {
                            Text(problem).type(.small).foregroundStyle(HG.bad)
                            Button(Copy.Night.tryAgain) { retry += 1 }.buttonStyle(.quiet())
                        }
                        if let report {
                            contents(report)
                        } else if problem == nil {
                            Text(Copy.Decisions.checking).type(.small)
                        }
                    }
                    .padding(.horizontal, Space.side)
                    .padding(.vertical, 12)
                }
                if let report, let title = report.reviewButtonTitle {
                    Button(title) { navigator.open(.decisions(report.waitingSessionIDs)) }
                        .buttonStyle(.pill(.filled, height: 48, fillsWidth: true))
                        .padding(.horizontal, Space.side)
                        .padding(.bottom, Space.bottom)
                }
            }
        }
        .screen()
        .onChange(of: appState.pairingGeneration) { _, _ in report = nil }
        .task(id: "\(shiftID)-\(appState.pairingGeneration)-\(appState.networkGeneration)-\(appState.isConnected)-\(retry)") {
            guard appState.isConnected, let client = appState.apiClient else { return }
            problem = nil
            do {
                let loaded = try await client.fetchNightReport(shiftID: shiftID)
                try Task.checkCancellation()
                guard appState.apiClient === client else { return }
                report = loaded
                if loaded.shiftID == shiftID {
                    let saved = try await client.markDisplayedReportSeen(loaded)
                    guard !Task.isCancelled, appState.apiClient === client else { return }
                    if !saved { problem = Copy.Night.couldNotSave }
                }
            } catch {
                guard !Task.isCancelled, appState.apiClient === client else { return }
                if !error.isCancellation { problem = NightSupport.errorMessage(for: error) }
            }
        }
    }

    @ViewBuilder
    private func contents(_ report: NightReport) -> some View {
        Text(report.countsLine).type(.small)
        if let reason = report.stopReason {
            if let stamp = report.endedAt, let date = TimestampFormatter.parse(stamp) {
                Text(Copy.Night.stoppedAt(date.formatted(date: .omitted, time: .shortened))).type(.small)
            }
            Text(reason).type(.small).foregroundStyle(HG.muted)
        }
        ReportGroup(title: Copy.Night.readyHeading, items: report.ready) { item in
            ReportRow(title: item.title, detail: item.proof, sessionID: item.sessionID)
        }
        ReportGroup(title: Copy.Night.needsYouHeading, items: report.needsYou) { item in
            ReportRow(title: item.title, detail: [item.question, item.why].joined(separator: " "), sessionID: item.sessionID)
        }
        ReportGroup(title: Copy.Night.notDoneHeading, items: report.notDone) { item in
            ReportRow(title: item.title, detail: item.reason, sessionID: item.sessionID)
        }
        SectionLabel(Copy.Night.costHeading)
        ForEach(report.cost.byAgent) { agent in Text(agent.line()).type(.small) }
        Text(report.cost.totalTimeLine + " · " + report.cost.usdLabel).type(.small)
    }
}

struct ReportGroup<Item: Equatable & Sendable, Row: View>: View {
    let title: String
    let items: [Item]
    @ViewBuilder let row: (Item) -> Row
    @State private var expanded = false

    var body: some View {
        let slice = WeekSummaryState.slice(items, isExpanded: expanded)
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                if !title.isEmpty { SectionLabel(title) }
                ForEach(slice.items.indices, id: \.self) { index in
                    row(slice.items[index])
                }
                if let toggle = slice.toggleTitle {
                    Button(toggle) { expanded.toggle() }.buttonStyle(.quiet())
                }
            }
        }
    }
}

struct ReportRow: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @EnvironmentObject private var tipJar: TipJarManager
    let title: String
    let detail: String?
    let sessionID: String?

    var body: some View {
        if let sessionID {
            Button { navigator.openSession(id: sessionID, in: appState, tipJar: tipJar) } label: {
                LinkRowLabel(title: title, note: detail, minHeight: 44)
            }
            .buttonStyle(.row)
        } else {
            LinkRowLabel(title: title, note: detail, minHeight: 44, hasArrow: false)
        }
    }
}
