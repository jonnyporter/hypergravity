import SwiftUI

struct PlacesView: View {
    @Environment(\.scenePhase) private var scenePhase
    @Environment(AppModel.self) private var app
    @State private var places: [PlaceInfo] = []
    @State private var devices: [PlaceDevice] = []
    @State private var links: [GuestLink] = []
    @State private var query = ""
    @State private var detail: PlaceInfo?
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
                    Button(adding ? Copy.Sure.cancel : Copy.Places.addPlace) {
                        if adding { closeForm() } else { adding = true }
                    }.plainButton(HG.accentText)
                    if devices.isEmpty && !adding { pairButton }
                }
                if !adding && places.allSatisfy(\.isLocal) {
                    Text(Copy.Places.emptyComputers).type(.macNote).foregroundStyle(HG.muted)
                }
                if adding {
                    Text(Copy.Places.pairComputer).type(.macNote)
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
            if place.isWindows { Text(Copy.Places.windowsLimits).type(.macNote).foregroundStyle(HG.muted) }
            if let reason = place.disabledReason, reason != place.routeSummary {
                Text(verbatim: reason).type(.macNote)
            }
            if app.isConnected && place.isReady {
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
