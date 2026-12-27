import SwiftUI
import CryptoKit

/// What became of the work in the main branch: what merging will do, how far it is, and
/// afterwards whether every line arrived.
struct MainView: View {
    @ObservedObject var main: MainWork
    let work: Work
    let sessionID: String
    let onUndo: (Work) -> Void
    /// The project's folder, and whether the work has a copy of its own.
    let path: String
    var isOwnCopy = false
    /// The filled button of the screen stands somewhere else.
    var isQuiet = false
    /// What stands on the screen already.
    var elsewhere: Set<Work.Action> = []
    var running: Work.Action?
    /// Leads to the message box with the start of a message about the missing lines. `nil` where
    /// the box stands beside this page.
    var onAsk: (() -> Void)?
    let onStep: (Work.Step) -> Void

    var body: some View {
        let words = MainWords(work, piece: main.piece, isOwnCopy: isOwnCopy)
        WorkPage {
            VStack(alignment: .leading, spacing: 0) {
                WorkHead(title: words.title, note: words.notes.joined(separator: " "), since: words.since)
                ForEach(work.main?.solutions ?? [], id: \.self) { note in
                    Text(note).type(.small).textSelection(.enabled).padding(.horizontal, Sized.side)
                }
                if !words.steps.isEmpty { steps(words) }
                if !words.facts.isEmpty { facts(words.facts) }
                if work.main?.state == .lost { lost }
                if let commits = main.piece?.commits, !commits.isEmpty { list(commits) }
            }
        } foot: {
            VStack(alignment: .leading, spacing: 12) {
                if let offer = main.incoming?.offer, isOwnCopy {
                    Text(offer).type(.small)
                    Button(Copy.Main.takeIn) {
                        Task { if let updated = await main.takeIn(sessionID) { onUndo(updated) } }
                    }
                    .disabled(main.updating || main.isUndoing || running != nil)
                }
                SingleUndoButton(main: main, work: work, sessionID: sessionID, onUndo: onUndo)
                    .disabled(running != nil)
                buttons.disabled(main.isUndoing)
            }
        }
        .task(id: sessionID) {
            if isOwnCopy && !work.isMultiRepo { await main.checkIncoming(sessionID) }
        }
        .task(id: work.main) { await main.look(work.main, project: path) }
    }

    // MARK: - Parts

