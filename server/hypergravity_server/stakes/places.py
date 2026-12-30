"""Which files are special by their name: rules that programs follow, secrets, what runs when it is opened."""

from __future__ import annotations

import re
import sys
import unicodedata

# Whoever writes these decides what a program does later, when nobody looks.
_RULES = {
    "agent": """agents.md agents.override.md claude.md claude.local.md gemini.md warp.md skill.md .claude .codex .gemini .agents
        .agent .hypergravity .antigravity .mcp.json .cursor .cursorrules .windsurf .windsurfrules .clinerules .roo .roorules
        .aider.conf.yml claude_desktop_config.json mcp.json mcp_config.json cline_mcp_settings.json .continue .junie .kiro .amazonq .opencode opencode.json copilot-instructions.md .rules""",
    "git": """.git .gitconfig .gitmodules .gitattributes .githooks .husky .pre-commit-config.yaml lefthook.yml .lefthook.yml
        lefthook.yaml lefthook-local.yml .overcommit.yml .lintstagedrc .lintstagedrc.json .git-credentials""",
    "shell": """.zshenv .zprofile .zshrc .zlogin .zlogout .bash_profile .bash_login .bash_logout .bashrc .profile .kshrc .cshrc
        .tcshrc .login .inputrc .envrc .direnvrc .oh-my-zsh .p10k.zsh config.fish .tmux.conf .screenrc""",
    "start": """launchagents launchdaemons loginitems startupitems crontab cron.d cron.daily cron.hourly periodic sudoers
        sudoers.d authorized_keys .ssh com.apple.loginitems.plist""",
    "editor": """.vscode .idea .zed .fleet .vim .vimrc .gvimrc .exrc .nvimrc .nvim.lua .emacs .emacs.d .dir-locals.el .spacemacs
        .devcontainer devcontainer.json .devcontainer.json""",
    "checks": """.gitlab-ci.yml .circleci .travis.yml .drone.yml jenkinsfile azure-pipelines.yml bitbucket-pipelines.yml
        .buildkite appveyor.yml .appveyor.yml .woodpecker .woodpecker.yml .gitea .forgejo codeowners""",
    "tool": """.npmrc .yarnrc .yarnrc.yml .pnpmfile.cjs pnpmfile.js bunfig.toml .pypirc pip.conf .pip .condarc .cargo .gemrc
        .bundle .mvn .curlrc .wgetrc .netrc .docker .kube .terraformrc ansible.cfg .ansible.cfg .gnupg .aws mise.toml .mise.toml
        .mise .tool-versions .sdkmanrc init.gradle init.gradle.kts gradle-wrapper.properties gradle-wrapper.jar sitecustomize.py
        usercustomize.py .pdbrc .gdbinit .lldbinit .psqlrc .sqliterc .my.cnf .irbrc .pryrc .rprofile .netrwhist""",
}  # fmt: skip
_KIND = {name: kind for kind, names in _RULES.items() for name in names.split()}
_ENDS = {".git": "git", ".code-workspace": "editor", ".pth": "tool", ".lintstagedrc.js": "git"}
_PAIRS = {(".github", "workflows"): "checks", (".github", "actions"): "checks", (".config", "git"): "git",
          (".config", "gh"): "tool", (".config", "fish"): "shell", (".yarn", "releases"): "tool",
          (".yarn", "plugins"): "tool", (".gradle", "init.d"): "tool", (".config", "zed"): "editor",
          (".config", "nvim"): "editor", (".config", "pip"): "tool", (".config", "uv"): "tool",
          (".config", "mise"): "tool", (".config", "direnv"): "shell"}  # fmt: skip

_SECRETS = set("""
    .ssh .gnupg .aws .azure .kube .netrc .npmrc .pypirc .git-credentials .password-store .hypergravity credentials
    credentials.json .credentials.json secrets.json secrets.yml secrets.yaml secrets.toml keychains cookies
    logins.json key4.db wallet.dat .pgpass .my.cnf auth.json .docker .vault-token .terraform.d master.key
    credentials.toml .zsh_history .bash_history .python_history .node_repl_history .psql_history
    """.split()) | {"login data"}  # fmt: skip
