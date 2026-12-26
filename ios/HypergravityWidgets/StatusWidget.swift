import SwiftUI
import WidgetKit

struct StatusWidgetEntry: TimelineEntry {
    let date: Date
    let snapshot: GlanceSnapshot?
    let showTitlesLocked: Bool
}

struct StatusWidgetTimelineProvider: TimelineProvider {
    func placeholder(in context: Context) -> StatusWidgetEntry {
        StatusWidgetEntry(date: Date(), snapshot: GlanceWidgetDisplay.sampleSnapshot, showTitlesLocked: false)
    }

    func getSnapshot(in context: Context, completion: @escaping (StatusWidgetEntry) -> Void) {
        let store = GlanceSnapshotStore()
        let snapshot = store.load() ?? (context.isPreview ? GlanceWidgetDisplay.sampleSnapshot : nil)
        completion(StatusWidgetEntry(date: Date(), snapshot: snapshot, showTitlesLocked: store.showTitlesLocked))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<StatusWidgetEntry>) -> Void) {
        let now = Date()
        let store = GlanceSnapshotStore()
        let snapshot = store.load()
        let showTitlesLocked = store.showTitlesLocked
        let entries = GlanceWidgetDisplay.timelineDates(for: snapshot, now: now).map { date in
            StatusWidgetEntry(date: date, snapshot: snapshot, showTitlesLocked: showTitlesLocked)
        }
        let refresh = GlanceWidgetDisplay.nextReloadDate(for: snapshot, now: now)
        completion(Timeline(entries: entries, policy: .after(refresh)))
    }
}

struct StatusWidget: Widget {
    static let kind = "HypergravityStatusWidget"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: Self.kind, provider: StatusWidgetTimelineProvider()) { entry in
            StatusWidgetView(entry: entry)
        }
        .configurationDisplayName("Hypergravity") // words: draft
        .description("See what needs you, what’s running, and plan limits.") // words: draft
        #if os(macOS)
        .supportedFamilies([.systemSmall, .systemMedium])
        #else
        .supportedFamilies([
            .systemSmall,
            .systemMedium,
            .accessoryInline,
            .accessoryCircular,
            .accessoryRectangular,
        ])
        #endif
    }
}

private struct StatusWidgetView: View {
    let entry: StatusWidgetEntry

    @Environment(\.widgetFamily) private var family
    @Environment(\.redactionReasons) private var redactionReasons
    @Environment(\.showsWidgetContainerBackground) private var showsContainerBackground
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        let palette = GlanceWidgetPalette.current()
        let isLocked = GlanceWidgetDisplay.isLockedOrStandBy(
            family: family,
            redactionReasons: redactionReasons,
            showsContainerBackground: showsContainerBackground
        )
        let displayed = entry.snapshot.map { snapshot in
            isLocked ? snapshot.redactedForLockedScreen(showTitlesLocked: entry.showTitlesLocked) : snapshot
        }

