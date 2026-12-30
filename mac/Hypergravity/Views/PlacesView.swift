import SwiftUI

struct PlacesView: View {
    @Environment(\.scenePhase) private var scenePhase
    @Environment(AppModel.self) private var app
    @State private var places: [PlaceInfo] = []
    @State private var devices: [PlaceDevice] = []
    @State private var links: [GuestLink] = []
    @State private var query = ""
    @State private var detail: PlaceInfo?
    @State private var remote: PlaceInfo?
    @State private var expanded = false
    @State private var adding = false
    @State private var host = ""
    @State private var invitation = ""
    @State private var busy = false
    @State private var problem: String?
    @State private var supported: Bool?
    @State private var loadProblem: String?
    @State private var revision = 0

    init() {}

    #if HG_TESTING
    init(sample: [PlaceInfo], adding: Bool = false, query: String = "") {
        _places = State(initialValue: sample)
        _supported = State(initialValue: true)
        _adding = State(initialValue: adding)
        _query = State(initialValue: query)
    }
    #endif

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if !app.isConnected {
                Text(places.isEmpty ? Copy.Screen.labelNotConnected : Copy.Places.cachedPlacesNote)
            } else if let loadProblem {
                Text(verbatim: loadProblem).foregroundStyle(HG.bad)
                Button(Copy.Places.tryAgain) { Task { await reload() } }.plainButton(HG.accentText)
            } else if supported == nil || busy {
                ProgressView().controlSize(.small)
            }
            if let problem { ProblemLine(text: problem) { self.problem = nil } }
            if supported == false { Text(Copy.Places.olderHelper).foregroundStyle(HG.muted) }
            if supported == true {
                HStack(spacing: 16) {
                    MacLabel(Copy.Places.computersHeading)
                    Spacer()
                    Button(adding ? Copy.Sure.cancel : Copy.Hosted.connect) {
                        if adding { closeForm() } else { adding = true }
                    }.plainButton(HG.accentText)
                    if devices.isEmpty && !adding { pairButton }
                }
                if !adding && places.allSatisfy(\.isLocal) {
                    Text(Copy.Hosted.tip).type(.macNote).foregroundStyle(HG.muted)
                }
                if adding {
                    Text(Copy.Hosted.instructions).type(.macNote).fixedSize(horizontal: false, vertical: true)
                    HStack {
                        SecureField(Copy.Screen.labelPairingLinkFromAnotherMac, text: $invitation) // words: draft
                        let uri = invitation.trimmingCharacters(in: .whitespacesAndNewlines)
                        Button(Copy.Places.pairDevice) {
                            change { api in
                                let _: PlaceInfo = try await api.send(
                                    method: "POST", path: "/api/places/mac", queryItems: [],
                                    body: ["uri": uri], timeout: 20
                                )
                                closeForm()
                            }
                        }.disabled(uri.isEmpty)
                    }
                    Text(Copy.Places.sshTrustNote).type(.macNote)
                    HStack {
                        TextField(Copy.Screen.labelSshAlias, text: $host) // words: draft
                        Button(Copy.Places.addPlace) {
                            change { api in
                                _ = try await api.addSSHPlace(.init(host: host))
                                closeForm()
                            }
                        }.disabled(host.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                }
                // This Mac is what the page is about, so only the others are listed.
                let picker = PlacePickerModel(places: places.filter { !$0.isLocal }, device: .mac, query: query, isExpanded: expanded)
                if picker.showsSearch { TextField(Copy.Places.placeSearch, text: $query) }
                if picker.isEmpty && !picker.trimmedQuery.isEmpty {
                    Text(Copy.Places.placeNoMatch).type(.macNote).foregroundStyle(HG.muted)
                }
                let fold = picker.fold
                LazyVStack(alignment: .leading, spacing: 12) {
                    ForEach(fold.visible) { place in
                        Rule()
                        computer(place)
                    }
                }
                if let title = fold.toggleTitle { Button(title) { expanded.toggle() } }
            }
            if !devices.isEmpty || supported == false {
                HStack {
                    if !devices.isEmpty { MacLabel(Copy.Places.pairedDevicesHeading) }
                    Spacer()
                    pairButton
                }
            }
            ForEach(devices) { device in
                HStack {
                    Text(device.name).lineLimit(1).help(device.name)
                    Text(device.stateLabel).foregroundStyle(HG.muted)
                    Spacer()
                    Menu(device.rights.label) {
                        ForEach(DeviceRights.assignable, id: \.self) { right in
                            Button(right.label) {
                                change { api in
                                    _ = try await api.updateDeviceRights(id: device.id, .init(rights: right))
                                }
                            }
                        }
                    }.fixedSize()
                }
            }
            if !links.isEmpty { MacLabel(Copy.Places.guestLinksHeading) }
            ForEach(links) { link in
                HStack {
                    VStack(alignment: .leading) {
                        Text(link.sessionTitle).lineLimit(1).help(link.sessionTitle)
                        Text(link.expiryText()).type(.macNote)
                        if link.waitingSuggestions > 0 {
                            Text(Copy.Places.waitingSuggestions(link.waitingSuggestions)).type(.macNote)
                        }
                    }
                    Spacer()
                    Button(Copy.Places.revoke) { change { try await $0.revokeGuestLink(id: link.id) } }
                }
            }
        }
        .type(.macRow)
        .buttonStyle(.macQuiet(HG.muted, .macNote, height: 22))
        .sheet(item: $remote) { place in
            if let client = app.client {
                HostedSessions(place: place, client: client)
                    .id(place.id)
            }
        }
        .disabled(busy || !app.isConnected)
        .task(id: app.isConnected && scenePhase == .active ? app.connectionGeneration : nil) {
            guard scenePhase == .active, app.client != nil else { return }
            while !Task.isCancelled, app.isConnected {
                if !busy { await reload() }
                try? await Task.sleep(for: .seconds(8))
            }
        }
    }

