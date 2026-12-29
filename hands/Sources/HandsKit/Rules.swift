import ApplicationServices
import Foundation

/// What the hands never do, whoever asks. The helper has no say in it.
public enum Rules {
    /// Apps that are ALWAYS closed regardless of strictness: passwords, macOS auth prompts,
    /// money/wallets, system UI chrome, and Hypergravity itself.
    private static let hardBlocked: Set = [
        // Passwords and keys
        "com.apple.keychainaccess", "com.apple.passwords", "com.1password.1password", "com.agilebits.onepassword7",
        "com.agilebits.onepassword-osx", "com.bitwarden.desktop", "com.dashlane.dashlanephonefinal", "com.lastpass.lastpass",
        "com.lastpass.lastpassmacdesktop", "org.keepassxc.keepassxc", "in.sinew.enpass-desktop", "in.sinew.enpass-desktop-app",
        "com.nordpass.macos", "me.proton.pass.electron", "me.proton.pass.catalyst", "com.markmcguill.strongbox",
        "com.markmcguill.strongbox.mac", "com.authy.authy-mac", "com.yubico.yubioath", "com.yubico.authenticator",
        "com.apple.securityagent", "com.apple.localauthentication.uiagent", "com.apple.coreservices.uiagent",
        // Money
        "com.apple.wallet", "com.apple.passbook",
        // Core macOS shell and remote screen control
        "com.apple.spotlight", "com.apple.dock", "com.apple.systemuiserver", "com.apple.controlcenter",
        "com.apple.loginwindow", "com.apple.screensharing", "com.apple.remotedesktop", "com.apple.universalcontrol",
    ]

    /// Apps blocked in strict/background mode, but accessible when the user explicitly runs Slingshot in proactive mode.
    private static let strictOnly: Set = [
        // Commands and developer tools
        "com.apple.terminal", "com.googlecode.iterm2", "dev.warp.warp-stable", "dev.warp.warp-preview", "com.mitchellh.ghostty",
        "net.kovidgoyal.kitty", "org.alacritty", "io.alacritty", "com.github.wez.wezterm", "co.zeit.hyper", "org.tabby",
        "com.raphamorim.rio", "com.apple.scripteditor2", "com.apple.automator", "com.apple.shortcuts", "com.apple.dt.xcode",
        "com.microsoft.vscode", "com.microsoft.vscodeinsiders", "com.vscodium", "com.todesktop.230313mzl4w4u92",
        "com.exafunction.windsurf", "dev.zed.zed", "dev.zed.zed-preview", "com.sublimetext.4", "com.panic.nova",
        "com.apple.activitymonitor", "com.apple.console", "com.apple.diskutility", "com.apple.migrateassistant",
        "com.apple.directoryutility", "com.apple.archiveutility", "com.apple.installer",
        // Launchers and automation utilities
        "com.runningwithcrayons.alfred", "com.raycast.macos", "org.hammerspoon.hammerspoon", "com.stairways.keyboardmaestro.engine",
        "com.stairways.keyboardmaestro.editor", "com.hegenberg.bettertouchtool",
        // Other agents and virtual machines
        "com.anthropic.claudefordesktop", "com.openai.codex", "com.google.antigravity",
        "com.utmapp.utm", "com.vmware.fusion", "com.parallels.desktop.console",
    ]

    private static let hardBlockedBeginning = ["net.oovra.hypergravity", "net.oovra.deckel"]
    private static let strictOnlyBeginning = ["com.jetbrains.", "com.google.android.studio", "ai.elementlabs."]

    /// Words in the name of an app that always indicate passwords or money.
    private static let hardBlockedNamed: Set = [
        "bank", "banking", "password", "passwords", "authenticator", "wallet", "keychain", "brokerage", "paypal", "venmo",
        "revolut", "robinhood", "coinbase", "binance", "metamask", "electrum", "ledger",
    ]

    /// Words in the name of an app blocked only in strict/background mode.
    private static let strictOnlyNamed: Set = [
        "terminal", "claude", "codex", "antigravity", "opencode",
    ]

    /// The app that the tests of the hands use. It is one of our own, so it is allowed only when nothing else is.
    public static let testApp = "net.oovra.hypergravity.hands.testapp"

