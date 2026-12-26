import SwiftUI
import UIKit

// MARK: - Places overview sections

/// Computers list shown on `MacScreen` (both live and cached offline read-only).
struct ComputersSection: View {
    var isOfflineReadOnly = false
    let onSelectPlace: (PlaceInfo) -> Void

    @EnvironmentObject private var appState: AppState
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var search = ""
    @State private var isExpanded = false

    private var orderedPlaces: [PlaceInfo] {
        PlacesScreenState.orderedPlaces(
            appState.places,
            localModelName: appState.loadedModelDisplayName
        )
    }

    private var picker: PlacePickerModel {
        PlacePickerModel(
            places: orderedPlaces,
            device: .phone,
            query: search,
            isExpanded: isExpanded
        )
    }

    var body: some View {
        let model = picker
        let localModelName = appState.loadedModelDisplayName

        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Places.computersHeading)
                .padding(.bottom, 8)

            if isOfflineReadOnly {
                NoteBox(text: Copy.Places.cachedPlacesNote)
                    .padding(.bottom, 12)
            }

            if !isOfflineReadOnly,
               let problem = appState.placesProblem,
               appState.placesSupport != .unsupported {
                VStack(alignment: .leading, spacing: 4) {
                    ProblemText(problem)
                    Button(Copy.Places.tryAgain) {
                        Task { await appState.refreshPlaces() }
                    }
                    .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                }
                .padding(.bottom, 8)
            }

            if model.showsSearch {
                PlacesSearchField(text: $search, prompt: Copy.Places.placeSearch)
                    .padding(.bottom, 10)
            }