    private func steps(_ words: MainWords) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            if words.since == nil, words.steps.allSatisfy({ $0.mark == nil }) {
                heading(Copy.Main.stepsAhead).padding(.bottom, 8)
            }
            ForEach(words.steps) { step in
                WorkLine(mark: step.mark, title: step.title)
            }
            Rule()
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 24)
    }

    private func facts(_ facts: [MainWords.Fact]) -> some View {
        VStack(spacing: 0) {
            ForEach(facts) { fact in
                HStack(alignment: .firstTextBaseline, spacing: 16) {
                    Text(fact.title).foregroundStyle(HG.muted).fixedSize()
                    Text(fact.value)
                        .foregroundStyle(HG.ink)
                        .multilineTextAlignment(.trailing)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .trailing)
                }
                .type(Sized.row)
                .padding(.vertical, 8)
                .frame(minHeight: Sized.lineHeight)
                .overlay(alignment: .top) { Rule() }
                .accessibilityElement(children: .combine)
            }
            Rule()
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 24)
    }

    @ViewBuilder
    private var lost: some View {
        if let lost = main.piece?.lost, !lost.isEmpty {
            VStack(alignment: .leading, spacing: 20) {
                ForEach(lost) { entry in
                    LostLines(lost: entry)
                    if let target = work.main?.branch, !work.isMultiRepo {
                        MissingLineChoice(main: main, entry: entry, folder: path, target: target, session: sessionID)
                            .id(entry.id + (entry.by?.id ?? "") + target)
                    }
                }
            }
            .padding(.top, 24)
        } else if main.piece != nil {
            Text(Copy.Main.linesUnknown)
                .type(Sized.row)
                .foregroundStyle(HG.muted)
                .padding(.horizontal, Sized.side)
                .padding(.top, 24)
        }
    }

    private func list(_ commits: [WorkPiece.Commit]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            heading(Copy.Main.commits).padding(.bottom, 8)
            ForEach(commits) { commit in
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(verbatim: commit.title).type(Sized.row).foregroundStyle(HG.ink)
                        Text(verbatim: [String(commit.id.prefix(7)), commit.at.map { TimestampFormatter.short($0) }].compactMap { $0 }.joined(separator: ", "))
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    if commit.added > 0 || commit.removed > 0 { ChangeCounts(added: commit.added, removed: commit.removed, style: Sized.fact) }
                }
                .padding(.vertical, 8)
                .frame(minHeight: Sized.lineHeight)
                .overlay(alignment: .top) { Rule() }
                .accessibilityElement(children: .combine)
            }
            Rule()
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 28)
    }

    private func heading(_ text: String) -> some View {
        Text(text).type(Sized.note).foregroundStyle(HG.muted).accessibilityAddTraits(.isHeader)
    }

    // MARK: - What can be done

    /// Everything the session offers right now that has to do with the way into main.
    @ViewBuilder
    private var buttons: some View {
        let steps = work.steps(on: .main, besides: elsewhere)
        let main = steps.first { [.land, .stop, .fixClash, .fixChecks].contains($0.action) }
        let others = steps.filter { $0 != main }
        if !steps.isEmpty {
            WorkButtons {
                ForEach(others) { button($0) }
            } main: {
                if let main { button(main).mainButton(isFilled: main.action != .stop && !main.isQuiet && !isQuiet) }
            }
            .disabled(running != nil)
        } else if work.main?.state == .lost, let onAsk {
            WorkButtons {} main: { Button(ChoiceWords.askAgent, action: onAsk).mainButton(isFilled: false) }
        }
    }

    private func button(_ step: Work.Step) -> some View {
        Button(step.title) { onStep(step) }
    }
}

struct SingleUndoButton: View {
    @ObservedObject var main: MainWork
    let work: Work?
    let sessionID: String
    let onUndo: (Work) -> Void

    var body: some View {
        if let problem = main.problem { WorkProblem(text: problem) }
        if let request = work?.singleUndo {
            Button(Copy.Multi.undoMerge) {
                Task {
                    if let updated = await main.undo(request, sessionID: sessionID) {
                        onUndo(updated)
                    }
                }
            }
            .disabled(main.isUndoing)
        }
    }
}

/// Lines of one file that did not arrive, and what took them out.
struct LostLines: View {
    let lost: WorkPiece.Lost

    var body: some View {
        let lines = lost.lines.enumerated().map { index, text in
            DiffLine(id: index, kind: lost.isBack ? .added : .removed, text: text, number: lost.line.map { $0 + index })
        }
        VStack(alignment: .leading, spacing: 0) {
            Text(verbatim: Copy.Main.place(lost.path, line: lost.line))
                .type(.monoSmall)
                .foregroundStyle(HG.muted)
                .lineLimit(1)
                .truncationMode(.head)
                .padding(.horizontal, Sized.side)
                .padding(.bottom, 8)
            DiffLines(places: [DiffPlace(id: 0, lines: lines)])
                .padding(.vertical, 8)
                .background(HG.code)
                .overlay(alignment: .top) { Rule() }
                .overlay(alignment: .bottom) { Rule() }
            VStack(alignment: .leading, spacing: 4) {
                if lost.more > 0 { Text(Copy.Main.more(lost.more)) }
                if let by = lost.by {
                    let time = by.at.map { TimestampFormatter.short($0) }
                    Text(verbatim: lost.isBack ? Copy.Main.broughtBack(by.title, author: by.author, time: time) : Copy.Main.takenOut(by.title, author: by.author, time: time))
                } else if lost.isBack {
                    Text(Copy.Main.isBack(lost.lines.count + lost.more))
                }
            }
            .type(Sized.note)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, Sized.side)
            .padding(.top, 8)
        }
    }
}

