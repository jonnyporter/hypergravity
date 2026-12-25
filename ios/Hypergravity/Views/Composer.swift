import PhotosUI
import SwiftUI
import UniformTypeIdentifiers

/// The commands that can be typed instead of a message.
enum ChatCommand: String, CaseIterable, Identifiable {
    case model, diff, mode, stop

    var id: String { rawValue }
    var word: String { "/" + rawValue }

    var note: String {
        switch self {
        case .model: return "Switch the model"
        case .diff: return "See what changed"
        case .mode: return "Change how far it may go"
        case .stop: return "Stop it"
        }
    }

    /// Those that begin like what was typed, or all of them if none does.
    static func matching(_ draft: String) -> [ChatCommand] {
        let word = draft.trimmingCharacters(in: .whitespacesAndNewlines).lowercased().split(separator: " ").first.map(String.init) ?? "/"
        let found = allCases.filter { $0.word.hasPrefix(word) }
        return found.isEmpty ? allCases : found
    }
}

/// The field at the bottom of a session, with everything that belongs to a message.
struct ComposerBar: View {
    @ObservedObject var chat: ChatModel
    @Binding var showsReach: Bool
    let isTyping: FocusState<Bool>.Binding
    /// The keyboard leaves little room. What is not needed to write goes until it closes.
    let isTight: Bool

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.bottomSpace) private var bottomSpace
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var picksPictures = false
    @State private var picked: [PhotosPickerItem] = []
    @State private var adding: Task<Void, Never>?

    private var isCommand: Bool {
        chat.pictures.isEmpty && chat.draft.trimmingCharacters(in: .whitespacesAndNewlines).hasPrefix("/")
    }

    /// Only the list of commands was opened, there is nothing to send yet.
    private var isBareSlash: Bool {
        isCommand && chat.draft.trimmingCharacters(in: .whitespacesAndNewlines) == "/"
    }

    /// Stopping is one of the commands, so their list does not need the line below.
    private var hasFooter: Bool { chat.isWorking && !isCommand && !isTight }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            notices
            VStack(alignment: .leading, spacing: 0) {
                if isCommand {
                    ViewThatFits(in: .vertical) {
                        commands
                        ScrollView { commands }.frame(minHeight: 46)
                    }
                }
                VStack(alignment: .leading, spacing: 0) {
                    if !chat.pictures.isEmpty || chat.isAddingPictures { pictures }
                    field
                    buttons.padding(.top, 8)
                }
                .padding(.horizontal, 16)
                .padding(.top, 14)
                .padding(.bottom, 12)
            }
            .background { RoundedRectangle(cornerRadius: 18).fill(HG.raised) }
            .clipShape(RoundedRectangle(cornerRadius: 18))
            if hasFooter { footer }
        }
        .padding(.horizontal, Space.side)
        .padding(.top, 14)
        .padding(.bottom, hasFooter ? 0 : max(bottomSpace, 10))
        .frame(maxWidth: ScreenWidth.column)
        .frame(maxWidth: .infinity)
        .overlay(alignment: .top) { Rule() }
        .background(HG.background)
        .photosPicker(
            isPresented: $picksPictures, selection: $picked,
            maxSelectionCount: max(1, ChatModel.mostPictures - chat.pictures.count), matching: .images
        )
        .onChange(of: picked) { _, items in
            guard !items.isEmpty else { return }
            picked = []
            adding?.cancel()
            adding = Task { await add(items) }
        }
        .onChange(of: chat.wantsTyping) { _, wants in
            guard wants else { return }
            chat.wantsTyping = false
            isTyping.wrappedValue = true
        }
    }

    // MARK: Lines above the field

    @ViewBuilder
    private var notices: some View {
        if !chat.isInReach {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(connectionText)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Button("Try now") { chat.socket.reconnectNow() }
                    .buttonStyle(.quiet(HG.accentText, .small))
            }
            .padding(.bottom, 8)
        }
        if let error = chat.socket.lastError {
            NoticeLine(text: error, isProblem: true) { chat.socket.lastError = nil }
                .padding(.bottom, 8)
        }
    }

    private var connectionText: String {
        let issue = chat.socket.connectionError.flatMap { appState.message(for: $0) } ?? "Your Mac does not answer."
        return chat.socket.needsManualRetry ? issue : issue + " Trying again."
    }

    // MARK: In the box

    private var commands: some View {
        VStack(spacing: 0) {
            ForEach(ChatCommand.matching(chat.draft)) { command in
                Button { run(command.word) } label: {
                    HStack(spacing: 14) {
                        Text(command.word)
                            .type(.mono)
                            .foregroundStyle(HG.ink)
                            .frame(minWidth: 66, alignment: .leading)
                            .fixedSize()
                        Text(command.note)
                            .type(.small)
                            .foregroundStyle(HG.muted)
                            .multilineTextAlignment(.leading)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 6)
                    .frame(minHeight: 46)
                    .overlay(alignment: .bottom) { Rule() }
                }
                .buttonStyle(.row)
                .accessibilityElement(children: .combine)
            }
        }
    }

    private var pictures: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 10) {
                ForEach(chat.pictures, id: \.self) { picture in
                    AttachedPicture(dataURL: picture, width: 72, height: 56)
                        .overlay(alignment: .topTrailing) {
                            Button { chat.pictures.removeAll { $0 == picture } } label: {
                                CrossMark()
                                    .stroke(HG.ink, style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
                                    .frame(width: 8, height: 8)
                                    .frame(width: 22, height: 22)
                                    .background { Circle().fill(HG.background) }
                                    .frame(width: 44, height: 44, alignment: .topTrailing)
                                    .padding(4)
                                    .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel("Remove the picture")
                        }
                }
                if chat.isAddingPictures {
                    OrbitRing(size: 20).frame(width: 72, height: 56).accessibilityLabel("Adding a picture")
                }
            }
        }
        .scrollIndicators(.hidden)
        .padding(.bottom, 12)
    }

    private var field: some View {
        TextField(
            "", text: $chat.draft,
            prompt: Text(chat.isWorking ? "Say something while it works" : "Say what you need").foregroundStyle(HG.dim),
            axis: .vertical
        )
        .type(isCommand ? .mono : .body)
        .foregroundStyle(HG.ink)
        .tint(HG.accent)
        .lineLimit(1...(typeSize.isAccessibilitySize || isTight ? 2 : 7))
        .focused(isTyping)
        .textFieldStyle(.plain)
        .accessibilityLabel("Message")
    }

    @ViewBuilder
    private var buttons: some View {
        let isSteering = chat.isWorking && chat.canSend && !isCommand
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 8) {
                reach
                if !isSteering { addPicture.padding(.leading, 8) }
                Spacer(minLength: 4)
                sendButtons(isSteering)
            }
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 16) {
                    reach
                    if !isSteering { addPicture }
                }
                HStack(spacing: 8) { sendButtons(isSteering) }
            }
            VStack(alignment: .leading, spacing: 4) {
                reach
                if !isSteering { addPicture }
                VStack(alignment: .leading, spacing: 8) { sendButtons(isSteering) }
            }
        }
    }

    private var reach: some View {
        Button {
            isTyping.wrappedValue = false
            showsReach = true
        } label: {
            HStack(spacing: 6) {
                Text(chat.session.agentMode.label)
                Chevron(direction: .down, width: 7, lineWidth: 1.5)
            }
            .fixedSize()
        }
        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
        .accessibilityLabel("How far it may go alone, \(chat.session.agentMode.label)")
    }

    private var addPicture: some View {
        Button("Add a picture") { picksPictures = true }
            .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
            .disabled(chat.pictures.count >= ChatModel.mostPictures || chat.isAddingPictures)
            .fixedSize()
    }

    @ViewBuilder
    private func sendButtons(_ isSteering: Bool) -> some View {
        if isSteering {
            Button("Queue") { send(.queue) }
                .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
                .fixedSize()
                .accessibilityHint("Waits until it is done with what it does now")
            Button("Steer now") { send(.interrupt) }
                .buttonStyle(.pill(height: 44, fillsWidth: false))
                .fixedSize()
                .keyboardShortcut(.return, modifiers: .command)
                .accessibilityHint("Interrupts it")
        } else if !chat.isWorking || isCommand, !isBareSlash {
            Button("Send") { send(nil) }
                .buttonStyle(.pill(height: 44, fillsWidth: false))
                .fixedSize()
                .keyboardShortcut(.return, modifiers: .command)
                .disabled(!chat.canSend)
        }
    }

    /// In one line, or in two when the text is set large.
    private var footer: some View {
        let isSteering = chat.canSend
        let hint = Text("Steer now interrupts it").type(.label).foregroundStyle(HG.dim)
        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 18) {
                if isSteering { hint }
                Spacer(minLength: 0)
                if isSteering { addPicture }
                stop
            }
            VStack(alignment: .leading, spacing: 0) {
                if isSteering { hint }
                HStack(spacing: 18) {
                    if isSteering { addPicture }
                    Spacer(minLength: 0)
                    stop
                }
            }
        }
        .padding(.top, 4)
    }

    private var stop: some View {
        Button("Stop") { chat.stop() }
            .buttonStyle(.quiet(HG.bad, .small, alignment: .trailing))
            .fixedSize()
            .accessibilityLabel("Stop it")
            .disabled(!chat.isInReach)
    }

    // MARK: Actions

    private func send(_ steer: SteerMode?) {
        if isCommand, run(chat.draft) { return }
        guard chat.canSend else { return }
        isTyping.wrappedValue = false
        chat.send(steer)
    }

    @discardableResult
    private func run(_ typed: String) -> Bool {
        let parts = typed.split(whereSeparator: \.isWhitespace).map(String.init)
        guard let first = parts.first?.lowercased(),
              let command = ChatCommand.allCases.first(where: { $0.word == first }) else { return false }
        chat.draft = ""
        isTyping.wrappedValue = false
        switch command {
        case .model: navigator.open(.chatModels(chat))
        case .diff: navigator.open(.chatChanges(chat))
        case .stop: chat.stop()
        case .mode:
            // A word that is not a mode changes nothing.
            guard parts.count > 1 else {
                showsReach = true
                return true
            }
            let word = parts.dropFirst().joined(separator: " ")
            guard let mode = AgentMode(rawValue: word.lowercased()) else {
                chat.socket.lastError = "There is no mode called \(word). Use ask, plan, agent or auto."
                return true
            }
            if mode == .auto {
                // The sheet asks first.
                showsReach = true
            } else if mode != chat.session.agentMode {
                Task { _ = await chat.update(mode: mode) }
            }
        }
        return true
    }

    private func add(_ items: [PhotosPickerItem]) async {
        chat.isAddingPictures = true
        defer { chat.isAddingPictures = false }
        var failed = 0, skipped = 0
        for item in items {
            if Task.isCancelled { return }
            var data = try? await item.loadTransferable(type: Data.self)
            if data == nil { data = try? await item.loadTransferable(type: PickedPicture.self)?.data }
            guard let data, let encoded = await ImageEncodingHelper.encodeJPEGDataURLOffMain(from: data) else {
                failed += 1
                continue
            }
            if Task.isCancelled { return }
            guard chat.pictures.count < ChatModel.mostPictures else {
                skipped += 1
                continue
            }
            if !chat.pictures.contains(encoded) { chat.pictures.append(encoded) }
        }
        if failed > 0 {
            chat.socket.lastError = failed == 1 ? "One picture could not be read." : "\(failed) pictures could not be read."
        } else if skipped > 0 {
            chat.socket.lastError = "A message takes \(ChatModel.mostPictures) pictures at most."
        }
    }
}

private struct PickedPicture: Transferable {
    let data: Data

    static var transferRepresentation: some TransferRepresentation {
        DataRepresentation(importedContentType: .image) { PickedPicture(data: $0) }
    }
}

private struct CrossMark: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path()
        path.move(to: rect.origin)
        path.addLine(to: CGPoint(x: rect.maxX, y: rect.maxY))
        path.move(to: CGPoint(x: rect.maxX, y: rect.minY))
        path.addLine(to: CGPoint(x: rect.minX, y: rect.maxY))
        return path
    }
}