            if model.isEmpty {
                Text(Copy.Places.placeNoMatch)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
                    .overlay(alignment: .bottom) { Rule() }
            } else {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(model.visiblePlaces.enumerated()), id: \.element.id) { index, place in
                        Button { onSelectPlace(place) } label: {
                            computerRow(place, localModelName: localModelName, hasRule: index > 0)
                        }
                        .buttonStyle(.row)
                        .accessibilityElement(children: .combine)
                        .accessibilityAddTraits(.isButton)
                    }
                    Rule()
                }
                if model.fold.canToggle, let title = model.fold.toggleTitle {
                    Button(title) { isExpanded.toggle() }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                }
            }

            if !isOfflineReadOnly,
               appState.isLoadingPlaces,
               appState.places.isEmpty,
               appState.placesSupport == .unknown {
                HStack(spacing: 10) {
                    OrbitRing(size: 14, dotSize: 4, lineWidth: 1.4)
                    Text(Copy.Places.loadingPlaces)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                }
                .padding(.top, 10)
            } else if !isOfflineReadOnly,
                      PlacesScreenState.showsEmptyComputers(support: appState.placesSupport, places: appState.places) {
                Text(Copy.Places.emptyComputers)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 10)
            }
        }
    }

    private func computerRow(_ place: PlaceInfo, localModelName: String?, hasRule: Bool) -> some View {
        let trailing = PlacesScreenState.computerTrailing(for: place, localModelName: localModelName)
        let subtitle = PlacesScreenState.computerSubtitle(for: place)
        return HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                if typeSize.isAccessibilitySize {
                    stackedComputerHeader(name: place.name, trailing: trailing)
                } else {
                    ViewThatFits(in: .horizontal) {
                        HStack(alignment: .firstTextBaseline, spacing: 12) {
                            Text(place.name)
                                .type(.rowStrong)
                                .foregroundStyle(HG.ink)
                                .lineLimit(2)
                                .truncationMode(.tail)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Text(trailing)
                                .type(.label)
                                .foregroundStyle(HG.muted)
                                .lineLimit(1)
                                .truncationMode(.tail)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                        stackedComputerHeader(name: place.name, trailing: trailing)
                    }
                }
                if place.state == .checking {
                    HStack(spacing: 8) {
                        OrbitRing(size: 12, dotSize: 3.5, lineWidth: 1.2)
                        Text(Copy.Places.checkingComputer)
                            .type(.label)
                            .foregroundStyle(HG.muted)
                    }
                } else if let subtitle, !subtitle.isEmpty {
                    Text(subtitle)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .lineLimit(2)
                        .truncationMode(.tail)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Chevron().foregroundStyle(HG.dim)
        }
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, minHeight: 58, alignment: .leading)
        .overlay(alignment: .top) { if hasRule { Rule() } }
        .contentShape(Rectangle())
    }

    private func stackedComputerHeader(name: String, trailing: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(name)
                .type(.rowStrong)
                .foregroundStyle(HG.ink)
                .lineLimit(2)
                .truncationMode(.tail)
            Text(trailing)
                .type(.label)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// Calling device rights read exclusively from `GET /api/devices/me`.
struct ThisDeviceSection: View {
    @EnvironmentObject private var appState: AppState
    @Environment(\.dynamicTypeSize) private var typeSize

    private var deviceName: String {
        Copy.Places.thisDeviceName(isPad: UIDevice.current.userInterfaceIdiom == .pad)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Places.thisDeviceHeading)
                .padding(.bottom, 8)

            if let identity = appState.deviceIdentity {
                rightsRow(identity: identity)
                if let problem = appState.deviceIdentityProblem {
                    VStack(alignment: .leading, spacing: 4) {
                        ProblemText(problem)
                        Button(Copy.Places.tryAgain) {
                            Task { await appState.refreshDeviceIdentity() }
                        }
                        .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                    }
                    .padding(.top, 10)
                }
                VStack(alignment: .leading, spacing: 4) {
                    Text(Copy.Phrase.changeRights("\(identity.rights.note)", "\(Copy.Places.changeRightsOnMac)"))
                        .type(.label)
                        .foregroundStyle(HG.dim)
                        .fixedSize(horizontal: false, vertical: true)
                    if PlacesScreenState.showsOlderHelperNote(
                        placesSupport: appState.placesSupport,
                        guestsSupport: appState.guestsSupport,
                        deviceIdentityUnsupported: appState.deviceIdentityUnsupported
                    ) {
                        Text(Copy.Places.olderHelper)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.top, 10)
            } else if appState.isLoadingDeviceIdentity {
                HStack(spacing: 12) {
                    StatusMark(kind: .working, size: 14)
                    Text(Copy.Places.loadingRights)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                }
                .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
                .overlay(alignment: .top) { Rule() }
                .overlay(alignment: .bottom) { Rule() }
            } else if let problem = appState.deviceIdentityProblem {
                VStack(alignment: .leading, spacing: 4) {
                    ProblemText(problem)
                    Button(Copy.Places.tryAgain) {
                        Task { await appState.refreshDeviceIdentity() }
                    }
                    .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                }
                .padding(.vertical, 12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .overlay(alignment: .top) { Rule() }
                .overlay(alignment: .bottom) { Rule() }
            } else {
                deviceHeader(rightsLabel: DeviceRights.unknown.label, routeLabel: nil)
                    .padding(.vertical, 12)
                    .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
                    .overlay(alignment: .bottom) { Rule() }
                Text(Copy.Places.changeRightsOnMac)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 10)
            }
        }
    }

    private func rightsRow(identity: DeviceIdentity) -> some View {
        deviceHeader(rightsLabel: identity.rights.label, routeLabel: identity.routeLabel)
            .padding(.vertical, 12)
            .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
            .overlay(alignment: .bottom) { Rule() }
            .accessibilityElement(children: .combine)
    }

    @ViewBuilder
    private func deviceHeader(rightsLabel: String, routeLabel: String?) -> some View {
        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 2) {
                Text(deviceName).type(.rowStrong).foregroundStyle(HG.ink)
                Text(rightsLabel).type(.label).foregroundStyle(HG.muted)
                if let routeLabel, !routeLabel.isEmpty {
                    Text(routeLabel).type(.label).foregroundStyle(HG.dim)
                }
            }
        } else {
            VStack(alignment: .leading, spacing: 2) {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    Text(deviceName)
                        .type(.rowStrong)
                        .foregroundStyle(HG.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Text(rightsLabel)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .fixedSize()
                }
                if let routeLabel, !routeLabel.isEmpty {
                    Text(routeLabel)
                        .type(.label)
                        .foregroundStyle(HG.dim)
                }
            }
        }
    }
}

/// Active guest links listed on `MacScreen`, hidden until at least one link exists.
struct GuestLinksSection: View {
    var isOfflineReadOnly = false

    @EnvironmentObject private var appState: AppState
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var isExpanded = false
    @State private var revokingID: String?
    @State private var linkToRevoke: GuestLink?
    @State private var rowProblems: [String: String] = [:]

    private var links: [GuestLink] {
        PlacesScreenState.visibleGuestLinks(appState.guestLinks, support: appState.guestsSupport)
    }

