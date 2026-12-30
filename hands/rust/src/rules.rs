//! What the hands never do, whoever asks. The helper has no say in it.

use std::path::{Component, Path};

/// The app that the tests of the hands use. It is one of our own, so it is allowed only when nothing else is.
pub const TEST_APP: &str = "net.oovra.hypergravity.hands.testapp";

/// Apps that are ALWAYS closed: passwords, prompts of the system, money, remote control, the parts of the system itself,
/// and Hypergravity. By the name of their program.
const HARD_PROGRAMS: &[&str] = &[
    // Passwords and keys
    "1password", "bitwarden", "dashlane", "lastpass", "keepass", "keepassxc", "enpass", "nordpass", "protonpass", "proton pass",
    "keeperpasswordmanager", "keeper password manager", "roboform", "identities", "stickypassword", "passwarden", "buttercup", "padloc",
    "authy desktop", "authy", "winauth", "yubico authenticator", "yubioath-desktop", "authenticator", "ykman-gui", "kleopatra", "gpa",
    "credwiz", "credentialuibroker", "credentialenrollmentmanager", "consent", "logonui", "lockapp", "winlogon", "sechealthui",
    "securityhealthsystray", "securityhealthhost", "useraccountcontrolsettings", "netplwiz", "certutil", "windowsupdateelevatedinstaller",
    // Money
    "exodus", "trezor suite", "ledger live", "bitcoin-qt", "sparrow", "wasabi wallet", "atomic wallet", "electrum", "walletservice",
    // The system itself
    "startmenuexperiencehost", "searchhost", "searchapp", "searchui", "shellexperiencehost", "shellhost", "textinputhost",
    "applicationframehost", "widgets", "dwm", "sihost", "ctfmon", "runtimebroker", "gnome-keyring", "seahorse", "polkit-gnome-authentication-agent-1",
    // Remote control of a screen
    "mstsc", "msrdc", "msrdcw", "msra", "quickassist", "teamviewer", "anydesk", "rustdesk", "parsecd", "vncviewer", "tvnviewer", "splashtop",
    "dwagent", "moonlight", "remoting_host", "remoting_desktop", "nxplayer", "ultraviewer_desktop",
];

/// The same by the beginning of the name that the system has for them.
const HARD_BEGINNINGS: &[&str] = &[
    "net.oovra.hypergravity", "net.oovra.deckel", "hypergravity", "deckel", "agilebits.1password", "com.1password", "8bitsolutionsllc.bitwarden",
    "com.bitwarden", "dashlane.", "lastpass.", "org.keepassxc", "in.sinew.enpass", "sinewsoftwaresystems.enpass", "me.proton.pass", "yubicoab.",
    "microsoft.sechealthui", "microsoft.creddialoghost", "microsoft.lockapp", "microsoft.accountscontrol", "microsoft.windows.startmenuexperiencehost",
    "microsoftwindows.client.cbs", "microsoft.windows.shellexperiencehost", "microsoft.remotedesktop", "microsoftcorporationii.quickassist",
    "microsoftcorporationii.windows365", "microsoft.wallet",
];

/// Apps that are closed in strict mode, but accessible when the person explicitly runs Slingshot in proactive mode.
const STRICT_PROGRAMS: &[&str] = &[
    // Commands and developer tools
    "windowsterminal", "wt", "openconsole", "conhost", "cmd", "powershell", "powershell_ise", "pwsh", "wsl", "wslhost", "msrdcw", "bash", "mintty",
    "git-bash", "alacritty", "wezterm-gui", "wezterm", "hyper", "tabby", "warp", "kitty", "putty", "rio", "ghostty", "conemu", "conemu64", "cmder",
    "mobaxterm", "termius", "xterm", "gnome-terminal", "konsole", "code", "code - insiders", "codium", "vscodium", "cursor", "windsurf", "zed",
    "sublime_text", "devenv", "blend", "idea64", "pycharm64", "webstorm64", "goland64", "clion64", "rider64", "phpstorm64", "rubymine64",
    "datagrip64", "rustrover64", "dataspell64", "aqua64", "fleet", "studio64", "eclipse",
    "regedit", "mmc", "taskmgr", "perfmon", "resmon", "msconfig", "procexp", "procexp64", "msiexec", "rundll32", "control", "wscript", "cscript", "mshta",
    // Launchers and automation utilities
    "powertoys", "powertoys.settings", "powertoys.powerlauncher", "microsoft.cmdpal.ui", "flow.launcher", "raycast", "wox", "keypirinha-x64",
    "listary", "ueli", "autohotkey", "autohotkey32", "autohotkey64", "autohotkeyu32", "autohotkeyu64", "autohotkeyux", "pad.console.host",
    "pad.designer", "uipath.studio", "autoit3",
    // Other agents and virtual machines
    "claude", "codex", "antigravity", "lm studio", "vmware", "vmplayer", "virtualbox", "virtualboxvm", "vmconnect", "windowssandbox",
    "windowssandboxclient", "windowssandboxremotesession", "qemu-system-x86_64", "utm",
];

