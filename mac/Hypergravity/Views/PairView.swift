import SwiftUI

/// The code a phone scans, drawn by the app itself.
struct PairView: View {
    @Environment(AppModel.self) private var app

    @State private var work: PairingWork
    @State private var didCopy = false
    /// The switch stays where it is after it was used.
    @State private var offersLogin = false

    private let close: () -> Void

    init(kind: DeviceKind = .phone, close: @escaping () -> Void = {}) {
        _work = State(initialValue: PairingWork(kind: kind))
        self.close = close
    }

    var body: some View {
        HStack(spacing: 56) {
            if let phone = remotePhone {
                VStack(alignment: .leading, spacing: 12) {
                    ScreenSetting(device: phone.id).id(phone.id)
                    Rule()
                    RemoteReach()
                }
                .frame(width: 340)
            } else {
                code
            }
            words.frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, 60)
        .padding(.top, 58)
        .padding(.bottom, 44)
        // As high as with the code, so the window stays as it is when a phone comes in.
        .frame(width: 880)
        .frame(minHeight: 460)
        .background(alignment: .leading) {
            if remotePhone == nil {
                // The companion orbits behind the scanning area.
                BlackHoleView(
                    state: work.arrived == nil ? .opening : .running, size: 560, framing: .open,
                    touch: .turn, companion: showsCode ? .aroundCard : HoleCompanion(), light: showsCode ? 0.4 : 1, edge: 0.8
                )
                .offset(x: -50, y: 7)
                .accessibilityHidden(true)
            }
        }
        .clipped()
        .ignoresSafeArea()
        .background { PairingReader(work: work) }
        .onExitCommand(perform: close)
        .windowLife()
        .macLook()
        .onChange(of: app.isConnected) { _, isConnected in if !isConnected { work.lost() } }
        .onChange(of: app.phones) { _, devices in work.look(at: devices) }
        // The code on the screen has done its work, or nobody sees it any longer.
        .onChange(of: work.arrived?.id) { _, id in
            guard id != nil else { return }
            offersLogin = !app.login.isOn
            Task { await app.forgetPairingCodes() }
        }
        .onDisappear { if !work.isElsewhere { Task { await app.forgetPairingCodes() } } }
    }

    private var showsCode: Bool { work.arrived == nil && work.kind == .phone }

    /// Use the current device list. A disconnected or downgraded phone must not keep a stale grant UI.
    private var remotePhone: PairedPhone? {
        guard work.kind == .phone, let id = work.arrived?.id, app.isConnected, !app.isOldHelper else { return nil }
        return app.phones.first { $0.id == id && $0.kind == .phone && $0.hasFullRights }
    }

    private var code: some View {
        ZStack {
            if showsCode {
                if let link = work.link, let code = QRCode(link) {
                    QRView(code: code)
                        .frame(width: 204, height: 204)
                        .padding(14)
                        .background { RoundedRectangle(cornerRadius: 10).fill(Color(red: 0.91, green: 0.902, blue: 0.875)) }
                        .accessibilityElement()
                        .accessibilityLabel(Copy.Screen.labelPairingCode)
                        .accessibilityAddTraits(.isImage)
                } else if work.problem == nil {
                    Text(app.isConnected ? Copy.Pairing.creatingCode : Copy.Screen.labelStarting)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                }
            }
        }
        .frame(width: 340, height: 340)
    }