    var body: some View {
        let current = links
        if !current.isEmpty {
            let fold = ListFold(items: current, isExpanded: isExpanded)
            VStack(alignment: .leading, spacing: 0) {
                SectionLabel(Copy.Places.guestLinksHeading)
                    .padding(.bottom, 8)
                if let problem = appState.guestsProblem, !isOfflineReadOnly {
                    VStack(alignment: .leading, spacing: 4) {
                        ProblemText(problem)
                        Button(Copy.Places.tryAgain) {
                            Task { await appState.refreshGuestLinks() }
                        }
                        .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                    }
                    .padding(.bottom, 8)
                }
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(fold.visible.enumerated()), id: \.element.id) { index, link in
                        guestRow(link, hasRule: index > 0)
                    }
                    Rule()
                }
                if fold.canToggle, let title = fold.toggleTitle {
                    Button(title) { isExpanded.toggle() }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                }
            }
            .confirmationDialog(
                Copy.Places.revokeConfirmTitle,
                isPresented: Binding(
                    get: { linkToRevoke != nil },
                    set: { if !$0 { linkToRevoke = nil } }
                ),
                titleVisibility: .visible,
                presenting: linkToRevoke
            ) { link in
                Button(Copy.Places.revokeAction, role: .destructive) {
                    Task { await revoke(link) }
                }
                Button(Copy.Places.cancel, role: .cancel) {}
            } message: { _ in
                Text(Copy.Places.revokeConfirmNote)
            }
        }
    }

    private func guestRow(_ link: GuestLink, hasRule: Bool) -> some View {
        let title = link.sessionTitle.isEmpty ? Copy.Places.sharedSessionFallback : link.sessionTitle
        let expiry = link.expiryText()
        let meta = [expiry, link.label.isEmpty ? nil : link.label]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
            .joined(separator: ", ")
        let canRevoke = !isOfflineReadOnly && PlacesScreenState.canRevokeGuestLink(
            link,
            rights: appState.deviceRights,
            support: appState.guestsSupport
        )
        let isRevoking = revokingID == link.id

        return VStack(alignment: .leading, spacing: 6) {
            let layout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
            layout {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .type(.rowStrong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(2)
                        .truncationMode(.tail)
                    if !meta.isEmpty {
                        Text(meta)
                            .type(.label)
                            .foregroundStyle(HG.muted)
                    }
                    if link.waitingSuggestions > 0 {
                        Text(Copy.Places.waitingSuggestions(link.waitingSuggestions))
                            .type(.label)
                            .foregroundStyle(HG.accentText)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if canRevoke {
                    Button(isRevoking ? Copy.Places.revoking : Copy.Places.revoke) {
                        linkToRevoke = link
                    }
                    .buttonStyle(.quiet(HG.bad, .label, alignment: typeSize.isAccessibilitySize ? .leading : .trailing))
                    .disabled(isRevoking)
                    .fixedSize()
                }
            }
            if let problem = rowProblems[link.id] {
                ProblemText(problem)
            }
        }
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, minHeight: 58, alignment: .leading)
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    private func revoke(_ link: GuestLink) async {
        guard revokingID == nil else { return }
        revokingID = link.id
        rowProblems[link.id] = nil
        defer { revokingID = nil }
        if let error = await appState.revokeGuestLink(id: link.id) {
            rowProblems[link.id] = error
        }
    }
}

// MARK: - Place detail sheet (read-only on iPhone)

struct PlaceDetailSheet: View {
    let placeID: String
    let initialPlace: PlaceInfo
    var isOfflineReadOnly = false

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var detail: PlaceInfo?
    @State private var isLoading = false
    @State private var problem: String?

    private var place: PlaceInfo { detail ?? initialPlace }

    var body: some View {
        let current = place
        let facts = PlaceDetailFacts.rows(for: current)
        let picker = PlacePickerModel(places: [current], device: .phone)

        BottomSheet(title: current.name) {
            HStack(spacing: 8) {
                if current.state == .checking {
                    OrbitRing(size: 13, dotSize: 4, lineWidth: 1.4)
                }
                Text(current.routeSummary)
                    .type(.body)
                    .foregroundStyle(HG.muted)
            }
            .padding(.top, 6)

            if isLoading {
                HStack(spacing: 10) {
                    OrbitRing(size: 13, dotSize: 4, lineWidth: 1.3)
                    Text(Copy.Places.checkingComputer)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                }
                .padding(.top, 12)
            }

            if let problem {
                ProblemText(problem)
                    .padding(.top, 12)
            }

            if !facts.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    SectionLabel(Copy.Places.preflightHeading)
                        .padding(.bottom, 6)
                    ForEach(facts) { fact in
                        factRow(fact)
                    }
                }
                .padding(.top, 18)
            }

            VStack(alignment: .leading, spacing: 0) {
                SectionLabel(Copy.Places.modelsHeading)
                    .padding(.bottom, 6)
                if current.models.isEmpty {
                    Text(Copy.Places.noModelsReported)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .padding(.vertical, 8)
                        .overlay(alignment: .top) { Rule() }
                } else {
                    ForEach(Array(current.models.enumerated()), id: \.element.id) { index, model in
                        HStack(alignment: .firstTextBaseline, spacing: 12) {
                            Text(model.displayLabel)
                                .type(.small)
                                .foregroundStyle(HG.ink)
                                .lineLimit(2)
                                .truncationMode(.tail)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Text(model.isLoaded ? Copy.Places.modelLoaded : Copy.Places.modelNotLoaded)
                                .type(.label)
                                .foregroundStyle(model.isLoaded ? HG.accentText : HG.dim)
                                .fixedSize()
                        }
                        .padding(.vertical, 8)
                        .overlay(alignment: .top) { if index > 0 { Rule() } }
                    }
                }
            }
            .padding(.top, 18)

            if !current.agents.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    SectionLabel(Copy.Places.agentsHeading)
                        .padding(.bottom, 6)
                    ForEach(Array(current.agents.enumerated()), id: \.element.id) { index, agent in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(agent.displayName)
                                .type(.small)
                                .foregroundStyle(HG.ink)
                            if let agentProblem = picker.problem(for: agent, on: current) {
                                Text(agentProblem)
                                    .type(.label)
                                    .foregroundStyle(HG.muted)
                                    .fixedSize(horizontal: false, vertical: true)
                            } else if let standing = agent.standing {
                                Text(standing)
                                    .type(.label)
                                    .foregroundStyle(HG.muted)
                            }
                        }
                        .padding(.vertical, 8)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .overlay(alignment: .top) { if index > 0 { Rule() } }
                    }
                }
                .padding(.top, 18)
            }

            if !current.projects.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    SectionLabel(Copy.Places.projectsHeading)
                        .padding(.bottom, 6)
                    ForEach(Array(current.projects.enumerated()), id: \.element.id) { index, project in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(project.name)
                                .type(.small)
                                .foregroundStyle(HG.ink)
                                .lineLimit(2)
                                .truncationMode(.tail)
                            Text(verbatim: project.canonicalRemote ?? project.path)
                                .type(.monoSmall)
                                .foregroundStyle(HG.dim)
                                .lineLimit(1)
                                .truncationMode(.middle)
                        }
                        .padding(.vertical, 8)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .overlay(alignment: .top) { if index > 0 { Rule() } }
                    }
                }
                .padding(.top, 18)
            }

            if !current.isLocal {
                Text(Copy.Places.placesManageOnMac)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 18)
            }

            Button(Copy.Places.done) { dismiss() }
                .buttonStyle(.pill(.outlined))
                .padding(.top, 20)
        }
        .task(id: "\(placeID)-\(isOfflineReadOnly)") {
            guard !initialPlace.isLocal,
                  !isOfflineReadOnly,
                  appState.placesSupport == .supported else { return }
            isLoading = true
            problem = nil
            defer { isLoading = false }
            switch await appState.fetchPlaceDetail(id: placeID) {
            case let .loaded(loaded):
                detail = loaded
            case .unsupported:
                break
            case let .failed(message):
                if !message.isEmpty { problem = message }
            }
        }
    }

    @ViewBuilder
    private func factRow(_ fact: PlaceDetailFacts) -> some View {
        let style: TypeStyle = fact.isMono ? .monoSmall : .small
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 2) {
                    Text(fact.title).type(.label).foregroundStyle(HG.muted)
                    Text(verbatim: fact.value)
                        .type(style)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 14) {
                    Text(fact.title).type(.label).foregroundStyle(HG.muted)
                    Spacer(minLength: 8)
                    Text(verbatim: fact.value)
                        .type(style)
                        .foregroundStyle(HG.ink)
                        .multilineTextAlignment(.trailing)
                        .lineLimit(2)
                        .truncationMode(.middle)
                }
            }
        }
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
    }
}