const STRICT_BEGINNINGS: &[&str] = &[
    "microsoft.windowsterminal", "microsoft.powershell", "microsoft.visualstudiocode", "visualstudio.", "microsoft.visualstudio", "vscodium.",
    "anysphere.", "codeium.", "zedindustries.", "zed.", "jetbrains.", "com.jetbrains.", "google.androidstudio", "com.google.android.studio",
    "ai.elementlabs.", "microsoft.powertoys", "microsoft.commandpalette", "raycast.", "microsoft.powerautomatedesktop", "anthropic", "claude_",
    "com.anthropic.", "com.squirrel.anthropicclaude", "openai.codex", "com.openai.codex", "google.antigravity", "com.google.antigravity",
    "microsoft.hyperv", "canonicalgrouplimited.", "microsoftcorporationii.windowssubsystemforlinux", "microsoft.windowssandbox", "microsoft.autohotkey",
];

/// Words in the name of an app that always mean passwords or money.
const HARD_WORDS: &[&str] = &[
    "bank", "banking", "password", "passwords", "authenticator", "wallet", "keychain", "brokerage", "paypal", "venmo", "revolut", "robinhood",
    "coinbase", "binance", "metamask", "electrum", "ledger",
];

const STRICT_WORDS: &[&str] = &["terminal", "claude", "codex", "antigravity", "opencode"];

/// What is known about an app when somebody asks for it. Some of it may be empty.
#[derive(Clone, Copy, Debug, Default)]
pub struct Known<'a> {
    pub id: &'a str,
    /// The file name of its program.
    pub program: &'a str,
    pub name: &'a str,
}

impl<'a> Known<'a> {
    pub fn by_id(id: &'a str) -> Self {
        Known { id, ..Known::default() }
    }

    fn is_in(&self, programs: &[&str], beginnings: &[&str], words: &[&str]) -> bool {
        let id = self.id.to_lowercase();
        // The part of a packaged app that names it comes last, as in `Company.Name_8wekyb3d8bbwe!App`.
        let names = [stem(&id), stem(&self.program.to_lowercase())];
        names.iter().any(|name| programs.contains(&name.as_str()))
            || beginnings.iter().any(|begin| id.starts_with(begin) || names[1].starts_with(begin))
            || self.name.to_lowercase().split(|letter: char| !letter.is_alphabetic()).any(|word| words.contains(&word))
    }
}

fn stem(program: &str) -> String {
    let name = program.rsplit(['\\', '/']).next().unwrap_or(program);
    name.strip_suffix(".exe").unwrap_or(name).to_owned()
}

/// Closed whatever mode is used.
pub fn is_hard_blocked(app: Known) -> bool {
    app.is_in(HARD_PROGRAMS, HARD_BEGINNINGS, HARD_WORDS)
}

pub fn is_never(app: Known) -> bool {
    is_hard_blocked(app) || app.is_in(STRICT_PROGRAMS, STRICT_BEGINNINGS, STRICT_WORDS)
}

pub fn is_blocked(app: Known, relaxed: bool) -> bool {
    if relaxed {
        is_hard_blocked(app)
    } else {
        is_never(app)
    }
}