    /// Always-blocked check (passwords, money, macOS auth/chrome, and Hypergravity itself).
    public static func isHardBlocked(id: String, name: String = "") -> Bool {
        let id = id.lowercased()
        if hardBlocked.contains(id) || hardBlockedBeginning.contains(where: id.hasPrefix) { return true }
        let words = name.lowercased().split { !$0.isLetter }.map(String.init)
        return words.contains(where: hardBlockedNamed.contains)
    }

    public static func isNever(id: String, name: String = "") -> Bool {
        if isHardBlocked(id: id, name: name) { return true }
        let id = id.lowercased()
        if strictOnly.contains(id) || strictOnlyBeginning.contains(where: id.hasPrefix) { return true }
        let words = name.lowercased().split { !$0.isLetter }.map(String.init)
        return words.contains(where: strictOnlyNamed.contains)
    }

    public static func isBlocked(id: String, name: String = "", relaxed: Bool) -> Bool {
        relaxed ? isHardBlocked(id: id, name: name) : isNever(id: id, name: name)
    }

    /// Parts of System Settings that decide who may do what on this Mac.
    static let settings = "com.apple.systempreferences"
    private static let closedSettings = [
        "privacy", "security", "passwords", "password", "touch id", "face id", "users", "login", "lock screen", "wallet", "sharing",
        "profiles", "device management", "apple account", "apple id", "family",
    ]

    static func isClosedPart(app: String, title: String) -> Bool {
        guard app.lowercased() == settings else { return false }
        // Between two parts it has no title for a moment.
        let title = plain(title)
        return title.isEmpty || closedSettings.contains { title.contains($0) } || closedTitles.contains { title.contains($0) }
    }

    /// The parts of the settings are small programs of their own, and those know their names in every language.
    private static let closedPrograms: Set = [
        "SecurityPrivacyExtension", "SecurityImprovementsExtension", "PasswordsSettingsExtension", "Touch ID & Password", "LockScreen",
        "LoginItems", "UsersGroups", "AppleIDSettings", "FamilySettings", "ProfilesSettingsExt", "Sharing", "WalletSettingsExtension",
        "ScreenTimePreferencesExtension", "AppExtensionManagement", "SettingsSystemExtensionController",
    ]
    static let closedTitles: Set<String> = titles(of: closedPrograms, in: Locale.preferredLanguages)

    static func titles(of programs: Set<String>, in languages: [String]) -> Set<String> {
        let folder = URL(fileURLWithPath: "/System/Library/ExtensionKit/Extensions")
        return Set(programs.flatMap { program -> [String] in
            guard let bundle = Bundle(url: folder.appending(path: program + ".appex")),
                  let table = bundle.url(forResource: "InfoPlist", withExtension: "loctable").flatMap({ NSDictionary(contentsOf: $0) }) else { return [] }
            return Bundle.preferredLocalizations(from: table.allKeys.compactMap { $0 as? String }, forPreferences: languages).compactMap { language in
                let names = table[language] as? [String: Any]
                return (names?["CFBundleDisplayName"] ?? names?["CFBundleName"]) as? String
            }
        }.map(plain).filter { $0.count > 1 })
    }

    /// Without the wide spaces that keep names such as Touch ID together.
    private static func plain(_ text: String) -> String {
        text.lowercased().replacingOccurrences(of: "\u{a0}", with: " ").trimmingCharacters(in: .whitespaces)
    }

    // MARK: Files

    /// Files that start something when they are opened.
    private static let starting: Set = [
        "app", "command", "tool", "terminal", "workflow", "action", "scpt", "scptd", "applescript", "shortcut", "pkg", "mpkg", "dmg", "iso",
        "prefpane", "saver", "webloc", "inetloc", "fileloc", "mobileconfig", "sh", "zsh", "bash", "jar", "kext", "plugin", "bundle", "appex",
    ]

    /// Whether a file may be opened at all. Which files belong to the work is for the helper to know.
    static func mayOpen(_ path: String) -> Bool {
        let file = URL(fileURLWithPath: path).resolvingSymlinksInPath().standardizedFileURL
        let parts = file.pathComponents
        guard path.hasPrefix("/"), !parts.contains(where: { $0.hasPrefix(".") }), !parts.contains("Library") else { return false }
        guard !starting.contains(file.pathExtension.lowercased()) else { return false }
        // Without an ending macOS looks at the file itself, and a program is started.
        var isFolder: ObjCBool = false
        guard FileManager.default.fileExists(atPath: file.path, isDirectory: &isFolder) else { return false }
        return isFolder.boolValue || !file.pathExtension.isEmpty || !FileManager.default.isExecutableFile(atPath: file.path)
    }

