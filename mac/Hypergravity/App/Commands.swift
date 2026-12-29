import AppKit

/// What the keys and the menus do. They act on the window in front.
extension Desk {
    private var session: SessionSummary? { current?.sessionID.flatMap(app.session) }
    private var targetProjectPath: String? {
        if let session { return session.effectiveProjectPath }
        if let projectPath = current?.projectPath { return projectPath }
        return app.newestProjectPath
    }
    private var conversation: Conversation? { session.flatMap { app.conversation($0.id) } }
    private var standing: Standing? {
        guard let session, let conversation, let current else { return nil }
        return Standing(session, conversation.socket, current, app)
    }

    func can(_ command: AppCommand) -> Bool {
        guard current?.ask == nil else { return false }
        // While something is looked for, Return belongs to what was found.
        if current?.finding != nil || current?.isSearching == true {
            switch command {
            case .send, .steerNow, .stop, .approve, .reject, .dictate, .readAloud, .copyLastAnswer: return false
            default: break
            }
        }
        return canIgnoringOverlay(command)
    }

    private var openFileWork: FileWork? {
        guard current?.side == .files,
              current?.openApproval == nil,
              let id = current?.sessionID,
              let path = current?.file,
              let files = app.files else {
            return nil
        }
        return files.work(FileKey(place: .session(id), path: path), asText: current?.isAsText ?? false)
    }

    static func canRunFileCommandFromSearch(_ command: AppCommand, on work: FileWork?) -> Bool {
        guard let work else { return false }
        switch command {
        case .save:
            return work.canType
        case .goToLine:
            return work.phase == .open && work.text != nil
        default:
            return false
        }
    }

    static func performFileCommand(_ command: AppCommand, on work: FileWork) {
        if command == .save {
            work.save(isAsked: true)
        } else if command == .goToLine {
            work.asksForLine = true
        }
    }

    /// Evaluates availability as it will be once the `⌘K` panel closes.
    func canFromSearch(_ command: AppCommand) -> Bool {
        guard current?.ask == nil else { return false }
        if command == .save || command == .goToLine {
            if let action = command.action, NSApplication.shared.target(forAction: action) != nil {
                return true
            }
            return Self.canRunFileCommandFromSearch(command, on: openFileWork)
        }
        if current?.finding != nil {
            switch command {
            case .send, .steerNow, .stop, .approve, .reject, .dictate, .readAloud, .copyLastAnswer:
                return false
            default:
                break
            }
        }
        return canIgnoringOverlay(command)
    }

