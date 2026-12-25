import CryptoKit
import DeckelModel
import Foundation

/// Finds what a project offers to check itself with: tests, types, lint and builds, also in folders further down.
struct CheckFinder {
    let root: String
    /// Where installed packages can be when the folder itself has none: the main folder of the repository.
    let mainRoot: String?
    let workspacePath: String

    private static let deepest = 3
    private static let mostFolders = 2000
    static let most = 24
    private static let skipped: Set<String> = [
        "node_modules", "vendor", "target", "build", "dist", "out", "Pods", "Carthage", "DerivedData", "venv", "coverage", "fixtures", "testdata",
        "third_party", "bower_components", "__pycache__",
    ]

    /// Without `git check-ignore`, which the caller asks about the folders that were found.
    func find() -> [GateSpec] {
        folders().flatMap(checks(in:))
    }

    /// Folders with something in them that says how a project is built, the nearest first.
    private func folders() -> [String] {
        let manager = FileManager.default
        var found: [String] = []
        var level = [""]
        var seen = 0
        for depth in 0...Self.deepest {
            var next: [String] = []
            for folder in level {
                seen += 1
                guard seen <= Self.mostFolders, let names = try? manager.contentsOfDirectory(atPath: path(folder)) else { continue }
                if names.contains(where: Self.saysHow) { found.append(folder) }
                guard depth < Self.deepest else { continue }
                next += names.sorted().compactMap { name in
                    guard !name.hasPrefix("."), !Self.skipped.contains(name), !name.contains(".xc") else { return nil }
                    let below = folder.isEmpty ? name : "\(folder)/\(name)"
                    var info = stat()
                    guard lstat(path(below), &info) == 0, info.st_mode & S_IFMT == S_IFDIR else { return nil }
                    // Another repository, or another copy of this one.
                    return manager.fileExists(atPath: path(below) + "/.git") ? nil : below
                }
            }
            level = next
        }
        return found
    }

    private static let manifests: Set<String> = [
        "package.json", "pyproject.toml", "setup.py", "setup.cfg", "pytest.ini", "tox.ini", "requirements.txt", "manage.py", "Cargo.toml", "go.mod",
        "Makefile", "makefile", "GNUmakefile", "Package.swift", "gradlew", "mvnw", "pom.xml", "mix.exs", "Gemfile", "composer.json", "deno.json", "deno.jsonc",
        "pubspec.yaml",
    ]

    private static func saysHow(_ name: String) -> Bool {
        manifests.contains(name) || name.hasSuffix(".xcodeproj") || name.hasSuffix(".sln") || name.hasSuffix(".slnx")
    }

    // MARK: - Files

    private func path(_ relative: String) -> String { relative.isEmpty ? root : "\(root)/\(relative)" }
    private func join(_ folder: String, _ name: String) -> String { folder.isEmpty ? name : "\(folder)/\(name)" }
    private func has(_ relative: String) -> Bool { FileManager.default.fileExists(atPath: path(relative)) }

    /// Installed packages: in the folder, or in the main folder, from where a check gets them.
    private func hasInstalled(_ relative: String) -> Bool {
        has(relative) || mainRoot.map { FileManager.default.fileExists(atPath: "\($0)/\(relative)") } == true
    }

    private func text(_ relative: String) -> String {
        guard let data = FileManager.default.contents(atPath: path(relative)), data.count < 2_000_000 else { return "" }
        return String(decoding: data, as: UTF8.self)
    }

    /// The nearest folder from here up to the root for which something is true.
    private func nearest<Found>(_ folder: String, _ look: (String) -> Found?) -> Found? {
        var folder = folder
        while true {
            if let found = look(folder) { return found }
            if folder.isEmpty { return nil }
            folder = folder.split(separator: "/").dropLast().joined(separator: "/")
        }
    }

    // MARK: - Checks

    private func check(_ folder: String, _ command: String, timeout: Int = 900, preset: GatePreset = .custom, name: String? = nil) -> GateSpec {
        let words = command.split(separator: " ").map(String.init)
        return Self.spec(
            workspacePath: workspacePath, name: (name ?? command) + (folder.isEmpty ? "" : " (\(folder))"), executable: words[0], arguments: Array(words.dropFirst()),
            folder: folder, timeout: timeout, preset: preset
        )
    }

    /// The id comes from what the check is, so that results can be matched to it later.
    static func spec(
        workspacePath: String, name: String, executable: String, arguments: [String], folder: String, timeout: Int, preset: GatePreset
    ) -> GateSpec {
        let place = folder.isEmpty ? "." : folder
        let digest = Array(SHA256.hash(data: Data(([workspacePath, place, executable] + arguments).joined(separator: "\0").utf8)))
        return GateSpec(
            id: digest.withUnsafeBytes { UUID(uuid: $0.loadUnaligned(as: uuid_t.self)) }, workspacePath: workspacePath, name: name, executable: executable,
            arguments: arguments, relativeCWD: place, timeoutSeconds: timeout, preset: preset, isTrusted: true
        )
    }

