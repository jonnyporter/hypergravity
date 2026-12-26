#if os(macOS)
import AppKit
#endif
import SwiftUI

/// The names with values of a place, one file below the other. A narrow page sets each value
/// below its name.
struct EnvSections: View {
    let env: EnvWork
    /// The only file to show, where it was opened by its name.
    var only: String?
    var width: CGFloat = 0
    let onText: (String, Int?) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let place = env.env {
                if place.canMake, only == nil, let example = place.example { MakeEnv(example: example) { env.make() } }
                ForEach(place.own(only: only)) { file in
                    EnvSection(env: env, file: file, missing: place.missing.filter { $0.into == file.path }, hasTitle: only == nil, width: width, onText: onText)
                }
                if only == nil, !place.ofProjects.isEmpty {
                    SectionLabel(Copy.Env.ofProjects).padding(.horizontal, Sized.side).padding(.top, 22).padding(.bottom, 6)
                    ForEach(place.ofProjects) { file in
                        ProjectFile(env: env, file: file, missing: place.missing.filter { $0.into == file.path }, width: width, onText: onText)
                    }
                }
                if !env.kept.isEmpty { KeptValues(env: env) }
                Text(Copy.Env.programs)
                    .type(Sized.note)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, Sized.side)
                    .padding(.vertical, 20)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// What was asked for and is not decided yet, or did not work. It stands above the rows, so that
/// it is in sight wherever one has scrolled to.
struct EnvNotices: View {
    let env: EnvWork

    var body: some View {
        VStack(spacing: 0) {
            if env.env == nil, let problem = env.problem, UpdateNote.isOne(problem) {
                UpdateNote(text: problem) { env.load() }
            } else if env.env == nil, let problem = env.problem {
                FileNotice(text: problem, isBad: true) { Button(Copy.Files.tryAgain) { env.load() } }
            }
            if case .stopped(let why) = env.saving {
                FileNotice(text: why, isBad: true) { Button(Copy.Files.tryAgain) { env.retry() } }
            }
            if let note = env.note { FileNotice(text: note, isBad: true) { Button(Copy.Files.letGo) { env.forgetNote() } } }
            if let new = env.replacement {
                FileNotice(text: Copy.Env.replace(new.names.filter { !new.risky.contains($0) }, risky: new.risky)) {
                    let isNew = new.risky.count == new.names.count
                    Button(isNew ? Copy.Env.addButton : Copy.Env.replaceButton) { env.replace(true) }
                    Button(isNew ? Copy.Env.leaveOut : Copy.Env.keepOld(new.names.count)) { env.replace(false) }
                }
            }
        }
    }
}

private struct MakeEnv: View {
    let example: String
    let onMake: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                Text(Copy.Env.none).type(Sized.strong).foregroundStyle(HG.ink)
                Text(Copy.Env.fromExample(example)).type(Sized.note).foregroundStyle(HG.muted)
            }
            Button(Copy.Env.make, action: onMake).mainButton(isFilled: false)
        }
        .padding(Sized.side)
    }
}

// MARK: - One file

private extension EnvFile {
    /// What to say when its values get into Git, or are there.
    var aboutGit: String? { isInGit ? Copy.Env.inGit : isIgnored ? nil : Copy.Env.goesToGit }
}

/// The file of a project further down, as a closed row. Nobody asked for it by opening the folder above.
private struct ProjectFile: View {
    let env: EnvWork
    let file: EnvFile
    let missing: [MissingName]
    let width: CGFloat
    let onText: (String, Int?) -> Void

    @State private var isOpen = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button { isOpen.toggle() } label: {
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 14) {
                        Text(verbatim: file.path).type(Sized.mono).foregroundStyle(HG.ink).lineLimit(1).truncationMode(.head)
                        Spacer(minLength: 0)
                        if !isOpen, !missing.isEmpty { Text(Copy.Env.missing(missing.count)).type(Sized.note).foregroundStyle(HG.dim).fixedSize() }
                        Chevron(direction: isOpen ? .up : .down, width: 7, lineWidth: 1.4).foregroundStyle(HG.dim)
                    }
                    if !isOpen, let words = file.aboutGit {
                        Text(words).type(Sized.note).foregroundStyle(HG.bad).fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.horizontal, Sized.side)
                .frame(minHeight: Sized.rowHeight + 10)
                .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityValue(isOpen ? Copy.Files.isOpen : Copy.Files.isClosed)
            if isOpen { EnvSection(env: env, file: file, missing: missing, hasTitle: false, width: width, onText: onText) } else { Rule() }
        }
    }
}

