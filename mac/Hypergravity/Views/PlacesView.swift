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
    @State private var supported = false
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if supported {
                HStack {
                    if places.allSatisfy(\.isLocal) {
                        Text(Copy.Places.emptyComputers).type(.macNote).foregroundStyle(HG.muted)
                    } else {
                        MacLabel(Copy.Places.computersHeading)
                    }
                    Spacer()
                    Button(Copy.Places.addPlace) { adding.toggle() }.plainButton(HG.accentText)
                    if devices.isEmpty { pairButton }
                }
                if adding {
                    Text(Copy.Places.pairComputer).type(.macNote)
                    HStack {
                        SecureField(Copy.Screen.labelPairingLinkFromAnotherMac, text: $invitation) // words: draft
                        Button(Copy.Places.pairDevice) {
                            let uri = invitation
                            invitation = ""
                            change { api in
                                let _: PlaceInfo = try await api.send(
                                    method: "POST", path: "/api/places/mac", queryItems: [],
                                    body: ["uri": uri], timeout: 20
                                )
                                adding = false
                            }
                        }.disabled(invitation.isEmpty)
                    }
                    Text(Copy.Places.sshTrustNote).type(.macNote)
                    HStack {
                        TextField(Copy.Screen.labelSshAlias, text: $host) // words: draft
                        Button(Copy.Screen.labelCheck) { // words: draft
                            change { api in
                                _ = try await api.addSSHPlace(.init(host: host))
                                host = ""
                                adding = false
                            }
                        }.disabled(host.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                }
                // This Mac is what the page is about, so only the others are listed.
                let picker = PlacePickerModel(places: places.filter { !$0.isLocal }, device: .mac, query: query, isExpanded: expanded)
                if picker.showsSearch { TextField(Copy.Places.placeSearch, text: $query) }
                let fold = picker.fold
                LazyVStack(alignment: .leading, spacing: 12) {
                    ForEach(fold.visible) { place in
                        Rule()
                        computer(place)
                    }
                }
                if let title = fold.toggleTitle { Button(title) { expanded.toggle() } }
            }
            if !devices.isEmpty || !supported {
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
            if let problem { ProblemLine(text: problem) { self.problem = nil } }
        }
        .type(.macRow)
        .buttonStyle(.macQuiet(HG.muted, .macNote, height: 22))
        .disabled(busy || !app.isConnected)
        .task(id: app.isConnected && scenePhase == .active) {
            guard scenePhase == .active else { return }
            while !Task.isCancelled, app.isConnected {
                if !busy && problem == nil { await reload() }
                try? await Task.sleep(for: .seconds(8))
            }
        }
    }

    private var pairButton: some View {
        Button(Copy.Screen.labelPairAPhone) { Desk.shared.openPairing() }.plainButton(HG.accentText)
    }

    private func computer(_ place: PlaceInfo) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                if place.isWindows { IconView(.pc) }
                Text(place.name).lineLimit(1).help(place.name)
                Spacer()
                Text(place.routeSummary).foregroundStyle(HG.muted)
            }
            if place.isWindows { Text(Copy.Places.windowsLimits).type(.macNote).foregroundStyle(HG.muted) }
            if let reason = place.disabledReason { Text(reason).type(.macNote) }
            ForEach(place.models.filter(\.isLoaded)) { Text($0.displayLabel).type(.macNote) }
            if detail?.id == place.id, let detail {
                ForEach(PlaceDetailFacts.rows(for: detail)) { row in
                    Text(row.title + "  " + row.value).type(.macNote)
                }
                ForEach(detail.projects, id: \.path) { project in
                    Text(project.path).lineLimit(1).truncationMode(.middle).help(project.path)
                }
            }
            if !place.isLocal {
                HStack {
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
        guard let api = app.client, !busy else { return }
        busy = true
        problem = nil
        Task {
            defer { busy = false }
            do {
                try await action(api)
                await reload()
            } catch { problem = error.localizedDescription }
        }
    }

    private func reload() async {
        guard let api = app.client else { return }
        do {
            let result = try await api.fetchPlacesStatus()
            guard !Task.isCancelled else { return }
            supported = result.isSupported
            places = result.places
            app.hasPairedComputers = places.contains { $0.kind == .mac }
            app.borrowedModels = places.borrowedModels
            devices = try await api.fetchPairedDevices().devices
            links = try await api.fetchGuestLinksStatus().links.filter { !$0.isRevoked && !$0.isExpired() }
        } catch {
            if !Task.isCancelled { problem = error.localizedDescription }
        }
    }
}