    private func checks(in folder: String) -> [GateSpec] {
        packageJSON(folder) + python(folder) + swift(folder) + rust(folder) + others(folder) + make(folder)
    }

    private func packageJSON(_ folder: String) -> [GateSpec] {
        guard let manifest = try? JSONSerialization.jsonObject(with: Data(text(join(folder, "package.json")).utf8)) as? [String: Any] else { return [] }
        let scripts = (manifest["scripts"] as? [String: Any] ?? [:]).compactMapValues { $0 as? String }
        let locks = [
            ("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lock", "bun"), ("bun.lockb", "bun"), ("package-lock.json", "npm"),
            ("npm-shrinkwrap.json", "npm"),
        ]
        let program = nearest(folder) { place -> String? in
            let above = place == folder ? manifest : try? JSONSerialization.jsonObject(with: Data(text(join(place, "package.json")).utf8)) as? [String: Any]
            if let named = (above?["packageManager"] as? String)?.split(separator: "@").first.map(String.init), ["npm", "pnpm", "yarn", "bun"].contains(named) {
                return named
            }
            return locks.first { has(join(place, $0.0)) }?.1
        } ?? "npm"

        func run(_ script: String, preset: GatePreset = .custom) -> GateSpec {
            let isShort = script == "test" && program != "bun"
            return check(folder, isShort ? "\(program) test" : "\(program) run \(script)", preset: preset)
        }
        var found: [GateSpec] = []
        if let test = scripts["test"], !test.contains("no test specified") { found.append(run("test", preset: .npmTest)) }
        let types = ["typecheck", "type-check", "types", "check-types", "check:types", "types:check", "tsc"].first { scripts[$0] != nil }
        if let types {
            found.append(run(types))
        } else if has(join(folder, "tsconfig.json")), !text(join(folder, "tsconfig.json")).contains("\"references\""),
                  scripts["build"]?.contains("tsc") != true, hasInstalled(join(folder, "node_modules/.bin/tsc")) {
            found.append(check(folder, "node_modules/.bin/tsc --noEmit", name: "tsc --noEmit"))
        }
        for script in ["lint", "check"] where scripts[script] != nil { found.append(run(script)) }
        if scripts["build"] != nil { found.append(run("build", preset: .npmBuild)) }
        return found
    }

    private func python(_ folder: String) -> [GateSpec] {
        let manifests = ["pyproject.toml", "setup.py", "setup.cfg", "pytest.ini", "tox.ini", "requirements.txt", "requirements-dev.txt", "manage.py"]
        guard manifests.contains(where: { has(join(folder, $0)) }) else { return [] }
        let project = text(join(folder, "pyproject.toml"))
        let environment = [".venv", "venv"].first { hasInstalled(join(folder, "\($0)/bin/python")) }
        func isInstalled(_ program: String) -> Bool { environment.map { hasInstalled(join(folder, "\($0)/bin/\(program)")) } == true }
        let usesUV = has(join(folder, "uv.lock"))
        let python = environment.map { "\($0)/bin/python" } ?? "python3"
        let tests = ["tests", "test"].first { has(join(folder, $0)) }
        let hasTests = tests != nil || (try? FileManager.default.contentsOfDirectory(atPath: path(folder)))?.contains { $0.hasPrefix("test_") && $0.hasSuffix(".py") } == true

        var found: [GateSpec] = []
        let namesPytest = manifests.contains { text(join(folder, $0)).contains("pytest") } || has(join(folder, "pytest.ini")) || has(join(folder, "conftest.py"))
            || tests.map { has(join(folder, "\($0)/conftest.py")) } == true
        if hasTests, isInstalled("pytest") {
            found.append(check(folder, "\(python) -m pytest", name: "pytest"))
        } else if hasTests, namesPytest {
            found.append(check(folder, usesUV ? "uv run pytest" : "\(python) -m pytest", name: "pytest"))
        } else if has(join(folder, "manage.py")) {
            found.append(check(folder, "\(python) manage.py test", name: "manage.py test"))
        } else if hasTests {
            found.append(check(folder, "\(python) -m unittest" + (tests.map { " discover -s \($0)" } ?? ""), name: "unittest"))
        }
        if project.contains("[tool.mypy") || has(join(folder, "mypy.ini")), isInstalled("mypy") {
            found.append(check(folder, "\(python) -m mypy .", name: "mypy"))
        }
        if project.contains("[tool.ruff") || has(join(folder, "ruff.toml")) || has(join(folder, ".ruff.toml")), isInstalled("ruff") {
            found.append(check(folder, "\(python) -m ruff check", name: "ruff check"))
        }
        return found
    }