private struct EnvSection: View {
    let env: EnvWork
    let file: EnvFile
    let missing: [MissingName]
    let hasTitle: Bool
    let width: CGFloat
    let onText: (String, Int?) -> Void

    /// As wide as the longest name, up to half the page. `nil` below a width where nobody could
    /// read the values beside them.
    private var nameWidth: CGFloat? {
        guard width >= 340 else { return nil }
        let longest = (file.names.map(\.name) + missing.map(\.name)).map(\.count).max() ?? 0
        return min(max(CGFloat(longest) * 7.9 + 4, 110), (width - Sized.side * 2) * 0.5)
    }

    /// Nothing is in it yet, so there is nothing that could be called saved.
    private var isBlank: Bool {
        file.problem == nil && file.names.isEmpty && missing.isEmpty && file.oddLines.isEmpty
            && env.saving == .saved && !env.isEdited && env.before == nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 14) {
                if hasTitle {
                    Text(verbatim: file.path).type(Sized.mono).foregroundStyle(HG.ink).lineLimit(1).truncationMode(.head).accessibilityAddTraits(.isHeader)
                }
                if !isBlank { SavingWord(saving: env.saving, alsoIn: env.alsoIn, isEdited: env.isEdited) }
                if let before = env.before, before.file == file.path {
                    Button(Copy.Files.undo) { env.undo() }.plainButton().accessibilityLabel(Copy.Env.undo(before.name))
                }
                Spacer(minLength: 0)
                if !missing.isEmpty { Text(Copy.Env.missing(missing.count)).type(Sized.note).foregroundStyle(HG.accentText).fixedSize() }
                Button(Copy.Env.asText) { onText(file.path, nil) }.plainButton()
            }
            .padding(.horizontal, Sized.side)
            .frame(minHeight: Sized.rowHeight + 10)
            if let problem = file.problem { warning(problem) }
            if let words = file.aboutGit { warning(words) }
            if isBlank {
                Text(Copy.Env.whatItIs)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, Sized.side)
                    .padding(.bottom, 8)
            }
            VStack(alignment: .leading, spacing: 0) {
                ForEach(file.rows) { EnvRow(env: env, row: $0, nameWidth: nameWidth) }
                // A name that was filled in comes to the end of the file, which is right above. So
                // nothing moves while somebody goes from one to the next.
                ForEach(missing) { MissingRow(env: env, missing: $0, nameWidth: nameWidth) }
                if file.problem == nil { NewNameRow(env: env, file: file.path, nameWidth: nameWidth) }
            }
            .disabled(!file.canWrite)
            .padding(.horizontal, Sized.side)
            ForEach(file.oddLines, id: \.self) { line in
                HStack(spacing: 14) {
                    Text(Copy.Env.oddLine(line)).type(Sized.note).foregroundStyle(HG.muted)
                    Button(Copy.Files.look) { onText(file.path, line) }.plainButton()
                }
                .padding(.horizontal, Sized.side)
            }
        }
        .padding(.bottom, 10)
        .overlay(alignment: .bottom) { Rule() }
    }

    private func warning(_ text: String) -> some View {
        Text(text).type(Sized.note).foregroundStyle(HG.bad).fixedSize(horizontal: false, vertical: true).padding(.horizontal, Sized.side).padding(.bottom, 8)
    }
}

/// One quiet word: how it stands.
struct SavingWord: View {
    let saving: FileWork.Saving
    var alsoIn = 0
    var isEdited = false

    var body: some View {
        switch saving {
        case .saved where isEdited: word(Copy.Files.edited, HG.muted)
        case .saved: word(alsoIn > 0 ? Copy.Env.savedToo(alsoIn) : Copy.Files.saved, HG.dim)
        case .underWay: word(Copy.Files.saving, HG.dim)
        case .stopped: word(Copy.Files.notSaved, HG.bad)
        }
    }

    private func word(_ text: String, _ color: Color) -> some View { Text(text).type(Sized.note).foregroundStyle(color).fixedSize() }
}