    private func closeForm() {
        host = ""
        invitation = ""
        adding = false
        problem = nil
    }

    private var pairButton: some View {
        Button(Copy.Screen.labelPairAPhone) { Desk.shared.openPairing() }.plainButton(HG.accentText)
    }

    private func computer(_ place: PlaceInfo) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            ViewThatFits(in: .horizontal) {
                HStack {
                    if place.isWindows { IconView(.pc) }
                    Text(verbatim: place.name).fixedSize()
                    Spacer()
                    Text(place.routeSummary).foregroundStyle(HG.muted).fixedSize()
                }
                VStack(alignment: .leading, spacing: 4) {
                    Text(verbatim: place.name)
                    Text(place.routeSummary).type(.macNote).foregroundStyle(HG.muted)
                }
            }
            if place.kind == .mac, place.isReady, app.isConnected {
                HostChoices(place: place, useHere: { model in
                    let window = Desk.shared.openMain()
                    guard window.new.text.isEmpty, window.new.pictures.isEmpty else {
                        problem = Copy.Hosted.safeDraft
                        return
                    }
                    window.startNew(mode: .ask)
                    window.new.worker = Worker(modelID: model.id)
                    window.new.contextLength = 0
                }, workThere: { remote = place })
            }
            if let reason = place.disabledReason, reason != place.routeSummary {
                Text(verbatim: reason).type(.macNote)
            }
            if app.isConnected && place.isReady && place.kind != .mac {
                ForEach(place.models.filter(\.isLoaded)) { Text(verbatim: $0.name).type(.macNote) }
            }
            if detail?.id == place.id, let detail {
                ForEach(PlaceDetailFacts.rows(for: detail)) { row in
                    Text(row.title + "  " + row.value).type(.macNote)
                }
                ForEach(detail.projects, id: \.path) { project in
                    Text(project.path).lineLimit(1).truncationMode(.middle).help(project.path)
                }
            }
            if !place.isLocal {
                HStack(spacing: 16) {
                    Button(Copy.Places.checkAgain) { change { detail = try await $0.fetchPlace(id: place.id) } }
                    if place.kind == .ssh && !place.isWindows {
                        if place.helperVersion == nil {
                            Button(Copy.Places.installHelper) { change { _ = try await $0.installPlaceHelper(id: place.id, confirmed: true) } }
                        } else {
                            Button(Copy.Places.removeHelper) { change { _ = try await $0.removePlaceHelper(id: place.id) } }
                        }
                    }
                    Button(Copy.Places.forgetPlace) { change { try await $0.forgetPlace(id: place.id) } }
                }
            }
        }
    }

    private func change(_ action: @escaping @MainActor (APIClient) async throws -> Void) {
        guard let api = app.client, !busy, app.isConnected else { return }
        revision += 1
        busy = true
        problem = nil
        Task {
            defer { busy = false }
            do {
                try await action(api)
                guard app.client === api else { return }
                await reload()
            } catch {
                guard !error.isCancellation, app.client === api else { return }
                problem = error.localizedDescription
            }
        }
    }

    private func reload() async {
        guard let api = app.client, app.isConnected else { return }
        revision += 1
        let before = revision
        func current() -> Bool {
            before == revision && !Task.isCancelled && app.client === api && app.isConnected
        }
        do {
            let result = try await api.fetchPlacesStatus()
            guard current() else { return }
            supported = result.isSupported
            places = result.places
            app.hasPairedComputers = places.contains { $0.kind == .mac }
            app.borrowedModels = places.borrowedModels
            let paired = try await api.fetchPairedDevices()
            guard current() else { return }
            devices = paired.devices
            let guests = try await api.fetchGuestLinksStatus()
            guard current() else { return }
            links = guests.links.filter { !$0.isRevoked && !$0.isExpired() }
            loadProblem = nil
        } catch {
            guard current(), !error.isCancellation else { return }
            loadProblem = error.localizedDescription
        }
    }
}

