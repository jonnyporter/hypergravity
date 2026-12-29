import Foundation
import Observation

/// One file that is open. It keeps what was typed until it is on the disk, brings in what others
/// write, and asks only when both have changed the same lines.
///
/// Everything about the file happens one after the other. And every text that comes from outside
/// is compared with the last one both sides had. So an answer that comes late, twice or in
/// another order than expected can do no harm.
@MainActor @Observable
final class FileWork: Identifiable {
    enum Phase: Equatable {
        case opening
        case open
        /// It could not be opened, and why.
        case failed(String)
    }

    enum Saving: Equatable {
        case saved
        case underWay
        /// It is only here. The words say what stands in the way.
        case stopped(String)
    }

    /// Something only the person can decide. Nothing is saved until then.
    enum Question: Equatable {
        case clash(FileClash)
        /// The folder is on another branch than when the file was opened.
        case otherBranch(String)
        case replaced(OpenedFile.Kind)
        case gone
    }

    private(set) var key: FileKey
    private(set) var phase = Phase.opening
    private(set) var saving = Saving.saved
    private(set) var question: Question?
    private(set) var dropped: [DroppedLines] = []
    /// Dropped lines that can't come back, because the folder is on this branch now.
    private(set) var elsewhere: [DroppedLines.ID: String] = [:]
    /// What the helper said about the file. Its text is not kept here.
    private(set) var file: OpenedFile?
    private(set) var text: FileText?
    /// Shown as plain letters although it is a file with keys.
    let isAsText: Bool

    /// Where one was when the page was closed.
    @ObservationIgnored var place: ReadingPlace?
    /// A line to go to as soon as there is a page.
    var target: FileTarget?
    /// The page asks for the number of a line.
    var asksForLine = false

    nonisolated var id: ObjectIdentifier { ObjectIdentifier(self) }

    @ObservationIgnored private let service: any FilesService
    @ObservationIgnored private let drafts: FileDrafts?
    @ObservationIgnored private let look: () -> CodeLook
    /// Told after a new version is known, so that the helper hears what is on the screen.
    @ObservationIgnored var onSave: () -> Void = {}
    @ObservationIgnored var onVersion: () -> Void = {}
    /// Told after lines were put back or let go.
    @ObservationIgnored var onDropped: () -> Void = {}

    /// The last text that both this page and the disk had, and its version.
    @ObservationIgnored private var base = ""
    @ObservationIgnored private(set) var version = ""
    /// The base is a text that the helper has never had as a file, so it has to be sent along.
    @ObservationIgnored private var baseIsOurs = false
    /// Texts that were sent and never answered. They may be on the disk all the same, and then
    /// they are nobody else's.
    @ObservationIgnored private var unanswered: [(text: String, edits: Int)] = []
    /// Counts what the person did.
    @ObservationIgnored private var edits = 0
    @ObservationIgnored private var savedEdits = 0
    @ObservationIgnored private var queue: Task<Void, Never>?
    @ObservationIgnored private var timer: Task<Void, Never>?
    @ObservationIgnored private var isSaveQueued = false
    @ObservationIgnored private var failures = 0
    @ObservationIgnored private var refreshFailures = 0
    /// Something was written while a question was open.
    @ObservationIgnored private var isBehind = false
    @ObservationIgnored private var lastKept = ContinuousClock.now

    /// How long somebody has to stop typing before it is saved.
    nonisolated static let pause = Duration.milliseconds(1500)
    @ObservationIgnored private let pause: Duration

    init(_ key: FileKey, asText: Bool = false, service: any FilesService, drafts: FileDrafts? = nil, pause: Duration = FileWork.pause, look: @escaping () -> CodeLook) {
        self.key = key
        isAsText = asText
        (self.service, self.drafts, self.pause, self.look) = (service, drafts, pause, look)
    }

    var hasUnsaved: Bool { edits != savedEdits }
    var canType: Bool { phase == .open && file?.canWrite == true && question == nil }
    /// A file of no project is written only when somebody says so.
    private var savesByItself: Bool { file?.whyNot != .alone }

    // MARK: - One after the other