/// A name, its value, and signs at the right.
private struct EnvColumns<Name: View, Value: View, Signs: View>: View {
    let nameWidth: CGFloat?
    @ViewBuilder let name: Name
    @ViewBuilder let value: Value
    @ViewBuilder let signs: Signs

    private var signWidth: CGFloat { Sized.sign * 2 }

    var body: some View {
        if let nameWidth {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                name.frame(width: nameWidth, alignment: .leading)
                value.frame(maxWidth: .infinity, alignment: .leading)
                HStack(spacing: 0) { signs }.frame(width: signWidth, alignment: .trailing)
            }
            .frame(minHeight: Sized.rowHeight)
        } else {
            VStack(alignment: .leading, spacing: 0) {
                name
                // By the middle: a hidden value is an empty field, which has no baseline to stand on.
                HStack(alignment: .center, spacing: 8) {
                    value.frame(maxWidth: .infinity, alignment: .leading)
                    HStack(spacing: 0) { signs }
                }
            }
            .padding(.vertical, 6)
        }
    }
}

private struct EnvRow: View {
    let env: EnvWork
    let row: EnvFile.Row
    let nameWidth: CGFloat?

    var body: some View {
        let name = row.name, visible = env.visible(row), isSecret = name.value == nil && !name.isEmpty
        VStack(alignment: .leading, spacing: 0) {
            if let note = name.note {
                Text(verbatim: note).type(Sized.note).foregroundStyle(HG.dim).lineLimit(2).padding(.top, 10)
            }
            EnvColumns(nameWidth: nameWidth) {
                NameText(name: name.name)
            } value: {
                EnvField(
                    label: Copy.Env.value(of: name.name), visible: visible, prompt: visible == nil ? EnvField.dots : Copy.Env.empty,
                    onPaste: { env.paste($0, into: row.file) }, onEdit: { env.isEdited = $0 }
                ) { env.save(row, $0) }
            } signs: {
                if isSecret {
                    SignButton(name: env.seen[row.id] == nil ? Copy.Env.show(name.name) : Copy.Env.hide(name.name)) { env.look(row) } sign: { EyeSign(isCrossed: env.seen[row.id] != nil) }
                }
                if visible != "" {
                    SignButton(name: Copy.Env.copy(name.name)) { env.copy(row) } sign: {
                        if env.copied == row.id { DoneSign() } else { CopySign() }
                    }
                }
            }
            if name.isPublic { note(Copy.Env.isPublic, HG.bad) }
            if name.isRisky { note(Copy.Env.risky) }
            if name.hasUnseen { note(Copy.Env.unseen, HG.bad) }
            if name.isTwice { note(Copy.Env.twice) }
            if !name.differsIn.isEmpty { Differs(env: env, row: row) }
        }
        .contentShape(Rectangle())
        .contextMenu {
            Button(Copy.Env.copyName) { Clipboard.copy(name.name) }
            Button(Copy.Env.remove) { env.remove(row) }
        }
        .accessibilityElement(children: .contain)
        .accessibilityAction(named: Copy.Env.remove) { env.remove(row) }
    }

    private func note(_ text: String, _ color: Color = HG.muted) -> some View {
        Text(text).type(Sized.note).foregroundStyle(color).fixedSize(horizontal: false, vertical: true).padding(.bottom, 6)
    }
}

/// Another place has another value, and which one is right only a person knows.
private struct Differs: View {
    let env: EnvWork
    let row: EnvFile.Row

    private static let project = "project"

    var body: some View {
        let isCopy = row.name.differsIn == [Self.project]
        Flow(spacing: 14) {
            Text(isCopy ? Copy.Env.projectDiffers : Copy.Env.differs(row.name.differsIn.count)).type(Sized.note).foregroundStyle(HG.muted).frame(minHeight: Sized.rowHeight)
            HStack(spacing: 14) {
                if isCopy { Button(Copy.Env.takeIt) { env.take(row.name.name, from: Self.project, into: row.file) } }
                Button(Copy.Env.everywhere) { env.useEverywhere(row.name.name, in: row.file) }
            }
            .plainButton()
        }
    }
}

private struct NameText: View {
    let name: String

