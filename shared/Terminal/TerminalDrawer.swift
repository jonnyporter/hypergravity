import SwiftUI

/// View-independent height clamping for the terminal drawer.
enum TerminalDrawerLayout {
    static let defaultHeight: CGFloat = 240
    static let minHeight: CGFloat = 140
    static let maxHeightFraction: CGFloat = 0.6

    static func maxHeight(forWindowHeight windowHeight: CGFloat) -> CGFloat {
        guard windowHeight.isFinite, windowHeight > 0 else { return defaultHeight }
        return max(minHeight, (windowHeight * maxHeightFraction).rounded(.down))
    }

    static func clampHeight(_ proposed: CGFloat, windowHeight: CGFloat) -> CGFloat {
        let upper = maxHeight(forWindowHeight: windowHeight)
        guard proposed.isFinite else { return min(max(defaultHeight, minHeight), upper) }
        return min(max(proposed, minHeight), upper)
    }

    static func resizedHeight(startHeight: CGFloat, dragDeltaY: CGFloat, windowHeight: CGFloat) -> CGFloat {
        // Dragging the top divider upward (negative delta Y) expands the drawer.
        clampHeight(startHeight - dragDeltaY, windowHeight: windowHeight)
    }
}

/// Snapshot of terminal drawer state supplied by the host screen.
struct TerminalDrawerState: Equatable, Sendable {
    var tabs: TerminalTabs
    var output: Data
    var outputOffset = 0
    var isOpening = false
    var isLoadingSaved = false
    var isClosingID: String?
    var isPreparingExcerpt = false
    var isDisconnected = false
    var isReadOnly = false
    var problem: String?
    var focusTrigger = 0

    func canConfirmClose(tabID: String) -> Bool {
        !isDisconnected && tabs.tabs.contains(where: { $0.id == tabID && $0.isLive })
    }

    var showsProblemBanner: Bool {
        !isDisconnected && (problem?.isEmpty == false)
    }

    var showsEndedBanner: Bool {
        !isDisconnected && tabs.selectedTab?.isEnded == true
    }

    init(
        tabs: TerminalTabs = TerminalTabs(),
        output: Data = Data(),
        isOpening: Bool = false,
        isLoadingSaved: Bool = false,
        isClosingID: String? = nil,
        isPreparingExcerpt: Bool = false,
        isDisconnected: Bool = false,
        isReadOnly: Bool = false,
        problem: String? = nil,
        focusTrigger: Int = 0
    ) {
        self.tabs = tabs
        self.output = output
        self.isOpening = isOpening
        self.isLoadingSaved = isLoadingSaved
        self.isClosingID = isClosingID
        self.isPreparingExcerpt = isPreparingExcerpt
        self.isDisconnected = isDisconnected
        self.isReadOnly = isReadOnly
        self.problem = problem
        self.focusTrigger = focusTrigger
    }
}

/// Shared terminal drawer with header, scrollable tabs, resize divider, state notices, and canvas.
struct TerminalDrawer: View {
    let state: TerminalDrawerState
    var showResizeHandle = false
    @Binding var height: CGFloat
    var windowHeight: CGFloat = 800
    let onSelectTab: (String) -> Void
    let onNewTab: () -> Void
    let onCloseTab: (String) -> Void
    let onStartShell: () -> Void
    let onAskAbout: () -> Void
    let onDismissDrawer: () -> Void
    var onDismissProblem: (() -> Void)?
    let onInput: (Data) -> Void
    let onResize: (Int, Int) -> Void
    let onSelectionChange: (String?) -> Void

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var showAllHistory = false
    @State private var pendingCloseTab: TerminalTab?
    @GestureState private var isDraggingResize = false
    @State private var dragStartHeight: CGFloat?

    init(
        state: TerminalDrawerState,
        showResizeHandle: Bool = false,
        height: Binding<CGFloat> = .constant(TerminalDrawerLayout.defaultHeight),
        windowHeight: CGFloat = 800,
        onSelectTab: @escaping (String) -> Void,
        onNewTab: @escaping () -> Void,
        onCloseTab: @escaping (String) -> Void,
        onStartShell: @escaping () -> Void,
        onAskAbout: @escaping () -> Void,
        onDismissDrawer: @escaping () -> Void,
        onDismissProblem: (() -> Void)? = nil,
        onInput: @escaping (Data) -> Void,
        onResize: @escaping (Int, Int) -> Void,
        onSelectionChange: @escaping (String?) -> Void = { _ in }
    ) {
        self.state = state
        self.showResizeHandle = showResizeHandle
        self._height = height
        self.windowHeight = windowHeight
        self.onSelectTab = onSelectTab
        self.onNewTab = onNewTab
        self.onCloseTab = onCloseTab
        self.onStartShell = onStartShell
        self.onAskAbout = onAskAbout
        self.onDismissDrawer = onDismissDrawer
        self.onDismissProblem = onDismissProblem
        self.onInput = onInput
        self.onResize = onResize
        self.onSelectionChange = onSelectionChange
    }

    private var selectedTab: TerminalTab? { state.tabs.selectedTab }