    private func then(_ work: @escaping @MainActor () async -> Void) {
        let before = queue
        queue = Task {
            await before?.value
            await work()
        }
    }

    /// Everything that is under way or waits for its turn is done.
    func settled() async {
        while let now = queue {
            await now.value
            if now == queue { return }
        }
    }

    // MARK: - Opening

    /// Also when it is open already: then what has changed since is brought in.
    func open() {
        then { [weak self] in await self?.openNow() }
    }

    private func openNow() async {
        do {
            let opened = try await service.open(key, asText: isAsText)
            guard let new = opened.text else {
                showReplacement(opened)
                return
            }
            if case .replaced = question { question = nil }
            refreshFailures = 0
            if text == nil {
                start(opened, new)
            } else {
                (file, phase) = (Self.withoutText(opened), .open)
                if question == .gone { question = nil }
                await bring(new, opened.version, opened.marks)
            }
        } catch {
            if text == nil {
                if (error as? APIError)?.statusCode == 404, let path = await whatFits() {
                    key = FileKey(place: key.place, path: path)
                    return await openNow()
                }
                let isOlderMac = (error as? APIError)?.isMissingRoute == true
                phase = .failed(isOlderMac ? Copy.Docs.updateMacForFiles : error.localizedDescription)
            } else if (error as? APIError)?.statusCode == 404 {
                question = .gone
                keep()
            } else {
                // What is shown may be an old one, so ask again.
                refreshFailures += 1
                let wait = pause(after: refreshFailures)
                Task { [weak self] in
                    try? await Task.sleep(for: wait)
                    self?.open()
                }
            }
        }
    }

    private func showReplacement(_ opened: OpenedFile) {
        if hasUnsaved {
            question = .replaced(opened.kind)
            keep()
            return
        }
        (file, phase, text, version, question) = (opened, .open, nil, opened.version, nil)
        onVersion()
    }

    /// An answer or a test names a file by a part of its path, or from the top of the disk. Where
    /// only one file fits it is that one.
    private func whatFits() async -> String? {
        let path = key.path, name = (path as NSString).lastPathComponent
        guard let found = try? await service.names(name, in: key.place, limit: 50).items.map(\.path) else { return nil }
        let ends = found.filter { $0 != path && $0.hasSuffix("/" + path) }
        return ends.count == 1 ? ends[0] : found.filter { path.hasSuffix("/" + $0) }.max { $0.count < $1.count }
    }

    /// Soon at first, later every half minute.
    private func pause(after failures: Int) -> Duration { pause * min(1 << min(failures, 5), 20) }

    private static func withoutText(_ file: OpenedFile) -> OpenedFile {
        var file = file
        file.text = nil
        return file
    }

    private func start(_ opened: OpenedFile, _ new: String) {
        let text = FileText(new, language: .of(path: key.path), look: look())
        text.setMarks(opened.marks)
        text.onEdit = { [weak self] in self?.typed() }
        text.onGoToLine = { [weak self] in self?.asksForLine = true }
        (base, version) = (new, opened.version)
        (file, self.text, phase) = (Self.withoutText(opened), text, .open)
        onVersion()
        // Something was typed here before and never reached the disk.
        guard let draft = drafts?.draft(for: key), draft.text != new else { return }
        let merge = Merge(base: Lines.split(draft.base), mine: Lines.split(draft.text), theirs: Lines.split(new))
        if merge.isClean {
            let mine = Lines.applying(merge.changes(), to: merge.mine)
            text.replaceAll(with: mine)
        } else {
            text.replaceAll(with: merge.mine)
            (base, version, baseIsOurs) = (draft.base, draft.version, true)
        }
        if text.string != base { typed() }
    }

    // MARK: - Saving

    private func typed() {
        edits += 1
        if saving == .saved { saving = .underWay }
        // Somebody who types on and on is not interrupted, but a crash must not take much.
        if ContinuousClock.now - lastKept > .seconds(10) { keep() }
        guard savesByItself, question == nil else { return }
        wait(pause)
    }

    private func wait(_ duration: Duration) {
        timer?.cancel()
        timer = Task { [weak self] in
            try? await Task.sleep(for: duration)
            guard !Task.isCancelled else { return }
            self?.save()
        }
    }