extension PlaceInfo {
    var sharedLocalModels: [ModelInfo] {
        guard kind == .mac, isReady else { return [] }
        return [self].borrowedModels.filter { $0.state == .ready || $0.state == .loaded }
    }
}

struct HostChoices: View {
    let place: PlaceInfo
    let useHere: (ModelInfo) -> Void
    let workThere: () -> Void

    var body: some View {
        let models = place.sharedLocalModels
        if !models.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                Menu(Copy.Hosted.choose) {
                    ForEach(models) { model in
                        Button { useHere(model) } label: { Text(verbatim: model.displayName) }
                    }
                }
                .menuStyle(.borderlessButton).fixedSize().foregroundStyle(HG.accentText)
                Text(Copy.Hosted.hereNote).type(.macNote).foregroundStyle(HG.muted)
                Divider()
                Button(Copy.Hosted.there(place.name), action: workThere)
                    .plainButton(HG.accentText).disabled(place.route != "lan")
                Text(place.route == "lan" ? Copy.Hosted.thereNote : Copy.Hosted.needsLAN)
                    .type(.macNote).foregroundStyle(HG.muted)
            }
            .fixedSize(horizontal: false, vertical: true)
            .padding(14).frame(maxWidth: .infinity, alignment: .leading)
            .background(HG.raised, in: RoundedRectangle(cornerRadius: 14))
        } else if place.models.contains(where: { $0.borrowed?.state == .unsupported }) {
            Text(Copy.Hosted.hostPermission).type(.macNote).foregroundStyle(HG.muted)
        }
    }
}

/// A session on the host deliberately has its own draft, history and connection.
private struct HostedSessions: View {
    struct Row: Decodable, Identifiable {
        let id, model, title, project, mode: String
        let active, needs: Bool
    }
    struct Line: Decodable, Identifiable { let id, role, content: String }
    struct Catalog: Decodable { let sessions: [Row]; let projects: [String] }
    struct Thread: Decodable { let session: Row; let messages: [Line]; let earlier: Int }
    struct Started: Decodable { let id: String }
    let place: PlaceInfo
    let client: APIClient
    @Environment(\.dismiss) private var dismiss
    @State private var catalog: Catalog?
    @State private var thread: Thread?
    @State private var selection = ""
    @State private var chosen = ""
    @State private var project = ""
    @State private var drafts: [String: String] = [:]
    @State private var problem: String?
    @State private var sending = false
    @State private var revision = 0
    @State private var refresh = 0