    private func swift(_ folder: String) -> [GateSpec] {
        var found: [GateSpec] = []
        let package = text(join(folder, "Package.swift"))
        if !package.isEmpty {
            found.append(check(folder, package.contains(".testTarget(") ? "swift test" : "swift build", timeout: 1800, preset: .swiftTest))
        }
        let names = (try? FileManager.default.contentsOfDirectory(atPath: path(folder))) ?? []
        for project in names.filter({ $0.hasSuffix(".xcodeproj") }).sorted().prefix(3) {
            let name = String(project.dropLast(".xcodeproj".count))
            let shared = (try? FileManager.default.contentsOfDirectory(atPath: path(join(folder, "\(project)/xcshareddata/xcschemes")))) ?? []
            let schemes = shared.filter { $0.hasSuffix(".xcscheme") }.map { String($0.dropLast(".xcscheme".count)) }.sorted()
            let scheme = schemes.contains(name) ? name : schemes.first ?? name
            // Building is enough here. Tests of an app start a simulator, or take over the screen.
            let settings = text(join(folder, "\(project)/project.pbxproj"))
            let platform = settings.contains("SDKROOT = macosx") && !settings.contains("SDKROOT = iphoneos") ? "macOS" : "iOS Simulator"
            let arguments = [
                "-quiet", "-project", project, "-scheme", scheme, "-destination", "generic/platform=\(platform)", "build", "CODE_SIGNING_ALLOWED=NO",
            ]
            found.append(Self.spec(
                workspacePath: workspacePath, name: "xcodebuild \(scheme)" + (folder.isEmpty ? "" : " (\(folder))"), executable: "xcodebuild",
                arguments: arguments, folder: folder, timeout: 1800, preset: .xcodebuild
            ))
        }
        return found
    }

    private func rust(_ folder: String) -> [GateSpec] {
        let manifest = text(join(folder, "Cargo.toml"))
        // A member is tested together with its workspace.
        let above = folder.split(separator: "/").dropLast().joined(separator: "/")
        let isMember = !folder.isEmpty && nearest(above) { text(join($0, "Cargo.toml")).contains("[workspace") ? true : nil } == true
        guard !manifest.isEmpty, !isMember else { return [] }
        return [check(folder, manifest.contains("[workspace") ? "cargo test --workspace" : "cargo test", timeout: 1800)]
    }

    private func others(_ folder: String) -> [GateSpec] {
        func here(_ name: String) -> Bool { has(join(folder, name)) }
        var found: [GateSpec] = []
        if here("go.mod") { found.append(check(folder, "go test ./...")) }
        if here("gradlew") { found.append(check(folder, "./gradlew test", timeout: 1800)) }
        if here("mvnw") { found.append(check(folder, "./mvnw test", timeout: 1800)) } else if here("pom.xml") { found.append(check(folder, "mvn test", timeout: 1800)) }
        if here("mix.exs") { found.append(check(folder, "mix test")) }
        if here("Gemfile") {
            if here("spec") { found.append(check(folder, "bundle exec rspec")) } else if here("bin/rails") { found.append(check(folder, "bin/rails test")) }
        }
        if here("composer.json"), hasInstalled(join(folder, "vendor/bin/phpunit")) { found.append(check(folder, "vendor/bin/phpunit", name: "phpunit")) }
        if here("deno.json") || here("deno.jsonc") { found.append(check(folder, "deno test")) }
        if here("pubspec.yaml"), here("test") {
            found.append(check(folder, text(join(folder, "pubspec.yaml")).contains("sdk: flutter") ? "flutter test" : "dart test"))
        }
        let names = (try? FileManager.default.contentsOfDirectory(atPath: path(folder))) ?? []
        if names.contains(where: { $0.hasSuffix(".sln") || $0.hasSuffix(".slnx") }) { found.append(check(folder, "dotnet test", timeout: 1800)) }
        return found
    }

    private func make(_ folder: String) -> [GateSpec] {
        guard let file = ["GNUmakefile", "makefile", "Makefile"].first(where: { has(join(folder, $0)) }) else { return [] }
        let lines = text(join(folder, file)).split(separator: "\n")
        return ["test", "check", "lint"].filter { target in
            lines.contains { $0.wholeMatch(of: /([\w.-]+(?:\s+[\w.-]+)*)\s*::?(?!=).*/)?.1.split(separator: " ").contains(Substring(target)) == true }
        }.map { check(folder, "make \($0)") }
    }
}
