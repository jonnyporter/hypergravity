import ApplicationServices
import Testing
@testable import HandsKit

@Suite struct RulesTests {
    @Test(arguments: [
        "com.apple.keychainaccess", "com.apple.Passwords", "com.1password.1password", "com.bitwarden.desktop", "com.apple.Terminal",
        "com.googlecode.iterm2", "com.mitchellh.ghostty", "com.apple.dt.Xcode", "com.microsoft.VSCode", "com.jetbrains.intellij",
        "com.apple.ScriptEditor2", "com.apple.shortcuts", "net.oovra.hypergravity.mac", "net.oovra.hypergravity.hands", "net.oovra.deckel",
        "com.apple.loginwindow", "com.apple.SecurityAgent", "com.apple.dock", "com.anthropic.claudefordesktop", "com.openai.codex",
        "com.google.antigravity", "ai.elementlabs.lmstudio",
    ])
    func neverOffers(_ id: String) { #expect(Rules.isNever(id: id)) }

    @Test(arguments: ["First National Bank", "My Wallet", "PayPal", "Company Authenticator", "Password Safe", "Some Terminal", "Claude", "OpenCode"])
    func neverOffersByName(_ name: String) { #expect(Rules.isNever(id: "com.example.app", name: name)) }

    @Test(arguments: [("com.apple.mail", "Mail"), ("com.apple.iWork.Numbers", "Numbers"), ("com.example.food", "Foodbanking"), ("com.apple.finder", "Finder")])
    func offers(_ id: String, _ name: String) { #expect(!Rules.isNever(id: id, name: name)) }

    @Test func aTestSeesNothingButItsApp() {
        let apps = Apps(only: Rules.testApp)
        #expect(!apps.isNever(id: Rules.testApp))
        #expect(!apps.isNever(id: "NET.oovra.Hypergravity.hands.testapp"))
        for id in ["com.apple.finder", "com.apple.mail", "net.oovra.hypergravity.mac", ""] { #expect(apps.isNever(id: id)) }
        #expect(apps.installed(matching: "Mail").isEmpty)
    }

    @Test func theTestAppExistsOnlyInTests() { #expect(Apps().isNever(id: Rules.testApp)) }

    @Test func onlyIsNoWayAroundTheList() {
        #expect(Apps(only: "com.apple.Terminal").isNever(id: "com.apple.Terminal"))
        #expect(Apps(only: "com.example.x").isNever(id: "com.example.x", name: "Some Bank"))
    }

    @Test func thePrivatePartsOfTheSettingsAreClosed() {
        for title in ["Privacy & Security", "Touch ID & Passcode", "Users & Groups", "Passwords", "Lock Screen"] {
            #expect(Rules.isClosedPart(app: "com.apple.systempreferences", title: title))
        }
        #expect(!Rules.isClosedPart(app: "com.apple.systempreferences", title: "Displays"))
        // Between two parts nobody knows which one comes.
        #expect(Rules.isClosedPart(app: "com.apple.systempreferences", title: ""))
        #expect(!Rules.isClosedPart(app: "com.apple.mail", title: "Privacy"))
    }

    /// macOS knows what they are called in every language.
    @Test func thePrivatePartsHaveOtherNamesInOtherLanguages() {
        let german = Rules.titles(of: ["SecurityPrivacyExtension", "UsersGroups", "LockScreen"], in: ["de-AT", "en"])
        #expect(german.isSuperset(of: ["datenschutz & sicherheit", "sperrbildschirm"]))
        #expect(!Rules.closedTitles.isEmpty)
        #expect(!Rules.closedTitles.contains("displays"))
    }

    @Test func opensOnlyFilesThatStartNothing() throws {
        let folder = FileManager.default.temporaryDirectory.resolvingSymlinksInPath().appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: folder.appending(path: ".secret"), withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        for name in ["report.pdf", "script", "start.command", ".secret/key.txt"] { try Data("x".utf8).write(to: folder.appending(path: name)) }
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: folder.appending(path: "script").path)
        try FileManager.default.createSymbolicLink(at: folder.appending(path: "link.pdf"), withDestinationURL: folder.appending(path: "start.command"))
        #expect(Rules.mayOpen(folder.appending(path: "report.pdf").path))
        for name in ["script", "start.command", ".secret/key.txt", "link.pdf", "not there.pdf"] { #expect(!Rules.mayOpen(folder.appending(path: name).path), "\(name)") }
        #expect(!Rules.mayOpen("report.pdf"))
        #expect(!Rules.mayOpen(NSHomeDirectory() + "/Library/Preferences"))
    }

    @Test func onlyWhoSignedItMayStartIt() throws {
        #expect(try Own.team() == nil)
        // Signed by Apple, and by nobody with this name.
        #expect(!Own.isSigned(getpid(), by: "ABCDE12345"))
        #expect(!Own.isSigned(getpid(), by: "X\" or true"))
    }

    @Test(arguments: ["Password", "New password:", "PIN", "CVC", "Security code", "Kennwort", "Mot de passe", "One-time code", "API key", "密码", "newPassword", "apiKey", "סיסמה", "كلمة المرور"])
    func isSecret(_ name: String) { #expect(Rules.isSecretName(name)) }

    @Test(arguments: ["Name", "Shipping address", "Pinned", "Opinion", "Spinning", "Notes", "Tangent", ""])
    func isNoSecret(_ name: String) { #expect(!Rules.isSecretName(name)) }

    @Test func aSentenceAboutPasswordsHidesNothing() {
        #expect(Rules.isSecretLabel("Password:"))
        #expect(!Rules.isSecretLabel("We never ask for your password by mail"))
    }

    @Test func aFieldWithDotsIsSecretWithoutAName() {
        #expect(Rules.isSecret(role: kAXTextFieldRole, subrole: kAXSecureTextFieldSubrole, name: ""))
        #expect(Rules.isSecret(role: kAXTextFieldRole, subrole: "", name: "Password"))
        // A text that only talks about passwords can be read.
        #expect(!Rules.isSecret(role: kAXStaticTextRole, subrole: "", name: "Password"))
    }
}
