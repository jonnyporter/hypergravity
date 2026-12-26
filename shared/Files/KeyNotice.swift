import SwiftUI

/// Looks at a message for keys while it is written, and once more before it goes.
@MainActor @Observable
final class KeyWatch {
    private(set) var found: FoundKey?
    /// It was about to be sent.
    private(set) var hasStopped = false
    private(set) var isMoving = false
    /// Its name has another value in the file already.
    private(set) var isTaken = false
    private(set) var problem: String?
    /// Values that a person wants in the message.
    @ObservationIgnored private var left: Set<String> = []

    func read(_ text: String) {
        let new = KeyFinder.keys(in: text).first { !left.contains($0.value) }
        if new?.value != found?.value { (hasStopped, isTaken, problem) = (false, false, nil) }
        if new != found { found = new }
    }

    /// A message with a key in it waits for a word of the person, once.
    func maySend(_ text: String) -> Bool {
        read(text)
        if found == nil { left = [] } else { hasStopped = true }
        return found == nil
    }

    func leave(_ text: String) {
        if let found { left.insert(found.value) }
        read(text)
    }

    /// The value goes into the file. Only when it is there, the name takes its place in the message.
    func move(_ text: Binding<String>, into env: EnvWork, as other: String? = nil, replaces: Bool = false) async {
        guard let key = found, !isMoving else { return }
        isMoving = true
        defer { isMoving = false }
        problem = nil
        let name = other ?? key.name
        switch await env.put(name, key.value, replaces: replaces) {
        case .saved:
            // Somebody may have gone on typing, so it is looked for again.
            if let now = KeyFinder.keys(in: text.wrappedValue).first(where: { $0.value == key.value }) {
                text.wrappedValue = KeyFinder.hiding(FoundKey(name: name, value: key.value, range: now.range), in: text.wrappedValue)
            }
            read(text.wrappedValue)
        case .taken: isTaken = true
        case .failed(let why): problem = why
        }
    }
}

extension View {
    /// Looks at what is typed, a moment after the last letter.
    func looksForKeys(in text: String, _ keys: KeyWatch) -> some View {
        task(id: text) {
            try? await Task.sleep(for: .milliseconds(120))
            if !Task.isCancelled { keys.read(text) }
        }
    }
}

/// Above a message that is not sent yet: there is a key in it, and one click puts it where it belongs.
struct KeyNotice: View {
    @Binding var text: String
    let keys: KeyWatch
    let env: EnvWork
    /// Sends the message as it is.
    let onSend: () -> Void

    var body: some View {
        if let key = keys.found {
            VStack(alignment: .leading, spacing: 0) {
                Flow(spacing: 14) {
                    Text(Self.line(for: key, isStopped: keys.hasStopped, isTaken: keys.isTaken))
                        .type(Sized.row)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(minHeight: Sized.rowHeight)
                    // Buttons stay direct children of Flow so they wrap cleanly on narrow screens.
                    Group {
                        if keys.isTaken {
                            let free = env.freeName(key.name)
                            Button(Copy.Env.replaceButton) { Task { await move(replaces: true) } }
                            Button(Copy.Env.addAs(free)) { Task { await move(as: free) } }
                        } else {
                            Button(moveTitle(for: key)) { Task { await move() } }
                        }
                        Button(leaveTitle, action: leave)
                    }
                    .plainButton(HG.accentText, isStrong: true)
                    .disabled(keys.isMoving)
                }
                if let problem = keys.problem {
                    Text(problem)
                        .type(Sized.note)
                        .foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .contain)
            .task(id: env.place) { env.load() }
        }
    }

    static func shown(_ key: FoundKey) -> String {
        // Use the value prefix even for named keys so the name is not repeated beside the move button.
        "\(key.value.prefix(4))…"
    }

    static func line(for key: FoundKey, isStopped: Bool, isTaken: Bool) -> String {
        if isTaken {
            return Copy.Env.keyTaken(key.name, isStopped: isStopped)
        }
        return Copy.Env.keyInMessage(shown(key), isStopped: isStopped)
    }

    func moveTitle(for key: FoundKey) -> String {
        Copy.Env.moveTo(env.home(of: key.name), as: key.name)
    }

    var leaveTitle: String {
        keys.hasStopped ? Copy.Env.sendAnyway : Copy.Env.leaveIt
    }

    func move(as name: String? = nil, replaces: Bool = false) async {
        await keys.move($text, into: env, as: name, replaces: replaces)
    }

    func leave() {
        let wasStopped = keys.hasStopped
        keys.leave(text)
        if wasStopped, keys.found == nil { onSend() }
    }
}

/// An agent needs a value that is not there. It is typed here and goes into the file, never into
/// the conversation.
struct SecretCard: View {
    let secret: SecretRequest
    let env: EnvWork
    /// It was answered, or no longer matters.
    let onDone: () -> Void

    @State private var value = ""
    @State private var isSending = false
    @State private var problem: String?
    @FocusState private var isTyping: Bool

    private struct LoadID: Hashable {
        let place: FilePlace
        let secret: String
    }

    private var who: String { secret.who ?? Copy.Env.someAgent }

    var prompt: String {
        let path = secret.path ?? ".env"
        // If a name appears more than once in the file, the last entry counts.
        let hasValue = env.env?.files.first { $0.path == path }?.names.last { $0.name == secret.name }?.isEmpty == false
        return hasValue ? Copy.Env.newValue : Copy.Env.value
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text(Copy.Env.needs(who, secret.name)).type(Sized.strong).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
                if let why = secret.why { Text(verbatim: why).type(Sized.row).foregroundStyle(HG.muted).lineLimit(4) }
                if let seen = secret.seenIn {
                    FileLink(spot: FileSpot(path: seen.path, line: seen.line, word: secret.name)) {
                        Text(Copy.Env.reason((seen.path as NSString).lastPathComponent, .code)).type(Sized.note).foregroundStyle(HG.accentText)
                    }
                }
            }
            SecureField("", text: $value, prompt: Text(prompt).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(Sized.mono)
                .focused($isTyping)
                .onSubmit { if !value.isEmpty { answer(value) } }
                .padding(.horizontal, 10)
                .padding(.vertical, Sized.fieldPadding + 3)
                .background { RoundedRectangle(cornerRadius: 8).fill(HG.background) }
                .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(isTyping ? HG.accent : HG.rule, lineWidth: 1) }
                .accessibilityLabel(Copy.Env.value(of: secret.name))
            Text(problem ?? Copy.Env.goesInto(secret.path ?? ".env", who)).type(Sized.note).foregroundStyle(problem == nil ? HG.dim : HG.bad).fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 18) {
                Button(Copy.Env.save) { answer(value) }.mainButton(isFilled: !value.isEmpty, size: .small).disabled(value.isEmpty)
                Button(Copy.Env.without) { answer(nil) }.plainButton()
            }
        }
        .disabled(isSending)
        .padding(16)
        .frame(maxWidth: 520, alignment: .leading)
        .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.raised) }
        .onAppear { isTyping = true }
        .task(id: LoadID(place: env.place, secret: secret.id)) { env.load() }
        .accessibilityElement(children: .contain)
    }

    private func answer(_ value: String?) {
        isSending = true
        Task {
            problem = await env.answer(secret, value)
            isSending = false
            guard problem == nil else { return }
            self.value = ""
            onDone()
        }
    }
}