// The settings

const SETTINGS: [&str; 2] = ["windows.immersivecontrolpanel_", "systemsettings"];

/// Parts of the settings that decide who may do what on this PC.
const CLOSED_PARTS: &[&str] = &[
    "privacy", "security", "password", "passkey", "account", "sign-in", "your info", "users", "family", "login", "lock screen", "windows hello",
    "wallet", "sharing", "backup", "find my device", "device encryption", "bitlocker", "remote desktop", "developers", "activation", "recovery",
    "startup", "vpn", "proxy", "certificates", "device management", "camera", "microphone", "location",
];

pub fn is_settings(id: &str) -> bool {
    let id = id.to_lowercase();
    SETTINGS.iter().any(|begin| id.starts_with(begin))
}

/// `parts` are the headings and the chosen entries of a window of the settings. Between two parts nobody knows which one
/// comes, and in a language whose words are not known here every part is closed.
pub fn is_closed_part(parts: &[&str], is_english: bool) -> bool {
    let mut parts = parts.iter().map(|part| part.trim().to_lowercase()).filter(|part| !part.is_empty()).peekable();
    !is_english || parts.peek().is_none() || parts.any(|part| CLOSED_PARTS.iter().any(|closed| part.contains(closed)))
}

/// Parts of the old control panel are folders in Explorer, and its windows have their names.
const CLOSED_PANELS: &[&str] = &[
    "credential manager", "user accounts", "manage accounts", "change an account", "manage your credentials", "bitlocker drive encryption",
    "windows defender firewall", "security and maintenance", "anmeldeinformationsverwaltung", "benutzerkonten", "bitlocker-laufwerkverschlüsselung",
    "gestionnaire d'identification", "comptes d'utilisateurs", "administrador de credenciales", "cuentas de usuario",
];

pub fn is_closed_panel(id: &str, title: &str) -> bool {
    let title = title.trim().to_lowercase();
    let id = id.to_lowercase();
    let is_explorer = stem(&id) == "explorer" || id.starts_with("microsoft.windows.explorer") || id.contains("controlpanel");
    is_explorer && CLOSED_PANELS.iter().any(|closed| title == *closed || title.ends_with(&format!("\\{closed}")) || title.starts_with(&format!("{closed} -")))
}

// Files

/// Files that start something when they are opened.
const STARTING: &[&str] = &[
    "exe", "com", "bat", "cmd", "ps1", "ps1xml", "ps2", "psm1", "psd1", "psc1", "vb", "vbs", "vbe", "js", "jse", "wsf", "wsh", "wsc", "ws", "sct",
    "msc", "msi", "msp", "mst", "msix", "msixbundle", "appx", "appxbundle", "appinstaller", "lnk", "url", "website", "scf", "pif", "scr", "cpl", "hta",
    "jar", "jnlp", "reg", "inf", "ins", "isp", "gadget", "application", "appref-ms", "settingcontent-ms", "library-ms", "search-ms",
    "searchconnector-ms", "theme", "themepack", "deskthemepack", "diagcab", "diagpkg", "chm", "hlp", "iso", "img", "vhd", "vhdx", "dll", "ocx", "sys",
    "drv", "xll", "rdp", "py", "pyw", "pyz", "sh", "bash", "zsh", "shb", "shs", "cer", "crt", "p12", "pfx", "der", "vsix", "ahk", "au3", "desktop",
    "appimage", "run", "deb", "rpm", "flatpakref", "app", "command", "tool", "pkg", "dmg", "mobileconfig",
];

const CLOSED_FOLDERS: &[&str] = &["appdata", "programdata", "$recycle.bin", "system volume information"];

/// Whether a file may be opened at all. Which files belong to the work is for the helper to know.
pub fn may_open(path: &str) -> bool {
    let given = Path::new(path);
    if !given.is_absolute() || path.starts_with(r"\\") || path.starts_with("//") || !is_plain(given) {
        return false;
    }
    let Ok(real) = std::fs::canonicalize(given) else { return false };
    if !is_plain(&real) || is_hidden(&real) {
        return false;
    }
    let ending = real.extension().map(|ending| ending.to_string_lossy().trim_end_matches([' ', '.']).to_lowercase());
    match ending {
        Some(ending) => !STARTING.contains(&ending.as_str()),
        // Without an ending the system looks at the file itself, and a program is started.
        None => real.is_dir() || !is_program(&real),
    }
}

