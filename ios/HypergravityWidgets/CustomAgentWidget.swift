import AppIntents
import SwiftUI
import WidgetKit

struct CustomAgentWidgetEntry: TimelineEntry {
    let date: Date
    let snapshot: GlanceSnapshot?
    let widget: AgentWidget?
    let showTitlesLocked: Bool
}

struct CustomAgentWidgetTimelineProvider: AppIntentTimelineProvider {
    typealias Entry = CustomAgentWidgetEntry
    typealias Intent = CustomAgentWidgetConfigurationIntent

    func placeholder(in context: Context) -> CustomAgentWidgetEntry {
        let sample = GlanceWidgetDisplay.sampleSnapshot
        return CustomAgentWidgetEntry(
            date: Date(),
            snapshot: sample,
            widget: sample.widgets.first,
            showTitlesLocked: false
        )
    }

    func snapshot(for configuration: CustomAgentWidgetConfigurationIntent, in context: Context) async -> CustomAgentWidgetEntry {
        let store = GlanceSnapshotStore()
        let snapshot = store.load() ?? (context.isPreview ? GlanceWidgetDisplay.sampleSnapshot : nil)
        let selected = GlanceWidgetDisplay.selectWidget(from: snapshot, slotID: configuration.slot?.id)
        return CustomAgentWidgetEntry(
            date: Date(),
            snapshot: snapshot,
            widget: selected,
            showTitlesLocked: store.showTitlesLocked
        )
    }

    func timeline(for configuration: CustomAgentWidgetConfigurationIntent, in context: Context) async -> Timeline<CustomAgentWidgetEntry> {
        let now = Date()
        let store = GlanceSnapshotStore()
        let snapshot = store.load()
        let selected = GlanceWidgetDisplay.selectWidget(from: snapshot, slotID: configuration.slot?.id)
        let showTitlesLocked = store.showTitlesLocked

        var dates = GlanceWidgetDisplay.timelineDates(for: snapshot, now: now)
        if let expires = selected?.expiresDate, expires > now {
            dates.append(expires)
        }
        let entries = Array(Set(dates)).sorted().map { date in
            CustomAgentWidgetEntry(
                date: date,
                snapshot: snapshot,
                widget: selected,
                showTitlesLocked: showTitlesLocked
            )
        }
        let refresh = GlanceWidgetDisplay.nextReloadDate(for: snapshot, now: now)
        return Timeline(entries: entries, policy: .after(refresh))
    }
}

struct CustomAgentWidget: Widget {
    static let kind = "HypergravityCustomAgentWidget"

    var body: some WidgetConfiguration {
        AppIntentConfiguration(
            kind: Self.kind,
            intent: CustomAgentWidgetConfigurationIntent.self,
            provider: CustomAgentWidgetTimelineProvider()
        ) { entry in
            CustomAgentWidgetView(entry: entry)
        }
        .configurationDisplayName("Agent widgets") // words: draft
        .description("Show a metric, progress bar, list, or status updated by an agent.") // words: draft
        #if os(macOS)
        .supportedFamilies([.systemSmall, .systemMedium])
        #else
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryRectangular])
        #endif
    }
}

private struct CustomAgentWidgetView: View {
    let entry: CustomAgentWidgetEntry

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
        let hideContent = isLocked && !entry.showTitlesLocked

