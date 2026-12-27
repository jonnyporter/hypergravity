import SwiftUI

/// View-independent state rules for `ProjectSpaceSection`.
struct ProjectSpaceSectionState: Equatable, Sendable {
    let space: ProjectSpace?
    let isMeasuring: Bool
    let isClearing: Bool
    let isReadOnly: Bool
    let problem: String?

    init(
        space: ProjectSpace?,
        isMeasuring: Bool = false,
        isClearing: Bool = false,
        isReadOnly: Bool = false,
        problem: String? = nil
    ) {
        self.space = space
        self.isMeasuring = isMeasuring
        self.isClearing = isClearing
        self.isReadOnly = isReadOnly
        self.problem = problem
    }

    var showsMeasuring: Bool {
        isMeasuring && space == nil
    }

    var showsEmpty: Bool {
        !isMeasuring && space?.copyCount == 0
    }

    var hasSafeClearTargets: Bool {
        guard let space else { return false }
        return space.safeFolders.contains(where: \.isValidClearTarget)
    }

    var clearableLine: String? {
        guard hasSafeClearTargets else { return nil }
        return space?.clearableLine
    }

    var showsClearButton: Bool {
        guard !isMeasuring, let space else { return false }
        return space.copyCount > 0 && space.clearableBytes > 0 && hasSafeClearTargets
    }

    var canClearCaches: Bool {
        showsClearButton && !isClearing && !isReadOnly
    }

    var clearButtonTitle: String {
        isClearing ? Copy.Space.clearing : Copy.Space.clearCaches
    }

    var visibleFolders: [ProjectSpaceFolder] {
        space?.topFolders ?? []
    }

    var moreFoldersLine: String? {
        space?.moreFoldersLine
    }
}

/// Shared `Disk space` section for `ProjectView` (Mac) and `ProjectScreen` (iPhone).
struct ProjectSpaceSection: View {
    let state: ProjectSpaceSectionState
    /// Must always ask the person for confirmation before clearing caches.
    let onClearCaches: () -> Void
    var onRetry: (() -> Void)?

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Space.title)
                .padding(.bottom, 6)

            if let problem = state.problem, !problem.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    WorkProblem(text: problem)
                    if let onRetry {
                        Button(Copy.Files.tryAgain, action: onRetry)
                            .plainButton()
                            .fixedSize()
                    }
                }
                .padding(.vertical, 6)
            }

            if state.showsMeasuring {
                measuringRow
            } else if let space = state.space {
                if state.showsEmpty {
                    Text(Copy.Space.empty)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .padding(.vertical, 8)
                } else {
                    summaryRow(space)
                    folderList
                }
            }
            Rule()
        }
    }

    private var measuringRow: some View {
        HStack(spacing: 10) {
            OrbitRing(size: 16, dotSize: 5)
            Text(Copy.Space.measuring)
                .type(Sized.note)
                .foregroundStyle(HG.muted)
        }
        .padding(.vertical, 8)
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder
    private func summaryRow(_ space: ProjectSpace) -> some View {
        let text = VStack(alignment: .leading, spacing: 2) {
            Text(verbatim: space.summaryLine)
                .type(Sized.strong)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
            if let clearableLine = state.clearableLine {
                Text(verbatim: clearableLine)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .multilineTextAlignment(.leading)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)

        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 0) {
                text
                if state.showsClearButton {
                    Button(state.clearButtonTitle, action: onClearCaches)
                        .plainButton()
                        .disabled(!state.canClearCaches)
                        .fixedSize()
                }
            }
        } else {
            HStack(alignment: .center, spacing: 12) {
                text
                if state.showsClearButton {
                    Button(state.clearButtonTitle, action: onClearCaches)
                        .plainButton()
                        .disabled(!state.canClearCaches)
                        .fixedSize()
                }
            }
        }
    }

    @ViewBuilder
    private var folderList: some View {
        let folders = state.visibleFolders
        if !folders.isEmpty {
            ForEach(folders) { folder in
                folderRow(folder)
            }
            if let more = state.moreFoldersLine {
                Text(verbatim: more)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 8)
                    .overlay(alignment: .top) { Rule() }
            }
        }
    }

    private func folderRow(_ folder: ProjectSpaceFolder) -> some View {
        let pathText = Text(verbatim: folder.id)
            .type(Sized.mono)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
        let sizeText = Text(verbatim: folder.formattedSize)
            .type(Sized.mono)
            .foregroundStyle(HG.ink)
            .fixedSize()

        return Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 2) {
                    #if os(macOS)
                    pathText.help(folder.id)
                    #else
                    pathText
                    #endif
                    sizeText.frame(maxWidth: .infinity, alignment: .trailing)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    #if os(macOS)
                    pathText.help(folder.id)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    #else
                    pathText
                        .frame(maxWidth: .infinity, alignment: .leading)
                    #endif
                    sizeText
                }
            }
        }
        .padding(.vertical, 6)
        .frame(minHeight: Sized.lineHeight)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .combine)
    }
}