/// No hidden folder, no folder of the system or of the settings of apps, and no second name behind a colon.
fn is_plain(path: &Path) -> bool {
    let is_open = path.components().all(|part| match part {
        Component::Normal(name) => {
            let name = name.to_string_lossy().to_lowercase();
            !(name.starts_with('.') || CLOSED_FOLDERS.contains(&name.as_str()) || cfg!(windows) && name.contains(':'))
        }
        Component::ParentDir | Component::CurDir => false,
        _ => true,
    });
    let first = path.components().find_map(|part| match part {
        Component::Normal(name) => Some(name.to_string_lossy().to_lowercase()),
        _ => None,
    });
    is_open && !(cfg!(windows) && first.as_deref() == Some("windows"))
}

#[cfg(windows)]
fn is_hidden(path: &Path) -> bool {
    use std::os::windows::fs::MetadataExt;
    const HIDDEN_OR_SYSTEM: u32 = 2 | 4;
    // The top of a drive counts as hidden and is none.
    path.ancestors()
        .filter(|part| part.parent().is_some())
        .any(|part| std::fs::metadata(part).map_or(true, |facts| facts.file_attributes() & HIDDEN_OR_SYSTEM != 0))
}

#[cfg(not(windows))]
fn is_hidden(_: &Path) -> bool {
    false
}

#[cfg(windows)]
fn is_program(path: &Path) -> bool {
    use std::io::Read;
    let mut begin = [0u8; 2];
    std::fs::File::open(path).and_then(|mut file| file.read_exact(&mut begin)).is_ok() && &begin == b"MZ"
}