// MARK: - Guest share sheet

/// Creates a one-time guest link (never persisted in app state) and revokes existing links for one session.
struct GuestShareSheet: View {
    let sessionID: String
    let sessionTitle: String

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @State private var ttl: GuestTTL = .week
    @State private var label = ""
    @State private var createdLink: CreatedGuestLink?
    @State private var didCopy = false
    @State private var isCreating = false
    @State private var problem: String?
    @State private var revokingID: String?
    @State private var linkToRevoke: GuestLink?
    @State private var rowProblems: [String: String] = [:]

    private var sessionLinks: [GuestLink] {
        PlacesScreenState.guestLinks(for: sessionID, from: appState.guestLinks, support: appState.guestsSupport)
    }

    private var canManage: Bool {
        appState.guestsSupport == .supported && RightsPolicy.canManageGuests(appState.deviceRights)
    }

    var body: some View {
        BottomSheet(title: Copy.Places.share) {
            SheetText(Copy.Places.guestPrivacyNote)

            if let created = createdLink {
                createdLinkSection(created)
            } else {
                createLinkSection
            }

            if !sessionLinks.isEmpty {
                existingLinksSection
                    .padding(.top, 22)
            }
        }
        .onDisappear { createdLink = nil }
        .onChange(of: appState.pairingGeneration) { _, _ in
            createdLink = nil
            dismiss()
        }
        .confirmationDialog(
            Copy.Places.revokeConfirmTitle,
            isPresented: Binding(
                get: { linkToRevoke != nil },
                set: { if !$0 { linkToRevoke = nil } }
            ),
            titleVisibility: .visible,
            presenting: linkToRevoke
        ) { link in
            Button(Copy.Places.revokeAction, role: .destructive) {
                Task { await revoke(link) }
            }
            Button(Copy.Places.cancel, role: .cancel) {}
        } message: { _ in
            Text(Copy.Places.revokeConfirmNote)
        }
    }