    func disabledReason(for command: AppCommand, fromSearch: Bool = false) -> String? {
        guard !(fromSearch ? canFromSearch(command) : can(command)) else { return nil }
        if current?.ask != nil {
            return Copy.CommandReason.closeTheOpenPromptFirst // words: draft
        }
        if current?.finding != nil || (!fromSearch && current?.isSearching == true) {
            switch command {
            case .send, .steerNow, .stop, .approve, .reject, .dictate, .readAloud, .copyLastAnswer:
                return Copy.CommandReason.closeTheOpenSearchPanelFirst // words: draft
            default:
                break
            }
        }
        switch command {
        case .findFile, .findWords:
            return session == nil ? Copy.CommandReason.openASessionFirst : Copy.CommandReason.filesArentAvailableYet // words: draft
        case .goToLine:
            return Copy.CommandReason.openAFileFirst // words: draft
        case .save:
            if fromSearch, openFileWork != nil {
                return Copy.CommandReason.fileCantBeEditedRightNow // words: draft
            }
            return Copy.CommandReason.openAFileFirst // words: draft
        case .project:
            return app.supportsProjects ? Copy.CommandReason.noProjectOpen : Copy.CommandReason.updateHypergravityOnYourMac // words: draft
        case .decisions, .rules:
            return Copy.CommandReason.notConnectedYet // words: draft
        case .dictate:
            guard let current else { return Copy.CommandReason.openAWindowFirst } // words: draft
            if let queue = current.decisionModel {
                return queue.busy ? Copy.CommandReason.waitForTheCurrentDecisionTo : Copy.CommandReason.decisionsArentReadyYet // words: draft
            }
            if current.place == .start {
                if current.startVoice.state.attachedClip != nil { return Copy.CommandReason.removeTheAttachedAudioClipFirst } // words: draft
                return Copy.CommandReason.waitForTheCurrentActionTo // words: draft
            }
            guard let session, let conversation else { return Copy.CommandReason.openASessionFirst } // words: draft
            if session.isImportedPhone { return Copy.Speaking.importedPhoneNote }
            if conversation.voice.state.attachedClip != nil { return Copy.CommandReason.removeTheAttachedAudioClipFirst } // words: draft
            return Copy.CommandReason.waitForTheCurrentActionTo // words: draft
        case .readAloud:
            guard let current else { return Copy.CommandReason.openAWindowFirst } // words: draft
            if let queue = current.decisionModel {
                return queue.busy ? Copy.CommandReason.waitForTheCurrentDecisionTo : Copy.CommandReason.decisionsArentReadyYet // words: draft
            }
            if current.place == .start || session == nil {
                return Copy.CommandReason.openASessionFirst // words: draft
            }
            return Copy.Speaking.nothingToRead
        case .nextWaiting:
            return Copy.CommandReason.noSessionsWaitingForYou // words: draft
        case .previousSession, .nextSession:
            return Copy.CommandReason.noOtherSessionToOpen // words: draft
        case .sidebar:
            return Copy.CommandReason.notAvailableInASingleSession // words: draft
        case .ownWindow:
            return session == nil ? Copy.CommandReason.openASessionFirst : Copy.CommandReason.alreadyInASeparateWindow // words: draft
        case .pin:
            return app.supportsOrganization ? Copy.CommandReason.openASessionFirst : Copy.CommandReason.updateHypergravityOnYourMac // words: draft
        case .later:
            if !app.supportsOrganization { return Copy.CommandReason.updateHypergravityOnYourMac } // words: draft
            return session?.isArchived == true ? Copy.CommandReason.unarchiveThisSessionFirst : Copy.CommandReason.openASessionFirst // words: draft
        case .archive:
            if !app.supportsOrganization { return Copy.CommandReason.updateHypergravityOnYourMac } // words: draft
            return session == nil ? Copy.CommandReason.openASessionFirst : Copy.CommandReason.waitUntilThisSessionStops // words: draft
        case .copyLastAnswer:
            if current?.place == .start || session == nil {
                return Copy.CommandReason.openASessionFirst // words: draft
            }
            return Copy.Speaking.nothingToRead
        case .rename, .delete, .showInFinder, .openTerminal, .terminal, .preview, .changes, .files, .env, .plan, .agreed, .request, .agents:
            return Copy.CommandReason.openASessionFirst // words: draft
        case .checks:
            return Copy.CommandReason.noChecksForThisSession // words: draft
        case .copyDiff:
            return Copy.CommandReason.noChangesToCopy // words: draft
        case .stop where current?.place == .rules && current?.rulesTab == .night:
            return Copy.CommandReason.noNightShiftRunning // words: draft
        case .stop:
            return Copy.CommandReason.nothingIsRunning // words: draft
        case .approve, .reject:
            return Copy.CommandReason.nothingIsWaitingForApproval // words: draft
        case .send, .steerNow:
            return Copy.CommandReason.writeAMessageFirst // words: draft
        case .newSession, .openFolder, .search, .listOrder, .thisMac, .pair, .keyboard:
            return nil
        }
    }