    private var clampedHeight: CGFloat {
        TerminalDrawerLayout.clampHeight(height, windowHeight: windowHeight)
    }

    var body: some View {
        let drawer = VStack(spacing: 0) {
            if showResizeHandle {
                resizeHandle
            } else {
                Rule()
            }
            header
            Rule()
            statusBanner
            canvas
        }
        .background(HG.background)
        .confirmationDialog(
            Copy.Terminal.endShellAsk,
            isPresented: Binding(
                get: { pendingCloseTab != nil },
                set: { if !$0 { pendingCloseTab = nil } }
            ),
            titleVisibility: .visible,
            presenting: pendingCloseTab
        ) { tab in
            Button(Copy.Terminal.endShell, role: .destructive) {
                pendingCloseTab = nil
                guard state.canConfirmClose(tabID: tab.id) else { return }
                onCloseTab(tab.id)
            }
            Button(Copy.Files.cancel, role: .cancel) {
                pendingCloseTab = nil
            }
        }
        .onChange(of: state.isDisconnected) { _, isDisconnected in
            if isDisconnected {
                pendingCloseTab = nil
            }
        }
        .onChange(of: state.tabs.tabs) { _, _ in
            if let pending = pendingCloseTab, !state.canConfirmClose(tabID: pending.id) {
                pendingCloseTab = nil
            }
        }
        .onChange(of: isDraggingResize) { _, isActive in
            if !isActive {
                dragStartHeight = nil
            }
        }

        if showResizeHandle {
            drawer.frame(height: clampedHeight)
        } else {
            drawer.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    // MARK: - Resize handle

    private var resizeHandle: some View {
        ZStack {
            Rectangle().fill(.clear)
            Rectangle()
                .fill(isDraggingResize ? HG.muted : HG.rule)
                .frame(height: 1)
        }
        .frame(height: 8)
        .contentShape(Rectangle())
        .gesture(
            DragGesture(minimumDistance: 1, coordinateSpace: .global)
                .updating($isDraggingResize) { _, isActive, _ in
                    isActive = true
                }
                .onChanged { value in
                    let start = dragStartHeight ?? clampedHeight
                    if dragStartHeight == nil {
                        dragStartHeight = start
                    }
                    height = TerminalDrawerLayout.resizedHeight(
                        startHeight: start,
                        dragDeltaY: value.translation.height,
                        windowHeight: windowHeight
                    )
                }
                .onEnded { _ in
                    dragStartHeight = nil
                }
        )
        #if os(macOS)
        .focusable()
        .onKeyPress(.upArrow) { adjustHeight(24); return .handled }
        .onKeyPress(.downArrow) { adjustHeight(-24); return .handled }
        #endif
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Copy.Terminal.resize)
        .accessibilityValue("\(Int(clampedHeight.rounded())) points")
        .accessibilityAdjustableAction { adjustHeight($0 == .increment ? 24 : -24) }
    }

    private func adjustHeight(_ delta: CGFloat) {
        height = TerminalDrawerLayout.clampHeight(clampedHeight + delta, windowHeight: windowHeight)
    }

    // MARK: - Header and tabs

    @ViewBuilder
    private var header: some View {
        let content = Group {
            if typeSize.isAccessibilitySize {
                ScrollView(.horizontal) {
                    HStack(spacing: 12) {
                        headerTitle
                        tabStrip
                        newTabButton
                        askButton
                        closeDrawerButton
                    }
                    .padding(.horizontal, Sized.side)
                }
                .scrollIndicators(.hidden)
            } else {
                HStack(spacing: 12) {
                    ScrollView(.horizontal) {
                        HStack(spacing: 10) {
                            headerTitle
                            tabStrip
                            newTabButton
                        }
                    }
                    .scrollIndicators(.hidden)
                    Spacer(minLength: 8)
                    HStack(spacing: 12) {
                        askButton
                        closeDrawerButton
                    }
                    .fixedSize()
                }
                .padding(.horizontal, Sized.side)
            }
        }
        // A row of tabs that scrolls sideways would otherwise take half the height.
        content
            .frame(minHeight: headerMinHeight)
            .fixedSize(horizontal: false, vertical: true)
    }

    private var headerMinHeight: CGFloat {
        #if os(macOS)
        36
        #else
        48
        #endif
    }

    private var headerTitle: some View {
        Text(Copy.Terminal.title)
            .type(Sized.note)
            .foregroundStyle(HG.dim)
            .fixedSize()
            .accessibilityAddTraits(.isHeader)
    }

    private var tabStrip: some View {
        let visible = state.tabs.visibleTabs(showAllHistory: showAllHistory)
        let hiddenCount = state.tabs.hiddenHistoryCount(showAllHistory: showAllHistory)
        let canCollapse = showAllHistory && state.tabs.tabs.count > TerminalTabs.foldThreshold
        return LazyHStack(spacing: 4) {
            ForEach(visible) { tab in
                tabChip(tab)
            }
            if hiddenCount > 0 {
                Button(Copy.List.all(state.tabs.tabs.count)) {
                    showAllHistory = true
                }
                .plainButton(HG.dim)
                .fixedSize()
            } else if canCollapse {
                Button(Copy.List.fewer) {
                    showAllHistory = false
                }
                .plainButton(HG.dim)
                .fixedSize()
            }
        }
    }

    private func tabChip(_ tab: TerminalTab) -> some View {
        let isSelected = tab.id == state.tabs.selectedID
        let isClosing = state.isClosingID == tab.id
        let position = state.tabs.tabs.firstIndex(where: { $0.id == tab.id }).map { $0 + 1 }
        let label = tab.tabLabel(index: position)
        let chip = HStack(spacing: 0) {
            Button {
                onSelectTab(tab.id)
            } label: {
                Text(verbatim: label)
                    .type(Sized.mono)
                    .lineLimit(1)
                    .foregroundStyle(isSelected ? HG.ink : HG.muted)
                    .padding(.leading, 8)
                    .frame(minHeight: Sized.iconSide)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .accessibilityAddTraits(isSelected ? .isSelected : [])
            .accessibilityHint(tab.cwd.isEmpty ? "" : PathWords.short(tab.cwd))

            IconButton(.close, isClosing ? Copy.Terminal.closing : Copy.Terminal.closeTab, size: Sized.iconTiny, color: HG.dim) {
                if state.tabs.needsCloseConfirmation(id: tab.id) {
                    pendingCloseTab = tab
                } else {
                    onCloseTab(tab.id)
                }
            }
            .disabled(isClosing || state.isDisconnected)
            .accessibilityValue(label)
        }
        .background {
            if isSelected {
                RoundedRectangle(cornerRadius: 6).fill(HG.accentSoft)
            }
        }

        #if os(macOS)
        return chip.help(tab.cwd.isEmpty ? label : tab.cwd)
        #else
        return chip
        #endif
    }

    private var newTabButton: some View {
        IconButton(.new, Copy.Terminal.newTab, size: Sized.iconSmall, action: onNewTab)
            .disabled(!state.tabs.canOpenNewTab || state.isOpening || state.isDisconnected)
    }

    private var askButton: some View {
        Button(state.isPreparingExcerpt ? Copy.Terminal.preparingExcerpt : Copy.Terminal.askAbout) {
            onAskAbout()
        }
        .plainButton()
        .disabled(selectedTab == nil || state.isPreparingExcerpt || state.isDisconnected)
        .fixedSize()
    }

    private var closeDrawerButton: some View {
        IconButton(.close, Copy.Terminal.close, action: onDismissDrawer)
    }

    // MARK: - Status strip

    @ViewBuilder
    private var statusBanner: some View {
        if state.isDisconnected {
            bannerRow {
                Text(Copy.Terminal.disconnected)
                    .type(Sized.note)
                    .foregroundStyle(HG.bad)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        if state.showsProblemBanner, let problem = state.problem {
            bannerRow {
                WorkProblem(text: problem)
                if let onDismissProblem {
                    IconButton(.close, Copy.Changes.dismiss, size: Sized.iconSmall, action: onDismissProblem)
                }
            }
        }
        if state.showsEndedBanner {
            bannerRow {
                let startButton = Button(Copy.Terminal.startShell, action: onStartShell)
                    .plainButton(HG.accentText, isStrong: true)
                    .disabled(state.isOpening || !state.tabs.canOpenNewTab)
                    .fixedSize()

                if typeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 0) {
                        Text(Copy.Terminal.previousOutput)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                        startButton
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                } else {
                    Text(Copy.Terminal.previousOutput)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    startButton
                }
            }
        }
    }

    private func bannerRow<Content: View>(@ViewBuilder content: () -> Content) -> some View {
        HStack(alignment: .center, spacing: 12) {
            content()
        }
        .padding(.horizontal, Sized.side)
        .padding(.vertical, 6)
        .overlay(alignment: .bottom) { Rule() }
    }

    // MARK: - Canvas

    @ViewBuilder
    private var canvas: some View {
        if state.isOpening, selectedTab == nil {
            loadingState(Copy.Terminal.opening)
        } else if state.isLoadingSaved, state.output.isEmpty {
            loadingState(Copy.Terminal.loadingSaved)
        } else if let tab = selectedTab {
            TerminalEmulatorView(
                output: state.output,
                outputOffset: state.outputOffset,
                sessionKey: tab.id,
                isEditable: tab.isLive && !state.isReadOnly && !state.isDisconnected,
                accessibilityLabel: tab.displayTitle(),
                focusTrigger: state.focusTrigger,
                onInput: onInput,
                onResize: onResize,
                onSelectionChange: onSelectionChange
            )
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            VStack(spacing: 12) {
                Text(Copy.Terminal.empty)
                    .type(Sized.row)
                    .foregroundStyle(HG.muted)
                Button(Copy.Terminal.newTab, action: onNewTab)
                    .mainButton(isFilled: false, size: .small)
                    .disabled(state.isDisconnected || state.isOpening)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(Sized.side)
        }
    }

    private func loadingState(_ message: String) -> some View {
        HStack(spacing: 10) {
            OrbitRing(size: 16, dotSize: 5)
            Text(message)
                .type(Sized.row)
                .foregroundStyle(HG.muted)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .accessibilityElement(children: .combine)
    }
}
