import SwiftUI

/// The code a phone scans, drawn by the app itself.
struct PairView: View {
    @Environment(AppModel.self) private var app

    @State private var kind = DeviceKind.phone
    @State private var rights = DeviceRights.look
    @State private var problem: String?
    @State private var creating = false
    @State private var link: String?
    @State private var asksForNew = false
    @State private var didCopy = false
    /// A link was taken along and may be opened on the phone after this window has closed.
    @State private var isElsewhere = false

    var body: some View {
        HStack(spacing: 56) {
            code
            words.frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, 60)
        .padding(.top, 58)
        .padding(.bottom, 44)
        .frame(width: 880)
        .background(alignment: .leading) {
            // Behind everything, half as bright, so the code stands out.
            BlackHoleView(state: app.phones.contains(where: \.connected) ? .running : .opening, size: 520, framing: .open)
                .opacity(0.5)
                .offset(x: -30)
                .accessibilityHidden(true)
        }
        .clipped()
        .ignoresSafeArea()
        .windowLife()
        .macLook()
        // A phone that was just paired has used up the code.
        .onChange(of: app.phones.map(\.id).sorted()) { _, _ in link = nil }
        .onChange(of: app.isConnected) { _, _ in link = nil }
        // Nobody can use a picture of the code then.
        .onDisappear { if !isElsewhere { Task { await app.forgetPairingCodes() } } }
        .task {
            while !Task.isCancelled {
                await app.lookForPhones()
                try? await Task.sleep(for: .seconds(2))
            }
        }
        .task(id: app.isConnected) {
            guard app.isConnected else { return }
            await app.watchAgents()
        }
        .sheet(isPresented: $asksForNew) { question }
    }

    private func makeCode() async {
        guard let client = app.client, !creating else { return }
        creating = true
        problem = nil
        defer { creating = false }
        do {
            let code = try await client.makePairingCode(kind: kind, rights: rights)
            guard code.kind == kind, code.rights == rights else {
                await app.forgetPairingCodes()
                problem = Copy.Places.olderHelper
                return
            }
            guard !Task.isCancelled else { return }
            isElsewhere = false
            link = code.link
            Task {
                try? await Task.sleep(for: .seconds(max(1, code.seconds)))
                if link == code.link { link = nil }
            }
        } catch { problem = error.localizedDescription }
    }

    private var code: some View {
        ZStack {
            OrbitRing(size: 340, dotSize: 14, lineWidth: 2, color: HG.ink, period: 14)
                .accessibilityHidden(true)
            if let link, let code = QRCode(link) {
                QRView(code: code)
                    .frame(width: 204, height: 204)
                    .padding(14)
                    .background { RoundedRectangle(cornerRadius: 10).fill(Color(red: 0.91, green: 0.902, blue: 0.875)) }
                    .accessibilityElement()
                    .accessibilityLabel("Pairing code")
                    .accessibilityAddTraits(.isImage)
            } else {
                Text(Copy.Places.pairDevice).type(.macRow).foregroundStyle(HG.muted)
            }
        }
        .frame(width: 340, height: 340)
    }