    private func canIgnoringOverlay(_ command: AppCommand) -> Bool {
        switch command {
        case .findFile, .findWords: return session != nil && app.files != nil
        case .goToLine, .save: return command.action.map { NSApplication.shared.target(forAction: $0) != nil } ?? false
        case .newSession, .openFolder, .search, .listOrder, .thisMac, .pair, .keyboard: return true
        case .project: return app.supportsProjects && targetProjectPath != nil
        case .decisions, .rules: return app.client != nil
        case .dictate, .readAloud:
            guard let current else { return false }
            if let queue = current.decisionModel { return queue.ready && !queue.busy }
            if current.place == .start {
                return command == .dictate && !current.isStarting && current.queuedStart == nil
                    && !current.isImporting && current.startVoice.state.attachedClip == nil
            }
            guard let session, let conversation else { return false }
            if command == .readAloud {
                return VoiceControlsModel.lastAssistantAnswer(in: conversation.socket.messages) != nil
            }
            return current.visibleVoice === conversation.voice && !session.isImportedPhone
                && !conversation.sendingDraft && conversation.voice.state.attachedClip == nil
        case .nextWaiting: return !app.groups.waiting.isEmpty
        case .previousSession, .nextSession:
            guard let first = app.groups.all.first else { return false }
            return app.groups.all.count > 1 || current?.sessionID != first.id
        case .sidebar: return current?.isSingle == false
        case .ownWindow: return session != nil && current?.isSingle == false
        case .pin: return session != nil && app.supportsOrganization
        case .later:
            guard let session, app.supportsOrganization else { return false }
            return !session.isArchived
        case .archive:
            guard let session, app.supportsOrganization else { return false }
            return session.isArchived || ListRowActions.canArchive(session)
        case .copyLastAnswer:
            guard let conversation else { return false }
            return VoiceControlsModel.lastAssistantAnswer(in: conversation.socket.messages) != nil
        case .rename, .delete, .showInFinder, .openTerminal, .terminal, .preview, .changes, .files, .env, .agreed, .request, .agents: return session != nil
        case .checks: return standing?.work?.checks != nil || standing?.work?.proof?.hasProof == true || current?.side == .checks
        case .plan: return session != nil
        case .copyDiff: return conversation?.changes?.files.isEmpty == false
        case .stop where current?.place == .rules && current?.rulesTab == .night:
            return app.night?.shift?.state == .running || app.night?.shift?.state == .paused
        case .stop: return conversation?.socket.agentState.isActive == true || standing?.work?.offers(.stop) != nil
        case .approve, .reject: return standing?.approval != nil
        case .send, .steerNow:
            guard let current else { return false }
            return current.place == .start ? current.canSendFromStart(app: app) : conversation?.hasDraft == true
        }
    }

    /// What the menu says, since some of them go both ways.
    func title(_ command: AppCommand) -> String {
        func toggle(_ isOn: Bool) -> String { isOn ? Copy.Screen.labelHide(command.title) : Copy.Screen.labelShow2(command.title) }
        switch command {
        case .newSession where current?.place == .rules: return Copy.Rules.newRule
        case .sidebar: return toggle(current?.showsSidebar == true)
        case .listOrder: return app.preferences.listOrder == .state ? Copy.List.byProject : Copy.List.byState
        case .pin: return session?.pinned == true ? Copy.List.unpin : Copy.List.pin
        case .archive: return session?.isArchived == true ? Copy.List.unarchive : Copy.List.archive
        case .changes: return toggle(isOpen(.changes))
        case .preview: return toggle(isOpen(.preview))
        case .checks: return toggle(isOpen(.checks))
        case .plan: return toggle(isOpen(.plan))
        case .request: return toggle(isOpen(.request))
        case .agents: return toggle(isOpen(.agents))
        case .files: return toggle(isOpen(.files))
        case .env: return toggle(isOpen(.env))
        default: return command.title
        }
    }

    private func isOpen(_ side: WindowModel.Side) -> Bool { current?.side == side && current?.openApproval == nil }