    private func createdLinkSection(_ created: CreatedGuestLink) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            SectionLabel(Copy.Places.createdLinkTitle)
                .padding(.top, 16)
            Text(Copy.Places.createdLinkNote)
                .type(.label)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            Text(verbatim: created.url)
                .type(.monoSmall)
                .foregroundStyle(HG.ink)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
                .codeSurface()
            VStack(spacing: 10) {
                Button(didCopy ? Copy.Places.copied : Copy.Places.copyLink) {
                    UIPasteboard.general.string = created.url
                    didCopy = true
                }
                .buttonStyle(.pill())
                Button(Copy.Places.done) {
                    createdLink = nil
                    dismiss()
                }
                .buttonStyle(.pill(.outlined))
            }
            .padding(.top, 6)
        }
    }

    private var createLinkSection: some View {
        VStack(alignment: .leading, spacing: 14) {
            TextField(
                "",
                text: $label,
                prompt: Text(Copy.Places.guestLabelPlaceholder).foregroundStyle(HG.dim)
            )
            .type(.body)
            .foregroundStyle(HG.ink)
            .textInputAutocapitalization(.words)
            .submitLabel(.done)
            .padding(.horizontal, 12)
            .frame(minHeight: 46)
            .codeSurface()
            .padding(.top, 16)
            .accessibilityLabel(Copy.Places.guestLabelPlaceholder)

            SegmentRow(
                label: Copy.Places.share,
                options: GuestTTL.allCases,
                selection: $ttl
            ) { $0.label }

            if let problem {
                ProblemText(problem)
            }

            VStack(spacing: 10) {
                Button(isCreating ? Copy.Places.creatingLink : Copy.Places.createLink) {
                    Task { await createLink() }
                }
                .buttonStyle(.pill())
                .disabled(!canManage || isCreating)
                Button(Copy.Places.cancel) { dismiss() }
                    .buttonStyle(.pill(.outlined))
                    .disabled(isCreating)
            }
            .padding(.top, 4)
        }
    }

    private var existingLinksSection: some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Places.guestLinksHeading)
                .padding(.bottom, 6)
            ForEach(Array(sessionLinks.enumerated()), id: \.element.id) { index, link in
                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(link.label.isEmpty ? Copy.Places.guestFallback : link.label)
                                .type(.small)
                                .foregroundStyle(HG.ink)
                            Text(link.expiryText())
                                .type(.label)
                                .foregroundStyle(HG.muted)
                            if link.waitingSuggestions > 0 {
                                Text(Copy.Places.waitingSuggestions(link.waitingSuggestions))
                                    .type(.label)
                                    .foregroundStyle(HG.accentText)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        if canManage {
                            Button(revokingID == link.id ? Copy.Places.revoking : Copy.Places.revoke) {
                                linkToRevoke = link
                            }
                            .buttonStyle(.quiet(HG.bad, .label, alignment: .trailing))
                            .disabled(revokingID == link.id)
                            .fixedSize()
                        }
                    }
                    if let error = rowProblems[link.id] {
                        ProblemText(error)
                    }
                }
                .padding(.vertical, 10)
                .overlay(alignment: .top) { if index > 0 { Rule() } }
            }
        }
    }

    private func createLink() async {
        guard canManage, !isCreating else { return }
        isCreating = true
        problem = nil
        didCopy = false
        defer { isCreating = false }
        do {
            let created = try await appState.createGuestLink(
                sessionID: sessionID,
                ttl: ttl,
                label: label
            )
            createdLink = created
        } catch {
            if !error.isCancellation {
                problem = appState.message(for: error) ?? error.localizedDescription
            }
        }
    }

    private func revoke(_ link: GuestLink) async {
        guard revokingID == nil else { return }
        revokingID = link.id
        rowProblems[link.id] = nil
        defer { revokingID = nil }
        if let error = await appState.revokeGuestLink(id: link.id) {
            rowProblems[link.id] = error
        } else if createdLink?.link.id == link.id {
            createdLink = nil
        }
    }
}

// MARK: - Move session sheet

struct MoveSessionSheet: View {
    let session: SessionSummary
    var isWorking = false
    var heldBy: String? = nil
    var initialRemote: String? = nil
    let onMoved: (MoveSessionResponse, String) -> Void

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @State private var search = ""
    @State private var selectedPlaceID: String?
    @State private var isExpanded = false
    @State private var isMoving = false
    @State private var problem: String?
    @State private var lastResponse: MoveSessionResponse?
    @State private var confirmsMove = false
    @State private var sessionRemote: String?

    private var didMove: Bool {
        lastResponse.map { !$0.isBlockedBySecrets } ?? false
    }

