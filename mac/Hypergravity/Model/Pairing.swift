import AppKit
import CoreImage.CIFilterBuiltins

/// Where a phone can find this Mac.
struct PairingAddresses: Decodable, Equatable, Sendable {
    let lanURL: String?
    let tailscaleURL: String?
    let relayURL: String?
    let hostname: String

    enum CodingKeys: String, CodingKey {
        case hostname
        case lanURL = "lan_url"
        case tailscaleURL = "tailscale_url"
        case relayURL = "wormhole_url"
    }
}

/// The link a phone reads from the code. The key for the relay never travels over the
/// network, so the helper leaves it out and the app takes it from the settings file.
enum PairingLink {
    static func make(_ addresses: PairingAddresses, _ settings: SavedSettings) -> String {
        var items: [(String, String)] = [
            ("lan", addresses.lanURL ?? ""),
            ("tailscale", addresses.tailscaleURL ?? ""),
            ("token", settings.token),
            ("name", addresses.hostname),
        ]
        if !settings.serverID.isEmpty { items.append(("server_id", settings.serverID)) }
        if let relay = addresses.relayURL, !relay.isEmpty, let room = settings.relayRoom, let key = settings.relayKey {
            items += [("wormhole", relay), ("room", room), ("ekey", key)]
        }
        let query = items.map { "\($0.0)=\(escape($0.1))" }.joined(separator: "&")
        return "hypergravity://pair?\(query)"
    }

    private static let plain = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~/")

    private static func escape(_ text: String) -> String {
        text.addingPercentEncoding(withAllowedCharacters: plain) ?? ""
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
        CIContext(options: [.useSoftwareRenderer: true]).render(
            image, toBitmap: &pixels, rowBytes: side * 4, bounds: extent,
            format: .RGBA8, colorSpace: CGColorSpace(name: CGColorSpace.sRGB)
        )
        var rows = (0..<side).map { row in (0..<side).map { pixels[(row * side + $0) * 4] < 128 } }
        // The generator leaves a light edge; the view draws its own.
        while let first = rows.first, !first.contains(true) { rows.removeFirst() }
        while let last = rows.last, !last.contains(true) { rows.removeLast() }
        let left = rows.compactMap { $0.firstIndex(of: true) }.min() ?? 0
        let right = rows.compactMap { $0.lastIndex(of: true) }.max() ?? 0
        guard right > left, rows.count == right - left + 1 else { return nil }
        modules = rows.map { Array($0[left...right]) }
    }
}
