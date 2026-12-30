import SwiftUI

/// Who works, with which model and how hard it thinks. The button in the message box says it, a click opens the chooser.
struct WorkerChoice: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let worker: Worker?
    /// While it works, only a model of the same agent can take over.
    var isWorking = false
    @Binding var effort: ReasoningEffort
    @Binding var context: Int
    @Binding var isFast: Bool
    /// Work that has not begun can wait for a model that is still downloading.
    var takesDownloads = false
    var isGitRepo = false
    var onCleanHandOver: ((Worker) -> Void)? = nil
    var onStartRace: (() -> Void)? = nil
    var openModels: (() -> Void)? = nil
    let onChoose: (Worker) -> Void

    var body: some View {
        let dials = ModelDials(
            worker, models: app.chooserModels, agents: app.agents, localEfforts: app.modelEfforts,
            effort: $effort, length: $context, isFast: $isFast, isWorking: isWorking
        )
        ChoiceButton(
            choice: .worker, title: "", words: words(dials), label: Copy.Box.worker, isBare: true, request: window.whoRequest
        ) { close in
            let choices = ModelChoices(
                app.chooserKnown, chosen: worker.map { [$0] } ?? [],
                rules: ModelChoices.Rules(isWorking: isWorking, takesDownloads: takesDownloads)
            )
            ModelChooser(choices, dials: dials, desk: desk(choices, close), onTake: onChoose) {
                close()
                // Whoever is done here goes on to write.
                window.focus()
            }
            .modifier(WatchAgents(andLimits: true))
            .task {
                while !Task.isCancelled {
                    await app.refreshBorrowedModels()
                    try? await Task.sleep(for: .seconds(3))
                }
            }
        }
    }

    private func words(_ dials: ModelDials) -> ChosenWords {
        guard let worker else {
            return ChosenWords(model: app.hasOverview ? Copy.Screen.labelNoModel : Copy.Box.worker)
        }
        return ChosenWords(
            model: window.downloadName(of: worker, in: app) ?? worker.modelName(models: app.chooserModels, agents: app.agents),
            levels: dials.levels, effort: effort, isFast: dials.fastPrice != nil && isFast
        )
    }

    private func desk(_ choices: ModelChoices, _ close: @escaping () -> Void) -> ChooserDesk {
        var desk = app.chooserDesk
        if let work = app.modelsWork, work.supportsLocalModels {
            desk.browse = { query in
                close()
                work.browseCatalog(query)
                if window.isSingle || openModels != nil {
                    Desk.shared.openMain().showMac(.getModel)
                } else {
                    window.showMac(.getModel)
                }
            }
        }
        desk.extras = { who in
            var extras: [ChooserDesk.Extra] = []
            if app.workersSupported, let onCleanHandOver, let target = choices.heir(who) {
                extras.append(ChooserDesk.Extra(title: Copy.Workers.cleanHandOver, isAble: !isWorking) {
                    close()
                    onCleanHandOver(target)
                })
            }
            if who == .thisMac, !window.isSingle {
                extras.append(ChooserDesk.Extra(title: Copy.Screen.labelModelsAndMemory) {
                    close()
                    if let openModels { openModels() } else { window.showMac(.downloadedModels) }
                })
            }
            return extras
        }
        if app.workersSupported, isGitRepo, let onStartRace {
            desk.below = ChooserDesk.Extra(title: Copy.Workers.startRace, icon: .race, isAble: !isWorking) {
                close()
                onStartRace()
            }
        }
        return desk
    }

}

extension AppModel {
    /// Everything that is known about who could do the work.
    var chooserKnown: ModelChoices.Known {
        ModelChoices.Known(
            agents: agents, models: chooserModels, usage: workers?.agents ?? [], memory: memory,
            recent: sessions.sorted { $0.updatedAt > $1.updatedAt }.map(\.worker),
            hints: workersSupported ? workers?.hints ?? [:] : [:], noModels: noModelsLine
        )
    }

    var chooserSource: ChooserSource {
        ChooserSource(
            known: chooserKnown, localEfforts: modelEfforts, desk: chooserDesk,
            watch: { [weak self] in await self?.watchAgents(andLimits: true) }
        )
    }

    /// Loads the model somebody has picked, wherever that was.
    func load(picked worker: Worker) async {
        guard worker.isLocal, worker.lender == nil, worker.modelID != loadedModel?.id else { return }
        if modelsWork == nil {
            await load(worker.modelID, contextLength: 0)
        } else {
            await performModelOffer(.load(modelID: worker.modelID, contextLength: 0))
        }
    }

    var chooserDesk: ChooserDesk {
        ChooserDesk(
            client: client,
            signIn: { [weak self] in await self?.signIn(to: $0.id) },
            stopSigningIn: { [weak self] in await self?.stopSigningIn(to: $0.id) },
            lookAgain: { [weak self] in await self?.lookForAgents() },
            notice: modelNotice,
            openPrivacy: { Outside.openPrivacyFilesAndFolders() }
        )
    }

    private var modelNotice: ModelListNotice {
        ModelListNotice.make(
            modelsCount: models.count,
            places: modelPlaces,
            usesLMStudio: usesLMStudio,
            lmStudioOnline: status?.lmStudioOnline ?? true,
            isLooking: modelsWork?.isLooking ?? false,
            hasLoaded: modelsWork?.hasLoaded ?? false,
            device: .mac
        )
    }

    /// An empty list and a closed LM Studio need different things.
    private var noModelsLine: String? {
        guard let empty = modelNotice.emptyLine else { return nil }
        guard usesLMStudio else { return empty }
        switch modelServer {
        case .notInstalled, .closed, .farAway:
            let words = MacSentence(self)
            return SentenceWords.joined([words.title, words.note])
        case .unknown, .noModels, .noneLoaded, .ready:
            return empty
        }
    }
}

private extension WindowModel {
    /// A chosen model that is still on its way has no other name yet.
    func downloadName(of worker: Worker, in app: AppModel) -> String? {
        guard worker.isLocal, worker.modelID.hasPrefix("download:") else { return nil }
        let id = String(worker.modelID.dropFirst("download:".count))
        return app.modelsWork?.download(id: id)?.displayName ?? lastSelectedDownloadName
    }
}