    var body: some View {
        Text(verbatim: name)
            .type(Sized.mono)
            .foregroundStyle(HG.ink)
            .lineLimit(1)
            .truncationMode(.middle)
            #if os(macOS)
            .help(name)
            #endif
    }
}

/// A value to change: a click puts the cursor into it, and leaving it saves. A hidden one stays
/// dots until something new is typed.
struct EnvField: View {
    static let dots = "••••••••••••"

    let label: String
    /// `nil` is a hidden value.
    let visible: String?
    var prompt = ""
    /// Many lines with names, which are no value.
    var onPaste: ((String) -> Void)?
    /// What stands here is not what is in the file.
    var onEdit: (Bool) -> Void = { _ in }
    let onSave: (String) -> Void

    @State private var text: String
    /// Saved already, while the cursor is still in it.
    @State private var given: String?
    @State private var isOver = false
    @FocusState private var isTyping: Bool

    init(
        label: String, visible: String?, prompt: String = "", onPaste: ((String) -> Void)? = nil, onEdit: @escaping (Bool) -> Void = { _ in },
        onSave: @escaping (String) -> Void
    ) {
        (self.label, self.visible, self.prompt, self.onPaste, self.onEdit, self.onSave) = (label, visible, prompt, onPaste, onEdit, onSave)
        _text = State(initialValue: visible ?? "")
    }

    var body: some View {
        TextField("", text: $text, prompt: Text(isTyping && visible == nil ? Copy.Env.newValue : prompt).foregroundStyle(HG.dim), axis: .vertical)
            .textFieldStyle(.plain)
            .lineLimit(1...8)
            .type(Sized.mono)
            .foregroundStyle(HG.ink)
            .autocorrectionDisabled()
            #if os(iOS)
            .textInputAutocapitalization(.never)
            .keyboardType(.asciiCapable)
            .submitLabel(.done)
            .onChange(of: text) { old, new in
                // Return ends it here too. A break inside of a value can only be pasted.
                guard new.count == old.count + 1, new.filter({ $0 != "\n" }) == old.filter({ $0 != "\n" }) else { return }
                text = old
                isTyping = false
            }
            #endif
            .privacySensitive()
            .focused($isTyping)
            .onSubmit { isTyping = false }
            #if os(macOS)
            .onExitCommand {
                text = visible ?? ""
                isTyping = false
            }
            #endif
            .onChange(of: isTyping) { _, isOn in
                guard !isOn else { return }
                if text == given { text = visible ?? "" } else { leave() }
                given = nil
                onEdit(false)
            }
            .onChange(of: text) { _, new in if isTyping { onEdit(new != visible ?? "" && new != given) } }
            // Somebody goes on in another window or app, and may start the program there.
            .onLeavingWindow { if isTyping { leave() } }
            .onChange(of: visible) { _, new in if !isTyping { text = new ?? "" } }
            .onDisappear(perform: leave)
            .padding(.horizontal, 8)
            .padding(.vertical, Sized.fieldPadding)
            .background { RoundedRectangle(cornerRadius: 7).fill(isTyping ? HG.raised : .clear) }
            .overlay { RoundedRectangle(cornerRadius: 7).strokeBorder(isTyping ? HG.accent : isOver ? HG.rule : .clear, lineWidth: 1) }
            .onHover { isOver = $0 }
            .accessibilityLabel(label)
            .accessibilityValue(visible == nil && text.isEmpty ? Copy.Env.hidden : text)
    }

    private func leave() {
        guard text != visible ?? "", text != given else { return }
        given = text
        onEdit(false)
        if let onPaste, EnvLines.count(text) > 1 {
            onPaste(text)
            text = visible ?? ""
        } else {
            onSave(text)
        }
    }
}

extension View {
    /// The window is no longer the one that gets the keys, or the app is left.
    func onLeavingWindow(_ action: @escaping () -> Void) -> some View { modifier(LeavingWindow(action: action)) }
}

private struct LeavingWindow: ViewModifier {
    let action: () -> Void
    #if os(iOS)
    @Environment(\.scenePhase) private var scenePhase
    #endif

    func body(content: Content) -> some View {
        #if os(iOS)
        content.onChange(of: scenePhase) { _, phase in if phase != .active { action() } }
        #else
        content.onReceive(NotificationCenter.default.publisher(for: NSWindow.didResignKeyNotification)) { _ in action() }
        #endif
    }
}

