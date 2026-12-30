import AppKit
import SwiftUI

/// Settings for models on this Mac: folders, download destination, idle unload,
/// saved conversation space, runner choice, and LM Studio address when relevant.
struct ModelSettingsView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var isLMStudioInstalled = LMStudio.app != nil
    @State private var keepReadFieldState = ModelSettingsModel.KeepReadFieldState()
    @State private var addressFieldState = ModelSettingsModel.LMStudioAddressFieldState()
    @FocusState private var keepReadFocused: Bool
    @FocusState private var addressFocused: Bool
    @ScaledMetric(relativeTo: .footnote) private var gbFieldWidth: CGFloat = 64

    private var work: ModelsWork? { app.modelsWork }

    var body: some View {
        PageScroll {
            if let work {
                content(work)
            } else if app.isOldHelper {
                olderHelperNote
            } else if let helperSettings = app.settings {
                lmStudioAddressSection(helperSettings, isFirst: true)
            } else {
                loadingRow
            }
        }
        .task(id: "\(app.connectionGeneration)|\(app.isConnected)") {
            await app.toolsStore.syncAndLoad(
                helper: app.client, isConnected: app.isConnected,
                connectionGeneration: app.connectionGeneration
            )
        }
        .onAppear {
            refreshInstalledState()
            app.refresh(all: true)
            Task { await app.loadModelSettings() }
        }
        .onChange(of: work != nil) { _, ready in
            if ready {
                Task { await app.loadModelSettings() }
            }
        }
        .onChange(of: app.isConnected) { wasConnected, nowConnected in
            if !wasConnected && nowConnected {
                app.refresh(all: true)
                if let work, work.settings == nil, !work.settingsUnsupported {
                    Task { await app.loadModelSettings() }
                }
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            refreshInstalledState()
            if let work, work.places.contains(where: { $0.state != .there }) {
                Task { await app.refreshModels(again: true) }
            }
        }
    }

    @ViewBuilder
    private func content(_ work: ModelsWork) -> some View {
        let isUnsupported = work.settingsUnsupported
            || (work.hasLoaded && !work.supportsLocalModels && work.settings == nil)

        if let problem = work.generalSettingsProblem {
            // Without our own engine this says why the page holds so little. Nothing failed.
            if isUnsupported {
                Text(verbatim: problem)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.bottom, 16)
            } else {
                ProblemLine(text: problem) { work.dismissProblem() }
                    .padding(.bottom, 16)
            }
        }

        if isUnsupported {
            if let helperSettings = app.settings {
                lmStudioAddressSection(helperSettings, isFirst: true)
            } else if app.isOldHelper {
                olderHelperNote
            } else {
                loadingRow
            }
        } else if work.settings == nil, !work.hasLoaded, work.places.isEmpty {
            if work.isLoadingSettings || work.isLooking {
                loadingRow
            }
        } else {
            if let length = work.settings?.defaultContextLength {
                DefaultContextRow(length: Binding(
                    get: { work.settings?.defaultContextLength ?? length },
                    set: { value in
                        guard value != work.settings?.defaultContextLength else { return }
                        Task { await app.changeModelSettings(ModelSettingsChange(defaultContextLength: value)) }
                    }
                ))
                if let problem = work.settingsProblem(for: .defaultContextLength) {
                    ProblemLine(text: problem) { work.dismissSettingsProblem(for: .defaultContextLength) }
                        .padding(.vertical, 8)
                }
            }

            if app.toolsStore.isSupported {
                if app.toolsStore.snapshot != nil {
                    WebAccessSwitch(store: app.toolsStore)
                }
                if let problem = app.toolsStore.problem {
                    ProblemLine(text: problem) { app.toolsStore.dismissProblem() }
                        .padding(.top, 8)
                }
            }

            foldersSection(work)

            if let modelSettings = work.settings {
                destinationSection(modelSettings, work: work)
                idleSection(modelSettings, work: work)
                keepReadSection(modelSettings, work: work)
                helperModelsSection(modelSettings, work: work)
                runnerSection(modelSettings, work: work)

                if ModelSettingsModel.showsLMStudioAddress(
                    runWith: modelSettings.runWith,
                    isLMStudioInstalled: isLMStudioInstalled,
                    supportsLocalModels: true
                ), let helperSettings = app.settings {
                    lmStudioAddressSection(helperSettings, isFirst: false)
                }
            } else if work.isLoadingSettings {
                loadingRow.padding(.top, 24)
            }
        }
    }

    private var loadingRow: some View {
        Text(Copy.Models.loadingSettings)
            .type(.macRow)
            .foregroundStyle(HG.muted)
            .padding(.vertical, 12)
    }

    private var olderHelperNote: some View {
        Text(Copy.Screen.labelHypergravityOnYourMacIsAnOlder)
            .type(.macRow)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.vertical, 16)
    }

    // MARK: - Folders

    @ViewBuilder
    private func foldersSection(_ work: ModelsWork) -> some View {
        let places = work.places
        let customDestination = work.settings?.folder
        let rows = places.map { ModelSettingsModel.placeRow(for: $0, customDestination: customDestination) }

        MacLabel(Copy.Models.foldersHeading)
            .padding(.top, 16)
            .padding(.bottom, 6)

        if rows.isEmpty {
            Text(work.isLooking || !work.hasLoaded ? Copy.Models.looking : Copy.Models.noFolders)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .overlay(alignment: .top) { Rule() }
        } else {
            ForEach(rows) { row in
                placeRowView(row, work: work)
            }
        }

        HStack(spacing: 12) {
            Button(Copy.Models.addFolder) {
                chooseFolder(
                    prompt: Copy.Models.addFolderPrompt,
                    message: Copy.Models.addFolderMessage
                ) { path in
                    Task { await app.addModelPlace(path) }
                }
            }
            .buttonStyle(.macQuiet(HG.accentText, .macRow))
            .fixedSize()
            Spacer(minLength: 0)
        }
        .padding(.top, 6)
        .overlay(alignment: .top) { Rule() }

        if ModelSettingsModel.hasAddedPlaces(places, customDestination: customDestination) {
            Text(Copy.Models.forgetFolderNote)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 4)
        }

        if let problem = work.settingsProblem(for: .folders) {
            ProblemLine(text: problem) { work.dismissSettingsProblem(for: .folders) }
                .padding(.top, 8)
        }
    }

    @ViewBuilder
    private func placeRowView(_ row: ModelSettingsModel.PlaceRow, work: ModelsWork) -> some View {
        let isBusy = work.isPlaceBusy(row.path)
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    Text(verbatim: row.name)
                        .type(.macRowStrong)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                    if let count = row.countText {
                        Text(count)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                    }
                    placePathAndProblem(row)
                    if row.offersOpenSetting || row.canForget {
                        ViewThatFits(in: .horizontal) {
                            HStack(spacing: 14) { placeActionButtons(row, isBusy: isBusy) }
                            VStack(alignment: .leading, spacing: 4) { placeActionButtons(row, isBusy: isBusy) }
                        }
                        .padding(.top, 2)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                HStack(alignment: .top, spacing: 14) {
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Text(verbatim: row.name)
                                .type(.macRowStrong)
                                .foregroundStyle(HG.ink)
                            if let count = row.countText {
                                Text(count)
                                    .type(.macNote)
                                    .foregroundStyle(HG.muted)
                                    .fixedSize()
                            }
                        }
                        placePathAndProblem(row)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)

                    if row.offersOpenSetting || row.canForget {
                        HStack(spacing: 14) {
                            placeActionButtons(row, isBusy: isBusy)
                        }
                    }
                }
            }
        }
        .padding(.vertical, 10)
        .frame(minHeight: 54, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .contain)
    }

    @ViewBuilder
    private func placePathAndProblem(_ row: ModelSettingsModel.PlaceRow) -> some View {
        Text(verbatim: row.displayPath)
            .type(.macMono)
            .foregroundStyle(HG.dim)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
        if let problemLine = row.problemLine {
            Text(verbatim: problemLine)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 2)
        }
    }

    @ViewBuilder
    private func placeActionButtons(_ row: ModelSettingsModel.PlaceRow, isBusy: Bool) -> some View {
        if row.offersOpenSetting {
            Button(Copy.Models.openSetting) { openAccessSetting() }
                .buttonStyle(.macQuiet(HG.accentText, .macRow))
                .fixedSize()
                .accessibilityLabel(Copy.Phrase.openSetting("\(Copy.Models.openSetting)", "\(row.name)"))
        }
        if row.canForget {
            Button(Copy.Models.forgetFolder) {
                Task { await app.forgetModelPlace(row.path) }
            }
            .buttonStyle(.macQuiet(HG.accentText, .macRow))
            .disabled(isBusy)
            .fixedSize()
            .accessibilityLabel(Copy.Phrase.forgetFolder("\(Copy.Models.forgetFolder)", "\(row.name)"))
        }
    }

    // MARK: - New models go to

    @ViewBuilder
    private func destinationSection(_ modelSettings: ModelSettings, work: ModelsWork) -> some View {
        let destination = ModelSettingsModel.destination(for: modelSettings)

        MacLabel(Copy.Models.newModelsGoTo)
            .padding(.top, 24)
            .padding(.bottom, 6)

        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    destinationPath(destination)
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 14) { destinationButtons(destination, currentCustom: modelSettings.folder, places: work.places) }
                        VStack(alignment: .leading, spacing: 4) {
                            destinationButtons(destination, currentCustom: modelSettings.folder, places: work.places)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                HStack(alignment: .center, spacing: 14) {
                    destinationPath(destination)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    HStack(spacing: 14) {
                        destinationButtons(destination, currentCustom: modelSettings.folder, places: work.places)
                    }
                }
            }
        }
        .padding(.vertical, 10)
        .frame(minHeight: 46, alignment: .leading)
        .overlay(alignment: .top) { Rule() }

        if let problem = work.settingsProblem(for: .folderForNew) {
            ProblemLine(text: problem) { work.dismissSettingsProblem(for: .folderForNew) }
                .padding(.top, 8)
        }
    }

    private func destinationPath(_ destination: ModelSettingsModel.Destination) -> some View {
        Text(verbatim: destination.displayPath)
            .type(.macMono)
            .foregroundStyle(HG.ink)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder
    private func destinationButtons(
        _ destination: ModelSettingsModel.Destination,
        currentCustom: String,
        places: [ModelPlace]
    ) -> some View {
        if destination.isCustom {
            Button(Copy.Models.useDefaultFolder) {
                Task { await app.changeModelSettings(ModelSettingsChange(folder: "")) }
            }
            .buttonStyle(.macQuiet(HG.accentText, .macRow))
            .fixedSize()
        }
        Button(Copy.Models.changeFolder) {
            let start = ModelSettingsModel.panelStartPath(for: destination.path, places: places)
            chooseFolder(
                prompt: Copy.Models.chooseFolderPrompt,
                message: Copy.Models.chooseFolderMessage,
                startingAt: start
            ) { path in
                guard path != currentCustom else { return }
                Task { await app.changeModelSettings(ModelSettingsChange(folder: path)) }
            }
        }
        .buttonStyle(.macQuiet(HG.accentText, .macRow))
        .fixedSize()
    }

    // MARK: - Unload after

    @ViewBuilder
    private func idleSection(_ modelSettings: ModelSettings, work: ModelsWork) -> some View {
        MacLabel(Copy.Models.unloadAfter)
        .padding(.top, 24)
        .padding(.bottom, 6)

        VStack(alignment: .leading, spacing: 10) {
            Text(Copy.Models.unloadAfterNote)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)

            SegmentRow(
                label: Copy.Models.unloadAfter,
                options: ModelSettingsModel.idleChoices(holding: modelSettings.idleMinutes),
                selection: Binding(
                    get: { modelSettings.idleMinutes },
                    set: { next in
                        guard next != modelSettings.idleMinutes else { return }
                        Task { await app.changeModelSettings(ModelSettingsChange(idleMinutes: next)) }
                    }
                )
            ) { ModelSettingsModel.idleLabel(for: $0) }
        }
        .padding(.top, 10)
        .overlay(alignment: .top) { Rule() }

        if let problem = work.settingsProblem(for: .idleMinutes) {
            ProblemLine(text: problem) { work.dismissSettingsProblem(for: .idleMinutes) }
                .padding(.top, 8)
        }
    }

    // MARK: - Room on disk for what models have read

    @ViewBuilder
    private func keepReadSection(_ modelSettings: ModelSettings, work: ModelsWork) -> some View {
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 6) {
                    MacLabel(Copy.Models.keepReadHeading)
                    keepReadField(modelSettings.keepReadGB)
                }
            } else {
                HStack(alignment: .center, spacing: 12) {
                    MacLabel(Copy.Models.keepReadHeading)
                    keepReadField(modelSettings.keepReadGB)
                }
            }
        }
        .padding(.top, 24)
        .padding(.bottom, 6)

        VStack(alignment: .leading, spacing: 10) {
            Text(Copy.Models.keepReadNote)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)

            SegmentRow(
                label: Copy.Models.keepReadHeading,
                options: ModelSettingsModel.keepReadChoices,
                selection: Binding(
                    get: { modelSettings.keepReadGB },
                    set: { next in
                        keepReadFieldState.selectPreset(next)
                        keepReadFocused = false
                        guard next != modelSettings.keepReadGB else { return }
                        saveKeepReadGB(next)
                    }
                )
            ) { ModelSettingsModel.keepReadLabel(for: $0) }
        }
        .padding(.top, 10)
        .overlay(alignment: .top) { Rule() }

        if let problem = work.settingsProblem(for: .keepReadGB) {
            ProblemLine(text: problem) { work.dismissSettingsProblem(for: .keepReadGB) }
                .padding(.top, 8)
        }
    }

    private func keepReadField(_ current: Int) -> some View {
        HStack(spacing: 6) {
            TextField(
                "",
                text: $keepReadFieldState.text,
                prompt: Text(String(current)).foregroundStyle(HG.dim)
            )
            .textFieldStyle(.plain)
            .type(.macMono)
            .foregroundStyle(HG.ink)
            .multilineTextAlignment(typeSize.isAccessibilitySize ? .leading : .trailing)
            .focused($keepReadFocused)
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .frame(minWidth: gbFieldWidth, maxWidth: typeSize.isAccessibilitySize ? gbFieldWidth * 1.5 : gbFieldWidth, minHeight: 26)
            .background { RoundedRectangle(cornerRadius: 7).fill(HG.raised) }
            .overlay {
                RoundedRectangle(cornerRadius: 7)
                    .strokeBorder(keepReadFocused ? HG.accent : HG.rule, lineWidth: 1)
                    .allowsHitTesting(false)
            }
            .accessibilityLabel(Copy.Models.keepReadFieldLabel)
            .onSubmit {
                let live = app.modelsWork?.settings?.keepReadGB ?? current
                let toSave = keepReadFieldState.submit(current: live)
                keepReadFocused = false
                if let toSave { saveKeepReadGB(toSave) }
            }

            Text(Copy.Models.gigabytesUnit)
                .type(.macMono)
                .foregroundStyle(HG.muted)
                .fixedSize()
                .accessibilityHidden(true)
        }
        .onAppear {
            keepReadFieldState.sync(confirmed: app.modelsWork?.settings?.keepReadGB ?? current)
            // Opening the page is no wish to type here, though macOS takes the first field.
            Task {
                try? await Task.sleep(for: .milliseconds(100))
                keepReadFocused = false
            }
        }
        .onChange(of: current) { _, next in
            keepReadFieldState.sync(confirmed: next)
        }
        .onChange(of: keepReadFocused) { _, isFocused in
            let live = app.modelsWork?.settings?.keepReadGB ?? current
            if let toSave = keepReadFieldState.focusChanged(isFocused: isFocused, current: live) {
                saveKeepReadGB(toSave)
            }
        }
        .onDisappear {
            if keepReadFocused {
                let live = app.modelsWork?.settings?.keepReadGB ?? current
                let toSave = keepReadFieldState.focusChanged(isFocused: false, current: live)
                keepReadFocused = false
                if let toSave {
                    saveKeepReadGB(toSave)
                }
            }
        }
    }

    private func saveKeepReadGB(_ gigabytes: Int) {
        Task {
            await app.changeModelSettings(ModelSettingsChange(keepReadGB: gigabytes))
            // Sync even if a refusal reverted within the same frame without firing onChange.
            if let confirmed = app.modelsWork?.settings?.keepReadGB {
                keepReadFieldState.syncAfterSave(confirmed: confirmed)
            }
        }
    }

    // MARK: - Helper models

    @ViewBuilder
    private func helperModelsSection(_ modelSettings: ModelSettings, work: ModelsWork) -> some View {
        MacLabel(Copy.Models.helperHeading)
            .padding(.top, 24)
            .padding(.bottom, 6)

        SwitchRow(
            title: Copy.Models.useHelperModels,
            note: Copy.Models.useHelperModelsNote,
            isOn: Binding(
                get: { modelSettings.useHelperModels },
                set: { next in
                    guard next != modelSettings.useHelperModels else { return }
                    Task { await app.changeModelSettings(ModelSettingsChange(useHelperModels: next)) }
                }
            )
        )

        if let problem = work.settingsProblem(for: .useHelperModels) {
            ProblemLine(text: problem) { work.dismissSettingsProblem(for: .useHelperModels) }
                .padding(.top, 8)
        }
    }

    // MARK: - Run models with

    @ViewBuilder
    private func runnerSection(_ modelSettings: ModelSettings, work: ModelsWork) -> some View {
        let rows = ModelSettingsModel.runners(
            current: modelSettings.runWith,
            isLMStudioInstalled: isLMStudioInstalled
        )

        MacLabel(Copy.Models.runWithHeading)
            .padding(.top, 24)
            .padding(.bottom, 6)

        VStack(spacing: 0) {
            ForEach(rows) { row in
                Button {
                    guard !row.isSelected else { return }
                    if row.runWith == .own {
                        addressFieldState.discardEdit()
                        addressFocused = false
                    }
                    Task { await app.changeModelSettings(ModelSettingsChange(runWith: row.runWith)) }
                } label: {
                    HStack(spacing: 12) {
                        ChoiceMark(isOn: row.isSelected, size: 14)
                        MacRowText(
                            title: row.title,
                            note: row.note,
                            isStrong: row.isSelected,
                            noteLines: nil
                        )
                        .fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.vertical, 8)
                    .frame(minHeight: 50, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
                }
                .buttonStyle(.row)
                .accessibilityElement(children: .combine)
                .accessibilityAddTraits(row.isSelected ? [.isButton, .isSelected] : .isButton)
            }
        }

        if let problem = work.settingsProblem(for: .runWith) {
            ProblemLine(text: problem) { work.dismissSettingsProblem(for: .runWith) }
                .padding(.top, 8)
        }
    }

    // MARK: - LM Studio address

    @ViewBuilder
    private func lmStudioAddressSection(_ helperSettings: HelperSettings, isFirst: Bool) -> some View {
        MacLabel(Copy.Models.lmStudioAddress)
            .padding(.top, isFirst ? 0 : 24)
            .padding(.bottom, 6)

        VStack(alignment: .leading, spacing: 8) {
            Text(Copy.Models.lmStudioAddressNote)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)

            Group {
                if typeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 8) {
                        addressField
                        saveAddressButton
                    }
                } else {
                    HStack(spacing: 12) {
                        addressField
                        saveAddressButton
                    }
                }
            }
        }
        .padding(.top, 10)
        .overlay(alignment: .top) { Rule() }
        .onAppear {
            addressFieldState.sync(saved: helperSettings.lmStudioURL)
        }
        .onChange(of: helperSettings.lmStudioURL) { _, next in
            addressFieldState.sync(saved: next)
        }
        .onChange(of: addressFocused) { _, isFocused in
            if let next = addressFieldState.focusChanged(isFocused: isFocused) {
                sendAddressSave(next)
            }
        }
        .onDisappear {
            if addressFocused {
                let next = addressFieldState.focusChanged(isFocused: false)
                addressFocused = false
                if let next {
                    sendAddressSave(next)
                }
            }
        }

        if let addressProblem = addressFieldState.problem {
            ProblemLine(text: addressProblem) { addressFieldState.problem = nil }
                .padding(.top, 8)
        }
    }

    private var addressField: some View {
        TextField("", text: $addressFieldState.text)
            .textFieldStyle(.plain)
            .type(.macMono)
            .foregroundStyle(HG.ink)
            .focused($addressFocused)
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            .frame(minHeight: 32)
            .overlay {
                RoundedRectangle(cornerRadius: 9)
                    .strokeBorder(addressFocused ? HG.accent : HG.dim, lineWidth: 1)
                    .allowsHitTesting(false)
            }
            .accessibilityLabel(Copy.Models.lmStudioAddress)
            .onSubmit {
                let next = addressFieldState.submit()
                addressFocused = false
                if let next {
                    sendAddressSave(next)
                }
            }
    }

    private var saveAddressButton: some View {
        Button(Copy.Models.save) {
            let next = addressFieldState.submit()
            addressFocused = false
            if let next {
                sendAddressSave(next)
            }
        }
        .buttonStyle(.macQuiet(HG.accentText, .macRow))
        .disabled(!addressFieldState.canSave)
        .fixedSize()
    }

    private func sendAddressSave(_ initial: String) {
        Task {
            var currentToSend: String? = initial
            while let url = currentToSend {
                let error = await app.changeLMStudioURL(url)
                let saved = app.settings?.lmStudioURL ?? addressFieldState.saved
                currentToSend = addressFieldState.finishSave(sent: url, saved: saved, error: error)
            }
        }
    }

    // MARK: - macOS actions

    private func refreshInstalledState() {
        let installed = LMStudio.app != nil
        if isLMStudioInstalled != installed {
            isLMStudioInstalled = installed
        }
    }

    private func openAccessSetting() {
        if let open = work?.onOpenAccessSetting {
            open()
        } else {
            Outside.openPrivacyFilesAndFolders()
        }
    }

    private func chooseFolder(
        prompt: String,
        message: String,
        startingAt start: String? = nil,
        onChoose: @escaping (String) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        panel.prompt = prompt
        panel.message = message
        if let start, !start.isEmpty {
            panel.directoryURL = URL(fileURLWithPath: start)
        }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        onChoose(url.path)
    }
}

struct DefaultContextRow: View {
    @Binding var length: Int

    private var choices: [Int] {
        let sizes = [1, 2, 4, 8, 16, 32, 48, 64, 96, 128, 192, 256, 384, 512, 768, 1024]
        return Set(sizes.map { $0 * 1024 } + [0, length]).sorted()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 12) {
                    title.fixedSize()
                    Spacer(minLength: 0)
                    picker.fixedSize()
                }
                VStack(alignment: .leading, spacing: 8) {
                    title
                    picker
                }
            }

            Text(Copy.Models.defaultContextNote)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.vertical, 12)
    }

    private var title: some View {
        Text(Copy.Models.defaultContext).type(.macRow).foregroundStyle(HG.ink)
    }

    private var picker: some View {
        Picker(Copy.Models.defaultContext, selection: $length) {
            ForEach(choices, id: \.self) { size in
                Text(size == 0 ? Copy.Length.automatic : ContextScale.label(size)).tag(size)
            }
        }
        .labelsHidden()
        .frame(minWidth: 128)
    }
}
