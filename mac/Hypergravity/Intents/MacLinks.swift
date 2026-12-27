import AppKit

extension WindowModel {
    func fill(_ prompt: PreparedPrompt) {
        cancelQueuedStart()
        startVoice.cancelAll()
        startVoice.removeClip()
        ask = nil
        let folder = prompt.folder ?? (prompt.warning == nil ? new.folder : nil)
        new = NewSession(text: prompt.text, folder: folder, mode: .agent)
        preparedSource = prompt.source
        startNew(folder: folder)
        keys.read(prompt.text)
    }
}

extension Desk {
    func follow(_ link: GlanceDeepLink) async {
        switch link {
        case .pair:
            openPairing()
        case .guest(let guest):
            guard let url = guest.browserURL, confirm(Copy.Validation.openGuestLinkInYourBrowser, Copy.Screen.labelOpen, Copy.Screen.labelCancel) else { return } // words: draft
            NSWorkspace.shared.open(url)
        case .sessionList:
            openMain().showsSidebar = true
        case .decisions:
            openMain().showDecisions()
        case .newPrompt(let project, let prompt, let from):
            if project != nil && !app.hasSessions { _ = await waitForHelper() }
            guard !Task.isCancelled else { return }
            let window = openMain()
            guard !window.isStarting, !window.startVoice.isBusy else { return linkProblem(GlanceCopy.linkInvalid) }
            if !window.new.text.isEmpty || !window.new.pictures.isEmpty || window.queuedStart != nil || window.startVoice.state.attachedClip != nil {
                guard confirm(GlanceCopy.linkReplaceDraftTitle, GlanceCopy.linkReplaceDraft, GlanceCopy.linkKeepDraft) else { return }
            }
            let prepared = PreparedPrompt(project: project, prompt: prompt, from: from, paths: linkPaths)
            window.fill(prepared)
            if let warning = prepared.warning { linkProblem(warning) }
        case .project(let path):
            guard await waitForHelper() else { return linkProblem(GlanceCopy.linkMacUnreachable) }
            guard linkPaths.contains(path) else { return linkProblem(GlanceCopy.linkInvalid) }
            showProject(path)
        case .session(let id, let message, let file):
            guard await waitForHelper(), let client = app.client else { return linkProblem(GlanceCopy.linkMacUnreachable) }
            do {
                let generation = app.connectionGeneration
                let session = try await client.fetchSessionDetail(id: id).session
                guard !Task.isCancelled, generation == app.connectionGeneration, client === app.client, session.id == id else { return }
                app.cacheSession(session)
                let window = openMain()
                window.show(id, messageID: message)
                guard let file else { return }
                let target: GlanceDeepLink.FileTarget?
                switch file {
                case let .secret(path):
                    target = GlanceDeepLink.resolveFileTarget(path, line: nil, in: session.workspacePath)
                case let .file(path, line):
                    target = GlanceDeepLink.resolveFileTarget(path, line: line, in: session.workspacePath)
                }
                switch target {
                case let .secret(path):
                    window.open(.env)
                    window.linkedEnvPath = path
                case let .file(path, line):
                    window.openFile(path, FileTarget(line: line))
                case nil: linkProblem(GlanceCopy.linkInvalid)
                }
            } catch {
                guard !Task.isCancelled else { return }
                let gone = (error as? APIError)?.statusCode == 404
                if gone { openMain().showsSidebar = true }
                linkProblem(gone ? GlanceCopy.linkSessionGone : GlanceCopy.linkMacUnreachable)
            }
        }
    }

    private var linkPaths: [String] {
        app.projects.map(\.path) + app.sessions.map(\.workspacePath)
    }

    private func waitForHelper() async -> Bool {
        for _ in 0..<100 {
            if app.hasSessions && app.isConnected { return true }
            do { try await Task.sleep(for: .milliseconds(100)) } catch { return false }
        }
        return false
    }

    private func confirm(_ title: String, _ accept: String, _ cancel: String) -> Bool {
        let alert = NSAlert()
        alert.messageText = title
        alert.addButton(withTitle: cancel)
        alert.addButton(withTitle: accept)
        return alert.runModal() == .alertSecondButtonReturn
    }

    func linkProblem(_ message: String) {
        guard !Task.isCancelled else { return }
        let alert = NSAlert()
        alert.messageText = message
        alert.runModal()
    }
}