_SECRET_PAIRS = {(".config", "gh"), (".config", "gcloud"), (".config", "op"), ("library", "messages"), ("library", "mail"),
                 ("library", "safari"), ("library", "cookies"), ("library", "keychains"), ("library", "containers"),
                 ("library", "group containers"), ("application support", "google"), ("application support", "firefox"),
                 ("application support", "1password"), ("application support", "bitwarden"), ("application support", "arc"),
                 ("application support", "bravesoftware"), ("application support", "com.apple.tcc")}  # fmt: skip
if sys.platform == "win32":
    _KIND |= {"profile.ps1": "shell", "microsoft.powershell_profile.ps1": "shell"}
    _PAIRS |= {("programs", "startup"): "start", ("system32", "tasks"): "start"}
    _SECRETS |= {"consolehost_history.txt"}
    _SECRET_PAIRS |= {("microsoft", "protect"), ("microsoft", "vault"), ("microsoft", "edge"), ("google", "chrome"), ("mozilla", "firefox"),
                      ("bravesoftware", "brave-browser"), ("microsoft", "outlook")}  # fmt: skip
elif sys.platform != "darwin":
    _PAIRS |= {(".config", "autostart"): "start", (".config", "systemd"): "start", ("etc", "systemd"): "start"}
    _SECRET_PAIRS |= {(".config", "google-chrome"), (".config", "chromium"), (".config", "bravesoftware"), (".mozilla", "firefox"),
                      ("share", "keyrings"), (".thunderbird", "profiles.ini")}  # fmt: skip
_SECRET_NAME = re.compile(
    r"\.env(?!\.?(?:example|sample|template|dist|defaults?|test|schema)$)(?:\..+|rc)?|.*\.(?:pem|p12|pfx|p8|keystore|jks|kdbx?|ppk|"
    r"keychain|keychain-db|ovpn|asc)|(?!.*\.pub$)id_(?:rsa|dsa|ecdsa|ed25519).*|.*service[-_]?account.*\.json|.*(?<!public)\.key"
)
_OPENS = re.compile(
    r"\.(?:app|command|tool|sh|zsh|bash|csh|ksh|terminal|workflow|action|scptd?|applescript|osax|m?pkg|dmg|iso|jar|jnlp|pyw?|rb|pl|"
    r"exe|msi|bat|cmd|ps1|vbs|webloc|inetloc|fileloc|ftploc|afploc|url|shortcut|mobileconfig|configprofile|provisionprofile|"
    r"prefpane|saver|plugin|bundle|kext|dext|appex|qlgenerator|safariextz|crx|xpi|vsix|xip|service|desktop|"
    r"sparseimage|sparsebundle|xlsb|iqy|oqy|rqy|dqy|alfredworkflow|kmmacros|playground|cer|crt|der|p12|pfx|ovpn|tblk|rdp|vncloc|mobileprovision|xlsm|xlam|xltm|docm|dotm|pptm|potm)$"
)
_CODE = re.compile(
    r"(?:^|/)(?:cmakelists\.txt|vagrantfile|brewfile|fastfile|dangerfile|makefile|gnumakefile|justfile|rakefile|gemfile|podfile|procfile|dockerfile|jenkinsfile|package\.json|pyproject\.toml|cargo\.toml|setup\.cfg|tox\.ini|(?:docker-)?compose\.ya?ml)$|"
    r"\.(?:py|js|mjs|cjs|jsx|ts|tsx|sh|zsh|bash|rb|pl|php|swift|go|rs|c|cc|cpp|h|m|mm|java|kt|cs|lua|sql|gradle|cmake|mk|ya?ml|plist)$"
)
# What an app only shows. All other kinds of files may do something when they are opened.
_SHOWN = re.compile(
    r"\.(?:pdf|png|jpe?g|gif|webp|hei[cf]|tiff?|bmp|icns|ico|psd|ai|eps|raw|dng|cr2|nef|txt|md|mdx|markdown|rst|tex|log|csv|tsv|xlsx|numbers|docx|odt|ods|odp|rtfd?|pages|pptx|key|epub|mobi|"
    r"json[l5c]?|xml|ya?ml|toml|ini|cfg|diff|patch|zip|gz|tgz|tar|7z|rar|mov|mp4|m4[avb]|mp3|wav|aiff?|flac|ogg|aac|mkv|webm|avi|srt|vtt|ics|vcf|eml|emlx|msg|sqlite3?|db|fig|sketch|xd|drawio|"
    r"af(?:design|photo|pub)|px[dm]|blend|stl|obj|usdz|gl(?:b|tf)|step|3mf|dxf|dwg|[ot]tf|woff2?|ipynb|xcodeproj|xcworkspace|xcresult|trace|swift|[jt]sx?|css|scss|go|rs|c|cc|cpp|h|hpp|mm?|java|kt|cs|sql|lock|gpx|kmz?|mid|band|logicx?)$"
)
_KEY = re.compile(
    r"-----begin |\b(?:sk|pk|rk|ghp|gho|ghs|github_pat|xox[abpr]|akia|asia|aiza|glpat|npm|hf|ya29|eyj)[-_a-z0-9]{12,}|(?:password|passwort|passwd|secret|token|api.?key)\w*\s*[:=]", re.I
)