        Group {
            if entry.snapshot == nil {
                emptyMessage(GlanceCopy.pairFirst, palette: palette)
            } else if let widget = entry.widget {
                if hideContent {
                    lockedView(widget: widget, palette: palette)
                } else {
                    unlockedView(widget: widget, palette: palette)
                }
            } else {
                emptyMessage(GlanceCopy.noCustom, palette: palette)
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

    private func emptyMessage(_ message: String, palette: Palette) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(verbatim: GlanceCopy.customTitle)
                .type(.label)
                .foregroundStyle(GlanceWidgetDisplay.isAccessory(family) ? Color.primary : palette.ink.color)
                .lineLimit(1)
            Text(verbatim: message)
                .type(GlanceWidgetDisplay.isAccessory(family) ? .monoSmall : .label)
                .foregroundStyle(GlanceWidgetDisplay.isAccessory(family) ? Color.secondary : palette.muted.color)
                .lineLimit(3)
                .minimumScaleFactor(0.8)
            if !GlanceWidgetDisplay.isAccessory(family) {
                Spacer(minLength: 0)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
        .padding(GlanceWidgetDisplay.isAccessory(family) ? 0 : 14)
    }

    private func lockedView(widget: AgentWidget, palette: Palette) -> some View {
        let label = widget.updatedDate.map { GlanceCopy.lockedCustom(GlanceWidgetDisplay.formatTime($0)) }
            ?? GlanceCopy.lockedCustomNoTime
        return VStack(alignment: .leading, spacing: 4) {
            Text(verbatim: label)
                .type(.label)
                .foregroundStyle(GlanceWidgetDisplay.isAccessory(family) ? Color.primary : palette.muted.color)
                .lineLimit(2)
                .minimumScaleFactor(0.8)
            if !GlanceWidgetDisplay.isAccessory(family) {
                Spacer(minLength: 0)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
        .padding(GlanceWidgetDisplay.isAccessory(family) ? 0 : 14)
    }

    @ViewBuilder
    private func unlockedView(widget: AgentWidget, palette: Palette) -> some View {
        let isExpired = widget.isExpired(now: entry.date)
        let isAccessory = GlanceWidgetDisplay.isAccessory(family)
        let footer = footerLine(widget: widget, isExpired: isExpired)

        VStack(alignment: .leading, spacing: isAccessory ? 2 : 6) {
            Text(verbatim: widget.title.isEmpty ? GlanceCopy.customTitle : widget.title)
                .type(isAccessory ? .label : .rowStrong)
                .foregroundStyle(isAccessory ? Color.primary : palette.ink.color)
                .lineLimit(1)
                .truncationMode(.tail)

            formBody(widget: widget, isExpired: isExpired, isAccessory: isAccessory, palette: palette)

            if !isAccessory {
                Spacer(minLength: 0)
            }

            if !footer.isEmpty {
                Text(verbatim: footer)
                    .type(.monoSmall)
                    .foregroundStyle(isAccessory ? Color.secondary : (isExpired ? palette.bad.color : palette.dim.color))
                    .lineLimit(1)
                    .minimumScaleFactor(0.75)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
        .padding(isAccessory ? 0 : 14)
        .privacySensitive(!entry.showTitlesLocked)
    }

    @ViewBuilder
    private func formBody(widget: AgentWidget, isExpired: Bool, isAccessory: Bool, palette: Palette) -> some View {
        switch widget.form {
        case .metric:
            if let value = widget.value {
                Text(verbatim: value)
                    .type(isAccessory ? .monoSmall : .heading)
                    .foregroundStyle(isAccessory ? Color.primary : palette.ink.color)
                    .monospacedDigit()
                    .lineLimit(1)
                    .minimumScaleFactor(0.75)
            }
            if !isAccessory, !dynamicTypeSize.isAccessibilitySize, let note = widget.note {
                Text(verbatim: note)
                    .type(.label)
                    .foregroundStyle(palette.muted.color)
                    .lineLimit(2)
                    .minimumScaleFactor(0.8)
            }

        case .progress:
            let ratio = min(max(widget.progress ?? 0, 0), 1)
            let displayValue = widget.value ?? "\(Int((ratio * 100).rounded()))%"
            Text(verbatim: displayValue)
                .type(isAccessory ? .monoSmall : .name)
                .foregroundStyle(isAccessory ? Color.primary : palette.ink.color)
                .monospacedDigit()
                .lineLimit(1)
                .minimumScaleFactor(0.8)
            if !isAccessory {
                ProgressView(value: ratio, total: 1.0)
                    .progressViewStyle(.linear)
                    .tint(isExpired ? palette.dim.color : palette.accent.color)
                if family == .systemMedium, !dynamicTypeSize.isAccessibilitySize, let note = widget.note {
                    Text(verbatim: note)
                        .type(.label)
                        .foregroundStyle(palette.muted.color)
                        .lineLimit(1)
                        .minimumScaleFactor(0.8)
                }
            }

        case .list:
            let maxRows = isAccessory ? 2 : (family == .systemSmall ? 3 : 4)
            let rows = Array(widget.items.prefix(maxRows))
            if rows.isEmpty {
                if let note = widget.note {
                    Text(verbatim: note)
                        .type(.monoSmall)
                        .foregroundStyle(isAccessory ? Color.secondary : palette.muted.color)
                        .lineLimit(2)
                }
            } else {
                ForEach(Array(rows.enumerated()), id: \.offset) { index, item in
                    if !isAccessory, index > 0 {
                        Rectangle()
                            .fill(palette.rule.color)
                            .frame(height: 1)
                    }
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(verbatim: item.label)
                            .type(isAccessory ? .monoSmall : .label)
                            .foregroundStyle(isAccessory ? Color.primary : palette.ink.color)
                            .lineLimit(1)
                            .minimumScaleFactor(0.8)
                        Spacer(minLength: 4)
                        if !item.value.isEmpty {
                            Text(verbatim: item.value)
                                .type(.monoSmall)
                                .foregroundStyle(isAccessory ? Color.secondary : palette.muted.color)
                                .lineLimit(1)
                                .minimumScaleFactor(0.8)
                        }
                    }
                }
            }

        case .status:
            HStack(spacing: 6) {
                if !isAccessory {
                    LiveMark(
                        phase: GlanceWidgetDisplay.livePhase(for: widget.status),
                        isStale: isExpired,
                        failed: widget.status == .failed,
                        size: 11,
                        palette: palette
                    )
                }
                Text(verbatim: widget.status?.label ?? "")
                    .type(isAccessory ? .monoSmall : .rowStrong)
                    .foregroundStyle(isAccessory ? Color.primary : palette.ink.color)
                    .lineLimit(1)
                    .minimumScaleFactor(0.8)
            }
            if !isAccessory, !dynamicTypeSize.isAccessibilitySize, let note = widget.note {
                Text(verbatim: note)
                    .type(.label)
                    .foregroundStyle(palette.muted.color)
                    .lineLimit(2)
                    .minimumScaleFactor(0.8)
            }
        }
    }

    private func footerLine(widget: AgentWidget, isExpired: Bool) -> String {
        let time = widget.updatedDate.map(GlanceWidgetDisplay.formatTime)
        if isExpired {
            return time.map(GlanceCopy.outOfDate) ?? ""
        }
        if let by = widget.by, let time {
            return GlanceCopy.updatedBy(by, time)
        }
        if let time {
            return GlanceCopy.updated(time)
        }
        return ""
    }
}
