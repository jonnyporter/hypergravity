import SwiftUI

/// The code a phone scans, drawn by the app itself.
struct PairView: View {
    @Environment(AppModel.self) private var app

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
        .task(id: [app.isConnected.description] + app.phones.map(\.id).sorted()) { await keepFresh() }
        // Nobody can use a picture of the code then.
        .onDisappear { if !isElsewhere { Task { await app.forgetPairingCodes() } } }
        .task {
            while !Task.isCancelled {
                await app.lookForPhones()
                try? await Task.sleep(for: .seconds(2))
            }
        }
        .sheet(isPresented: $asksForNew) { question }
    }

    /// A new code well before the time of this one is over.
    private func keepFresh() async {
        while app.isConnected, !Task.isCancelled {
            let code = await app.pairingCode()
            guard !Task.isCancelled else { return }
            link = code?.link
            try? await Task.sleep(for: .seconds(code.map { $0.seconds / 2 } ?? 2))
        }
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
                Text("Creating code").type(.macRow).foregroundStyle(HG.muted)
            }
        }
        .frame(width: 340, height: 340)
    }

    private var words: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Scan with your iPhone")
                .type(TypeStyle(face: .serif, size: 42, lineHeight: 1.08, tracking: -0.84))
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            Text(app.hadPhonesBefore ? Self.again : "Open Hypergravity on your iPhone and scan this code. Anyone with this code can access this Mac’s sessions, so keep it private.")
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 12)
                .padding(.bottom, 18)
            row(models.title, models.note, isDone: models.isReady)
            row(phone.title, phone.note, isDone: phone.isReady)
            OpenAtStartRow()
            HStack(spacing: 10) {
                Button(didCopy ? "Copied" : "Copy pairing link") { copy() }
                    .buttonStyle(.macPill(isFilled: false, height: 36))
                    .disabled(link == nil)
                Button("New code") { asksForNew = true }
                    .buttonStyle(.macQuiet(HG.muted, .macRow, height: 36))
                    .padding(.leading, 8)
                    .disabled(link == nil || app.isOldHelper)
                    .help(app.isOldHelper ? "Hypergravity on your Mac is an older version started in Terminal. Create a new code there." : "")
            }
            .padding(.top, 16)
        }
    }

    /// Why a phone that was paired before version 3 needs the code once more.
    // words: draft
    private static let again = "The connection to your iPhone is encrypted now. Update Hypergravity on your iPhone, then scan this code once. Anyone with this code can access this Mac’s sessions, so keep it private."

    private func row(_ title: String, _ note: String, isDone: Bool) -> some View {
        HStack(alignment: .top, spacing: 14) {
            ChoiceMark(isOn: isDone, size: 14).padding(.top, 3)
            MacRowText(title: title, note: note)
        }
        .padding(.vertical, 10)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .combine)
        .accessibilityValue(isDone ? "Ready" : "Not ready")
    }

    private var models: (title: String, note: String, isReady: Bool) {
        let count = app.models.filter(\.fitsInMemory).count
        switch app.modelServer {
        case .unknown: return ("Checking for models", "One moment", false)
        case .noneLoaded where count > 0, .ready where count > 0:
            return ("This Mac can run models", CountWords.number(count, "model ready", "models ready"), true)
        case .noneLoaded where !app.models.isEmpty, .ready where !app.models.isEmpty:
            // words: draft
            return ("No model fits this Mac", "Download a smaller one in LM Studio.", false)
        case .noneLoaded, .ready, .noModels: return ("No models ready", "Download a model in LM Studio.", false)
        case .notInstalled: return ("LM Studio not installed", "Needed to run models on this Mac. You can still pair your iPhone.", false)
        case .closed: return ("LM Studio isn’t open", "Open it to run models on this Mac. You can still pair your iPhone.", false)
        case let .farAway(host): return ("No response from \(host)", "Check that LM Studio is running there.", false)
        }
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
            Text("Create a new code?").type(.macTitle).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
            Text("Every paired phone will be disconnected at once and must scan the new code. Sessions and settings stay unchanged.")
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 10) {
                Spacer()
                Button("Cancel") { asksForNew = false }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button("Create new code") {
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
