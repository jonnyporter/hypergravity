import SwiftUI
import WidgetKit

struct LimitsWidgetEntry: TimelineEntry {
    let date: Date
    let snapshot: GlanceSnapshot?
    let showTitlesLocked: Bool
}

struct LimitsWidgetTimelineProvider: TimelineProvider {
    func placeholder(in context: Context) -> LimitsWidgetEntry {
        LimitsWidgetEntry(date: Date(), snapshot: GlanceWidgetDisplay.sampleSnapshot, showTitlesLocked: false)
    }

    func getSnapshot(in context: Context, completion: @escaping (LimitsWidgetEntry) -> Void) {
        let store = GlanceSnapshotStore()
        let snapshot = store.load() ?? (context.isPreview ? GlanceWidgetDisplay.sampleSnapshot : nil)
        completion(LimitsWidgetEntry(date: Date(), snapshot: snapshot, showTitlesLocked: store.showTitlesLocked))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<LimitsWidgetEntry>) -> Void) {
        let now = Date()
        let store = GlanceSnapshotStore()
        let snapshot = store.load()
        let showTitlesLocked = store.showTitlesLocked
        let entries = GlanceWidgetDisplay.timelineDates(for: snapshot, now: now).map { date in
            LimitsWidgetEntry(date: date, snapshot: snapshot, showTitlesLocked: showTitlesLocked)
        }
        let refresh = GlanceWidgetDisplay.nextReloadDate(for: snapshot, now: now)
        completion(Timeline(entries: entries, policy: .after(refresh)))
    }
}

struct LimitsWidget: Widget {
    static let kind = "HypergravityLimitsWidget"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: Self.kind, provider: LimitsWidgetTimelineProvider()) { entry in
            LimitsWidgetView(entry: entry)
        }
        .configurationDisplayName("Limits") // words: draft
        .description("Check plan usage and reset times.") // words: draft
        #if os(macOS)
        .supportedFamilies([.systemSmall, .systemMedium])
        #else
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryRectangular])
        #endif
    }
}