extension WorkPiece.Lost {
    func proposedFile(_ text: String) -> String? {
        guard more == 0, !lines.isEmpty, let line, line > 0,
              !text.contains("\r\n"), !lines.contains(where: { $0.contains("\n") }) else { return nil }
        var rows = text.components(separatedBy: "\n")
        let index = line - 1
        guard index < rows.count else { return nil }
        let matches = rows.dropFirst(index).starts(with: lines)
        if isBack {
            guard matches else { return nil }
            rows.removeSubrange(index..<(index + lines.count))
        } else {
            guard !matches else { return nil }
            rows.insert(contentsOf: lines, at: index)
        }
        return rows.joined(separator: "\n")
    }
}

private struct MissingLineChoice: View {
    let main: MainWork
    let entry: WorkPiece.Lost
    let folder: String
    let target: String
    let session: String
    @State private var review = false
    @State private var omit = false
    @State private var opened: OpenedFile?
    @State private var proposed: String?
    @State private var busy = false
    @State private var failed = false
    @State private var saved = false
    @State private var omitted = false

    private var key: String {
        let parts = [folder, session, target, entry.id, entry.by?.id ?? "", String(entry.isBack), String(entry.more)] + entry.lines
        return "omitted." + Data(SHA256.hash(data: Data(parts.joined(separator: "\0").utf8))).base64EncodedString()
    }
    private var file: FileKey { FileKey(place: .project(folder), path: entry.path) }

    var body: some View {
        Flow(spacing: 16) {
            if saved { Text(Copy.Main.savedLines) }
            else {
                Button(Copy.Main.returnLines) { begin(false) }
                if omitted { Text(Copy.Main.omittedHere) }
                else { Button(Copy.Main.omitLines) { begin(true) } }
            }
        }
        .buttonStyle(.quiet())
        .padding(.horizontal, Sized.side)
        .onAppear { omitted = UserDefaults.standard.bool(forKey: key) }
        .sheet(isPresented: $review) {
            VStack(alignment: .leading, spacing: 12) {
                Text(verbatim: target + " / " + entry.path).font(.headline)
                Text(omit ? Copy.Main.reviewOmission : Copy.Main.reviewReturn)
                ScrollView {
                    LostLines(lost: entry)
                    if let proposed {
                        Text(verbatim: proposed).font(.body.monospaced()).textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                if failed { Text(Copy.Main.reviewUnavailable).foregroundStyle(HG.bad) }
                if busy { ProgressView() }
                Flow(spacing: 16) {
                    Button(Copy.Checks.cancel) { review = false }
                    Button(omit ? Copy.Main.omitLines : Copy.Agents.save) {
                        if omit {
                            UserDefaults.standard.set(true, forKey: key)
                            omitted = true
                            review = false
                        } else { Task { await save() } }
                    }.disabled(!omit && (proposed == nil || failed))
                }
                .buttonStyle(.quiet())
                .disabled(busy)
            }
            .padding()
            .frame(minWidth: 280, idealWidth: 520, minHeight: 320, idealHeight: 520)
            .interactiveDismissDisabled(busy)
            .task {
                guard !omit else { return }
                busy = true
                defer { busy = false }
                guard let result = try? await main.files.open(file, asText: false),
                      result.branch == target, result.kind == .text, result.canWrite,
                      let text = result.text, let change = entry.proposedFile(text) else {
                    failed = true
                    return
                }
                opened = result
                proposed = change
            }
        }
    }

    private func begin(_ leavingOut: Bool) {
        omit = leavingOut
        failed = false
        opened = nil
        proposed = nil
        review = true
    }

    private func save() async {
        guard !busy, let opened, let proposed else { return }
        busy = true
        defer { busy = false }
        guard let answer = try? await main.files.save(file, proposed, basedOn: opened.version, base: nil),
              case .saved = answer else { failed = true; return }
        UserDefaults.standard.removeObject(forKey: key)
        saved = true
        review = false
    }
}
