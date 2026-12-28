import SwiftUI

struct WaitingMessages: View {
    @ObservedObject var socket: SessionSocket

    var body: some View {
        let rows = socket.waiting
        ForEach(rows) { row in
            WaitingRow(row: row, canConfirm: rows.first?.id == row.id && socket.connectionState.isConnected
                       && !socket.agentState.isActive && socket.delivery != nil,
                       confirm: { socket.confirm(row) })
                .task(id: row.state) {
                    if !row.automatic { await socket.refreshHistoryNow() }
                }
        }
    }
}

/// The words stay reachable even after the session disappears from the list.
struct WaitingList: View {
    let serverID: String?
    let open: (String) -> Void
    @State private var showing = false

    var body: some View {
        let rows = Outbox.shared.waiting(on: serverID)
        if !rows.isEmpty {
            Button(Copy.Screen.outboxCount(rows.count)) { showing = true }
                .buttonStyle(.quiet(HG.accentText, .label))
                .padding(.vertical, 8)
                .sheet(isPresented: $showing) {
                    VStack {
                        HStack {
                            Spacer()
                            Button(Copy.Screen.labelDone) { showing = false }
                        }
                        ScrollView {
                            VStack(alignment: .leading, spacing: 18) {
                                ForEach(rows) { row in
                                    VStack(alignment: .leading, spacing: 8) {
                                        Button {
                                            showing = false
                                            open(row.sessionID)
                                        } label: {
                                            IconLabel(icon: .talk, title: row.title.isEmpty ? row.sessionID : row.title, size: Sized.iconSmall)
                                        }
                                        .disabled(row.state == .gone)
                                        WaitingRow(row: row)
                                    }
                                }
                            }
                        }
                    }
                    .padding()
                    #if os(macOS)
                    .frame(width: 460, height: 440)
                    #endif
                }
        }
    }
}

private struct WaitingRow: View {
    let row: WaitingMessage
    var canConfirm = false
    var confirm: () -> Void = {}
    @State private var editing = false
    @State private var draft = ""
    private var box: Outbox { .shared }
    private var files: [GivenFile] { PastedDraft(row.text).given }

    private var reason: String {
        switch row.state {
        case .waiting: return Copy.Screen.outboxWaiting
        case .checking: return Copy.Screen.outboxChecking
        case .old: return Copy.Screen.outboxOld
        case .changed: return Copy.Screen.outboxChanged
        case .gone: return Copy.Screen.outboxGone
        case .blocked: return Copy.Screen.outboxBlocked
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let worker = row.worker { Text(verbatim: worker.chip).type(Sized.note) }
            Text(verbatim: reason).foregroundStyle(HG.muted)
            if let images = row.images, !images.isEmpty {
                ScrollView(.horizontal) {
                    HStack {
                        ForEach(images.indices, id: \.self) { index in
                            OpenPicture(all: images.map(PictureSource.dataURL), index: index) {
                                AttachedPicture(dataURL: images[index], width: 56, height: 44)
                            }
                        }
                    }
                }
            }
            GivenRow(files: files)
            if editing {
                TextField("", text: $draft, axis: .vertical)
                    .textFieldStyle(.roundedBorder)
                    .lineLimit(2...10)
                if !KeyFinder.keys(in: draft).isEmpty {
                    Text(Copy.Screen.outboxKeys)
                }
                HStack {
                    Button(Copy.Screen.labelCancel) { close() }
                    Button(Copy.Rules.saveChanges) {
                        if box.edit(row, text: PastedDraft(row.text).saying(draft)) { close() }
                    }
                    .disabled((row.images == nil && files.isEmpty && draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                              || !KeyFinder.keys(in: draft).isEmpty)
                }
            } else {
                let said = PastedDraft(row.text).said
                if !said.isEmpty { Text(verbatim: said).textSelection(.enabled) }
                if row.state != .checking {
                    HStack(spacing: 16) {
                        Button(Copy.Screen.labelEdit, .edit) {
                            box.pause(row)
                            draft = PastedDraft(row.text).said
                            editing = true
                        }
                        Button(Copy.Computer.takeBack) { _ = box.withdraw(row) }
                        if !row.automatic && canConfirm {
                            Button(Copy.Screen.labelSendNow, action: confirm)
                        }
                    }
                    .disabled(box.editing.contains(row.id))
                }
            }
            if box.saveFailed {
                Text(Copy.Screen.outboxStorage)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .buttonStyle(.quiet(HG.accentText, .label))
        .onDisappear { if editing { close() } }
    }

    private func close() {
        box.resume(row)
        editing = false
        draft = ""
    }
}