    /// At once: with ⌘S, and when somebody leaves the field, the page or the app.
    func save(isAsked: Bool = false) {
        timer?.cancel()
        guard hasUnsaved, question == nil, savesByItself || isAsked, !isSaveQueued else { return }
        isSaveQueued = true
        then { [weak self] in
            guard let self else { return }
            isSaveQueued = false
            await saveNow()
        }
    }

    private func markSaved() {
        savedEdits = edits
        saving = .saved
        drafts?.forget(key)
    }

    private func saveNow() async {
        await text?.written()
        guard let text, hasUnsaved, question == nil else { return }
        let sent = text.string, at = edits
        guard sent != base else { return markSaved() }
        do {
            var answer = try await service.save(key, sent, basedOn: version, base: baseIsOurs ? base : nil)
            if answer == .baseNeeded { answer = try await service.save(key, sent, basedOn: version, base: base) }
            failures = 0
            await take(answer, sent, at)
        } catch {
            // The helper says so when it has written nothing. Only silence can mean both.
            if (error as? APIError)?.statusCode == nil { unanswered = unanswered.suffix(3) + [(sent, at)] }
            stop(error)
        }
    }

    private func take(_ answer: SaveAnswer, _ sent: String, _ at: Int) async {
        switch answer {
        case .saved(let version, let marks):
            onSave()
            (base, self.version, savedEdits, baseIsOurs) = (sent, version, at, false)
            finish(marks)
        case .merged(let changes, let version, let marks, _):
            onSave()
            let disk = Lines.join(Lines.applying(changes, to: Lines.split(sent)))
            // From here on both have had what was sent. The version stays the old one until their
            // changes are in the text too, or saving would throw them out.
            (base, savedEdits, baseIsOurs) = (sent, at, true)
            await bring(disk, version, marks)
        case .clash(let theirs, let version, let who):
            await text?.written()
            ask(theirs, version, who)
        case .otherBranch(let branch):
            question = .otherBranch(branch)
            keep()
        case .baseNeeded:
            stop(APIError.decodingError("base_needed"))
        }
    }

    /// The disk has a text that this page has sent, only the answer never came.
    private func isOwn(_ disk: String, _ version: String) -> Bool {
        guard let own = unanswered.last(where: { Lines.areSame($0.text, disk) }) else { return false }
        (base, self.version, baseIsOurs, savedEdits) = (disk, version, false, max(savedEdits, own.edits))
        return true
    }

    /// A version is on the disk and in the text.
    private func finish(_ marks: [LineMark]) {
        unanswered = []
        onVersion()
        if hasUnsaved {
            // More was typed since. The marks are for lines that have moved, the next ones fit.
            if case .stopped = saving, failures > 0 {} else { saving = .underWay }
            if savesByItself { wait(pause) }
        } else {
            saving = .saved
            text?.setMarks(marks)
            drafts?.forget(key)
        }
    }

    private func stop(_ error: Error) {
        keep()
        guard (error as? APIError)?.statusCode != 404 else { return question = .gone }
        saving = .stopped(error.localizedDescription)
        guard savesByItself else { return }
        failures += 1
        wait(pause(after: failures))
    }

    /// Keeps on this device what is not on the disk yet. Never a file with keys.
    func keep() {
        lastKept = .now
        guard let drafts, let text, hasUnsaved, file?.kind == .text else { return }
        drafts.keep(FileDrafts.Draft(key: key, text: text.string, base: base, version: version))
    }

    /// The connection is back, or the person wants to try again.
    func retry() {
        failures = 0
        if case .failed = phase { phase = .opening; open() } else { save(isAsked: true) }
    }

    // MARK: - What others write

