import SwiftUI

/// Who does the work, with which model and how hard it thinks, in a sheet from below. A tap chooses, and the sheet stays.
struct ChooserSheet: View {
    /// Given along, since a sheet does not always inherit what its screen has.
    @ObservedObject var appState: AppState
    let worker: Worker?
    var rules = ModelChoices.Rules()
    @Binding var effort: ReasoningEffort
    @Binding var context: Int
    @Binding var isFast: Bool
    /// Leads to the page with all models of the Mac, where one can also be downloaded.
    var onShowModels: (() -> Void)?
    var onBrowseModels: (() -> Void)?
    /// Goes on with a summary instead of the whole conversation.
    var onCleanHandOver: ((Worker) -> Void)?
    let onTake: (Worker) -> Void

    @Environment(\.dismiss) private var dismiss
    /// One that does not fit in memory needs a clear yes.
    @State private var asked: ModelInfo?

    private var choices: ModelChoices {
        ModelChoices(appState.chooserKnown, chosen: worker.map { [$0] } ?? [], rules: rules)
    }

    var body: some View {
        let choices = choices
        ChooserSheetPage(
            choices: choices,
            dials: ModelDials(
                worker, models: appState.chooserModels, agents: appState.agents, localEfforts: appState.modelEfforts,
                effort: $effort, length: $context, isFast: $isFast, isWorking: rules.isWorking
            ),
            source: source(choices), onTake: take
        )
        .task {
            while !Task.isCancelled {
                await appState.refreshPlaces()
                try? await Task.sleep(for: .seconds(3))
            }
        }
        .sheet(item: $asked) { model in
            TooLargeSheet(
                model: model,
                macName: appState.connectionConfig?.macName ?? "",
                hostOS: appState.activeComputerOS
            ) { onTake(Worker(modelID: model.id)) }
        }
    }

    private func source(_ choices: ModelChoices) -> ChooserSource {
        var source = appState.chooserSource
        if let work = appState.modelsWork, work.supportsLocalModels, let onBrowseModels {
            source.desk.browse = { query in
                dismiss()
                work.browseCatalog(query)
                onBrowseModels()
            }
        }
        source.desk.extras = { who in
            var extras: [ChooserDesk.Extra] = []
            if let onCleanHandOver, !rules.isWorking, let target = choices.heir(who) {
                extras.append(ChooserDesk.Extra(title: Copy.Workers.cleanHandOver) {
                    dismiss()
                    onCleanHandOver(target)
                })
            }
            if who == .thisMac, let onShowModels {
                extras.append(ChooserDesk.Extra(title: Copy.Screen.labelModelsAndMemory) {
                    dismiss()
                    onShowModels()
                })
            }
            return extras
        }
        return source
    }

    private func take(_ worker: Worker) {
        if worker.isLocal, let model = appState.localModels.first(where: { $0.id == worker.modelID }), !model.fitsInMemory {
            asked = model
        } else {
            onTake(worker)
        }
    }
}

/// A model that does not fit in memory can still be tried, after a clear yes.
private struct TooLargeSheet: View {
    let model: ModelInfo
    let macName: String
    let hostOS: String?
    let onUse: () -> Void

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        let mac = MacWords.kind(macName, os: hostOS)
        BottomSheet(title: Copy.Screen.labelWonTFit("\(model.displayName)")) {
            // Not all of the memory is there for a model, so the Mac's own size would only confuse.
            SheetText(Copy.Screen.labelThisModelNeedsOfMemoryMoreThan("\(model.sizeText)", "\(mac)", "\(mac)"))
            if !details.isEmpty {
                Text(details).type(.mono).foregroundStyle(HG.muted).padding(.top, 14)
            }
            VStack(spacing: 12) {
                Button(Copy.Screen.labelCancel) { dismiss() }.buttonStyle(.pill())
                Button(Copy.Screen.labelUseAnyway) {
                    dismiss()
                    onUse()
                }
                .buttonStyle(.pill(.outlined))
            }
            .padding(.top, 26)
        }
    }

    private var details: String {
        [model.paramsLabel, model.quantFormat, model.architecture, model.isAbliterated ? "abliterated" : ""]
            .filter { !$0.isEmpty }
            .joined(separator: ", ")
    }
}

extension AppState {
    /// Everything that is known about who could do the work.
    var chooserKnown: ModelChoices.Known {
        ModelChoices.Known(
            agents: agents, models: chooserModels, usage: workers?.agents ?? [],
            memory: MemoryShare(status: serverStatus, models: localModels),
            recent: sessions.sorted { $0.updatedAt > $1.updatedAt }.map(\.worker),
            hints: workers?.hints ?? [:], noModels: modelNotice.emptyLine
        )
    }

    var chooserSource: ChooserSource {
        ChooserSource(
            known: chooserKnown, localEfforts: modelEfforts, desk: chooserDesk,
            refresh: { [weak self] in
                async let models: Void? = self?.refreshModelsAndStatus()
                await self?.refreshWorkers()
                _ = await models
            },
            watch: { [weak self] in await self?.watchAgents(andLimits: true) }
        )
    }

    var chooserDesk: ChooserDesk {
        ChooserDesk(
            client: apiClient,
            signIn: { [weak self] in await self?.signIn(to: $0.id) },
            stopSigningIn: { [weak self] in await self?.stopSigningIn(to: $0.id) },
            lookAgain: { [weak self] in await self?.lookForAgents(again: true) },
            notice: modelNotice,
            refresh: { [weak self] in
                await self?.refreshModelsAndStatus()
                await self?.refreshWorkers()
                await self?.lookForAgents(again: true)
            }
        )
    }

    private var modelNotice: ModelListNotice {
        ModelListNotice.make(
            modelsCount: localModels.count,
            places: modelsWork?.listedPlaces ?? modelPlaces,
            usesLMStudio: modelsWork?.usesLMStudio ?? usesLMStudio,
            lmStudioOnline: serverStatus?.lmStudioOnline ?? true,
            isLooking: modelsWork?.isLooking ?? isLookingForModels,
            hasLoaded: modelsWork?.hasLoaded ?? hasLoadedModels,
            device: .phone
        )
    }
}

/// The button that says who does the work, with which level, and opens the chooser.
struct ChosenLabel: View {
    let words: ChosenWords

    var body: some View {
        HStack(spacing: 6) {
            HStack(spacing: 0) {
                Text(words.short).truncationMode(.middle)
                // The level stays readable when a name is long.
                if let rest = words.rest { Text(verbatim: ", " + rest).fixedSize() }
            }
            .lineLimit(1)
            Chevron(direction: .down, width: 7, lineWidth: 1.5)
        }
    }
}