    private var targets: [PlaceInfo] {
        let ordered = PlacesScreenState.orderedPlaces(
            appState.places,
            localModelName: appState.loadedModelDisplayName
        )
        return PlacesScreenState.availableMoveTargets(
            from: ordered,
            currentPlaceID: session.placeID,
            heldBy: heldBy
        )
    }

    private var picker: PlacePickerModel {
        PlacePickerModel(
            places: targets,
            device: .phone,
            query: search,
            selectedPlaceID: selectedPlaceID,
            isExpanded: isExpanded
        )
    }

    private var selectedPlace: PlaceInfo? {
        guard let selectedPlaceID else { return nil }
        return targets.first { $0.id == selectedPlaceID && $0.isReady }
    }

    var body: some View {
        let model = picker
        BottomSheet(title: Copy.Places.moveToPlace) {
            SheetText(Copy.Places.moveConfirmNote)

            if isWorking {
                NoteBox(text: Copy.Places.moveWorkingNote)
                    .padding(.top, 12)
            }

            if model.showsSearch {
                PlacesSearchField(text: $search, prompt: Copy.Places.placeSearch)
                    .padding(.top, 14)
            }

            if targets.isEmpty {
                Text(Copy.Places.moveNoTargets)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .padding(.top, 16)
            } else if model.isEmpty {
                Text(Copy.Places.placeNoMatch)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .padding(.top, 16)
            } else {
                SectionLabel(Copy.Places.moveOptionsHeading)
                    .padding(.top, 16)
                    .padding(.bottom, 6)
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(model.visiblePlaces.enumerated()), id: \.element.id) { index, place in
                        let note = place.isReady
                            ? matchSummary(on: place)
                            : (place.disabledReason ?? place.state.label)
                        ChoiceRow(
                            title: place.name,
                            note: note,
                            isOn: selectedPlaceID == place.id,
                            hasRule: index > 0
                        ) {
                            selectedPlaceID = place.id
                            problem = nil
                        }
                        .disabled(!place.isReady || isMoving || didMove)
                        .opacity(place.isReady ? 1 : 0.55)
                    }
                    Rule()
                }
                if model.fold.canToggle, let title = model.fold.toggleTitle {
                    Button(title) { isExpanded.toggle() }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                }
            }

            if let note = lastResponse?.statusNote {
                ProblemText(note)
                    .padding(.top, 12)
            } else if let problem {
                ProblemText(problem)
                    .padding(.top, 12)
            }

            VStack(spacing: 10) {
                Button(isMoving ? Copy.Places.moving : Copy.Places.move) {
                    confirmsMove = true
                }
                .buttonStyle(.pill())
                .disabled(
                    selectedPlace == nil
                        || isMoving
                        || didMove
                        || isWorking
                        || !RightsPolicy.canMoveSession(appState.deviceRights)
                )
                Button(didMove ? Copy.Places.done : Copy.Places.cancel) { dismiss() }
                    .buttonStyle(.pill(.outlined))
                    .disabled(isMoving)
            }
            .padding(.top, 20)
        }
        .confirmationDialog(
            selectedPlace.map { Copy.Places.moveConfirmTitle($0.name) } ?? Copy.Places.moveToPlace,
            isPresented: $confirmsMove,
            titleVisibility: .visible
        ) {
            Button(Copy.Places.move) {
                guard let target = selectedPlace else { return }
                Task { await performMove(to: target) }
            }
            Button(Copy.Places.cancel, role: .cancel) {}
        } message: {
            Text(Copy.Places.moveConfirmNote)
        }
        .onAppear {
            if selectedPlaceID == nil {
                selectedPlaceID = targets.first(where: \.isReady)?.id
            }
            if sessionRemote == nil {
                sessionRemote = initialRemote
            }
        }
        .task(id: session.effectiveProjectPath) {
            guard initialRemote == nil, let client = appState.apiClient else { return }
            guard let snapshot = try? await client.fetchProjectRepos(path: session.effectiveProjectPath),
                  !Task.isCancelled,
                  appState.apiClient === client else { return }
            sessionRemote = PlacesScreenState.sessionRemote(
                from: snapshot,
                workspacePath: session.effectiveProjectPath
            )
        }
    }

    private func matchSummary(on place: PlaceInfo) -> String {
        PlacesScreenState.moveTargetNote(
            workspacePath: session.effectiveProjectPath,
            remote: sessionRemote ?? initialRemote,
            on: place
        )
    }

    private func performMove(to target: PlaceInfo) async {
        guard !isMoving, !isWorking, !didMove else { return }
        isMoving = true
        problem = nil
        lastResponse = nil
        defer { isMoving = false }
        switch await appState.moveSession(id: session.id, targetPlaceID: target.id, confirm: true) {
        case let .updated(reply):
            lastResponse = reply
            if !reply.isBlockedBySecrets {
                onMoved(reply, target.id)
            }
            if !PlacesScreenState.shouldKeepMoveSheetOpen(for: reply) {
                dismiss()
            }
        case .unsupported:
            problem = Copy.Places.olderHelper
        case let .failed(message):
            if !message.isEmpty { problem = message }
        }
    }
}

