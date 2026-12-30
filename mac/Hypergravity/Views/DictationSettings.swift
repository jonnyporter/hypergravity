import AVFoundation
import SwiftUI

struct ModelTransfer: Sendable {
    let model: DictationModel
    let update: @Sendable (Double) -> Void

    init(_ model: DictationModel, update: @escaping @Sendable (Double) -> Void) {
        self.model = model
        self.update = update
    }

    static func allowed(_ url: URL?) -> Bool {
        guard let url, url.scheme == "https", let host = url.host?.lowercased(),
              url.user == nil, url.password == nil, url.port == nil || url.port == 443 else { return false }
        return ["huggingface.co", "hf.co"].contains { host == $0 || host.hasSuffix("." + $0) }
    }

    /// Use a download task with its own delegate. The async convenience call
    /// completes the file but does not reliably report bytes on macOS.
    private final class Receiver: NSObject, URLSessionDownloadDelegate, Sendable {
        let transfer: ModelTransfer
        let temp: URL
        let events: AsyncThrowingStream<Bool, Error>.Continuation

        init(transfer: ModelTransfer, temp: URL, events: AsyncThrowingStream<Bool, Error>.Continuation) {
            self.transfer = transfer
            self.temp = temp
            self.events = events
        }

        func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                        newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
            completionHandler(ModelTransfer.allowed(request.url) ? request : nil)
        }

        func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64,
                        totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
            let size = transfer.model.bytes
            guard totalBytesWritten <= size else { downloadTask.cancel(); return }
            let step = size / 200
            if totalBytesWritten == size || totalBytesWritten / step > (totalBytesWritten - bytesWritten) / step {
                transfer.update(Double(totalBytesWritten) / Double(size))
            }
        }

        func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
            guard let response = downloadTask.response as? HTTPURLResponse, response.statusCode == 200,
                  ModelTransfer.allowed(response.url) else {
                events.finish(throwing: DictationModel.Failure.unavailable)
                return
            }
            do {
                try FileManager.default.moveItem(at: location, to: temp)
                if case .terminated = events.yield(true) { try? FileManager.default.removeItem(at: temp) }
            } catch {
                events.finish(throwing: error)
            }
        }

        func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
            events.finish(throwing: error)
        }
    }

    func fetch(into folder: URL = DictationModel.folder) async throws {
        try Task.checkCancellation()
        let fm = FileManager.default
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let temp = folder.appendingPathComponent(".\(UUID().uuidString).part")
        let (stream, events) = AsyncThrowingStream.makeStream(of: Bool.self)
        let receiver = Receiver(transfer: self, temp: temp, events: events)
        let session = URLSession(configuration: .ephemeral, delegate: receiver, delegateQueue: nil)
        defer {
            session.invalidateAndCancel()
            try? fm.removeItem(at: temp)
        }
        session.downloadTask(with: model.url).resume()
        var received = false
        for try await done in stream { received = done }
        try Task.checkCancellation()
        guard received else { throw DictationModel.Failure.unavailable }
        try model.verify(temp)
        try Task.checkCancellation()
        try fm.moveItem(at: temp, to: folder.appendingPathComponent(model.filename))
    }
}

@Observable @MainActor
final class SpeechLibrary {
    static let shared = SpeechLibrary()
    private(set) var downloaded = Set(DictationModel.allCases.filter(\.downloaded))
    private(set) var fetching: DictationModel?
    private(set) var progress = 0.0
    private var task: Task<Void, Never>?
    var problem: String?

    func download(_ model: DictationModel) {
        guard fetching == nil, !model.downloaded else { return }
        fetching = model
        progress = 0
        problem = nil
        task = Task {
            defer {
                downloaded = Set(DictationModel.allCases.filter(\.downloaded))
                fetching = nil
                task = nil
            }
            do {
                let transfer = ModelTransfer(model) { [self] value in
                    Task { @MainActor in
                        guard self.fetching == model, value - self.progress > 0.005 || value == 1 else { return }
                        self.progress = value
                    }
                }
                try await transfer.fetch()
            } catch {
                if !Task.isCancelled { problem = tr("Dictation.failed", "Couldn’t download and verify this model. Check your connection and disk space, then try again.") }
            }
        }
    }

    func cancel() { task?.cancel() }

    func remove(_ model: DictationModel) {
        do {
            if model.downloaded { try FileManager.default.removeItem(at: model.file) }
            downloaded.remove(model)
            problem = nil
        } catch {
            problem = tr("Dictation.removeFailed", "Couldn’t remove this model. Check the folder permissions.")
        }
    }
}

/// Uses the real Slingshot pause and cleanup path. No session, screen, agent or
/// permission decision is attached to this ear.
@MainActor @Observable final class DictationTrial {
    let ear: SlingshotEar
    private(set) var raw = ""
    private(set) var words = ""
    private(set) var delay = 0
    private var timer: Task<Void, Never>?

