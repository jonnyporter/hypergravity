import Foundation

/// A browser download only. Never pass an unsigned asset to UpdateDelivery.
public struct DesktopRelease: Decodable, Sendable {
    struct Asset: Decodable, Sendable { let name, state: String; let size: Int }
    let tag_name: String
    let prerelease, draft: Bool
    let assets: [Asset]

    public struct Offer: Sendable {
        public let version: String
        private var url: String { "https://github.com/jonnyporter/hypergravity/releases/" }
        fileprivate var name: String { "Hypergravity-" + version + "-macos-arm64.dmg" }
        public var download: URL { URL(string: url + "download/" + version + "/" + name)! }
        public var notes: URL { URL(string: url + "tag/" + version)! }

        public init?(_ version: String, after installed: String) {
            func components(_ v: String) -> [Int]? {
                let parts = v.components(separatedBy: ".")
                guard parts.count == 3, parts.allSatisfy({ part in
                    part.count <= 9 && Int(part).map { $0 >= 0 && String($0) == part } == true
                }) else { return nil }
                return parts.compactMap(Int.init)
            }
            guard let current = components(installed), let next = components(version),
                  current.lexicographicallyPrecedes(next) else { return nil }
            self.version = version
        }
    }

    public func offer(after installed: String) -> Offer? {
        guard !prerelease, !draft, let item = Offer(tag_name, after: installed),
              assets.contains(where: { $0.name == item.name && $0.size > 0 && $0.state == "uploaded" })
        else { return nil }
        return item
    }

    public static func latest(after installed: String) async throws -> Offer? {
        let api = URL(string: "https://api.github.com/repos/jonnyporter/hypergravity/releases/latest")!
        var request = URLRequest(url: api, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 12)
        request.setValue("Hypergravity", forHTTPHeaderField: "User-Agent")
        let session = URLSession(configuration: .ephemeral)
        defer { session.invalidateAndCancel() }
        let (data, response) = try await session.data(for: request)
        guard response.url == api, (response as? HTTPURLResponse)?.statusCode == 200 else {
            throw URLError(.badServerResponse)
        }
        return try JSONDecoder().decode(Self.self, from: data).offer(after: installed)
    }
}