    // MARK: Passwords

    static func isSecret(role: String, subrole: String, name: String, roleDescription: String = "") -> Bool {
        if subrole == kAXSecureTextFieldSubrole { return true }
        if roleDescription.localizedCaseInsensitiveContains("secure") { return true }
        return [kAXTextFieldRole, kAXTextAreaRole, kAXComboBoxRole].contains(role) && isSecretName(name)
    }

    private static let secretToken = try! NSRegularExpression(
        pattern: #"(?<![A-Za-z0-9_-])(?:(?:sk_live_|sk_test_|rk_live_|github_pat_|glpat-|whsec_|npm_|gh[opsu]_|xox[abepr]-)[A-Za-z0-9_-]{6,}|sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}(?![0-9A-Z])|eyJ[A-Za-z0-9_-]{6,}\.eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,})|-----BEGIN [A-Z0-9 ]*PRIVATE KEY"#
    )
    private static let cardCandidate = try! NSRegularExpression(
        pattern: #"(?<![A-Za-z0-9])\d(?:[ -]?\d){12,18}(?![A-Za-z0-9])"#
    )

    /// High-precision check for credential tokens, private keys, JWTs, and Luhn-valid payment card numbers.
    public static func isSecretValue(_ text: String) -> Bool {
        guard text.count >= 10 else { return false }
        let range = NSRange(text.startIndex..., in: text)
        if secretToken.firstMatch(in: text, range: range) != nil { return true }
        return text.count >= 13 && hasCardNumber(text, range: range)
    }

    private static func hasCardNumber(_ text: String, range: NSRange) -> Bool {
        for match in cardCandidate.matches(in: text, range: range) {
            guard let swiftRange = Range(match.range, in: text) else { continue }
            let slice = text[swiftRange]
            let groups = slice.split { $0 == " " || $0 == "-" }
            guard groups.count <= 5, groups.allSatisfy({ $0.count >= 3 }) else { continue }
            let digits = slice.compactMap { $0.asciiValue.flatMap { (48...57).contains($0) ? Int($0 - 48) : nil } }
            guard (13...19).contains(digits.count), !digits.allSatisfy({ $0 == 0 }) else { continue }
            var sum = 0
            var double = false
            for digit in digits.reversed() {
                var value = double ? digit * 2 : digit
                if value > 9 { value -= 9 }
                sum += value
                double.toggle()
            }
            if sum.isMultiple(of: 10) { return true }
        }
        return false
    }

    /// Some fields show what is in them and are still about a secret, as when somebody asked to see the password.
    public static func isSecretName(_ name: String) -> Bool {
        // Some names are written as in a program: newPassword, apiKey.
        var spaced = "", last: Character = " "
        for letter in name {
            if letter.isUppercase, last.isLowercase { spaced += " " }
            spaced.append(letter)
            last = letter
        }
        let name = spaced.lowercased()
        let words = Set(name.split { !$0.isLetter && !$0.isNumber }.map(String.init))
        return !words.isDisjoint(with: secretWords) || secretPhrases.contains(where: name.contains)
    }

    /// Whether a text beside something says that it is a secret, as in "Password:". A whole sentence about passwords does not.
    static func isSecretLabel(_ text: String) -> Bool {
        text.count < 40 && text.split(whereSeparator: \.isWhitespace).count <= 4 && isSecretName(text)
    }

    private static let secretWords: Set = [
        "password", "passwords", "passcode", "passphrase", "pin", "cvc", "cvv", "cvv2", "otp", "passwort", "kennwort", "kennung",
        "contraseña", "senha", "wachtwoord", "lösenord", "hasło", "tan", "ssn", "parola", "heslo", "salasana", "adgangskode", "passord",
        "şifre", "jelszó", "סיסמה", "סיסמא",
    ]
    private static let secretPhrases = [
        "mot de passe", "security code", "card number", "verification code", "one-time code", "one time code", "recovery key",
        "secret key", "api key", "access key", "private key", "social security", "access token", "client secret", "recovery phrase",
        "seed phrase", "パスワード", "密码", "密碼", "비밀번호", "암호", "пароль", "كلمة السر", "كلمة المرور", "mật khẩu", "รหัสผ่าน",
    ]
}
