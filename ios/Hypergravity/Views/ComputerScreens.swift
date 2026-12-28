import SwiftUI
import UIKit

/// A picture of a window: fetched when it is looked at, held in memory only, never written.
/// What would be pressed is marked in it, and a tap opens it large.
struct ComputerPictureView: View {
    let name: String
    var frame: CGRect?
    var maxHeight: CGFloat = 320
    let load: (String) async -> Data?

    @State private var image: UIImage?
    @State private var isMissing = false
    @State private var isLarge = false

    var body: some View {
        Group {
            if let image {
                Button { isLarge = true } label: {
                    Image(uiImage: image).resizable().scaledToFit()
                        .frame(maxWidth: .infinity, maxHeight: maxHeight, alignment: .leading)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(frame == nil ? Copy.Computer.pictureOfWindow : Copy.Computer.pictureMarked)
                .accessibilityHint(Copy.Computer.larger)
            } else if isMissing {
                Text(Copy.Computer.noPicture).type(.label).foregroundStyle(HG.muted)
            } else {
                StatusMark(kind: .working, size: 14)
            }
        }
        .task(id: name) {
            image = nil
            isMissing = false
            let data = await load(name)
            guard !Task.isCancelled else { return }
            image = data.flatMap(UIImage.init(data:)).map { Self.marked($0, frame) }
            isMissing = image == nil
        }
        .fullScreenCover(isPresented: $isLarge) {
            if let image { LargePicture(image: image) }
        }
    }

    private static func marked(_ image: UIImage, _ frame: CGRect?) -> UIImage {
        guard let frame else { return image }
        let size = image.size
        let place = CGRect(x: frame.minX * size.width, y: frame.minY * size.height,
                           width: frame.width * size.width, height: frame.height * size.height)
        let format = UIGraphicsImageRendererFormat()
        format.scale = image.scale
        return UIGraphicsImageRenderer(size: size, format: format).image { context in
            image.draw(at: .zero)
            context.cgContext.setStrokeColor(UIColor(HG.accent).cgColor)
            context.cgContext.setLineWidth(max(3, size.width / 200))
            context.cgContext.stroke(place.insetBy(dx: -4, dy: -4))
        }
    }
}

private struct LargePicture: View {
    let image: UIImage
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .trailing, spacing: 0) {
            IconButton(.close, Copy.Computer.close, color: HG.ink) { dismiss() }
                .atEdge(.trailing)
                .padding(.horizontal, Space.side)
            Pinched(image: image)
                .accessibilityLabel(Copy.Computer.pictureOfWindow)
        }
        .background(HG.background)
        .hiddenInPictures(true)
    }
}

/// Larger with two fingers.
private struct Pinched: UIViewRepresentable {
    let image: UIImage

    func makeUIView(context: Context) -> UIScrollView {
        let scroll = UIScrollView()
        let picture = UIImageView(image: image)
        picture.contentMode = .scaleAspectFit
        picture.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        scroll.addSubview(picture)
        scroll.delegate = context.coordinator
        scroll.maximumZoomScale = 6
        return scroll
    }

