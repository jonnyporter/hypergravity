import SwiftUI
import UniformTypeIdentifiers

private let iconRoute = "/api/project/icon"
private let iconChanged = Notification.Name("ProjectPictureChanged")

private struct IconLocation: Hashable {
    let path: String
    let computer: ObjectIdentifier?

    init(_ path: String, _ client: APIClient?) {
        self.path = path
        self.computer = client.map(ObjectIdentifier.init)
    }
}

struct ProjectArtwork {
    var image: CGImage?
    var revision = ""
    var source: String?
    var canRestore = false

    private struct Reply: Decodable {
        let image: String?
        let revision: String?
        let source: String?
        let canRestore: Bool?

        enum CodingKeys: String, CodingKey {
            case image, revision, source
            case canRestore = "can_restore"
        }
    }

    func updated(path: String, client: APIClient) async throws -> ProjectArtwork {
        let reply: Reply = try await client.send(method: "GET", path: iconRoute,
            queryItems: [URLQueryItem(name: "path", value: path), URLQueryItem(name: "known", value: revision)],
            timeout: 8)
        try Task.checkCancellation()
        var next = self
        next.source = reply.source
        next.canRestore = reply.canRestore == true
        if let raw = reply.image {
            if raw.isEmpty {
                next.image = nil
            } else {
                guard raw.utf8.count <= 350000, let comma = raw.firstIndex(of: ","),
                      let data = Data(base64Encoded: String(raw[raw.index(after: comma)...])),
                      let result = ImageEncodingHelper.projectThumbnail(data)
                else { throw CocoaError(.fileReadCorruptFile) }
                next.image = result
            }
            next.revision = reply.revision ?? ""
        }
        return next
    }

    var note: String {
        switch source {
        case "custom": Copy.Project.customIcon
        case "hidden": Copy.Project.initialIcon
        case "automatic": image == nil ? Copy.Project.noIcon : Copy.Project.fromProject
        default: Copy.Project.changeIcon
        }
    }

    func mark(_ name: String, size: CGFloat) -> some View {
        ZStack {
            if let image { Image(decorative: image, scale: 1).resizable().scaledToFit() }
            else {
                Text(verbatim: String(name.prefix(1)).uppercased())
                    .font(.system(size: size * 0.55, weight: .medium)).foregroundStyle(HG.muted)
            }
        }
        .frame(width: size, height: size)
        .background(HG.code)
        .clipShape(RoundedRectangle(cornerRadius: size * 0.22))
        .accessibilityHidden(true)
    }
}

struct ProjectIcon: View {
    let path: String
    let name: String
    let client: APIClient?
    var editable = false

    var body: some View {
        ProjectMark(path: path, name: name, client: client, editable: editable)
            .id(IconLocation(path, client))
    }
}

private struct ProjectMark: View {
    let path: String
    let name: String
    let client: APIClient?
    let editable: Bool
    @Environment(\.scenePhase) private var phase
    @State private var artwork = ProjectArtwork()
    @State private var editing = false
    @State private var refresh = 0

    var body: some View {
        Group {
            if editable {
                Button { editing = true } label: {
                    HStack(spacing: 4) {
                        artwork.mark(name, size: 26)
                        IconView(.edit, size: 12, color: HG.muted)
                    }
                    .padding(.leading, 3).padding(.trailing, 6).padding(.vertical, 3)
                    .background(HG.raised, in: RoundedRectangle(cornerRadius: 9))
                    .overlay { RoundedRectangle(cornerRadius: 9).strokeBorder(HG.rule) }
                    #if os(iOS)
                    .frame(minHeight: 44)
                    #endif
                    .contentShape(Rectangle())
                }
                .buttonStyle(.row)
                .fixedSize()
                .accessibilityLabel(Copy.Project.changeIcon)
                .accessibilityIdentifier("project.changeIcon")
                .tip(Copy.Project.changeIcon)
                .disabled(client == nil)
                .projectIconEditor($editing, path: path, name: name, client: client, initial: artwork)
            } else {
                artwork.mark(name, size: 20)
            }
        }
        .task(id: phase == .active ? refresh : nil) {
            guard phase == .active, let client else { return }
            while !Task.isCancelled {
                if let fresh = try? await artwork.updated(path: path, client: client), !Task.isCancelled {
                    artwork = fresh
                }
                try? await Task.sleep(for: .seconds(editable ? 30 : 60))
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: iconChanged)) { note in
            if (note.object as? IconLocation) == IconLocation(path, client) { refresh += 1 }
        }
    }
}

extension View {
    /// The row remains a single tap target. The editor belongs to the row, so it
    /// survives the context menu disappearing and is also available to VoiceOver.
    func projectMenu<Actions: View>(path: String?, name: String, client: APIClient?,
                                    @ViewBuilder actions: () -> Actions) -> some View {
        modifier(ProjectMenu(path: path, name: name, client: client, actions: actions()))
    }

