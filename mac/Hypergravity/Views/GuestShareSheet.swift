import SwiftUI

struct GuestShareSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let session: SessionSummary
    @State private var ttl = GuestTTL.day
    @State private var created: CreatedGuestLink?
    @State private var busy = false
    @State private var problem: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(session.title).type(.macBar).foregroundStyle(HG.ink).lineLimit(1)
            Text(Copy.Places.guestPrivacyNote)
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            if let created {
                Text(verbatim: created.url)
                    .textSelection(.enabled)
                    .privacySensitive()
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                Button(Copy.Screen.labelCopyLink) { // words: draft
                    let board = NSPasteboard.general
                    board.clearContents()
                    board.setString(created.url, forType: .string)
                    board.setString("", forType: .init("org.nspasteboard.ConcealedType"))
                }
                .buttonStyle(.macQuiet(HG.accentText, .macRow))
            } else {
                SegmentRow(label: Copy.Places.share, options: GuestTTL.allCases, selection: $ttl) { $0.label }
            }
            if let problem { ProblemLine(text: problem) { self.problem = nil } }
            HStack {
                Button(Copy.Screen.labelClose) { dismiss() } // words: draft
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Spacer()
                Button(created == nil ? Copy.Places.createLink : Copy.Places.revoke) {
                    guard let client = app.client else { return }
                    busy = true
                    problem = nil
                    Task {
                        defer { busy = false }
                        do {
                            if let made = created {
                                try await client.revokeGuestLink(id: made.link.id)
                                created = nil
                            } else {
                                created = try await client.createGuestLink(.init(sessionID: session.id, ttl: ttl))
                            }
                        } catch { problem = error.localizedDescription }
                    }
                }
                .buttonStyle(.macPill())
                .keyboardShortcut(.defaultAction)
                .disabled(!app.isConnected)
            }.disabled(busy)
        }
        .padding(26)
        .frame(width: 420, alignment: .leading)
        .background(HG.raised)
        .interactiveDismissDisabled(busy)
    }
}

struct GuestReplies: View {
    @Environment(AppModel.self) private var app
    @ObservedObject var socket: SessionSocket
    let sessionID: String
    @State private var busy = false
    @State private var problem: String?

    var body: some View {
        if let suggestion = socket.guestSuggestions.first {
            VStack(alignment: .leading, spacing: 8) {
                Rule()
                Text(Copy.Places.guestSuggested(suggestion.label)).type(.macNote)
                ScrollView { Text(verbatim: suggestion.text).textSelection(.enabled).type(.macBody) }
                    .frame(maxHeight: 100)
                if let problem { ProblemLine(text: problem) { self.problem = nil } }
                HStack {
                    Button(Copy.Places.accept) { decide(suggestion, .accept) }
                    Button(Copy.Places.dismiss) { decide(suggestion, .dismiss) }
                }.disabled(busy || !app.isConnected)
            }.padding(.horizontal, 24).frame(maxWidth: ConversationView.column)
        }
    }

    private func decide(_ suggestion: GuestSuggestion, _ action: SuggestionAction) {
        guard let client = app.client, !busy else { return }
        busy = true
        problem = nil
        Task {
            defer { busy = false }
            do {
                let reply = try await client.decideSuggestion(
                    sessionID: sessionID, suggestionID: suggestion.id, action: action
                )
                socket.receiveSuggestion(reply)
            } catch { problem = error.localizedDescription }
        }
    }
}

struct SessionPlacesMenu: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    let session: SessionSummary
    @State private var supported = false
    @State private var canShare = false
    @State private var destinations: [PlaceInfo] = []
    @State private var target: PlaceInfo?
    @State private var fork = false
    @State private var moving = false
    @State private var notice: String?
    @State private var committed = false

    var body: some View {
        // A stack, not a group: a group with nothing in it never runs the task that would fill it.
        VStack(spacing: 0) {
            if supported || canShare {
                Menu(Copy.Places.title) {
                    if canShare { Button(Copy.Places.share) { window.isSharing = true } }
                    if committed || session.move?.moveState == .committed {
                        Button(Copy.Places.forkHere) { fork = true }
                    } else if supported {
                        Menu(Copy.Places.moveToPlace) {
                            ForEach(destinations) { place in
                                Button(place.name) { target = place }.disabled(!place.isReady)
                            }
                        }.disabled(destinations.isEmpty || session.isActive)
                    }
                }
                // Set like the names beside it, not as a button of the system.
                .menuStyle(.button)
                .buttonStyle(.macQuiet())
                .menuIndicator(.hidden)
                .fixedSize()
                .disabled(moving || !app.isConnected)
            }
        }
        .task(id: app.isConnected) {
            guard app.isConnected, let client = app.client else { return }
            let places = try? await client.fetchPlacesStatus()
            supported = places?.isSupported == true
            destinations = places?.places.filter { !$0.isLocal } ?? []
            canShare = (try? await client.fetchGuestLinksStatus().isSupported) == true
        }
        .sheet(isPresented: Binding(get: { window.isSharing == true }, set: { window.isSharing = $0 })) {
            GuestShareSheet(session: session)
        }
        .confirmationDialog(Copy.Places.moveConfirmTitle(target?.name ?? ""), isPresented: Binding(
            get: { target != nil }, set: { if !$0 { target = nil } }
        ), titleVisibility: .visible, presenting: target) { place in
            Button(Copy.Places.move) { transfer(to: place) }
        } message: { _ in
            Text((session.copyOf ?? session.workspacePath) + "\n" + Copy.Places.moveConfirmNote)
        }
        .confirmationDialog(Copy.Places.forkConfirmTitle, isPresented: $fork, titleVisibility: .visible) {
            Button(Copy.Places.forkHere) { transfer(to: nil) }
        } message: { Text(Copy.Places.forkConfirmNote) }
        .alert(notice ?? "", isPresented: Binding(
            get: { notice != nil }, set: { if !$0 { notice = nil } }
        )) { Button(Copy.Places.dismiss) { notice = nil } }
    }

    private func transfer(to destination: PlaceInfo?) {
        guard let client = app.client, !moving else { return }
        moving = true
        Task {
            defer {
                moving = false
                app.refresh(all: true)
            }
            do {
                if let destination {
                    let moved = try await client.moveSession(
                        id: session.id, .init(targetPlaceID: destination.id, confirm: true)
                    )
                    committed = true
                    notice = moved.missingEnvKeys.isEmpty ? Copy.Places.movedTo(destination.name)
                        : Copy.Places.moveMissingEnv(keys: moved.missingEnvKeys, place: destination.name)
                } else {
                    let copy = try await client.reclaimSession(id: session.id)
                    if let id = copy.newSessionID ?? copy.sessionID { window.show(id) }
                }
            } catch { notice = error.localizedDescription }
        }
    }
}