        Group {
            switch family {
            #if os(iOS)
            case .accessoryInline:
                inlineView(displayed)
            case .accessoryCircular:
                circularView(displayed, palette: palette)
            case .accessoryRectangular:
                rectangularView(displayed, palette: palette)
            #endif
            case .systemSmall:
                smallView(displayed, isLocked: isLocked, palette: palette)
            default:
                mediumView(displayed, isLocked: isLocked, palette: palette)
            }
        }
        .widgetURL(displayed?.deepLinkURL ?? URL(string: "hypergravity://session")!)
        .containerBackground(for: .widget) {
            if GlanceWidgetDisplay.isAccessory(family) {
                Color.clear
            } else {
                palette.background.color
            }
        }
        .environment(\.colorScheme, .dark)
    }

    @ViewBuilder
    private func inlineView(_ snapshot: GlanceSnapshot?) -> some View {
        if let snapshot {
            Text(verbatim: GlanceWidgetDisplay.inlineSummary(snapshot.counts))
        } else {
            Text(verbatim: GlanceCopy.statusTitle)
        }
    }

    @ViewBuilder
    private func circularView(_ snapshot: GlanceSnapshot?, palette: Palette) -> some View {
        let phase = snapshot?.phase ?? .idle
        let isStale = snapshot.map { $0.isStale(now: entry.date) || $0.lastFailedAt != nil } ?? false
        let count = snapshot.flatMap { GlanceWidgetDisplay.primaryCount($0.counts) }
        let label = snapshot.map { GlanceWidgetDisplay.inlineSummary($0.counts) } ?? GlanceCopy.pairFirst

        ZStack {
            AccessoryWidgetBackground()
            HStack(spacing: 3) {
                LiveMark(phase: phase, isStale: isStale, size: 11, palette: palette)
                if let count {
                    Text(verbatim: String(count))
                        .type(.monoSmall)
                        .monospacedDigit()
                        .lineLimit(1)
                        .minimumScaleFactor(0.75)
                }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(label)
    }

    @ViewBuilder
    private func rectangularView(_ snapshot: GlanceSnapshot?, palette: Palette) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(verbatim: GlanceCopy.statusTitle)
                    .type(.label)
                    .lineLimit(1)
                Spacer(minLength: 4)
                if let snapshot, let updated = snapshot.updatedDate {
                    Text(verbatim: GlanceWidgetDisplay.formatTime(updated))
                        .type(.monoSmall)
                        .monospacedDigit()
                        .lineLimit(1)
                        .minimumScaleFactor(0.75)
                }
            }
            if let snapshot {
                Text(verbatim: GlanceWidgetDisplay.inlineSummary(snapshot.counts))
                    .type(.label)
                    .lineLimit(1)
                    .minimumScaleFactor(0.8)
                if snapshot.lastFailedAt != nil {
                    Text(verbatim: GlanceCopy.refreshFailedNoTime)
                        .type(.monoSmall)
                        .lineLimit(1)
                        .minimumScaleFactor(0.75)
                } else if entry.showTitlesLocked, let top = snapshot.top {
                    Text(verbatim: top.title)
                        .type(.monoSmall)
                        .lineLimit(1)
                        .privacySensitive(false)
                } else if !snapshot.limits.isEmpty {
                    let text = snapshot.limits.prefix(2)
                        .map { "\($0.name) \(GlanceCopy.leftPercent($0.percentLeft))" }
                        .joined(separator: ", ")
                    Text(verbatim: text)
                        .type(.monoSmall)
                        .lineLimit(1)
                        .minimumScaleFactor(0.75)
                }
            } else {
                Text(verbatim: GlanceCopy.pairFirst)
                    .type(.monoSmall)
                    .lineLimit(2)
                    .minimumScaleFactor(0.8)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private func smallView(_ snapshot: GlanceSnapshot?, isLocked: Bool, palette: Palette) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(verbatim: GlanceCopy.statusTitle)
                .type(GlanceWidgetDisplay.smallBrand)
                .foregroundStyle(palette.ink.color)
                .lineLimit(1)
                .minimumScaleFactor(0.75)

            if let snapshot {
                let isStale = snapshot.isStale(now: entry.date) || snapshot.lastFailedAt != nil
                HStack(alignment: .center, spacing: 6) {
                    LiveMark(phase: snapshot.phase, isStale: isStale, size: 11, palette: palette)
                    Text(verbatim: snapshot.counts.summaryLine)
                        .type(.label)
                        .foregroundStyle(palette.ink.color)
                        .lineLimit(2)
                        .minimumScaleFactor(0.8)
                }

                if let top = snapshot.top, (!isLocked || entry.showTitlesLocked) {
                    Text(verbatim: top.title)
                        .type(.rowStrong)
                        .foregroundStyle(palette.ink.color)
                        .lineLimit(1)
                        .truncationMode(.tail)
                        .privacySensitive(!entry.showTitlesLocked)
                } else if let limit = snapshot.limits.first {
                    Text(verbatim: "\(limit.name) \(GlanceCopy.leftPercent(limit.percentLeft))")
                        .type(.monoSmall)
                        .foregroundStyle(palette.muted.color)
                        .lineLimit(1)
                        .minimumScaleFactor(0.8)
                }

                Spacer(minLength: 2)

                let timeLine = snapshot.statusTimeLine(now: entry.date, formatTime: GlanceWidgetDisplay.formatTime)
                if !timeLine.isEmpty {
                    Text(verbatim: timeLine)
                        .type(.monoSmall)
                        .foregroundStyle(snapshot.lastFailedAt != nil ? palette.bad.color : palette.dim.color)
                        .lineLimit(2)
                        .minimumScaleFactor(0.75)
                }
            } else {
                Spacer(minLength: 4)
                Text(verbatim: GlanceCopy.pairFirst)
                    .type(.label)
                    .foregroundStyle(palette.muted.color)
                    .lineLimit(3)
                    .minimumScaleFactor(0.8)
                Spacer(minLength: 0)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
        .padding(14)
    }

    @ViewBuilder
    private func mediumView(_ snapshot: GlanceSnapshot?, isLocked: Bool, palette: Palette) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(verbatim: GlanceCopy.statusTitle)
                    .type(GlanceWidgetDisplay.headerBrand)
                    .foregroundStyle(palette.ink.color)
                    .lineLimit(1)
                    .minimumScaleFactor(0.75)
                Spacer(minLength: 6)
                if let snapshot {
                    let timeLine = snapshot.statusTimeLine(now: entry.date, formatTime: GlanceWidgetDisplay.formatTime)
                    if !timeLine.isEmpty {
                        Text(verbatim: timeLine)
                            .type(.monoSmall)
                            .foregroundStyle(snapshot.lastFailedAt != nil ? palette.bad.color : palette.dim.color)
                            .lineLimit(1)
                            .minimumScaleFactor(0.7)
                    }
                }
            }

            if let snapshot {
                let isStale = snapshot.isStale(now: entry.date) || snapshot.lastFailedAt != nil
                HStack(alignment: .center, spacing: 6) {
                    LiveMark(phase: snapshot.phase, isStale: isStale, size: 11, palette: palette)
                    Text(verbatim: snapshot.counts.summaryLine)
                        .type(.label)
                        .foregroundStyle(palette.ink.color)
                        .lineLimit(1)
                        .minimumScaleFactor(0.8)
                    Spacer(minLength: 6)
                    if isStale, !isLocked {
                        Button(intent: RefreshGlanceIntent()) {
                            WidgetOutlineLabel(title: GlanceCopy.refreshButton, palette: palette)
                        }
                        .buttonStyle(.plain)
                    }
                }

                if let top = snapshot.top, (!isLocked || entry.showTitlesLocked) {
                    HStack(alignment: .center, spacing: 8) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(verbatim: top.title)
                                .type(.rowStrong)
                                .foregroundStyle(palette.ink.color)
                                .lineLimit(1)
                                .truncationMode(.tail)
                                .privacySensitive(!entry.showTitlesLocked)
                            if !dynamicTypeSize.isAccessibilitySize, !top.line.isEmpty {
                                Text.marked(top.line, code: .monoSmall, palette.muted.color)
                                    .type(.label)
                                    .foregroundStyle(palette.muted.color)
                                    .lineLimit(2)
                                    .truncationMode(.tail)
                                    .privacySensitive(!entry.showTitlesLocked)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)

                        if !isLocked, snapshot.supportsPinLater {
                            HStack(spacing: 6) {
                                Button(intent: SnoozeSessionIntent(sessionID: top.sessionID, unsnooze: false)) {
                                    WidgetOutlineLabel(title: GlanceCopy.laterButton, palette: palette)
                                }
                                .buttonStyle(.plain)
                                Button(intent: PinSessionIntent(sessionID: top.sessionID, pinned: !top.pinned)) {
                                    WidgetOutlineLabel(
                                        title: top.pinned ? GlanceCopy.unpinButton : GlanceCopy.pinButton,
                                        palette: palette
                                    )
                                }
                                .buttonStyle(.plain)
                            }
                            .fixedSize()
                        }
                    }
                }

                Spacer(minLength: 0)

                if !snapshot.limits.isEmpty {
                    Rectangle()
                        .fill(palette.rule.color)
                        .frame(height: 1)
                    HStack(spacing: 12) {
                        ForEach(snapshot.limits.prefix(2)) { limit in
                            Text(verbatim: GlanceWidgetDisplay.compactLimitLine(limit, now: entry.date))
                                .type(.monoSmall)
                                .foregroundStyle(palette.muted.color)
                                .lineLimit(1)
                                .minimumScaleFactor(0.75)
                        }
                        Spacer(minLength: 0)
                    }
                }
            } else {
                Spacer(minLength: 4)
                Text(verbatim: GlanceCopy.pairFirst)
                    .type(.label)
                    .foregroundStyle(palette.muted.color)
                    .lineLimit(2)
                    .minimumScaleFactor(0.8)
                Spacer(minLength: 0)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
    }
}