    init(input: SlingshotInput? = nil) {
        ear = SlingshotEar(input: input ?? SpeechInput())
        ear.sent = { [weak self] in self?.complete($0) }
        ear.stopped = { [weak self] _ in self?.complete(self?.raw ?? "") }
        ear.recognized = { [weak self] in self?.raw = $0 }
    }

    func start(reading: Bool) {
        raw = ""
        words = ""
        delay = 0
        ear.dictionaryProvider = { DictationDictionary(terms: ["Hypergravity", "Slingshot"]) }
        ear.voiceProcessingProvider = { reading }
        ear.start()
        timer?.cancel()
        timer = Task { [weak self] in
            try? await Task.sleep(for: .seconds(35))
            if !Task.isCancelled { self?.stop() }
        }
    }

    private func complete(_ text: String) {
        delay = Int(max(0, Date().timeIntervalSince1970 - ear.speechEnd) * 1000)
        words = text
        stop()
    }

    func stop() {
        timer?.cancel()
        timer = nil
        ear.stop()
    }
}

struct DictationSettings: View {
    @Environment(AppModel.self) private var app
    @AppStorage(DictationModel.choiceKey) private var choice = ""
    @AppStorage(DictationModel.languageKey) private var language = ""
    @AppStorage(DictationModel.processingKey) private var processing = ""
    @AppStorage(DictationModel.vocabularyKey) private var names = ""
    @State private var library = SpeechLibrary.shared
    @State private var trial = DictationTrial()
    @State private var confirmRemoval: DictationModel?
    @State private var expanded = false