private struct LimitsWidgetView: View {
    let entry: LimitsWidgetEntry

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
            case .accessoryRectangular:
                rectangularView(displayed)
            #endif
            case .systemSmall:
                smallView(displayed, palette: palette)
            default:
                mediumView(displayed, isLocked: isLocked, palette: palette)
            }
        }
        .widgetURL(URL(string: "hypergravity://session")!)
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
    private func rectangularView(_ snapshot: GlanceSnapshot?) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(verbatim: GlanceCopy.limitsTitle)
                    .type(.label)
                    .lineLimit(1)
                Spacer(minLength: 4)
                if let updated = snapshot?.updatedDate {
                    Text(verbatim: GlanceWidgetDisplay.formatTime(updated))
                        .type(.monoSmall)
                        .monospacedDigit()
                        .lineLimit(1)
                        .minimumScaleFactor(0.75)
                }
            }

            if let snapshot {
                let didFail = snapshot.lastFailedAt != nil
                if didFail {
                    Text(verbatim: GlanceCopy.refreshFailedNoTime)
                        .type(.monoSmall)
                        .lineLimit(1)
                        .minimumScaleFactor(0.75)
                }
                if snapshot.limits.isEmpty {
                    Text(verbatim: GlanceCopy.noLimits)
                        .type(.monoSmall)
                        .lineLimit(didFail ? 1 : 2)
                        .minimumScaleFactor(0.8)
                } else {
                    ForEach(snapshot.limits.prefix(didFail ? 1 : 2)) { limit in
                        Text(verbatim: "\(limit.name) \(limit.usageWords(now: entry.date))")
                            .type(.monoSmall)
                            .lineLimit(1)
                            .minimumScaleFactor(0.75)
                    }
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
    private func smallView(_ snapshot: GlanceSnapshot?, palette: Palette) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                Text(verbatim: GlanceCopy.limitsTitle)
                    .type(.label)
                    .foregroundStyle(palette.ink.color)
                    .lineLimit(1)
                Spacer(minLength: 2)
                if let snapshot, let updated = snapshot.updatedDate {
                    Text(verbatim: GlanceWidgetDisplay.formatTime(updated))
                        .type(.monoSmall)
                        .foregroundStyle(snapshot.lastFailedAt != nil ? palette.bad.color : palette.dim.color)
                        .monospacedDigit()
                        .lineLimit(1)
                        .minimumScaleFactor(0.75)
                }
            }

            if let snapshot {
                if snapshot.limits.isEmpty {
                    Spacer(minLength: 2)
                    Text(verbatim: GlanceCopy.noLimits)
                        .type(.label)
                        .foregroundStyle(palette.muted.color)
                        .lineLimit(3)
                        .minimumScaleFactor(0.8)
                    Spacer(minLength: 0)
                } else {
                    let shown = Array(snapshot.limits.prefix(2))
                    ForEach(Array(shown.enumerated()), id: \.element.id) { index, limit in
                        if index > 0 {
                            Rectangle()
                                .fill(palette.rule.color)
                                .frame(height: 1)
                        }
                        VStack(alignment: .leading, spacing: 1) {
                            HStack(alignment: .firstTextBaseline, spacing: 4) {
                                Text(verbatim: limit.name)
                                    .type(.label)
                                    .foregroundStyle(palette.ink.color)
                                    .lineLimit(1)
                                    .minimumScaleFactor(0.8)
                                Spacer(minLength: 2)
                                Text(verbatim: limit.usageWords(now: entry.date))
                                    .type(.monoSmall)
                                    .foregroundStyle(palette.ink.color)
                                    .monospacedDigit()
                                    .lineLimit(1)
                                    .minimumScaleFactor(0.8)
                            }
                            if let resetsDate = limit.resetsDate, resetsDate > entry.date {
                                Text(verbatim: GlanceCopy.resets(PlanReading.moment(resetsDate.timeIntervalSince1970, now: entry.date)))
                                    .type(.monoSmall)
                                    .foregroundStyle(palette.muted.color)
                                    .lineLimit(1)
                                    .minimumScaleFactor(0.75)
                            }
                        }
                    }
                    Spacer(minLength: 0)
                }

                if snapshot.lastFailedAt != nil || snapshot.isStale(now: entry.date) {
                    Text(verbatim: snapshot.statusTimeLine(now: entry.date, formatTime: GlanceWidgetDisplay.formatTime))
                        .type(.monoSmall)
                        .foregroundStyle(snapshot.lastFailedAt != nil ? palette.bad.color : palette.dim.color)
                        .lineLimit(1)
                        .minimumScaleFactor(0.7)
                }
            } else {
                Spacer(minLength: 2)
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
                Text(verbatim: GlanceCopy.limitsTitle)
                    .type(.rowStrong)
                    .foregroundStyle(palette.ink.color)
                    .lineLimit(1)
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
                    if !isLocked && (snapshot.isStale(now: entry.date) || snapshot.lastFailedAt != nil) {
                        Button(intent: RefreshGlanceIntent()) {
                            WidgetOutlineLabel(title: GlanceCopy.refreshButton, palette: palette)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            if let snapshot {
                if snapshot.limits.isEmpty {
                    Spacer(minLength: 2)
                    Text(verbatim: GlanceCopy.noLimits)
                        .type(.label)
                        .foregroundStyle(palette.muted.color)
                        .lineLimit(2)
                        .minimumScaleFactor(0.8)
                    Spacer(minLength: 0)
                } else {
                    let shown = Array(snapshot.limits.prefix(3))
                    ForEach(Array(shown.enumerated()), id: \.element.id) { index, limit in
                        if index > 0 {
                            Rectangle()
                                .fill(palette.rule.color)
                                .frame(height: 1)
                        }
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            Text(verbatim: limit.name)
                                .type(.label)
                                .foregroundStyle(palette.ink.color)
                                .lineLimit(1)
                                .minimumScaleFactor(0.8)
                            Text(verbatim: limit.usageWords(now: entry.date))
                                .type(.monoSmall)
                                .foregroundStyle(palette.ink.color)
                                .monospacedDigit()
                                .lineLimit(1)
                                .minimumScaleFactor(0.8)
                            if let pace = limit.paceBesideUsage(now: entry.date), !dynamicTypeSize.isAccessibilitySize {
                                Text(verbatim: pace.label)
                                    .type(.monoSmall)
                                    .foregroundStyle(palette.dim.color)
                                    .lineLimit(1)
                            }
                            Spacer(minLength: 4)
                            if let resetsDate = limit.resetsDate, resetsDate > entry.date {
                                Text(verbatim: GlanceCopy.resets(PlanReading.moment(resetsDate.timeIntervalSince1970, now: entry.date)))
                                    .type(.monoSmall)
                                    .foregroundStyle(palette.muted.color)
                                    .lineLimit(1)
                                    .minimumScaleFactor(0.75)
                            }
                            if let seenDate = limit.seenDate, !dynamicTypeSize.isAccessibilitySize {
                                Text(verbatim: GlanceCopy.readAt(GlanceWidgetDisplay.formatTime(seenDate)))
                                    .type(.monoSmall)
                                    .foregroundStyle(palette.dim.color)
                                    .lineLimit(1)
                                    .minimumScaleFactor(0.75)
                            }
                        }
                    }
                    Spacer(minLength: 0)
                }
            } else {
                Spacer(minLength: 2)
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