    /// The text on the disk is another one. What was typed stays, theirs comes in around it.
    private func bring(_ disk: String, _ version: String, _ marks: [LineMark], asksNow: Bool = false) async {
        await text?.written()
        guard let text else { return }
        guard version != self.version || disk != base, !isOwn(disk, version) else { return finish(marks) }
        let mine = text.string
        let merge = Merge(base: Lines.split(base), mine: Lines.split(mine), theirs: Lines.split(disk))
        guard merge.isClean else {
            // The person is typing in the very lines. When it is saved, the helper says so too,
            // and then there is time to ask.
            return asksNow ? ask(disk, version, nil) : save()
        }
        text.take(TextChanges(merge.changes(), in: text.letters, text.lines))
        (base, self.version, baseIsOurs) = (disk, version, false)
        if !hasUnsaved || text.string == disk { savedEdits = edits }
        finish(marks)
    }

    func hear(_ news: FileNews) {
        then { [weak self] in await self?.hearNow(news) }
    }

    private func hearNow(_ news: FileNews) async {
        switch news {
        case .changed(let from, let version, let changes, let marks, _):
            if version == self.version, question != .gone { return }
            if question != nil, question != .gone { return isBehind = true }
            if text != nil, question == nil, let changes, from == self.version, !baseIsOurs {
                await bring(Lines.join(Lines.applying(changes, to: Lines.split(base))), version, marks)
            } else {
                await openNow()
            }
        case .gone(let path):
            if let path { key.path = path; onVersion() } else { question = .gone; keep() }
        case .branch(let branch):
            if hasUnsaved { question = .otherBranch(branch); keep() } else { await openNow() }
        case .dropped(let lines):
            if lines.lines.isEmpty { dropped.removeAll { $0.id == lines.id } } else if !dropped.contains(where: { $0.id == lines.id }) { dropped.append(lines) }
        }
    }

    // MARK: - Asking

    private func ask(_ theirs: String, _ version: String, _ who: String?) {
        guard let text else { return }
        guard !isOwn(theirs, version) else { return finish([]) }
        let merge = Merge(base: Lines.split(base), mine: Lines.split(text.string), theirs: Lines.split(theirs))
        guard !merge.isClean else {
            // What was typed since has settled it.
            text.take(TextChanges(merge.changes(), in: text.letters, text.lines))
            (base, self.version, baseIsOurs) = (theirs, version, false)
            return finish([])
        }
        question = .clash(FileClash(merge: merge, theirs: theirs, version: version, who: who))
        keep()
    }

    /// The person has chosen for each place. It can be taken back like something typed.
    func decide(_ choices: [Int: FileClash.Choice]) {
        guard case .clash(let clash) = question, let text else { return }
        text.take(TextChanges(clash.merge.changes(), in: text.letters, text.lines))
        text.replaceAll(with: clash.lines(choices))
        (base, version, baseIsOurs, question) = (clash.theirs, clash.version, false, nil)
        if let lines = clash.dropped, choices.values.allSatisfy({ $0 == .theirs }) { letGo(lines) }
        edits += 1
        // Branch news can be waiting ahead of the next save.
        if text.string == base {
            markSaved()
            onVersion()
        } else {
            saving = .underWay
            save(isAsked: true)
        }
        catchUp()
    }

    private func catchUp() {
        guard isBehind else { return }
        isBehind = false
        open()
    }

    /// The branch is another one: write what is here into it, or see what it has.
    func answerBranch(keepsMine: Bool) {
        guard case .otherBranch = question else { return }
        if keepsMine {
            question = nil
            isBehind = false
            then { [weak self] in await self?.saveOnOtherBranch() }
        } else {
            discardEdits()
        }
    }

    /// Only what was typed goes into the file of this branch, not everything else that the other
    /// branch had.
    private func saveOnOtherBranch() async {
        do {
            let opened = try await service.open(key, asText: isAsText)
            guard let theirs = opened.text else { return showReplacement(opened) }
            file = Self.withoutText(opened)
            await bring(theirs, opened.version, opened.marks, asksNow: true)
            if question == nil { await saveNow() }
        } catch {
            stop(error)
        }
    }

    func discardEdits() {
        switch question {
        case .otherBranch, .replaced: break
        default: return
        }
        let pending = question
        then { [weak self] in
            guard let self, question == pending else { return }
            do {
                let opened = try await service.open(key, asText: isAsText)
                question = nil
                isBehind = false
                markSaved()
                guard let theirs = opened.text else { return showReplacement(opened) }
                file = Self.withoutText(opened)
                text?.replaceAll(with: Lines.split(theirs))
                (base, version, savedEdits) = (theirs, opened.version, edits)
                finish(opened.marks)
            } catch {
                saving = .stopped(error.localizedDescription)
                keep()
            }
        }
    }