    func updateUIView(_ scroll: UIScrollView, context: Context) {
        if scroll.zoomScale == 1 { scroll.subviews.first { $0 is UIImageView }?.frame = scroll.bounds }
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    final class Coordinator: NSObject, UIScrollViewDelegate {
        func viewForZooming(in scroll: UIScrollView) -> UIView? { scroll.subviews.first { $0 is UIImageView } }
    }
}

/// A question about work in another app: all that would happen, then what can be said to it.
struct ComputerCard: View {
    let question: ComputerQuestion
    let load: (String) async -> Data?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(verbatim: question.title).type(.headline).foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
                .fixedSize(horizontal: false, vertical: true)
            if !question.text.isEmpty { words(question.text) }
            if !question.window.isEmpty { words(question.window) }
            if let picture = question.picture {
                ComputerPictureView(name: picture, frame: question.frame, load: load).id(picture)
            }
            ForEach(Array(question.lines.enumerated()), id: \.offset) { _, line in
                VStack(alignment: .leading, spacing: 2) {
                    if !line.name.isEmpty { Text(verbatim: line.name).type(.label).foregroundStyle(HG.muted) }
                    Text(verbatim: line.value).type(.monoSmall).foregroundStyle(HG.ink)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityElement(children: .combine)
            }
            if let read = question.read {
                VStack(alignment: .leading, spacing: 8) {
                    Text(Copy.Computer.readLabel).type(.label).foregroundStyle(HG.muted)
                    words(read)
                    ForEach(Array(question.readTexts.enumerated()), id: \.offset) { _, quote in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(verbatim: quote.source).type(.label).foregroundStyle(HG.muted)
                            Text(verbatim: quote.text).type(.small).foregroundStyle(HG.ink)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(.leading, 10)
                        .overlay(alignment: .leading) { HG.rule.frame(width: 1) }
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func words(_ text: String) -> some View {
        Text(verbatim: text).type(.small).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
    }
}

/// The buttons of one question. They wake a moment after they appear, so nothing is under a finger.
struct ComputerChoices: View {
    let question: ComputerQuestion
    let isSending: Bool
    let onDecide: (ApprovalDecision) -> Void
    @State private var isArmed = false

    var body: some View {
        VStack(spacing: 10) {
            ForEach(question.choices) { choice in
                Button(choice.words) { onDecide(choice.decision) }
                    .buttonStyle(.pill(choice.isFilled ? .filled : .outlined))
                    .disabled(!isArmed || isSending)
            }
        }
        .task {
            try? await Task.sleep(for: ApprovalGuard.delay)
            if !Task.isCancelled { isArmed = true }
        }
    }
}

/// The steps in apps that belong to some work of the conversation, each with its small picture.
struct ComputerStepsList: View {
    let steps: [ComputerStep]
    /// Names of pictures that have arrived since, so one that was not there is asked for again.
    let arrived: Set<String>
    let load: (String) async -> Data?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(steps) { step in
                VStack(alignment: .leading, spacing: 4) {
                    Text(verbatim: step.line.isEmpty ? step.action : step.line).type(.small).foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                    if let name = step.pictures.best {
                        ComputerPictureView(name: name, maxHeight: 90, load: load)
                            .id("\(name) \(arrived.contains(name))")
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// What runs in other apps, said above the message field, with Stop at hand.
struct ComputerNotice: View {
    @ObservedObject var socket: SessionSocket
    let onList: () -> Void
    let onStop: () -> Void

    var body: some View {
        let state = socket.computer.state
        if let app = state?.appAtWork {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 12) {
                    StatusMark(kind: .working, size: 12)
                    Text(verbatim: state.flatMap { $0.now.isEmpty ? nil : $0.now } ?? app.name)
                        .type(.small).foregroundStyle(HG.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Button(Copy.Computer.stop, .stop, action: onStop).buttonStyle(.quiet(HG.bad, .small))
                }
                if let list = socket.computer.workList, !list.words.isEmpty {
                    Button(list.words, action: onList)
                        .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                        .accessibilityLabel("\(Copy.Computer.workList), \(list.words)")
                }
            }
            .padding(.bottom, 8)
        }
    }
}

/// The switch of a session, what macOS still has to allow, what is allowed, and the work list.
struct ComputerScreen: View {
    @ObservedObject var chat: ChatModel
    @ObservedObject var socket: SessionSocket

    @State private var expanded = false
    @State private var search = ""
    @State private var apps: [ComputerApp]?
    @State private var granting = false
    @State private var loadError: String?

    init(chat: ChatModel) { (self.chat, socket) = (chat, chat.socket) }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Computer.pageName)
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    ComputerSwitchRows(socket: socket)
                    ForEach(socket.computer.about?.permissions.filter { !$0.isGiven } ?? []) { permission in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(verbatim: permission.title).type(.body).foregroundStyle(HG.ink)
                            note(permission.text)
                            note(Copy.Computer.atTheMac)
                        }
                    }
                    if socket.computer.state?.isThere == true { allowed }
                    if let list = socket.computer.workList, !list.items.isEmpty { work(list) }
                    if let error = socket.lastError { ProblemText(error) }
                }
                .frame(maxWidth: ScreenWidth.column, alignment: .leading)
                .frame(maxWidth: .infinity)
                .padding(Space.side)
            }
        }
        .screen()
        .task { await socket.loadComputer() }
        // What is allowed does not come with the event, so it is read again when something changes.
        .onChange(of: socket.computer.state) { _, _ in Task { await socket.loadComputer() } }
    }

    @ViewBuilder
    private var allowed: some View {
        DisclosureGroup(Copy.Sure.allowApp, isExpanded: $expanded) {
            if expanded {
                VStack(alignment: .leading, spacing: 8) {
                    note(Copy.Computer.before)
                    TextField(Copy.Preview.find, text: $search)
                        .accessibilityLabel([Copy.Sure.allowApp, Copy.Preview.find].joined(separator: ", "))
                        .textFieldStyle(.roundedBorder)
                        .frame(minHeight: 44)
                    if let loadError { ProblemText(loadError) }
                    else if let apps {
                        let choices = ComputerApp.choices(apps, allowed: socket.computer.allowed)
                        if choices.isEmpty { note(Copy.Changes.noMatches) }
                        ForEach(choices) { app in
                            Menu {
                                Button(Copy.Computer.untilSession) { grant(app, project: false) }
                                Button(Copy.Computer.untilProject) { grant(app, project: true) }
                            } label: {
                                VStack(alignment: .leading) {
                                    Text(verbatim: app.name).type(.body)
                                    Text(verbatim: app.id).type(.small).foregroundStyle(HG.muted)
                                }.frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                            }
                            .accessibilityLabel([Copy.Sure.allowApp, app.name].joined(separator: ", "))
                            .accessibilityValue(app.id)
                            .disabled(granting)
                        }
                    } else { ProgressView() }
                }
                .task(id: search) {
                    apps = nil
                    loadError = nil
                    do {
                        try await Task.sleep(for: .milliseconds(200))
                        let found = try await chat.client.fetchComputerApps(search: String(search.prefix(200)))
                        if !Task.isCancelled { apps = found.apps }
                    } catch {
                        if !Task.isCancelled { loadError = error.localizedDescription }
                    }
                }
            }
        }
        .frame(minHeight: 44)
        if !socket.computer.allowed.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                Text(Copy.Computer.given).type(.label).foregroundStyle(HG.muted)
                ForEach(socket.computer.allowed) { one in
                    HStack(spacing: 12) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(verbatim: one.line).type(.body).foregroundStyle(HG.ink)
                            if let until = one.untilWords { note(until) }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        Button(Copy.Computer.takeBack) { Task { await socket.forbidComputer(one.what) } }
                            .buttonStyle(.quiet(HG.accentText, .small))
                            .accessibilityLabel("\(Copy.Computer.takeBack), \(one.line)")
                    }
                }
            }
        }
    }

    private func grant(_ app: ComputerApp, project: Bool) {
        guard !granting else { return }
        granting = true
        Task {
            defer { granting = false }
            await socket.allowComputer(app, project: project)
        }
    }

    private func work(_ list: ComputerWorkList) -> some View {
        let parts = list.parts(isWorking: socket.computer.state?.isWorking == true)
        return VStack(alignment: .leading, spacing: 10) {
            Text(Copy.Computer.workList).type(.label).foregroundStyle(HG.muted)
            note(list.words)
            if let now = parts.now { items(Copy.Computer.now, [now]) }
            if !parts.open.isEmpty { items(Copy.Computer.open, parts.open) }
            if !parts.done.isEmpty { items(Copy.Computer.done, parts.done) }
        }
    }

    private func items(_ title: String, _ list: [ComputerWorkList.Item]) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).type(.label).foregroundStyle(HG.dim)
            ForEach(Array(list.enumerated()), id: \.offset) { _, item in
                Text(verbatim: item.text).type(.small).foregroundStyle(HG.ink)
                if let why = item.note { note(why) }
            }
        }
    }

    private func note(_ text: String) -> some View {
        Text(verbatim: text).type(.label).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
    }
}

/// The switch itself. An older helper shows nothing; a Mac that can't do it says why.
private struct ComputerSwitchRows: View {
    @ObservedObject var socket: SessionSocket

    var body: some View {
        let value = ComputerSwitch(about: socket.computer.about, state: socket.computer.state)
        switch value {
        case .hidden:
            EmptyView()
        case let .unavailable(why):
            Text(verbatim: why).type(.small).foregroundStyle(HG.muted)
        default:
            // Turning it on asks first, on the screen for serious steps.
            Toggle(isOn: Binding(get: { value.isOn }, set: { on in
                Task { await socket.setComputer(isOn: on) }
            })) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(Copy.Computer.switchName).type(.body).foregroundStyle(HG.ink)
                    Text(value.isOn ? Copy.Computer.switchOn : Copy.Computer.switchOff)
                        .type(.label).foregroundStyle(HG.muted)
                }
            }
            .tint(HG.accent)
        }
    }
}