/// A name that something needs and nobody has set here.
private struct MissingRow: View {
    let env: EnvWork
    let missing: MissingName
    let nameWidth: CGFloat?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            EnvColumns(nameWidth: nameWidth) {
                NameText(name: missing.name)
            } value: {
                EnvField(label: Copy.Env.value(of: missing.name), visible: env.changes[missing.id]?.value ?? "", prompt: Copy.Env.missing, onPaste: { env.paste($0, into: missing.into) }, onEdit: { env.isEdited = $0 }) { env.fill(missing, $0) }
            } signs: {}
            if missing.isRisky {
                Text(Copy.Env.risky).type(Sized.note).foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true).padding(.bottom, 6)
            }
            if missing.path != nil || missing.from != nil {
                Flow(spacing: 14) {
                    if let path = missing.path {
                        FileLink(spot: FileSpot(path: path, line: missing.line, word: missing.name)) {
                            Text(Copy.Env.reason((path as NSString).lastPathComponent, missing.why)).type(Sized.note).foregroundStyle(HG.accentText)
                        }
                        .frame(minHeight: Sized.rowHeight - 8)
                    }
                    if let from = missing.from {
                        Button(from == "project" ? Copy.Env.takeFromProject : Copy.Env.takeFromCopy) { env.take(missing.name, from: from, into: missing.into) }.plainButton()
                    }
                }
                .padding(.bottom, 4)
            }
        }
        .accessibilityElement(children: .contain)
    }
}

/// The last line: a new name, or many that were copied somewhere.
private struct NewNameRow: View {
    let env: EnvWork
    let file: String
    let nameWidth: CGFloat?

    private enum Field { case name, value }

    @State private var name = ""
    @State private var value = ""
    #if os(macOS)
    @State private var cursorOffset: Int?
    #endif
    @FocusState private var focus: Field?

    private var isWrong: Bool { !name.isEmpty && !EnvLines.isName(name) }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            EnvColumns(nameWidth: nameWidth) {
                field(Copy.Env.newName, $name, .name)
            } value: {
                if name.isEmpty && value.isEmpty {
                    Text(Copy.Env.orLines).type(Sized.mono).foregroundStyle(HG.dim).padding(.horizontal, 8)
                } else {
                    field(Copy.Env.newValue, $value, .value)
                        #if os(macOS)
                        .onExitCommand {
                            value = ""
                            focus = nil
                        }
                        .background { CaretAtEnd(offset: cursorOffset) { cursorOffset = nil } }
                        #endif
                        .padding(.horizontal, 8)
                }
            } signs: {}
            if isWrong { Text(Copy.Env.wrongName).type(Sized.note).foregroundStyle(HG.bad).padding(.bottom, 6) }
        }
        .onChange(of: name) { old, new in
            // One line or many: names with their values were copied somewhere else.
            guard let line = EnvLines.split(new) else { return }
            if EnvLines.count(new) == 1, !new.contains(where: \.isNewline) {
                // Typed by hand: keep characters after `=` verbatim instead of trimming or unquoting.
                let typed = splitTyped(new)
                let parsedName = typed?.name ?? line.name
                let parsedValue = typed?.value ?? line.value
                name = parsedName
                if !parsedValue.isEmpty {
                    value = parsedValue
                    #if os(macOS)
                    cursorOffset = (parsedValue as NSString).length
                    #endif
                }
                focus = .value
            } else {
                if EnvLines.isName(old), !value.isEmpty {
                    env.add(old, value, to: file)
                    value = ""
                }
                env.paste(new, into: file)
                name = ""
            }
        }
        .onChange(of: focus) { _, new in
            #if os(macOS)
            if new != .value { cursorOffset = nil }
            #endif
            if new == nil { finish() }
        }
        .onChange(of: value) { _, new in
            #if os(macOS)
            if new.isEmpty { cursorOffset = nil }
            #endif
            env.isEdited = !new.isEmpty
        }
        .onLeavingWindow(finish)
        .onDisappear(perform: finish)
    }

    private func splitTyped(_ text: String) -> (name: String, value: String)? {
        guard let equals = text.firstIndex(of: "=") else { return nil }
        let prefix = String(text[..<equals])
        guard EnvLines.isName(prefix) else { return nil }
        return (prefix, String(text[text.index(after: equals)...]))
    }

    private func field(_ title: String, _ text: Binding<String>, _ field: Field) -> some View {
        // Both keep the breaks of what is pasted, so that many lines stay many.
        TextField("", text: text, prompt: Text(title).foregroundStyle(HG.dim), axis: .vertical)
            .textFieldStyle(.plain)
            .lineLimit(1...8)
            .type(Sized.mono)
            .foregroundStyle(HG.ink)
            .autocorrectionDisabled()
            #if os(iOS)
            .textInputAutocapitalization(field == .name ? .characters : .never)
            .keyboardType(.asciiCapable)
            #endif
            .focused($focus, equals: field)
            .onSubmit { focus = field == .name && !name.isEmpty && value.isEmpty ? .value : nil }
            .padding(.vertical, Sized.fieldPadding)
            .accessibilityLabel(title)
    }

    /// Both are there, so it is a new line of the file.
    private func finish() {
        guard EnvLines.isName(name), !value.isEmpty else { return }
        env.add(name, value, to: file)
        (name, value) = ("", "")
    }
}