    /// The file was deleted. What is shown here becomes a new one of the same name.
    func makeAgain() {
        guard question == .gone, let text else { return }
        then { [weak self] in
            guard let self else { return }
            do {
                let now = text.string
                try await service.make(key, text: now, isFolder: false)
                question = nil
                savedEdits = edits
                await openNow()
            } catch {
                stop(error)
            }
        }
    }

    // MARK: Lines that somebody dropped

    /// They are in the file again, or both versions are shown when something else stands there now.
    func putBack(_ lines: DroppedLines) {
        then { [weak self] in
            guard let self else { return }
            // First what was typed since, so that the disk has the same text as the page.
            await saveNow()
            guard !hasUnsaved, question == nil, let text else { return }
            do {
                switch try await service.putBack(lines, key) {
                case .back:
                    dropped.removeAll { $0.id == lines.id }
                    onDropped()
                    await openNow()
                case .clash(let mine, let base, let theirs, let version, let who):
                    text.replaceAll(with: Lines.split(mine))
                    edits += 1
                    let merge = Merge(base: Lines.split(base), mine: Lines.split(mine), theirs: Lines.split(theirs))
                    question = .clash(FileClash(merge: merge, theirs: theirs, version: version, who: who, dropped: lines))
                case .otherBranch(let branch):
                    elsewhere[lines.id] = branch
                }
            } catch {
                stop(error)
            }
        }
    }

    func letGo(_ lines: DroppedLines) {
        dropped.removeAll { $0.id == lines.id }
        let (service, key) = (service, key)
        Task { [weak self] in
            try? await service.letGo(lines, key)
            self?.onDropped()
        }
    }
}

/// Where one is in a text: the cursor and the first line one sees.
struct ReadingPlace: Equatable, Sendable {
    var selection: NSRange
    var top: PagePlace
}

/// Somebody opens a file and wants to type in it, perhaps at a certain place. Lines and columns
/// count from 1. Without a line it goes on where one was the last time.
struct FileTarget: Equatable, Sendable {
    var line: Int?
    /// Looked for where nobody knows the line.
    var word: String?
    var column = 1
    var length = 0
    /// Going to the same place twice is two things.
    var id = UUID()
}

/// Both changed the same lines of a file.
struct FileClash: Equatable, Sendable {
    enum Choice: Equatable, Sendable { case mine, theirs, both }

    let merge: Merge
    let theirs: String
    let version: String
    let who: String?
    /// The dropped lines that were to be put back, when it is about them.
    var dropped: DroppedLines?

    static func == (a: FileClash, b: FileClash) -> Bool { a.version == b.version && a.merge.places == b.merge.places }

    /// My text with what they changed elsewhere, and in each place what was chosen.
    func lines(_ choices: [Int: Choice]) -> [String] {
        var result = merge.mine
        for change in merge.changes({ choices[$0.id] ?? .mine == .mine ? .mine : .theirs }).reversed() {
            let start = change.line - 1
            let place = merge.places.first { $0.mine == start..<start + change.count && $0.theirs.count == change.lines.count }
            let mine = place.map { choices[$0.id] == .both ? Array(merge.mine[$0.mine]) : [] } ?? []
            result.replaceSubrange(start..<start + change.count, with: mine + change.lines)
        }
        return result
    }
}

// MARK: - What is not on the disk yet

/// Keeps text on this device that could not be saved, so that not even a crash takes it away.
final class FileDrafts: @unchecked Sendable {
    struct Draft: Codable, Sendable {
        var key: FileKey
        var text: String
        /// The text that both had last, to bring the two together later.
        var base: String
        var version: String
    }

    private let folder: URL
    private let queue = DispatchQueue(label: "net.oovra.hypergravity.drafts", qos: .utility)

    init(folder: URL) { self.folder = folder }