    private var words: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title)
                .type(TypeStyle(face: .serif, size: 37, lineHeight: 1.08, tracking: -0.74))
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            if let arrived = work.arrived {
                here(app.phones.first { $0.id == arrived.id } ?? arrived).padding(.top, 18)
                if work.kind == .phone {
                    Text(remotePhone != nil ? ScreenWords.verifyRemote : ScreenWords.denied)
                        .type(.macNote).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
                        .padding(.bottom, 10)
                }
                if offersLogin { OpenAtStartRow() }
                HStack(spacing: 10) {
                    Button(Copy.Screen.labelDone, action: close)
                        .buttonStyle(.macPill(height: 36))
                        .keyboardShortcut(.defaultAction)
                    Button(work.kind == .phone ? Copy.Screen.labelPairAnotherPhone : Copy.Screen.labelPairAnother) { work.pairAnother() }
                        .buttonStyle(.macQuiet(HG.muted, .macRow, height: 36))
                        .padding(.leading, 8)
                }
                .padding(.top, 16)
            } else {
                Text(note)
                    .type(.macBody)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 12)
                    .padding(.bottom, 18)
                allowed
                waiting
                if let problem = work.problem {
                    Text(problem)
                        .type(.macNote)
                        .foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.bottom, 6)
                }
                HStack(spacing: 10) {
                    Button(didCopy ? Copy.Screen.labelCopied : Copy.Screen.labelCopyPairingLink, didCopy ? .check : .copy) { copy() }
                        .buttonStyle(.macPill(isFilled: work.kind == .mac, height: 36))
                        .disabled(work.link == nil)
                    Button(work.kind == .phone ? Copy.Pairing.anotherMac : Copy.Pairing.phone) {
                        work.pair(work.kind == .phone ? .mac : .phone)
                    }
                    .buttonStyle(.macQuiet(HG.muted, .macRow, height: 36))
                    .padding(.leading, 8)
                }
                .padding(.top, 16)
            }
        }
    }

    private var title: String {
        switch (work.arrived, work.kind) {
        case (nil, .phone): return Copy.Pairing.scan
        case (nil, _): return Copy.Pairing.anotherMac
        case (_, .phone): return Copy.Screen.labelPhoneConnected
        default: return Copy.Pairing.macConnected
        }
    }

    private var note: String {
        guard work.kind == .phone else { return Copy.Screen.labelCopyThisLinkIntoPlacesOnThe }
        // Why a phone that was paired before version 3 needs the code once more.
        return app.hadPhonesBefore ? Copy.Screen.labelTheConnectionToYourIphoneIsEncrypted : Copy.Pairing.scanNote
    }

    /// Who came in, and with what.
    private func here(_ device: PairedPhone) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 12) {
                MacRowText(title: device.name, note: device.place, isStrong: true)
                StatusMark(kind: .arrived).accessibilityHidden(true)
            }
            .padding(.vertical, 10)
            .overlay(alignment: .top) { Rule() }
            .accessibilityElement(children: .combine)
            HStack(spacing: 12) {
                let rights = device.rights.flatMap(DeviceRights.init(rawValue:)) ?? work.rights
                MacRowText(title: accessTitle, note: rights.note, noteLines: nil)
                Text(rights.label).type(.macRow).foregroundStyle(HG.muted)
            }
            .padding(.vertical, 10)
            .overlay(alignment: .top) { Rule() }
            .accessibilityElement(children: .combine)
        }
    }

    private var accessTitle: String { work.kind == .phone ? Copy.Pairing.phoneAccess : Copy.Pairing.macAccess }

    /// What the device may do.
    private var allowed: some View {
        HStack(spacing: 14) {
            MacRowText(title: accessTitle, note: work.rights.note, noteLines: nil)
            Menu {
                Picker(Copy.Screen.labelRights, selection: Binding(get: { work.rights }, set: { work.allow($0) })) {
                    ForEach(DeviceRights.assignable, id: \.self) { Text($0.label).tag($0) }
                }
                .pickerStyle(.inline)
                .labelsHidden()
            } label: {
                HStack(spacing: 7) {
                    Text(work.rights.label)
                    Chevron(direction: .down, width: 7, lineWidth: 1.4)
                }
            }
            .menuStyle(.button)
            .menuIndicator(.hidden)
            .buttonStyle(.macPill(isFilled: false, height: 28))
            .fixedSize()
            .accessibilityLabel(accessTitle)
            .accessibilityValue(work.rights.label)
        }
        .padding(.vertical, 10)
        .overlay(alignment: .top) { Rule() }
    }

    private var waiting: some View {
        let isFar = app.settings?.relayConnected == true || app.status?.wormholeConnected == true
        return HStack(alignment: .top, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                MacRowText(
                    title: work.kind == .phone ? Copy.Screen.labelWaitingForAPhone : Copy.Places.waitingForDevice,
                    note: isFar ? Copy.Screen.labelOnTheSameWiFiOrVia : Copy.Screen.labelOnTheSameWiFi
                )
                // macOS asks once, with the first device.
                if work.kind == .phone && app.phones.isEmpty {
                    Text(PermissionHint.macLocalNetwork.text)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            StatusMark(kind: .working).padding(.top, 3).accessibilityHidden(true)
        }
        .padding(.vertical, 10)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .combine)
    }

    /// Clipboard managers are asked not to keep it, since it is as good as a key.
    private func copy() {
        guard let link = work.link else { return }
        let board = NSPasteboard.general
        board.clearContents()
        board.setString(link, forType: .string)
        board.setString("", forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
        didCopy = true
        work.tookLink()
        Task {
            try? await Task.sleep(for: .seconds(2))
            didCopy = false
        }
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

#if HG_TESTING
extension PairView {
    init(example: PairingWork, offersLogin: Bool = false) {
        self.init()
        _work = State(initialValue: example)
        _offersLogin = State(initialValue: offersLogin)
    }
}
#endif

private struct PairingReader: View {
    @Environment(\.scenePhase) private var scenePhase
    @Environment(AppModel.self) private var app
    let work: PairingWork

    var body: some View {
        if scenePhase == .active, app.isConnected, work.arrived == nil {
            Color.clear
                .task(id: work.round) { await work.keepFresh(app) }
                .task {
                    while !Task.isCancelled {
                        try? await Task.sleep(for: .seconds(2))
                        guard !Task.isCancelled else { return }
                        await app.lookForPhones()
                    }
                }
        }
    }
}