#if os(macOS)
/// Moves the cursor to the given offset after text is carried over from the name field, so the
/// next key adds to it instead of replacing it.
private struct CaretAtEnd: NSViewRepresentable {
    let offset: Int?
    let onDone: () -> Void

    func makeNSView(context: Context) -> Area { Area() }

    func updateNSView(_ area: Area, context: Context) {
        area.update(offset: offset, onDone: onDone)
    }

    static func dismantleNSView(_ area: Area, coordinator: ()) { area.stop() }

    final class Area: NSView {
        private var offset: Int?
        private var onDone: () -> Void = {}
        private var isObserving = false

        func update(offset: Int?, onDone: @escaping () -> Void) {
            (self.offset, self.onDone) = (offset, onDone)
            guard offset != nil else { return stop() }
            if let editor = window?.firstResponder as? NSTextView, isOurEditor(editor), !editor.string.isEmpty {
                if collapseIfSelectedAll(editor) { return }
                disarm()
                return
            }
            if !isObserving {
                isObserving = true
                NotificationCenter.default.addObserver(self, selector: #selector(selectionChanged(_:)), name: NSTextView.didChangeSelectionNotification, object: nil)
            }
            DispatchQueue.main.async { [weak self] in self?.finishIfFocused() }
        }

        func stop() {
            guard isObserving else { return }
            isObserving = false
            NotificationCenter.default.removeObserver(self, name: NSTextView.didChangeSelectionNotification, object: nil)
        }

        @objc private func selectionChanged(_ note: Notification) {
            guard offset != nil, let editor = note.object as? NSTextView, isOurEditor(editor) else { return }
            if collapseIfSelectedAll(editor) { return }
            DispatchQueue.main.async { [weak self] in self?.finishIfFocused() }
        }

        private func isOurEditor(_ editor: NSTextView) -> Bool {
            guard let window, editor.window === window, let field = editor.delegate as? NSTextField else { return false }
            return field.convert(field.bounds, to: nil).intersects(convert(bounds, to: nil))
        }

        @discardableResult
        private func collapseIfSelectedAll(_ editor: NSTextView) -> Bool {
            guard let target = offset else { return false }
            let length = (editor.string as NSString).length
            guard length > 0, editor.selectedRange() == NSRange(location: 0, length: length) else { return false }
            disarm()
            editor.setSelectedRange(NSRange(location: min(target, length), length: 0))
            return true
        }

        private func finishIfFocused() {
            guard offset != nil, let editor = window?.firstResponder as? NSTextView, isOurEditor(editor) else { return }
            if collapseIfSelectedAll(editor) { return }
            disarm()
        }

        private func disarm() {
            offset = nil
            stop()
            DispatchQueue.main.async { [onDone] in onDone() }
        }
    }
}
#endif

/// What agents changed there, with the way back.
private struct KeptValues: View {
    let env: EnvWork

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(env.kept) { old in
                HStack(alignment: .firstTextBaseline, spacing: 14) {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(Copy.Env.changed(old.names, old.who, isGone: old.isGone)).type(Sized.row).foregroundStyle(HG.ink).fixedSize(horizontal: false, vertical: true)
                        if let at = old.at.flatMap(TimestampFormatter.parse) {
                            Text(at, format: .dateTime.month(.abbreviated).day().hour().minute()).type(Sized.note).foregroundStyle(HG.muted)
                        }
                    }
                    Spacer(minLength: 0)
                    Button(Copy.Env.restore) { env.putBack(old) }.plainButton(HG.accentText, isStrong: true)
                }
                .padding(.vertical, 8)
            }
        }
        .padding(.horizontal, Sized.side)
        .padding(.vertical, 6)
        .overlay(alignment: .bottom) { Rule() }
    }
}