    private var words: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.Places.pairDevice)
                .type(TypeStyle(face: .serif, size: 42, lineHeight: 1.08, tracking: -0.84))
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            Picker(Copy.Places.pairDevice, selection: $kind) {
                ForEach(DeviceKind.pairable, id: \.self) { Text($0.label).tag($0) }
            }.pickerStyle(.segmented).labelsHidden().disabled(creating || link != nil).padding(.top, 12)
            Picker("Rights", selection: $rights) { // words: draft
                ForEach(DeviceRights.assignable, id: \.self) { Text($0.label).tag($0) }
            }.pickerStyle(.segmented).labelsHidden().disabled(creating || link != nil)
            Text(rights.note).type(.macNote).padding(.vertical, 10)
            if let problem { ProblemLine(text: problem) { self.problem = nil } }
            if link == nil {
                Button("Create code") { Task { await makeCode() } } // words: draft
                    .buttonStyle(.macPill()).disabled(creating || !app.isConnected)
            } else {
                Button("Cancel code") { // words: draft
                    link = nil
                    Task { await app.forgetPairingCodes() }
                }
            }
            let readiness = app.readySummary.pairRow
            row(readiness.title, readiness.note, isDone: readiness.isReady)
            if kind == .phone {
                row(phone.title, phone.note, isDone: phone.isReady, detail: PermissionHint.macLocalNetwork.text)
            } else {
                Text("Copy this link into Places on the other Mac. Keep it private.").type(.macNote) // words: draft
            }
            OpenAtStartRow()
            HStack(spacing: 10) {
                Button(didCopy ? "Copied" : "Copy pairing link") { copy() }
                    .buttonStyle(.macPill(isFilled: false, height: 36))
                    .disabled(link == nil)
                Button("Disconnect all devices") { asksForNew = true } // words: draft
                    .buttonStyle(.macQuiet(HG.muted, .macRow, height: 36))
                    .padding(.leading, 8)
                    .disabled(creating || !app.isConnected || app.isOldHelper)
                    .help(app.isOldHelper ? "Hypergravity on your Mac is an older version started in Terminal. Create a new code there." : "")
            }
            .padding(.top, 16)
        }
    }

    /// Why a phone that was paired before version 3 needs the code once more.
    // words: draft
    private static let again = "The connection to your iPhone is encrypted now. Update Hypergravity on your iPhone, then scan this code once. Anyone with this code can access this Mac’s sessions, so keep it private."

    private func row(_ title: String, _ note: String, isDone: Bool, detail: String? = nil) -> some View {
        HStack(alignment: .top, spacing: 14) {
            ChoiceMark(isOn: isDone, size: 14).padding(.top, 3)
            VStack(alignment: .leading, spacing: 4) {
                MacRowText(title: title, note: note)
                if let detail {
                    Text(detail)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(.vertical, 10)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .combine)
        .accessibilityValue(isDone ? "Ready" : "Not ready")
    }

    private var phone: (title: String, note: String, isReady: Bool) {
        if let phone = app.phones.first(where: \.connected) { return ("Phone connected", phone.place, true) }
        let isFar = app.settings?.relayConnected == true || app.status?.wormholeConnected == true
        return ("Waiting for a phone", isFar ? "On the same Wi-Fi, or via relay" : "On the same Wi-Fi", false)
    }

    /// Clipboard managers are asked not to keep it, since it is as good as a key.
    private func copy() {
        guard let link else { return }
        let board = NSPasteboard.general
        board.clearContents()
        board.setString(link, forType: .string)
        board.setString("", forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
        didCopy = true
        isElsewhere = true
        Task {
            try? await Task.sleep(for: .seconds(2))
            didCopy = false
        }
    }

    private var question: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Disconnect all devices?").type(.macTitle).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader) // words: draft
            Text("Every paired device will be disconnected at once and must pair again. Sessions and settings stay unchanged.") // words: draft
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 10) {
                Spacer()
                Button("Cancel") { asksForNew = false }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button("Disconnect all", role: .destructive) { // words: draft
                    asksForNew = false
                    Task { if await app.endAllPairings() { link = nil } }
                }
                .buttonStyle(.macPill())
            }
            .padding(.top, 14)
        }
        .padding(26)
        .frame(width: 420)
        .background(HG.raised)
        .preferredColorScheme(.dark)
    }
}

/// The code's squares, drawn sharp at any size.
struct QRView: View {
    let code: QRCode

    var body: some View {
        Canvas(rendersAsynchronously: false) { context, size in
            let count = CGFloat(code.modules.count)
            let step = min(size.width, size.height) / count
            var path = Path()
            for (y, row) in code.modules.enumerated() {
                var x = 0
                // Runs of dark squares in one piece, so no hairline shows between them.
                while x < row.count {
                    guard row[x] else { x += 1; continue }
                    let start = x
                    while x < row.count, row[x] { x += 1 }
                    path.addRect(CGRect(x: CGFloat(start) * step, y: CGFloat(y) * step, width: CGFloat(x - start) * step, height: step))
                }
            }
            context.fill(path, with: .color(Color(red: 0.07, green: 0.07, blue: 0.086)), style: FillStyle(antialiased: false))
        }
    }
}