    func perform(_ command: AppCommand) {
        guard can(command) else { return }
        switch command {
        case .rules: openMain().showRules()
        case .newSession:
            if let current, current.place == .rules, current.rulesTab == .active {
                current.newRuleRequest += 1
            } else if let current, current.place == .rules, current.rulesTab == .night, app.night != nil {
                current.writeForTonight()
            } else { startNew() }
        case .openFolder:
            FolderPanel.choose(from: app.suggestedFolder) { [weak self] in self?.startNew(folder: $0) }
        case .ownWindow: if let session { openAlone(session.id) }
        case .search: (current ?? openMain()).isSearching.toggle()
        case .decisions: openMain().showDecisions()
        case .dictate:
            if let queue = current?.decisionModel { queue.voice() } else { dictate() }
        case .readAloud:
            if let queue = current?.decisionModel {
                queue.read()
            } else if let session, let conversation,
                      let text = VoiceControlsModel.lastAssistantAnswer(in: conversation.socket.messages) {
                _ = MacSpeechPlayback.shared.toggleAnswer(text, sessionID: session.id)
            }
        case .copyLastAnswer:
            if let conversation,
               let text = VoiceControlsModel.lastAssistantAnswer(in: conversation.socket.messages) {
                Clipboard.copy(text)
            }
        case .nextWaiting: if let next = app.groups.nextWaiting(after: current?.sessionID) { show(next.id) }
        case .previousSession: if let target = adjacentSession(offset: -1) { show(target.id) }
        case .nextSession: if let target = adjacentSession(offset: 1) { show(target.id) }
        case .project: if let path = targetProjectPath { showProject(path) }
        case .thisMac: showMac()
        case .pair: openPairing()
        case .keyboard: openSettings(.keyboard)
        case .sidebar: current?.showsSidebar.toggle()
        case .listOrder: app.toggleListOrder()
        case .changes: current?.toggle(.changes)
        case .preview: current?.toggle(.preview)
        case .checks: current?.toggle(.checks)
        case .plan: current?.toggle(.plan)
        case .agreed: current?.toggleAgreed()
        case .request: current?.toggle(.request)
        case .agents: current?.toggle(.agents)
        case .files: current?.toggle(.files)
        case .env: current?.toggle(.env)
        case .pin: if let session { app.setPinned(session.id, !session.pinned) }
        case .later: if let session { presentLaterMenu(for: session) }
        case .archive: if let session { app.setArchived(session.id, !session.isArchived) }
        case .rename: if let session { current?.ask = .rename(session.id) }
        case .delete: if let session { Task { await app.delete(session.id) } }
        case .showInFinder: if let session { Outside.showInFinder(session.workspacePath) }
        case .terminal: current?.terminal.toggle()
        case .openTerminal: if let session { Outside.openTerminal(in: session.workspacePath) }
        case .findFile: find(.files)
        case .findWords: find(.words)
        case .goToLine, .save:
            if let action = command.action, NSApplication.shared.target(forAction: action) != nil {
                NSApplication.shared.sendAction(action, to: nil, from: nil)
            } else if let work = openFileWork {
                Self.performFileCommand(command, on: work)
            }
        case .copyDiff:
            if let files = conversation?.changes?.files { Clipboard.copy(files.map(\.diff).joined(separator: "\n")) }
        case .stop where current?.place == .rules && current?.rulesTab == .night:
            current?.stopNightRequest += 1
        case .stop:
            if let conversation, let work = standing.map(\.work) { Task { await conversation.steps.run(.stop, work: work) } }
        case .send: current?.send(now: false, app)
        case .steerNow: current?.send(now: true, app)
        case .approve: answer(.approve)
        case .reject: answer(.reject)
        }
    }

    private func dictate() {
        guard let window = current else { return }
        let voice: VoiceControlsModel
        let source: DictationSource
        let read: () -> String
        let write: (String) -> Void
        if window.place == .start {
            let path = window.new.folder ?? app.suggestedFolder
            voice = window.startVoice
            source = .project(path: path, workspaceName: WithoutProject.covers(path) ? nil : path.map(PathWords.name))
            read = { [weak window] in window?.new.text ?? "" }
            write = { [weak window] in window?.new.text = $0 }
        } else if let session, let conversation {
            voice = conversation.voice
            source = .session(
                sessionID: session.id, changedPaths: conversation.changes?.files.map(\.path) ?? [],
                branch: conversation.changes?.branch ?? session.branch, workspaceName: session.workspaceName
            )
            read = { [weak conversation] in conversation?.draft ?? "" }
            write = { [weak conversation] in conversation?.draft = $0 }
        } else { return }
        guard window.visibleVoice === voice else { return }
        if voice.isBusy { voice.stopActiveCapture(); return }
        guard voice.setMode(.dictate, acceptsAudio: false, isImportedPhoneSession: false) else { return }
        voice.toggleMic(source: source, currentDraft: read, onDraftChange: write,
                        acceptsAudio: false, isImportedPhoneSession: false)
    }