// MARK: - Signs

private struct SignButton<Sign: View>: View {
    let name: String
    let action: () -> Void
    @ViewBuilder let sign: Sign

    var body: some View {
        Button(action: action) { sign.frame(width: Sized.sign, height: Sized.rowHeight).contentShape(Rectangle()) }
            .buttonStyle(.row)
            .foregroundStyle(HG.muted)
            .accessibilityLabel(name)
            #if os(macOS)
            .help(name)
            #endif
    }
}

/// Drawn like all signs of the app.
private struct EyeSign: View {
    let isCrossed: Bool

    var body: some View {
        Path { path in
            path.move(to: CGPoint(x: 0, y: 5.5))
            path.addQuadCurve(to: CGPoint(x: 16, y: 5.5), control: CGPoint(x: 8, y: -4.5))
            path.addQuadCurve(to: CGPoint(x: 0, y: 5.5), control: CGPoint(x: 8, y: 15.5))
            path.addEllipse(in: CGRect(x: 5.7, y: 3.2, width: 4.6, height: 4.6))
            if isCrossed {
                path.move(to: CGPoint(x: 2.5, y: 12))
                path.addLine(to: CGPoint(x: 13.5, y: -1))
            }
        }
        .stroke(style: StrokeStyle(lineWidth: 1.3, lineCap: .round, lineJoin: .round))
        .frame(width: 16, height: 11)
        .alignmentGuide(.firstTextBaseline) { $0[.bottom] }
    }
}

private struct CopySign: View {
    var body: some View {
        Path { path in
            path.addRoundedRect(in: CGRect(x: 4, y: 0, width: 9, height: 9), cornerSize: CGSize(width: 2, height: 2))
            path.move(to: CGPoint(x: 2, y: 4))
            path.addQuadCurve(to: CGPoint(x: 0, y: 6), control: CGPoint(x: 0, y: 4))
            path.addLine(to: CGPoint(x: 0, y: 11))
            path.addQuadCurve(to: CGPoint(x: 2, y: 13), control: CGPoint(x: 0, y: 13))
            path.addLine(to: CGPoint(x: 7, y: 13))
            path.addQuadCurve(to: CGPoint(x: 9, y: 11), control: CGPoint(x: 9, y: 13))
        }
        .stroke(style: StrokeStyle(lineWidth: 1.3, lineCap: .round, lineJoin: .round))
        .frame(width: 13, height: 13)
        .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1 }
    }
}

private struct DoneSign: View {
    var body: some View {
        Path { path in
            path.move(to: CGPoint(x: 0, y: 5))
            path.addLine(to: CGPoint(x: 4, y: 9))
            path.addLine(to: CGPoint(x: 12, y: 0))
        }
        .stroke(HG.added, style: StrokeStyle(lineWidth: 1.5, lineCap: .round, lineJoin: .round))
        .frame(width: 12, height: 9)
        .alignmentGuide(.firstTextBaseline) { $0[.bottom] }
    }
}

/// Hears when somebody else writes into a file with keys, also when nobody has it open as text.
struct EnvWatch: View {
    let env: EnvWork
    let files: OpenFiles

    var body: some View {
        ForEach((env.env?.files ?? []).map { files.work(FileKey(place: env.place, path: $0.path)) }) { work in
            Watcher(work: work, files: files) { env.load() }
        }
    }

    private struct Watcher: View {
        let work: FileWork
        let files: OpenFiles
        let onChange: () -> Void

        var body: some View {
            Color.clear
                .onAppear { files.show(work) }
                .onDisappear { files.hide(work) }
                .onChange(of: work.file?.version) { old, _ in if old != nil { onChange() } }
        }
    }
}