def fold(text: str) -> str:
    """How a Mac compares names: without case. Invisible signs and other ways to write a letter are gone as well."""
    if text.isascii():
        return text.lower()
    text = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", text).casefold())
    return "".join(c for c in text if unicodedata.category(c) not in ("Cf", "Cc"))


def _parts(path: str) -> list[str]:
    if sys.platform == "win32":  # It also takes AGENTS.md. and AGENTS.md::$DATA for AGENTS.md.
        path = "/".join(part.partition(":")[0].rstrip(". ") or part for part in path.replace("\\", "/").split("/"))
    return [part for part in fold(path).split("/") if part not in ("", ".")]


def rule_of(path: str) -> str:
    """The kind of rule that this file, or a folder it is in, belongs to. Empty for all others."""
    parts = _parts(path)
    for index, part in enumerate(parts):
        if kind := _KIND.get(part) or _PAIRS.get((parts[index - 1] if index else "", part)):
            return kind
        if part.startswith(".git") and part.rstrip(". ") in _KIND:  # Some file systems drop dots and spaces at the end.
            return "git"
        for end, kind in _ENDS.items():
            if part.endswith(end) and (end != ".git" or index < len(parts) - 1):
                return kind
    return ""


def is_secret(path: str) -> bool:
    """Keys, tokens, passwords, and what a person wrote or read in private."""
    parts = _parts(path)
    if not parts or parts[-1].endswith(".pub") or parts[-1] in ("known_hosts", "config") and ".ssh" in parts:
        return False
    if _SECRET_NAME.fullmatch(parts[-1]):
        return True
    return any(p in _SECRETS or (parts[i - 1] if i else "", p) in _SECRET_PAIRS for i, p in enumerate(parts))


def runs_when_opened(name: str) -> bool:
    """A file that starts a program, or leads to one, when somebody opens it."""
    return bool(_OPENS.search(fold(name).rstrip("/ .")))


def is_shown(name: str) -> bool:
    return bool(_SHOWN.search(fold(name).rstrip("/ .")))


def is_code(name: str) -> bool:
    """A file that a program reads to know what to do."""
    return bool(_CODE.search(fold(name)))


def is_personal(text: str) -> bool:
    """A card, a bank account, the number of a person, or the words that open a wallet."""
    for digits in re.findall(r"(?<!\d)(?:\d{4}[ -]?){3}\d{4}(?!\d)|(?<!\d)\d{4}[ -]?\d{6}[ -]?\d{5}(?!\d)", text):
        found = [int(sign) for sign in digits if sign.isdigit()][::-1]
        total = sum(found[::2]) + sum(sum(divmod(2 * one, 10)) for one in found[1::2])  # A card number is known by this sum.
        if total and not total % 10:
            return True
    if re.search(r"(?<!\d)\d{3}[- ]\d{2}[- ]\d{4}(?!\d)|\b[A-Z]{2}\d{2}(?: ?[A-Z\d]{4}){3,7}\b", text):
        return True
    runs = re.findall(r"(?:\b[a-z]{3,8}\b ){11,23}[a-z]{3,8}\b", text[:4000])
    return any(not {"the", "and", "for", "with", "that", "this", "you", "are", "not"} & set(run.split()) for run in runs)


def looks_secret(text: str) -> bool:
    """A key, a password, or more than somebody types into a field."""
    words = re.findall(r"[\w+/=-]{20,}", text)
    is_mixed = any(re.search(r"\d", word) and re.search(r"[a-zA-Z]", word) for word in words)
    return len(text) > 300 or bool(_KEY.search(text)) or is_mixed or is_personal(text)