    private var models: [ModelInfo] { place.sharedLocalModels }
    private var selectedModel: String { chosen.isEmpty ? models.first?.id ?? "" : chosen }
    private var draft: Binding<String> {
        let id = selection
        return Binding(get: { drafts[id] ?? "" }, set: { drafts[id] = $0 })
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text(Copy.Hosted.there(place.name)).type(.macTitle).lineLimit(1)
                Spacer()
                Button(Copy.Screen.labelDone) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false, height: 30)).keyboardShortcut(.cancelAction)
                    .disabled(sending)
            }
            if let problem {
                HStack {
                    Text(problem).type(.macNote).foregroundStyle(HG.bad)
                    Spacer()
                    Button(Copy.Hosted.again) { self.problem = nil; refresh += 1 }.plainButton(HG.accentText)
                }
            }
            if let catalog {
                Picker(Copy.Hosted.recent, selection: $selection) {
                    Text(Copy.Hosted.start).tag("")
                    ForEach(catalog.sessions) { row in
                        Text(verbatim: row.title).tag(row.id)
                    }
                }.disabled(sending)
                Divider()
                if selection.isEmpty {
                    newSession(catalog)
                } else if let thread, thread.session.id == selection {
                    conversation(thread)
                } else {
                    pending
                }
            } else {
                pending
            }
        }
        .type(.macRow).foregroundStyle(HG.ink)
        .padding(24).frame(width: 580, height: 560, alignment: .topLeading)
        .background(HG.raised).interactiveDismissDisabled(sending)
        .task(id: "\(selection) \(refresh)") { await load() }
    }

    private var pending: some View {
        VStack { if problem == nil { ProgressView().controlSize(.small) } }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func newSession(_ options: Catalog) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(Copy.Hosted.thereNote).type(.macBody).fixedSize(horizontal: false, vertical: true)
            Picker(Copy.Hosted.model, selection: Binding(get: { selectedModel }, set: { chosen = $0 })) {
                ForEach(models) { model in Text(verbatim: model.displayName).tag(model.id) }
            }
            Picker(Copy.Hosted.project, selection: $project) {
                Text(Copy.Hosted.only).tag("")
                ForEach(options.projects, id: \.self) { path in
                    Text(verbatim: path).lineLimit(1).truncationMode(.middle).tag(path)
                }
            }
            Text(Copy.Hosted.folderInfo).type(.macNote).foregroundStyle(HG.muted)
            Spacer()
            Button(Copy.Hosted.create) { submit(["action": "start", "model": selectedModel, "project": project]) }
                .buttonStyle(.macPill(height: 34)).frame(maxWidth: .infinity, alignment: .trailing)
                .disabled(selectedModel.isEmpty || problem != nil)
        }.disabled(sending)
    }

    private func conversation(_ view: Thread) -> some View {
        let row = view.session
        let name = models.first { $0.id == row.model }?.displayName ?? place.name
        return VStack(alignment: .leading, spacing: 12) {
            Text(verbatim: name + " · " + (row.project.isEmpty ? Copy.Hosted.only : row.project))
                .type(.macNote).foregroundStyle(HG.muted).lineLimit(1).truncationMode(.middle)
            ScrollViewReader { scroll in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 12) {
                        if view.earlier > 0 { Text(Copy.Hosted.prior(view.earlier)).type(.macNote).foregroundStyle(HG.muted) }
                        ForEach(view.messages) { message in
                            let mine = message.role != "assistant"
                            Text(verbatim: message.content).type(.macBody).textSelection(.enabled)
                                .padding(mine ? 12 : 2)
                                .background(mine ? HG.accentSoft : .clear, in: RoundedRectangle(cornerRadius: 12))
                                .frame(maxWidth: .infinity, alignment: mine ? .trailing : .leading)
                                .id(message.id)
                        }
                        if view.messages.isEmpty && !row.active {
                            Text(Copy.Hosted.empty).foregroundStyle(HG.muted)
                        }
                    }.padding(.vertical, 6)
                }
                .onChange(of: view.messages.last?.id, initial: true) {
                    if let id = view.messages.last?.id { scroll.scrollTo(id, anchor: .bottom) }
                }
            }
            if row.needs || row.active {
                Text(row.needs ? Copy.Hosted.needs : Copy.Hosted.working).type(.macNote).foregroundStyle(HG.accentText)
            }
            HStack(alignment: .bottom, spacing: 12) {
                TextField(Copy.Hosted.prompt, text: draft, axis: .vertical)
                    .lineLimit(1...5).textFieldStyle(.plain).padding(10)
                    .background(HG.rule.opacity(0.4), in: RoundedRectangle(cornerRadius: 12))
                    .disabled(sending)
                    .onSubmit { send(row) }
                if row.active {
                    Button(Copy.Hosted.stop) { submit(["action": "stop", "model": row.model, "id": row.id]) }
                        .buttonStyle(.macPill(isFilled: false, height: 34)).disabled(sending || problem != nil)
                } else {
                    Button(Copy.Hosted.send) { send(row) }.buttonStyle(.macPill(height: 34))
                        .disabled(sending || row.needs || problem != nil || draft.wrappedValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
        }
    }

    private func send(_ row: Row) {
        let text = draft.wrappedValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !row.active, !row.needs, selection == row.id else { return }
        submit(["action": "send", "model": row.model, "id": row.id, "content": text])
    }

    private func submit(_ fields: [String: String]) {
        guard !sending, problem == nil else { return }
        sending = true
        revision += 1
        Task {
            defer { sending = false }
            do {
                let result: Started = try await client.send(method: "POST", path: try PlacesPath.place(place.id) + "/sessions", body: fields, timeout: 42)
                if fields["action"] == "send" { drafts.removeValue(forKey: result.id) }
                if fields["action"] == "start" { catalog = nil; selection = result.id }
                refresh += 1
            } catch {
                problem = Copy.Hosted.check
            }
        }
    }

    private func load() async {
        let id = selection
        revision += 1
        let request = revision
        do {
            if catalog == nil || id.isEmpty {
                let info: Catalog = try await client.send(method: "GET", path: try PlacesPath.place(place.id) + "/sessions", timeout: 35)
                guard !Task.isCancelled, revision == request else { return }
                catalog = info
            }
            if id.isEmpty { thread = nil; problem = nil; return }
            while !Task.isCancelled {
                let info: Thread = try await client.send(method: "GET", path: try PlacesPath.place(place.id) + "/sessions",
                                                         queryItems: [URLQueryItem(name: "session_id", value: id)], timeout: 20)
                guard !Task.isCancelled, revision == request, selection == id else { return }
                thread = info
                problem = nil
                try await Task.sleep(for: .seconds(info.session.active ? 2 : 12))
                guard revision == request else { return }
            }
        } catch {
            if !Task.isCancelled, revision == request { problem = Copy.Hosted.offline }
        }
    }
}