// MARK: - Session move status banner

struct MoveStatusBanner: View {
    let move: SessionMove
    let rights: DeviceRights
    var places: [PlaceInfo] = []
    var isForking = false
    var problem: String?
    let onFork: () -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let state = MoveBannerState.from(move: move, rights: rights, places: places)

        if state.headline != nil || !move.blockedSecretFiles.isEmpty || !move.missingEnvKeys.isEmpty || problem != nil {
            VStack(alignment: .leading, spacing: 6) {
                let layout = typeSize.isAccessibilitySize
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                    : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
                if let headline = state.headline {
                    layout {
                        HStack(spacing: 8) {
                            if state.showsSpinner {
                                OrbitRing(size: 12, dotSize: 3.5, lineWidth: 1.2)
                            }
                            Text(headline)
                                .type(.label)
                                .foregroundStyle(HG.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        if state.showsFork {
                            Button(isForking ? Copy.Places.forking : Copy.Places.forkHere, action: onFork)
                                .buttonStyle(.quiet(HG.accentText, .label, alignment: typeSize.isAccessibilitySize ? .leading : .trailing))
                                .disabled(isForking)
                                .fixedSize()
                        }
                    }
                }
                if !move.blockedSecretFiles.isEmpty {
                    Text(Copy.Places.moveBlockedSecrets(move.blockedSecretFiles))
                        .type(.label)
                        .foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if !move.missingEnvKeys.isEmpty {
                    Text(Copy.Places.moveMissingEnv(keys: move.missingEnvKeys, place: state.targetLabel))
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let problem, !problem.isEmpty {
                    ProblemText(problem)
                }
            }
            .padding(.horizontal, Space.side)
            .padding(.vertical, 8)
            .frame(maxWidth: ScreenWidth.column, alignment: .leading)
            .frame(maxWidth: .infinity)
            .overlay(alignment: .bottom) { Rule() }
        }
    }
}

// MARK: - Pending guest suggestions banner

struct GuestSuggestionsStrip: View {
    let suggestions: [GuestSuggestion]
    let rights: DeviceRights
    let support: PlacesFeatureSupport
    let isWritableHere: Bool
    let busyID: String?
    let problems: [String: String]
    let onAccept: (GuestSuggestion) -> Void
    let onDismiss: (GuestSuggestion) -> Void

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var inspectedSuggestion: GuestSuggestion?

    var body: some View {
        let pending = GuestSuggestionState.pending(from: suggestions, support: support)
        if !pending.isEmpty {
            ScrollView { rows(pending) }
                .scrollBounceBehavior(.basedOnSize)
                .frame(maxHeight: 220)
                .frame(maxWidth: ScreenWidth.column)
                .frame(maxWidth: .infinity)
                .overlay(alignment: .top) { Rule() }
                .background(HG.background)
                .onChange(of: pending.map(\.id)) { _, ids in
                    if let current = inspectedSuggestion?.id, !ids.contains(current) {
                        inspectedSuggestion = nil
                    }
                }
                .sheet(item: $inspectedSuggestion) { suggestion in
                    GuestSuggestionDetailSheet(
                        suggestion: suggestion,
                        canAccept: GuestSuggestionState.canAccept(
                            suggestion,
                            rights: rights,
                            isWritableHere: isWritableHere,
                            support: support
                        ),
                        canDismiss: GuestSuggestionState.canDismiss(
                            suggestion,
                            rights: rights,
                            support: support
                        ),
                        showsHint: GuestSuggestionState.showsRightsHint(
                            suggestion,
                            rights: rights,
                            support: support
                        ),
                        isBusy: busyID == suggestion.id,
                        anyBusy: busyID != nil,
                        problem: problems[suggestion.id],
                        onAccept: {
                            inspectedSuggestion = nil
                            onAccept(suggestion)
                        },
                        onDismiss: {
                            inspectedSuggestion = nil
                            onDismiss(suggestion)
                        }
                    )
                }
        }
    }

    private func rows(_ pending: [GuestSuggestion]) -> some View {
        LazyVStack(alignment: .leading, spacing: 0) {
            ForEach(Array(pending.enumerated()), id: \.element.id) { index, suggestion in
                let canAccept = GuestSuggestionState.canAccept(
                    suggestion,
                    rights: rights,
                    isWritableHere: isWritableHere,
                    support: support
                )
                let canDismiss = GuestSuggestionState.canDismiss(
                    suggestion,
                    rights: rights,
                    support: support
                )
                let showsHint = GuestSuggestionState.showsRightsHint(
                    suggestion,
                    rights: rights,
                    support: support
                )
                let isBusy = busyID == suggestion.id
                let needsFull = GuestSuggestionState.needsFullView(
                    suggestion.text,
                    characterLimit: typeSize.isAccessibilitySize ? 80 : GuestSuggestionState.defaultOverflowCharacterLimit
                )

                VStack(alignment: .leading, spacing: 8) {
                    Text(Copy.Places.guestSuggested(suggestion.label))
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                    if needsFull {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(Copy.Places.suggestionContinues)
                                .type(.label)
                                .foregroundStyle(HG.muted)
                                .fixedSize(horizontal: false, vertical: true)
                            Button(Copy.Places.readFullMessage) {
                                inspectedSuggestion = suggestion
                            }
                            .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                        }
                    }
                    Text(verbatim: suggestion.text)
                        .type(.small)
                        .foregroundStyle(HG.ink)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                    if let error = problems[suggestion.id] {
                        ProblemText(error)
                    }
                    if canAccept || canDismiss {
                        ViewThatFits(in: .horizontal) {
                            HStack(spacing: 14) {
                                actionButtons(
                                    suggestion,
                                    canAccept: canAccept,
                                    canDismiss: canDismiss,
                                    isBusy: isBusy
                                )
                            }
                            VStack(alignment: .leading, spacing: 6) {
                                actionButtons(
                                    suggestion,
                                    canAccept: canAccept,
                                    canDismiss: canDismiss,
                                    isBusy: isBusy
                                )
                            }
                        }
                    } else if showsHint {
                        Text(Copy.Places.changeRightsOnMac)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.vertical, 10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .overlay(alignment: .top) { if index > 0 { Rule() } }
            }
        }
    }

    @ViewBuilder
    private func actionButtons(
        _ suggestion: GuestSuggestion,
        canAccept: Bool,
        canDismiss: Bool,
        isBusy: Bool
    ) -> some View {
        if canAccept {
            Button(isBusy ? Copy.Places.accepting : Copy.Places.accept) {
                onAccept(suggestion)
            }
            .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
            .disabled(busyID != nil)
            .fixedSize()
        }
        if canDismiss {
            Button(isBusy ? Copy.Places.dismissing : Copy.Places.dismiss) {
                onDismiss(suggestion)
            }
            .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
            .disabled(busyID != nil)
            .fixedSize()
        }
    }
}

private struct GuestSuggestionDetailSheet: View {
    let suggestion: GuestSuggestion
    let canAccept: Bool
    let canDismiss: Bool
    let showsHint: Bool
    let isBusy: Bool
    let anyBusy: Bool
    let problem: String?
    let onAccept: () -> Void
    let onDismiss: () -> Void

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        BottomSheet(title: Copy.Places.suggestionTitle) {
            SheetText(Copy.Places.guestSuggested(suggestion.label))
            Text(verbatim: suggestion.text)
                .type(.body)
                .foregroundStyle(HG.ink)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 14)
            if let problem, !problem.isEmpty {
                ProblemText(problem)
                    .padding(.top, 12)
            }
            if showsHint {
                Text(Copy.Places.changeRightsOnMac)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 12)
            }
            VStack(spacing: 10) {
                if canAccept {
                    Button(isBusy ? Copy.Places.accepting : Copy.Places.accept, action: onAccept)
                        .buttonStyle(.pill())
                        .disabled(anyBusy)
                }
                if canDismiss {
                    Button(isBusy ? Copy.Places.dismissing : Copy.Places.dismiss, action: onDismiss)
                        .buttonStyle(.pill(.outlined))
                        .disabled(anyBusy)
                }
                Button(Copy.Places.close) { dismiss() }
                    .buttonStyle(.quiet(HG.muted, .small))
            }
            .padding(.top, 20)
        }
    }
}

// MARK: - Shared search field

struct PlacesSearchField: View {
    @Binding var text: String
    let prompt: String
    @FocusState private var isFocused: Bool

    var body: some View {
        HStack(spacing: 8) {
            TextField("", text: $text, prompt: Text(prompt).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(.body)
                .foregroundStyle(HG.ink)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .submitLabel(.search)
                .focused($isFocused)
                .accessibilityLabel(prompt)
            if !text.isEmpty {
                Button(Copy.Models.clear) {
                    text = ""
                    isFocused = true
                }
                .buttonStyle(.quiet(HG.muted, .label))
                .fixedSize()
            }
        }
        .padding(.leading, 14)
        .padding(.trailing, text.isEmpty ? 14 : 4)
        .frame(minHeight: 46)
        .background { RoundedRectangle(cornerRadius: 12).fill(HG.raised) }
        .overlay {
            RoundedRectangle(cornerRadius: 12)
                .strokeBorder(isFocused ? HG.accent : HG.rule, lineWidth: 1)
                .allowsHitTesting(false)
        }
    }
}