    private var selected: DictationModel? { DictationModel(rawValue: choice) }
    private var locale: Locale { language.isEmpty ? AppLanguage.locale : Locale(identifier: language) }
    private var usable: Bool {
        guard let selected else { return true }
        return library.downloaded.contains(selected) && selected.accepts(locale) && installed
    }
    private var installed: Bool {
        DictationModel.executable.map { FileManager.default.isExecutableFile(atPath: $0.path) } == true
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            MacLabel(tr("Dictation.title", "Dictation"))
            VStack(alignment: .leading, spacing: 10) {
                picker(tr("Dictation.engine", "Speech recognition"), selection: $choice) {
                    Text(tr("Dictation.apple", "Apple on this Mac")).tag("")
                    ForEach(DictationModel.allCases.filter { library.downloaded.contains($0) || $0 == selected }) { model in
                        Text(model.name).tag(model.rawValue)
                    }
                }
                picker(tr("Dictation.language", "Spoken language"), selection: $language) {
                    Text(tr("Dictation.follow", "Use app language")).tag("")
                    ForEach(DictationModel.languages, id: \.self) { id in
                        Text(AppLanguage.locale.localizedString(forIdentifier: id) ?? id).tag(id)
                    }
                }
                picker(tr("Dictation.processing", "Echo cancellation in Slingshot"), selection: $processing) {
                    Text(tr("Dictation.auto", "When reading aloud")).tag("")
                    Text(tr("Dictation.on", "Always")).tag("on")
                    Text(tr("Dictation.off", "Off")).tag("off")
                }
                TextField(tr("Dictation.names", "Names separated by commas, like Halox, Claude Duet"), text: $names)
                    .textFieldStyle(.roundedBorder)
                    .accessibilityLabel(tr("Dictation.namesLabel", "Names to recognize"))
                    .onChange(of: names) { _, value in if value.count > 2048 { names = String(value.prefix(2048)) } }
                note(tr("Dictation.local", "Slingshot and message dictation use this Mac. Add up to 32 names to help recognition. Changes apply next time the microphone starts."))
                if !usable {
                    note(tr("Dictation.incompatible", "Choose a downloaded model for this language or switch to Apple."), problem: true)
                } else if selected != nil {
                    note(tr("Dictation.manual", "Whisper transcribes after a pause. Confirm permissions by hand. Control-Escape closes Slingshot immediately."))
                }
                DisclosureGroup(isExpanded: $expanded) {
                    if installed {
                        ForEach(DictationModel.allCases) { row($0) }
                        note(tr("Dictation.download", "Downloads come from Hugging Face. Hypergravity checks each file before using it."))
                    } else {
                        note(tr("Dictation.noEngine", "Install the Mac build with the speech engine to use Whisper."))
                    }
                    if let problem = library.problem { note(problem, problem: true) }
                } label: {
                    Text(tr("Dictation.manage", "Download and manage Whisper models")).type(.macRow).foregroundStyle(HG.ink)
                }
            }
            .disabled(trial.ear.isOn)
            Rule()
            test
        }
        .padding(.bottom, 24)
        .onDisappear { endTrial() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didResignActiveNotification)) { _ in
            if trial.ear.isOn { endTrial() }
        }
        .onChange(of: trial.ear.isOn) { _, active in app.isTestingDictation = active }
        .onChange(of: app.slingshotIsOn) { _, active in if active { endTrial() } }
        .alert(tr("Dictation.removeQuestion", "Remove this model from the Mac?"), isPresented: Binding(
            get: { confirmRemoval != nil }, set: { if !$0 { confirmRemoval = nil } }
        ), presenting: confirmRemoval) { model in
            Button(tr("Dictation.remove", "Remove"), role: .destructive) {
                library.remove(model)
                if !library.downloaded.contains(model), selected == model { choice = "" }
            }
            Button(tr("Dictation.cancel", "Cancel"), role: .cancel) {}
        } message: { model in
            Text(model == selected ? tr("Dictation.fallback", "Apple will handle the next dictation.") : model.name)
        }
    }

    private func picker<Items: View>(_ title: String, selection: Binding<String>, @ViewBuilder content: () -> Items) -> some View {
        HStack {
            Text(title).type(.macRow).foregroundStyle(HG.ink)
            Spacer()
            Picker(title, selection: selection, content: content).labelsHidden().frame(maxWidth: 215, alignment: .trailing)
        }
    }

    private func note(_ value: String, problem: Bool = false) -> some View {
        Text(value).type(.macNote).foregroundStyle(problem ? HG.bad : HG.muted)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func row(_ model: DictationModel) -> some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 3) {
                Text(model.name).type(.macRowStrong).foregroundStyle(HG.ink)
                let size = ByteCountFormatter.string(fromByteCount: model.bytes, countStyle: .file)
                note(model == .turbo ? tr("Dictation.multi", "Multilingual · {1}", size) : tr("Dictation.english", "English · {1}", size))
            }
            Spacer()
            if library.fetching == model {
                ProgressView(value: library.progress).frame(width: 76)
                Button(tr("Dictation.cancel", "Cancel")) { library.cancel() }
            } else if library.downloaded.contains(model) {
                if selected == model { Image(systemName: "checkmark").foregroundStyle(HG.accentText) }
                else {
                    Button(tr("Dictation.use", "Use")) { choice = model.rawValue }.disabled(!model.accepts(locale))
                }
                Button(tr("Dictation.remove", "Remove")) { confirmRemoval = model }
                    .disabled(app.slingshotIsOn)
            } else {
                Button(tr("Dictation.get", "Download")) { library.download(model) }
                    .disabled(library.fetching != nil)
            }
        }
        .padding(.vertical, 5)
    }

    private var test: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Button(trial.ear.isOn ? ScreenWords.stop : tr("Dictation.test", "Test dictation")) {
                    if trial.ear.isOn { endTrial() }
                    else if !app.slingshotIsOn {
                        app.isTestingDictation = true
                        trial.start(reading: app.preferences.readsSlingshot)
                    }
                }
                .buttonStyle(.macPill(isFilled: false))
                .disabled(!trial.ear.isOn && (!usable || app.slingshotIsOn))
                if trial.ear.isOn {
                    note(trial.ear.isListening ? tr("Dictation.listening", "Listening…") : Copy.Speaking.preparingSpeech)
                } else if let microphone = AVCaptureDevice.default(for: .audio) {
                    Button(microphone.localizedName) {
                        if let url = URL(string: "x-apple.systempreferences:com.apple.Sound-Settings.extension?input") { Outside.open(url) }
                    }.buttonStyle(.link).lineLimit(1).help(tr("Dictation.input", "Choose the input in Sound settings"))
                }
            }
            note(app.slingshotIsOn ? tr("Dictation.busy", "Close Slingshot before testing.") :
                tr("Dictation.safe", "Try one request. This test never runs a command, sends a message or saves audio."))
            if let error = trial.ear.error { note(error.message, problem: true) }
            if !trial.ear.partial.isEmpty { note(trial.ear.partial) }
            if !trial.words.isEmpty {
                Text(trial.words).type(.macRowStrong).foregroundStyle(HG.ink).textSelection(.enabled)
                if trial.raw != trial.words { note(tr("Dictation.raw", "Heard “{1}” before cleanup.", trial.raw)) }
                note(Slingshot.opensMainWindow(trial.words) ? tr("Dictation.main", "Target is the Hypergravity app.") :
                     tr("Dictation.noAction", "No action taken."))
                if trial.delay > 0 { note(tr("Dictation.delay", "About {1} ms after speech ended.", String(trial.delay))) }
            }
        }
    }

    private func endTrial() {
        trial.stop()
        app.isTestingDictation = false
    }
}