    /// The name of a file says nothing about what is in it.
    private func url(_ key: FileKey) -> URL {
        let bytes = (try? JSONEncoder.sorted.encode(key)) ?? Data()
        let sum = bytes.reduce(into: UInt64(0xcbf2_9ce4_8422_2325)) { $0 = ($0 ^ UInt64($1)) &* 0x0000_0100_0000_01b3 }
        return folder.appending(path: String(sum, radix: 16) + ".draft")
    }

    func keep(_ draft: Draft) {
        queue.async { [self] in
            try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            guard let data = try? JSONEncoder().encode(draft) else { return }
            #if os(iOS)
            try? data.write(to: url(draft.key), options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
            #else
            try? data.write(to: url(draft.key), options: .atomic)
            #endif
        }
    }

    func draft(for key: FileKey) -> Draft? {
        queue.sync { (try? Data(contentsOf: url(key))).flatMap { try? JSONDecoder().decode(Draft.self, from: $0) } }
    }

    func forget(_ key: FileKey) { queue.async { [self] in try? FileManager.default.removeItem(at: url(key)) } }

    func all() -> [FileKey] {
        queue.sync {
            let files = (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
            return files.compactMap { try? JSONDecoder().decode(Draft.self, from: Data(contentsOf: $0)).key }
        }
    }
}

private extension JSONEncoder {
    static var sorted: JSONEncoder {
        let encoder = JSONEncoder()
        encoder.outputFormatting = .sortedKeys
        return encoder
    }
}

// MARK: - All that are open

/// The files that are open on this device, for one Mac. A page that is closed leaves its file
/// here for a while, with what can be taken back.
@MainActor @Observable
final class OpenFiles {
    struct Save: Equatable {
        let place: FilePlace
        let id = UUID()
    }
    private(set) var lastSave: Save?

    @ObservationIgnored let service: any FilesService
    @ObservationIgnored private let drafts: FileDrafts?
    @ObservationIgnored private let look: (FileKey) -> CodeLook
    @ObservationIgnored private var works: [FileWork] = []
    @ObservationIgnored private var shown: [FileWork.ID: Int] = [:]
    @ObservationIgnored private var listening: Task<Void, Never>?
    @ObservationIgnored private var telling: Task<Void, Never>?

    /// Closed ones that are kept. The oldest goes first, but never one with something unsaved.
    private static let mostKept = 20

    @ObservationIgnored private let pause: Duration

    @ObservationIgnored private let values: any EnvService

    init(
        _ service: any FilesService, _ values: any EnvService, drafts: FileDrafts? = nil, pause: Duration = FileWork.pause,
        look: @escaping (FileKey) -> CodeLook
    ) {
        (self.service, self.values, self.drafts, self.pause, self.look) = (service, values, drafts, pause, look)
    }

    @ObservationIgnored private var envs: [FilePlace: EnvWork] = [:]

    /// At the end of a run the page says what it did to the lines and values of a person. A new
    /// message means that one has seen it.
    func runChanged(in place: FilePlace, isWorking: Bool) {
        if isWorking { env(place).forgetNews() } else { env(place).lookForNews() }
        if isWorking, env(place).env == nil { env(place).load() }
        if !isWorking { Task { await lookForDropped(in: place) } }
    }

    /// The names with values of a place. What was typed there stays until it is in the file.
    func env(_ place: FilePlace) -> EnvWork {
        if let env = envs[place] { return env }
        let env = EnvWork(place, values)
        envs[place] = env
        return env
    }

    /// A table typed in as text holds no keys, so what was typed is kept as for any file.
    func work(_ key: FileKey, asText: Bool = false, isTable: Bool = false) -> FileWork {
        if let index = works.firstIndex(where: { $0.key == key && $0.isAsText == asText }) {
            let work = works.remove(at: index)
            works.append(work)
            return work
        }
        // Keys are never written to a second place, also not to be safe.
        let work = FileWork(key, asText: asText, service: service, drafts: asText && !isTable ? nil : drafts, pause: pause) { [look] in look(key) }
        work.onSave = { [weak self] in self?.lastSave = Save(place: key.place) }
        work.onVersion = { [weak self] in self?.tellWatched() }
        work.onDropped = { [weak self] in self?.lookForDropped(in: key.place) }
        works.append(work)
        return work
    }

    /// The same file as it was typed in as text, when there is such.
    func typed(_ key: FileKey) -> FileWork? { works.last { $0.key == key && $0.isAsText } }

    /// A page shows it. From now on the helper says when somebody writes into it.
    func show(_ work: FileWork) {
        shown[work.id, default: 0] += 1
        guard shown[work.id] == 1 else { return }
        listen()
        // Coming back to a table from its text: what was typed is written before it is read.
        if !work.isAsText, let typed = typed(work.key), typed.hasUnsaved {
            typed.save()
            Task {
                await typed.settled()
                work.open()
            }
        } else {
            work.open()
        }
        tellWatched()
        lookForDropped(in: work.key.place)
    }

    func hide(_ work: FileWork) {
        work.save()
        shown[work.id, default: 1] -= 1
        guard shown[work.id] == 0 else { return }
        shown[work.id] = nil
        tellWatched()
        let closed = works.filter { shown[$0.id] == nil && !$0.hasUnsaved && $0.question == nil }
        let extra = Set(closed.dropLast(Self.mostKept).map(\.id))
        works.removeAll { extra.contains($0.id) }
    }

    private func tellWatched() {
        let open = works.filter { shown[$0.id] != nil }
        let files = Dictionary(open.map { ($0.key, $0.version) }) { a, _ in a }
        // One after the other, so that the last list is also the last one that arrives.
        telling = Task { [service, before = telling] in
            await before?.value
            await service.watch(files)
        }
    }

    private func listen() {
        guard listening == nil else { return }
        listening = Task { [weak self, service] in
            for await news in await service.news() {
                guard let self else { return }
                switch news {
                case .about(let key, let news):
                    for work in works where work.key == key { work.hear(news) }
                    if case .dropped = news { lookForDropped(in: key.place) }
                case .connected: connected()
                }
            }
        }
    }

    /// Lines that somebody took out after a person had typed them, also in files that are closed.
    private(set) var dropped: [FilePlace: [DroppedLines]] = [:]

    /// When a run has ended, and when a page or a list opens.
    func lookForDropped(in place: FilePlace) {
        Task { [weak self, service] in
            guard let all = try? await service.dropped(in: place), let self else { return }
            if dropped[place] ?? [] != all { dropped[place] = all }
            for lines in all { for work in works where work.key.place == place && work.key.path == lines.path { work.hear(.dropped(lines)) } }
        }
    }

    /// The connection was away: ask again how each open file stands, and try what is not saved.
    func connected() {
        for place in Set(works.filter { shown[$0.id] != nil }.map(\.key.place)).union(dropped.keys) { lookForDropped(in: place) }
        for work in works where shown[work.id] != nil { work.open() }
        for work in works where work.hasUnsaved { work.retry() }
        for env in envs.values { env.retry() }
    }

    // MARK: Lists

    @ObservationIgnored private var trees: [FilePlace: FolderTree] = [:]

    /// The list of a place keeps its open folders while other pages are shown.
    func tree(_ place: FilePlace) -> FolderTree {
        if let tree = trees[place] { return tree }
        let tree = FolderTree(place, service)
        trees[place] = tree
        return tree
    }

    // MARK: What is not saved

    var unsaved: [FileWork] { works.filter(\.hasUnsaved) }

    /// Before the app goes away.
    func saveAll() async {
        for work in unsaved {
            work.save()
            work.keep()
        }
        for work in unsaved { await work.settled() }
    }

    /// Text that an earlier run of the app could not save. It goes in by itself where nobody has
    /// to be asked.
    func finishDrafts() {
        for key in drafts?.all() ?? [] where !works.contains(where: { $0.key == key }) { work(key).open() }
    }

    /// Stops background listeners and drops in-memory state when switching or unpairing computers.
    func close() {
        listening?.cancel()
        listening = nil
        telling?.cancel()
        telling = nil
        shown.removeAll()
        works.removeAll()
        trees.removeAll()
        dropped.removeAll()
        envs.removeAll()
    }
}
