import AppKit
import CoreImage.CIFilterBuiltins

/// A code for one phone, made by the helper. Whoever has it before that phone has used it can come in
/// instead, so it is only for the screen of this Mac.
struct PairingCode: Decodable, Equatable, Sendable {
    let link: String
    /// How long it is good from when it was made.
    let seconds: Int

    enum CodingKeys: String, CodingKey {
        case seconds
        case link = "pairing_uri"
    }
}

/// The phones that may come in, the one that was here last first.
struct PairedPhones: Decodable, Equatable, Sendable {
    let phones: [PairedPhone]
    /// True after the update to version 3, until a phone is paired. The one key for everything opens
    /// nothing any more, so whoever used a phone before has to scan a code once.
    let hadPhonesBefore: Bool
    /// One of them has called in the home network. Its person is near and needs the code now.
    let isOldPhoneHere: Bool

    enum CodingKeys: String, CodingKey {
        case phones = "devices"
        case hadPhonesBefore = "paired_before"
        case isOldPhoneHere = "old_phone_here"
    }
}

struct PairedPhone: Decodable, Equatable, Identifiable, Sendable {
    let kind: DeviceKind
    let id: String
    /// "iPhone" or "iPad". The phone does not learn the name its person has given it.
    let name: String
    /// As Apple calls it inside, such as "iPhone17,1".
    let model: String
    /// The version of the app on it.
    let app: String
    let pairedAt: String
    let lastSeen: String
    let connected: Bool
    /// "lan", "tailscale" or "relay" while it is connected.
    let route: String?
    /// Whether this phone has push notifications registered.
    let hasPush: Bool
    /// Access level reported by the helper (`look`, `answer`, or `all`). Nil on older helpers.
    let rights: String?
    /// Whether this phone may open terminals on this Mac. Defaults to false when omitted.
    let allowTerminal: Bool
    /// True only when the helper explicitly included a boolean `allow_terminal` field.
    let supportsTerminal: Bool

    enum CodingKeys: String, CodingKey {
        case id, kind, name, model, app, connected, route, rights
        case pairedAt = "paired_at"
        case lastSeen = "last_seen"
        case hasPush = "has_push"
        case allowTerminal = "allow_terminal"
    }

    init(
        id: String,
        name: String,
        model: String = "",
        app: String = "",
        pairedAt: String = "",
        lastSeen: String = "",
        connected: Bool = false,
        route: String? = nil,
        hasPush: Bool = false,
        rights: String? = nil,
        allowTerminal: Bool = false,
        supportsTerminal: Bool = false
    ) {
        self.kind = .phone
        self.id = id
        self.name = name
        self.model = model
        self.app = app
        self.pairedAt = pairedAt
        self.lastSeen = lastSeen
        self.connected = connected
        self.route = route
        self.hasPush = hasPush
        self.rights = rights
        self.allowTerminal = allowTerminal
        self.supportsTerminal = supportsTerminal
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = c.kindly(.kind) ?? .phone
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        model = try c.decode(String.self, forKey: .model)
        app = try c.decode(String.self, forKey: .app)
        pairedAt = try c.decode(String.self, forKey: .pairedAt)
        lastSeen = try c.decode(String.self, forKey: .lastSeen)
        connected = try c.decode(Bool.self, forKey: .connected)
        route = try c.decodeIfPresent(String.self, forKey: .route)
        hasPush = c.kindly(.hasPush) ?? false
        rights = c.kindly(.rights)
        let rawAllowTerminal: Bool? = c.kindly(.allowTerminal)
        supportsTerminal = rawAllowTerminal != nil
        allowTerminal = rawAllowTerminal ?? false
    }

    var hasFullRights: Bool {
        rights == "all"
    }

    /// Always allows turning off an already-enabled toggle; enabling requires helper support and full rights.
    var canToggleTerminal: Bool {
        supportsTerminal && (allowTerminal || hasFullRights)
    }

    var terminalNote: String {
        if !supportsTerminal {
            return Copy.Terminal.updateMac
        }
        if !allowTerminal && !hasFullRights {
            return Copy.Terminal.phoneNeedsFullAccess
        }
        return Copy.Terminal.allowPhoneNote
    }

    var statusNote: String {
        if connected {
            return place
        }
        let shortTime = lastSeen.isEmpty ? "" : TimestampFormatter.short(lastSeen)
        return shortTime.isEmpty ? Copy.Terminal.notConnected : Copy.Terminal.lastSeen(shortTime)
    }

    var place: String {
        switch route {
        case "tailscale": return Copy.Screen.labelViaTailscale
        case "relay": return Copy.Screen.labelViaRelay
        default: return Copy.Screen.labelSameNetwork
        }
    }
}

/// A code drawn here and nowhere else, so nothing of it leaves the Mac.
struct QRCode: Equatable {
    /// Row by row, `true` where it is dark.
    let modules: [[Bool]]

    init?(_ text: String) {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(text.utf8)
        filter.correctionLevel = "M"
        guard let image = filter.outputImage else { return nil }
        let extent = image.extent.integral
        let side = Int(extent.width)
        guard side > 0, extent.height == extent.width else { return nil }
        var pixels = [UInt8](repeating: 0, count: side * side * 4)
        if let source = image.cgImage {
            let drawn = pixels.withUnsafeMutableBytes { bytes -> Bool in
                guard let context = CGContext(data: bytes.baseAddress, width: side, height: side,
                    bitsPerComponent: 8, bytesPerRow: side * 4, space: CGColorSpaceCreateDeviceRGB(),
                    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return false }
                context.draw(source, in: CGRect(x: 0, y: 0, width: side, height: side))
                return true
            }
            guard drawn else { return nil }
        } else {
            CIContext(options: [.useSoftwareRenderer: true]).render(
                image, toBitmap: &pixels, rowBytes: side * 4, bounds: extent,
                format: .RGBA8, colorSpace: CGColorSpace(name: CGColorSpace.sRGB)
            )
        }
        var rows = (0..<side).map { row in (0..<side).map { pixels[(row * side + $0) * 4] < 128 } }
        // A failed Core Image render can leave a uniformly black buffer.
        guard rows.contains(where: { $0.contains(false) }) else { return nil }
        // The generator leaves a light edge; the view draws its own.
        while let first = rows.first, !first.contains(true) { rows.removeFirst() }
        while let last = rows.last, !last.contains(true) { rows.removeLast() }
        let left = rows.compactMap { $0.firstIndex(of: true) }.min() ?? 0
        let right = rows.compactMap { $0.lastIndex(of: true) }.max() ?? 0
        guard right > left, rows.count == right - left + 1 else { return nil }
        modules = rows.map { Array($0[left...right]) }
    }
}