    @ViewBuilder fileprivate func projectIconEditor(_ presented: Binding<Bool>, path: String, name: String,
                                                    client: APIClient?, initial: ProjectArtwork) -> some View {
        #if os(macOS)
        popover(isPresented: presented) {
            if let client {
                ProjectIconEditor(path: path, name: name, client: client, artwork: initial)
                    .frame(width: 300).fixedSize(horizontal: false, vertical: true)
            }
        }
        #else
        sheet(isPresented: presented) {
            if let client {
                ScrollView {
                    ProjectIconEditor(path: path, name: name, client: client, artwork: initial)
                }
                .scrollBounceBehavior(.basedOnSize)
                .presentationDetents([.height(350), .large])
                .presentationDragIndicator(.visible)
                .presentationBackground(HG.raised)
                .preferredColorScheme(.dark)
            }
        }
        #endif
    }
}

private struct ProjectMenu<Actions: View>: ViewModifier {
    let path: String?
    let name: String
    let client: APIClient?
    let actions: Actions
    @State private var editing = false

    @ViewBuilder private var choices: some View {
        if path != nil, client != nil {
            Button(Copy.Project.changeIcon, sign: .picture) { editing = true }
        }
        actions
    }

    func body(content: Content) -> some View {
        content
            .contextMenu { choices }
            .accessibilityActions { choices }
            .projectIconEditor($editing, path: path ?? "", name: name, client: client, initial: ProjectArtwork())
            .onChange(of: IconLocation(path ?? "", client)) { editing = false }
    }
}

struct ProjectIconEditor: View {
    let path: String
    let name: String
    let client: APIClient
    @State var artwork: ProjectArtwork
    @Environment(\.dismiss) private var dismiss
    @State private var busy = false
    @State private var choosing = false
    @State private var removing = false
    @State private var problem: String?

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                artwork.mark(name, size: 48)
                VStack(alignment: .leading, spacing: 3) {
                    Text(verbatim: name).type(Sized.strong).foregroundStyle(HG.ink)
                        .lineLimit(1).truncationMode(.middle)
                    Text(artwork.note).type(Sized.note).foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }.frame(maxWidth: .infinity, alignment: .leading)
                ZStack {
                    IconButton(.close, Copy.Screen.labelClose) { dismiss() }.opacity(busy ? 0 : 1)
                    if busy { ProgressView().controlSize(.small) }
                }
            }.padding(.bottom, 16)
            Rule()
            action(.picture, Copy.Project.chooseIcon) { choosing = true }
            if artwork.source == "automatic" {
                action(.refresh, Copy.Project.refreshIcon) { Task { await load(notify: true) } }
            } else if artwork.source != nil {
                action(.refresh, Copy.Project.automaticIcon) { save(["source": "automatic"]) }
            }
            if artwork.image != nil {
                action(.eyeOff, Copy.Project.hideIcon) { removing = true }
            }
            if artwork.canRestore {
                action(.undo, Copy.Project.savedIcon) { save(["source": "saved"]) }
            }
        }
        .frame(minHeight: 197, alignment: .top)
        .padding(20)
        .background(HG.raised)
        .disabled(busy)
        .task { await load(notify: false) }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.png, .jpeg, .heic]) { result in
            busy = true
            Task {
                do {
                    let url = try result.get()
                    let data = try await Task.detached { try ImageEncodingHelper.projectUpload(from: url) }.value
                    guard let data else {
                        problem = Copy.Project.badIcon
                        busy = false
                        return
                    }
                    save(["image": data.base64EncodedString()])
                } catch {
                    if (error as? CocoaError)?.code != .userCancelled { problem = error.localizedDescription }
                    busy = false
                }
            }
        }
        .confirmationDialog(Copy.Project.removeIcon, isPresented: $removing, titleVisibility: .visible) {
            Button(Copy.Project.hideIcon, role: .destructive) { save(["image": ""]) }
        }
        .alert(problem ?? "", isPresented: Binding(get: { problem != nil }, set: { _ in problem = nil })) {}
    }

    private func action(_ icon: Icon, _ label: String, run: @escaping () -> Void) -> some View {
        Button(action: run) {
            HStack(spacing: 12) {
                IconView(icon, size: 18, color: HG.accentText)
                Text(label).type(Sized.row).foregroundStyle(HG.ink)
                    .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
    }

    private func load(notify: Bool) async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        do {
            artwork = try await artwork.updated(path: path, client: client)
            if notify { changed() }
        } catch {
            if !Task.isCancelled { problem = error.localizedDescription }
        }
    }

    private func changed() {
        NotificationCenter.default.post(name: iconChanged, object: IconLocation(path, client))
    }

    private func save(_ body: [String: String]) {
        busy = true
        Task {
            defer { busy = false }
            do {
                let _: [String: String] = try await client.send(method: "POST", path: iconRoute,
                    queryItems: [URLQueryItem(name: "path", value: path)], body: body)
                changed()
                dismiss()
            } catch { problem = error.localizedDescription }
        }
    }
}
