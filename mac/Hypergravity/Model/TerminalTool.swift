import Foundation

/// `hyg`, which is inside of the app. Installing it puts a link to it where terminals look.
struct TerminalTool: Sendable {
    enum State: Equatable, Sendable {
        case missing
        case installed(String)
        /// Something else has the name.
        case taken(String)
    }

    /// The command in this app.
    let source: String
    /// Folders that terminals look into, the best one first.
    let places: [String]

    static let name = "hyg"

    /// `nil` where the app was built without it.
    static var ofThisApp: TerminalTool? {
        guard let source = Bundle.main.resourceURL?.appending(path: "bin/\(name)").path, FileManager.default.isExecutableFile(atPath: source) else {
            return nil
        }
        let home = NSHomeDirectory()
        return TerminalTool(source: source, places: ["/usr/local/bin", "\(home)/.local/bin", "\(home)/bin", "/opt/homebrew/bin"])
    }

    var state: State {
        for place in places {
            let path = (place as NSString).appendingPathComponent(Self.name)
            if let target = try? FileManager.default.destinationOfSymbolicLink(atPath: path) {
                if target == source { return .installed(place) }
                // A link into an older or moved copy of the app can go.
                if !Self.isOurs(target) { return .taken(path) }
            } else if FileManager.default.fileExists(atPath: path) {
                return .taken(path)
            }
        }
        return .missing
    }

    /// Where it would go: a folder that is there and that needs no password.
    var place: String? {
        places.first { place in
            var isFolder: ObjCBool = false
            return FileManager.default.fileExists(atPath: place, isDirectory: &isFolder) && isFolder.boolValue
                && FileManager.default.isWritableFile(atPath: place)
        }
    }

    /// For whoever has none of the folders, or not the right to write there.
    var command: String { "sudo mkdir -p /usr/local/bin && sudo ln -sf '\(source)' /usr/local/bin/\(Self.name)" }

    func install() throws {
        guard let place, state == .missing else { return }
        remove()
        try FileManager.default.createSymbolicLink(
            atPath: (place as NSString).appendingPathComponent(Self.name), withDestinationPath: source
        )
    }

    /// Takes away the links that lead to Hypergravity, nothing else.
    func remove() {
        for place in places {
            let path = (place as NSString).appendingPathComponent(Self.name)
            guard let target = try? FileManager.default.destinationOfSymbolicLink(atPath: path), Self.isOurs(target) else { continue }
            try? FileManager.default.removeItem(atPath: path)
        }
    }

    private static func isOurs(_ target: String) -> Bool { target.hasSuffix(".app/Contents/Resources/bin/\(name)") }
}