    private func find(_ what: WindowModel.Finding) {
        guard let current else { return }
        current.isSearching = false
        current.finding = current.finding == what ? nil : what
    }

    /// Something that is not on screen yet is shown first and answered by the next press.
    private func answer(_ decision: ApprovalDecision) {
        guard let approval = standing?.approval, let current else { return }
        guard current.hasSeen(approval) else { return current.look(at: approval) }
        Task { await app.decide(approval, decision) }
    }

    /// The sessions in the order of the list, for Command 1 to 9.
    func show(number: Int) {
        let all = app.groups.all
        if all.indices.contains(number - 1) { show(all[number - 1].id) }
    }

    private func adjacentSession(offset: Int) -> SessionSummary? {
        let all = app.groups.all
        guard !all.isEmpty else { return nil }
        guard let id = current?.sessionID, let index = all.firstIndex(where: { $0.id == id }) else {
            return offset >= 0 ? all.first : all.last
        }
        return all[(index + offset + all.count) % all.count]
    }

    private func presentLaterMenu(for session: SessionSummary) {
        let menu = NSMenu(title: Copy.List.later)
        let handler = LaterMenuHandler()
        if session.isLater {
            menu.addItem(handler.item(Copy.List.bringBack) { [weak self] in
                self?.app.setLater(session.id, "off")
            })
            menu.addItem(.separator())
        }
        for preset in LaterPreset.options() {
            menu.addItem(handler.item(preset.title) { [weak self] in
                self?.app.setLater(session.id, preset.value())
            })
        }
        #if !HG_TESTING
        withExtendedLifetime(handler) {
            menu.popUp(positioning: nil, at: NSEvent.mouseLocation, in: nil)
        }
        #else
        _ = (menu, handler)
        #endif
    }
}

@MainActor
private final class LaterMenuHandler: NSObject {
    private var actions: [ObjectIdentifier: () -> Void] = [:]

    func item(_ title: String, action: @escaping () -> Void) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: #selector(run(_:)), keyEquivalent: "")
        item.target = self
        actions[ObjectIdentifier(item)] = action
        return item
    }

    @objc private func run(_ sender: NSMenuItem) {
        actions[ObjectIdentifier(sender)]?()
    }
}

private extension AppCommand {
    /// These belong to the text in which the cursor stands, in whatever window that is.
    var action: Selector? {
        switch self {
        case .save: return #selector(CodeTextView.saveDocument(_:))
        case .goToLine: return #selector(CodeTextView.goToLine(_:))
        default: return nil
        }
    }
}

extension WindowModel {
    /// Carries out a step of the session in this window: a button of the row above the message
    /// box, or the same one on the page it belongs to.
    func take(_ step: Work.Step, _ now: Standing, in conversation: Conversation, _ app: AppModel) {
        switch WorkSteps.place(of: step, in: now.work) {
        case .answer: answer(now.question, in: conversation)
        case let .work(place): open(Side(place))
        case .goBack: ask = .restore(conversation.id, before: nil)
        case .pullRequest: showPullRequest(for: step)
        case let .web(url): Outside.open(url)
        case nil:
            guard let action = step.action else { return }
            if let approval = now.approval, let decision = action.decision {
                let answer: ApprovalDecision = approval.isHook && action == .alwaysAllow ? .approveHook : decision
                Task { await app.decide(approval, answer) }
            } else {
                Task { await conversation.steps.run(action, work: now.work, agent: step.agentID, model: step.modelID) }
            }
        }
    }

    func showPullRequest(for step: Work.Step) {
        if step.action == .openRequest { return openRequestTab() }
        open(.changes)
        gitForm = .pullRequest
    }

    /// Sends what was chosen or typed.
    private func answer(_ question: UserQuestion?, in conversation: Conversation) {
        let draft = conversation.answer
        guard let question else { return }
        guard let answer = draft.answer(to: question) else { return askForAnswer() }
        Task { draft.didFail = await !conversation.socket.answerQuestion(questionID: question.id, answer: answer) }
    }