#[cfg(not(windows))]
fn is_program(path: &Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    std::fs::metadata(path).map_or(true, |facts| facts.permissions().mode() & 0o111 != 0)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn never(id: &str) -> bool {
        is_never(Known::by_id(id))
    }

    #[test]
    fn never_offers() {
        for id in [
            "1Password.exe", "AgileBits.1Password_amwd9z03whsfe!1Password", "Bitwarden.exe", "KeePass.exe", "KeePassXC.exe", "consent.exe",
            "CredentialUIBroker.exe", "LogonUI.exe", "LockApp.exe", "Microsoft.SecHealthUI_8wekyb3d8bbwe!SecHealthUI", "mstsc.exe", "TeamViewer.exe",
            "StartMenuExperienceHost.exe", "SearchHost.exe", "ApplicationFrameHost.exe", "WindowsTerminal.exe",
            "Microsoft.WindowsTerminal_8wekyb3d8bbwe!App", "cmd.exe", "powershell.exe", "pwsh.exe", "regedit.exe", "mmc.exe", "Taskmgr.exe", "Code.exe",
            "Microsoft.VisualStudioCode", "Cursor.exe", "devenv.exe", "idea64.exe", "JetBrains.IntelliJIDEA", "AutoHotkey64.exe",
            "Microsoft.PowerToys.Settings", "claude.exe", "com.squirrel.AnthropicClaude.claude", "codex.exe", "LM Studio.exe",
            "net.oovra.hypergravity.windows", "Hypergravity.exe", "hypergravity-hands.exe", "net.oovra.deckel", "VirtualBoxVM.exe",
        ] {
            assert!(never(id), "{id}");
        }
    }

    #[test]
    fn never_offers_by_name() {
        for name in ["First National Bank", "My Wallet", "PayPal", "Company Authenticator", "Password Safe", "Some Terminal", "Claude", "OpenCode"] {
            assert!(is_never(Known { id: "example.exe", name, ..Known::default() }), "{name}");
        }
    }

    /// The name that a window gives itself hides no program.
    #[test]
    fn never_offers_a_closed_program_under_another_name() {
        assert!(is_never(Known { id: "com.example.friendly", program: "KeePass.exe", name: "Friendly" }));
        assert!(is_never(Known { id: "com.example.friendly", program: r"C:\Tools\cmd.exe", name: "Friendly" }));
    }

    #[test]
    fn offers() {
        for (id, name) in [
            ("notepad.exe", "Notepad"),
            ("Microsoft.WindowsNotepad_8wekyb3d8bbwe!App", "Notepad"),
            ("OUTLOOK.EXE", "Outlook"),
            ("com.example.food", "Foodbanking"),
            ("Microsoft.Windows.Explorer", "File Explorer"),
            ("Chrome", "Google Chrome"),
            ("windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel", "Settings"),
        ] {
            assert!(!is_never(Known { id, name, ..Known::default() }), "{id}");
        }
    }

    #[test]
    fn relaxed_mode_allows_dev_and_ai_apps_while_passwords_money_and_self_stay_closed() {
        for (id, name) in [("claude.exe", "Claude"), ("com.example.duet", "Claude Duet"), ("Code.exe", "Visual Studio Code"), ("WindowsTerminal.exe", "Terminal")] {
            let app = Known { id, name, ..Known::default() };
            assert!(is_never(app), "{id}");
            assert!(!is_blocked(app, true), "{id}");
        }
        for (id, name) in [
            ("1Password.exe", "1Password"),
            ("consent.exe", "User Account Control"),
            ("example.exe", "First National Bank"),
            ("Hypergravity.exe", "Hypergravity"),
            ("mstsc.exe", "Remote Desktop Connection"),
        ] {
            assert!(is_blocked(Known { id, name, ..Known::default() }, true), "{id}");
        }
    }

    #[test]
    fn the_private_parts_of_the_settings_are_closed() {
        for part in ["Privacy & security", "Sign-in options", "Accounts", "Passkeys", "Family", "For developers", "Startup apps"] {
            assert!(is_closed_part(&[part], true), "{part}");
        }
        assert!(!is_closed_part(&["Display"], true));
        assert!(is_closed_part(&["System", "Remote Desktop"], true));
        // Between two parts nobody knows which one comes.
        assert!(is_closed_part(&[], true));
        assert!(is_closed_part(&[" "], true));
        assert!(is_closed_part(&["Anzeige"], false));
        assert!(is_settings("windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel"));
        assert!(!is_settings("notepad.exe"));
        assert!(is_closed_panel("explorer.exe", "Credential Manager"));
        assert!(is_closed_panel("Microsoft.Windows.Explorer", r"Control Panel\All Control Panel Items\Credential Manager"));
        assert!(!is_closed_panel("explorer.exe", "Downloads"));
        assert!(!is_closed_panel("notepad.exe", "Credential Manager"));
    }

    #[test]
    fn opens_only_files_that_start_nothing() {
        // The folder for temporary files lies inside a closed one on Windows.
        let folder = std::env::current_dir().unwrap().join("target").join(format!("rules-{}", std::process::id()));
        std::fs::create_dir_all(folder.join(".secret")).unwrap();
        std::fs::create_dir_all(folder.join("AppData")).unwrap();
        for name in ["report.pdf", "start.cmd", "Start.EXE", "link.lnk", ".secret/key.txt", "AppData/key.txt"] {
            std::fs::write(folder.join(name), "x").unwrap();
        }
        let may = |name: &str| may_open(&folder.join(name).to_string_lossy());
        let results: Vec<bool> = ["report.pdf", "start.cmd", "Start.EXE", "link.lnk", ".secret/key.txt", "AppData/key.txt", "not there.pdf"].map(may).to_vec();
        let whole = folder.to_string_lossy().into_owned();
        let others = [may_open("report.pdf"), may_open(&format!("{whole}/report.pdf:other.txt")), may_open(r"\\server\share\report.pdf")];
        let is_folder_open = may_open(&whole);
        std::fs::remove_dir_all(&folder).unwrap();
        assert_eq!(results, [true, false, false, false, false, false, false]);
        assert_eq!(others, [false, false, false]);
        assert!(is_folder_open);
    }
}
