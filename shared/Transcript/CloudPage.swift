import SwiftUI

struct CloudPage: View {
    let client: APIClient?
    let folder: String
    @State var item: CloudReceipt
    let open: (SessionSummary) -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @State private var draft = ""
    @State private var branch = ""
    @State private var another = false
    @State private var selected: CloudBranch?
    @State private var problem: String?
    @State private var busy = false
    @State private var revision = 0
    @State private var keys = KeyWatch()

    var body: some View {
        VStack(spacing: 14) {
            HStack(spacing: 10) {
                IconView(.cloud, size: Sized.iconSmall, color: HG.muted)
                Text(Copy.Cloud.cloud).type(.body).foregroundStyle(HG.ink)
                Spacer()
                IconButton(.close, Copy.Changes.close) { dismiss() }.disabled(busy)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    ForEach(item.messages.indices, id: \.self) { index in
                        SentMessage(message: FirstWords(item.messages[index]).message)
                    }
                    card
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 10)
            }
            .defaultScrollAnchor(.bottom)
            if let found = keys.found {
                Text(verbatim: KeyNotice.line(for: found, isStopped: keys.hasStopped, isTaken: false))
                    .type(.small).foregroundStyle(HG.muted)
            }
            if let problem {
                Text(verbatim: problem).type(.small).foregroundStyle(HG.muted)
            }
            if item.page != nil {
                HStack(alignment: .bottom, spacing: 12) {
                    TextField("", text: $draft, prompt: Text(Copy.Cloud.follow).foregroundStyle(HG.dim), axis: .vertical)
                        .textFieldStyle(.plain).type(.body).foregroundStyle(HG.ink).lineLimit(1...5)
                        .disabled(busy)
                    SendButton(label: Copy.Cloud.follow, isFilled: item.candidates?.isEmpty != false, action: send)
                        .keyboardShortcut(.return, modifiers: .command)
                        .disabled(busy || draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
                .padding(14).raisedCard(radius: 18)
                .looksForKeys(in: draft, keys)
            }
        }
        .padding(20)
        #if os(macOS)
        .frame(idealWidth: 590, maxWidth: 590, idealHeight: 610, maxHeight: 610)
        #endif
        .background(HG.background)
        .interactiveDismissDisabled(busy)
        .task(id: phase) {
            guard phase == .active, client != nil else { return }
            while !Task.isCancelled {
                if !busy { await refresh() }
                do { try await Task.sleep(for: .seconds(60)) } catch { return }
            }
        }
    }

    private var card: some View {
        VStack(alignment: .leading, spacing: 10) {
            Link(destination: item.page ?? URL(string: "https://claude.ai/code")!) {
                HStack {
                    Text(Copy.Cloud.web).type(.body).foregroundStyle(HG.ink)
                    Spacer()
                    IconView(.outside, size: Sized.iconSmall, color: HG.muted)
                }
            }
            .buttonStyle(.plain)
            Text(item.page == nil ? Copy.Cloud.uncertain : Copy.Cloud.progress)
            if item.local != nil {
                Text(Copy.Cloud.home)
                primary(Copy.Cloud.opened, nil)
            } else {
                let found = item.candidates ?? []
                if found.isEmpty { Text(item.candidates == nil ? Copy.Cloud.unknown : Copy.Cloud.none) }
                else {
                    Text(Copy.Cloud.choose)
                    ForEach(found) { candidate in
                        Button {
                            selected = candidate
                            another = false
                        } label: {
                            HStack {
                                IconView(.branch, size: Sized.iconSmall, color: HG.muted)
                                Text(verbatim: candidate.label).multilineTextAlignment(.leading)
                                Spacer()
                                if !another && (found.count == 1 || candidate == selected) {
                                    IconView(.check, size: Sized.iconSmall, color: HG.accentText)
                                }
                            }
                        }
                        .buttonStyle(.quiet(HG.ink))
                    }
                }
                Button(Copy.Cloud.another) { another.toggle() }.buttonStyle(.quiet())
                if another {
                    TextField("", text: $branch, prompt: Text(Copy.Cloud.branch))
                        .textFieldStyle(.plain).type(.body).foregroundStyle(HG.ink)
                        .autocorrectionDisabled()
                        #if os(iOS)
                        .textInputAutocapitalization(.never)
                        #endif
                    primary(Copy.Cloud.bring, nil).disabled(branch.isEmpty)
                } else if !found.isEmpty {
                    let choice = found.count == 1 ? found.first : found.first { $0 == selected }
                    primary(Copy.Cloud.bring, choice).disabled(choice == nil)
                }
            }
        }
        .type(.small).foregroundStyle(HG.muted)
        .padding(16).raisedCard().disabled(busy)
    }

    private func primary(_ label: String, _ choice: CloudBranch?) -> some View {
        Button(label) {
            guard let client, !busy else { return }
            busy = true
            revision += 1
            Task {
                defer { busy = false }
                do {
                    let local = try await client.bringCloud(item.id, branch: choice?.name ?? branch, commit: choice?.commit)
                    NotificationCenter.default.post(name: .cloudChanged, object: nil)
                    dismiss()
                    open(local)
                } catch {
                    await refresh()
                    problem = Copy.Cloud.failed
                }
            }
        }
        #if os(macOS)
        .buttonStyle(.macPill())
        #else
        .buttonStyle(.pill(height: 44))
        #endif
    }

    private func refresh() async {
        let generation = revision
        guard let client else { return }
        do {
            let project = try await client.cloudProject(folder, inspect: true)
            guard generation == revision, !Task.isCancelled else { return }
            if let latest = project.receipt(item.id) { item = latest }
            if problem == Copy.Cloud.offline { problem = nil }
        } catch {
            if generation == revision && !Task.isCancelled { problem = Copy.Cloud.offline }
        }
    }

    private func send() {
        guard let client, !busy, keys.maySend(draft) else { return }
        busy = true
        revision += 1
        Task {
            defer { busy = false }
            do {
                let updated = try await client.sendCloud(item.id, text: draft)
                item = updated
                draft = ""
                problem = nil
                await refresh()
            } catch let error as APIError where error.statusCode == 409 {
                problem = error.localizedDescription
            } catch { problem = Copy.Cloud.delivery }
        }
    }
}
