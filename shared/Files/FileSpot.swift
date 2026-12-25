import SwiftUI

/// A file as something in the app names it: a step, a diff, a failed check, an answer.
struct FileSpot: Hashable, Sendable {
    var path: String
    var line: Int?
    /// What to look for where nobody knows the line, such as the name of a test.
    var word: String?

    init(path: String, line: Int? = nil, word: String? = nil) {
        (self.path, self.line, self.word) = (path, line, word)
    }

    /// Reads "src/dates.py", "src/dates.py:23" and "tests/test_dates.py::test_old_form". Other words are no file.
    init?(_ text: String) {
        let text = text.trimmingCharacters(in: .whitespaces) as NSString
        guard text.length < 400, let found = Self.whole.firstMatch(in: text as String, range: NSRange(location: 0, length: text.length)) else { return nil }
        self.init(found, text)
    }

    private init?(_ found: NSTextCheckingResult, _ text: NSString) {
        func part(_ index: Int) -> String? {
            let range = found.range(at: index)
            return range.location == NSNotFound ? nil : text.substring(with: range)
        }
        guard let path = part(1) else { return nil }
        let line = (part(3) ?? part(4)).flatMap(Int.init), word = part(2)
        guard Self.isFile(path, isSure: line != nil || word != nil) else { return nil }
        // The last name counts: "TestDates::test_old_form".
        self.init(path: path, line: line, word: word?.split(separator: ":").last.map(String.init))
    }

    // MARK: Telling a file from other words

    private static let name = #"(?:~?/|\.{1,2}/)?(?:[\w.@+\[\]-]+/)*[\w.@+\[\]-]+"#
    private static let whole = try! NSRegularExpression(pattern: "^(\(name))(?:::([\\w:]+)(?:\\[.*\\])?)?(?::(\\d+)(?:[:-]\\d+)?|#L(\\d+)(?:-L?\\d+)?)?$")
    private static let inside = try! NSRegularExpression(pattern: "(?<![\\w/.@+:-])(\(name))(?:::([\\w:]*\\w)|:(\\d+)(?::\\d+)?|\", line (\\d+))")

    private static let names: Set<String> = [
        "makefile", "dockerfile", "gemfile", "rakefile", "procfile", "podfile", "license", "readme", ".gitignore", ".gitattributes", ".editorconfig", ".npmrc",
        ".nvmrc", ".prettierrc", ".eslintrc", ".dockerignore",
    ]
    private static let endings: Set<String> = [
        "txt", "csv", "tsv", "lock", "svg", "png", "jpg", "jpeg", "gif", "webp", "ico", "icns", "pdf", "plist", "entitlements", "strings", "xcstrings",
        "pbxproj", "cfg", "conf", "ini", "properties", "gradle", "patch", "diff", "snap", "ipynb", "log", "map", "xcconfig", "storyboard", "xib",
    ]
    /// "console.log" and "process.env" are no files, "logs/build.log" is one.
    private static let doubtful: Set<String> = ["env", "log", "map", "c", "h", "m", "r", "d", "v", "s", "go", "text", "name", "class", "properties", "diff"]
    private static let products: Set<String> = [
        "node.js", "next.js", "vue.js", "react.js", "three.js", "d3.js", "express.js", "nuxt.js", "ember.js", "alpine.js", "chart.js", "backbone.js", "p5.js",
    ]

    private static func isFile(_ path: String, isSure: Bool) -> Bool {
        let file = (path as NSString).lastPathComponent.lowercased(), ending = (file as NSString).pathExtension
        if names.contains(file) || file == ".env" || file.hasPrefix(".env.") { return true }
        guard !ending.isEmpty, file.count > ending.count + 1, !products.contains(file) else { return false }
        if doubtful.contains(ending), !isSure, !path.contains("/") { return false }
        return endings.contains(ending) || CodeLanguage.named(ending) != nil
    }

    // MARK: As a link

    private static let scheme = "hypergravity-file"

    var url: URL? {
        var parts = URLComponents()
        parts.scheme = Self.scheme
        parts.host = "open"
        parts.queryItems = [URLQueryItem(name: "path", value: path), URLQueryItem(name: "line", value: line.map(String.init)), URLQueryItem(name: "word", value: word)]
            .filter { $0.value != nil }
        return parts.url
    }

    init?(_ url: URL) {
        guard url.scheme == Self.scheme, let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems else { return nil }
        func value(_ name: String) -> String? { items.first { $0.name == name }?.value }
        guard let path = value("path") else { return nil }
        self.init(path: path, line: value("line").flatMap(Int.init), word: value("word"))
    }

    /// The same text, in which every place in a file leads there.
    static func linked(_ text: String) -> AttributedString {
        var result = AttributedString(text)
        let letters = text as NSString
        guard letters.length < 60_000 else { return result }
        for found in inside.matches(in: text, range: NSRange(location: 0, length: letters.length)) {
            guard let url = FileSpot(found, letters)?.url, let range = Range(found.range, in: text),
                  let from = AttributedString.Index(range.lowerBound, within: result), let to = AttributedString.Index(range.upperBound, within: result) else { continue }
            result[from..<to].link = url
            result[from..<to].underlineStyle = Text.LineStyle(color: HG.dim)
        }
        return result
    }
}

/// Where names of files lead in a window. Every window has one.
@MainActor @Observable
final class FileDoor {
    @ObservationIgnored var open: (FileSpot, _ isAlone: Bool) -> Void = { _, _ in }

    /// A click with the Command key gives the file a window of its own.
    static var isAlone: Bool {
        #if os(macOS)
        NSEvent.modifierFlags.contains(.command)
        #else
        false
        #endif
    }
}

extension View {
    /// From here on, names of files lead to their pages. Without a door they lead nowhere.
    func opensFiles(_ door: FileDoor?) -> some View {
        environment(door).environment(\.openURL, OpenURLAction { url in
            guard let spot = FileSpot(url) else { return .systemAction }
            door?.open(spot, FileDoor.isAlone)
            return .handled
        })
    }
}

/// The name of a file, which opens it.
struct FileLink<Label: View>: View {
    @Environment(FileDoor.self) private var door: FileDoor?
    @State private var isOver = false

    let spot: FileSpot
    @ViewBuilder let label: Label

    var body: some View {
        if let door {
            Button { door.open(spot, FileDoor.isAlone) } label: { label.underline(isOver) }
                .buttonStyle(.row)
                .onHover { isOver = $0 }
                .accessibilityLabel(Copy.Files.open((spot.path as NSString).lastPathComponent))
                .accessibilityAddTraits(.isLink)
                #if os(macOS)
                .help(spot.path)
                #endif
        } else {
            label
        }
    }
}