    /// Sends what is in this window's message box, or starts the session it describes.
    func send(now: Bool, _ app: AppModel) {
        switch place {
        // A key belongs into a file and not into a conversation, so a message with one waits.
        // While a download is selected, `armQueuedStart` owns the key and Auto checks in order.
        case .start:
            guard queuedStart == nil, !startVoice.isBusy else { return }
            if cloudStart.chosen {
                guard new.pictures.isEmpty, startVoice.state.attachedClip == nil else {
                    cloudStart.problem = Copy.Cloud.textOnly
                    return
                }
                let message = new.text
                guard keys.maySend(message) else { return }
                cloudStart.send(message) { [weak self] in
                    if self?.new.text == message { self?.new.text = "" }
                }
                return
            }
            guard !HelperSelection.needsTask(new.text) else { return }
            if Self.isTonight(new.text) { queueTonight(app); return }
            if let download = selectedDownload(in: app) {
                guard startVoice.state.attachedClip == nil else { return }
                start(app, download: download)
            } else if canWait(app) {
                // It looks for keys itself, and one that was left in the message is asked about only once.
                waitForAnybody(app)
            } else if keys.maySend(new.text) {
                start(app)
            }
        case .mac, .project, .decisions, .rules: break
        case let .session(id):
            guard let session = app.session(id), let conversation = app.conversation(id), conversation.hasDraft,
                  !conversation.voice.isBusy, !conversation.sendingDraft else { return }
            guard !session.isImportedPhone, !HelperSelection.needsTask(conversation.draft) else { return }
            let audio = conversation.voice.state.attachedClip
            if Self.isTonight(conversation.draft) { queueTonight(app); return }
            let draft = PastedDraft(conversation.draft)
            if SlashCommand.run(draft.said, session: session, window: self, app: app) {
                // Documents stay in the box, as pictures do.
                conversation.draft = draft.saying("")
            } else if terminal.pick(draft.said) {
                return
            } else if keys.maySend(conversation.draft) {
                if audio != nil, conversation.voice.sendRefusalMessage(
                    content: conversation.draft, images: conversation.pictures, agentID: session.agentID,
                    acceptsAudio: session.worker.acceptsAudio(agents: app.agents, models: app.models)
                ) != nil { return }
                let text = conversation.draft
                let pictures = conversation.pictures
                let pins = conversation.pins
                Task {
                    guard conversation.draft == text, conversation.pictures == pictures, conversation.pins == pins,
                          let latest = app.session(id), !latest.isImportedPhone,
                          audio == nil || latest.worker.acceptsAudio(agents: app.agents, models: app.models) else { return }
                    await conversation.send(now: now, audio: audio)
                }
            }
        }
    }

    private func start(_ app: AppModel, download: ModelDownload? = nil) {
        let audio = startVoice.state.attachedClip
        guard !startVoice.isBusy, new.isReady || audio != nil, !isStarting, queuedStart == nil else { return }
        if audio != nil {
            guard download == nil, let worker = new.worker ?? app.suggestedWorker,
                  startVoice.sendRefusalMessage(content: new.text, images: new.pictures, agentID: worker.agentID,
                      acceptsAudio: worker.acceptsAudio(agents: app.agents, models: app.models)) == nil else { return }
        }
        if let download {
            _ = armQueuedStart(download: download, app: app)
            return
        }
        guard let worker = new.worker ?? app.suggestedWorker,
              AppModel.isWorkerStartable(
                  worker,
                  models: app.chooserModels,
                  agents: app.agents,
                  modelsLoaded: app.modelsWork?.hasLoaded ?? true
              ) else {
            app.problem = Copy.FirstStart.noWorkerToStart
            return
        }
        let request = new
        isStarting = true
        let began = ContinuousClock.now
        Task {
            defer { isStarting = false }
            guard let id = await app.startSession(request, audio: audio, readyID: readyID) else { return }
            await boxHasMoved(since: began)
            if new == request && startVoice.state.attachedClip == audio { resetNew(app) }
            show(id)
        }
    }
}
