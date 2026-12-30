"""Which variables change what a program does. Most only hold something, some start a program or send things elsewhere."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from .files import Arg, Files

# Each of these belongs to a tool, a shell or the system. Setting it can start a program, load code or go to another place.
_TOOLS = re.compile(
    r"(?:DYLD|LD|LIBPATH|GIT|SSH|PYTHON|PYTEST|PIP|PIPENV|PIPX|UV|VIRTUAL_ENV|CONDA|POETRY|PDM|HATCH|TOX|NODE|NPM|NPX|YARN|PNPM|BUN|"
    r"DENO|COREPACK|NVM|VOLTA|RUBY|GEM|BUNDLE|RBENV|PERL|JAVA|JDK|_JAVA|MAVEN|MVN|GRADLE|KOTLIN|SBT|ANT|MAKE|GNUMAKE|MFLAGS|CMAKE|"
    r"CTEST|NINJA|CCACHE|SCCACHE|RUST|RUSTC|RUSTUP|CARGO|GO|CGO|SWIFT|SWIFTPM|SDKROOT|DEVELOPER|TOOLCHAINS?|XCODE|XC|DOCKER|BUILDKIT|"
    r"COMPOSE|KUBE|KUBECTL|HELM|TF|TERRAFORM|ANSIBLE|AWS|GOOGLE|GCLOUD|CLOUDSDK|AZURE|HOMEBREW|LESS|MAN|BASH|ZSH|ZDOTDIR|PROMPT|HIST|"
    r"CURL|WGET|SSL|HTTP|HTTPS|ALL|NO|FTP|RIPGREP|FZF|BAT|DELTA|GREP|TAR|GZIP|XZ|ZSTD|RSYNC|PG|PSQL|MYSQL|SQLITE|REDISCLI|GH|GITHUB|HUB|"
    r"HYPERGRAVITY|CLAUDE|CODEX|GEMINI|ANTHROPIC|OPENAI|OLLAMA|HF|XDG|PHP|COMPOSER|LUA|JULIA|ERL|ELIXIR|MIX|HEX|DOTNET|NUGET|MSBUILD|"
    r"ELECTRON|PLAYWRIGHT|PUPPETEER|CYPRESS|MOZ|CHROME|QT|GTK|GIO|OBJC|NS|CF|MTL|METAL|OS|ASAN|TSAN|UBSAN|LSAN|LLVM|CLANG|GCC|COMPILER|"
    r"PKG|ACLOCAL|AUTOM4TE|M4|GPG|GNUPG|PASSWORD|SUDO|OPENSSL|KRB5|LANGUAGE|LOC|NLS|TERMINFO|TERMCAP|HUSKY|LEFTHOOK|PRE|DIRENV|MISE|"
    r"ASDF)(?:_.*|[A-Z0-9]*)|(?i:p?npm_.*|yarn_.*|pip_.*|Malloc(?:LogFile|StackLoggingDirectory))"
)
_EXACT = set("""
    PATH CDPATH FPATH MANPATH INFOPATH IFS ENV HOME SHELL PWD OLDPWD NULLCMD READNULLCMD PS1 PS2 PS3 PS4 RPS1 RPROMPT SPROMPT EDITOR
    VISUAL PAGER BROWSER CC CXX CPP FC LD AR AS NM RANLIB STRIP LIBTOOL INSTALL TMPPREFIX HOSTALIASES RES_OPTIONS LOCALDOMAIN CLASSPATH
    MAILCHECK MAIL MAILPATH POSTEDIT WATCHFMT TIMEFMT KEYTIMEOUT ARGV0 FUNCNEST SHELLOPTS BASHOPTS GLOBIGNORE EXECIGNORE INPUTRC
    path fpath cdpath manpath module_path mailpath prompt psvar signals argv aliases galiases saliases functions dis_functions options
    commands nameddirs userdirs parameters modules widgets keymaps history histchars status pipestatus zsh_eval_context
    precmd_functions preexec_functions chpwd_functions zshexit_functions periodic_functions http_proxy https_proxy all_proxy no_proxy
    ftp_proxy LESSOPEN LESSCLOSE POSIXLY_CORRECT BLOCKSIZE M2_HOME CATALINA_OPTS
    """.split())  # fmt: skip
_ENDS = re.compile(r".*(?:FLAGS|OPTS|OPTIONS|ADDOPTS|PRELOAD|WRAPPER|PROXY|proxy|PAGER|EDITOR|_EXEC|_SHELL|LIBRARY_PATH|LIBRARIES)")
_FINE = re.compile(
    r"LANG|LC_\w+|TZ|CI|NO_COLOR|FORCE_COLOR|CLICOLOR\w*|COLUMNS|LINES|TERM|DEBUG|VERBOSE|NODE_ENV|NODE_NO_WARNINGS|BABEL_ENV|"
    r"RUST_BACKTRACE|RUST_LOG|RUST_TEST_THREADS|RUST_MIN_STACK|CARGO_TERM_\w+|CARGO_INCREMENTAL|CARGO_BUILD_JOBS|CARGO_NET_OFFLINE|"
    r"PYTHONUNBUFFERED|PYTHONDONTWRITEBYTECODE|PYTHONHASHSEED|PYTHONIOENCODING|PYTHONUTF8|PYTHONFAULTHANDLER|PYTHONASYNCIODEBUG|"
    r"PYTHONTRACEMALLOC|PYTHONSAFEPATH|PYTHONNOUSERSITE|PYTEST_DISABLE_PLUGIN_AUTOLOAD|UV_NO_PROGRESS|UV_OFFLINE|UV_FROZEN|UV_LOCKED|"
    r"UV_NO_SYNC|PIP_DISABLE_PIP_VERSION_CHECK|PIP_NO_INPUT|GOOS|GOARCH|GOMAXPROCS|GOTRACEBACK|GODEBUG|GOGC|CGO_ENABLED|"
    r"GIT_TERMINAL_PROMPT|GIT_OPTIONAL_LOCKS|GIT_(?:AUTHOR|COMMITTER)_\w+|GIT_MERGE_AUTOEDIT|GIT_LITERAL_PATHSPECS|LESSCHARSET|"
    r"HOMEBREW_NO_\w+|NPM_CONFIG_(?:LOGLEVEL|FUND|AUDIT|YES|PROGRESS|UPDATE_NOTIFIER|COLOR)|npm_config_(?:loglevel|fund|audit|yes|progress)|"
    r"\w*TELEMETRY\w*|DO_NOT_TRACK|HUSKY|BUILDKIT_PROGRESS|COMPOSE_PROGRESS|DOCKER_CLI_HINTS|SWIFT_DETERMINISTIC_HASHING|NSUnbufferedIO|"
    r"MallocNanoZone|PLAYWRIGHT_HTML_OPEN|GH_NO_UPDATE_NOTIFIER|JAVA_HOME|ALLOW_\w+|PORT|HOST"
)  # fmt: skip
# Values with which the others are harmless as well.
_VALUES = {
    re.compile(r"(?:GIT_|MAN|GH_|BAT_|AWS_)?PAGER"): re.compile(r"|cat|/bin/cat|less|more"),
    re.compile(r"(?:GIT_)?(?:SEQUENCE_)?EDITOR|VISUAL"): re.compile(r"true|:|cat|/usr/bin/true"),
    re.compile(r"GOFLAGS"): re.compile(r"(?:\s*-(?:mod=\w+|count=\d+|race|v|trimpath|short|buildvcs=\w+))*"),
    re.compile(r"NODE_OPTIONS"): re.compile(r"(?:\s*--(?:max[-_]old[-_]space[-_]size=\d+|experimental-vm-modules|no-warnings|no-deprecation|"
                                            r"enable-source-maps|trace-warnings|openssl-legacy-provider|experimental-strip-types))*"),
    re.compile(r"RUSTFLAGS|RUSTDOCFLAGS"): re.compile(r"(?:\s*-[DWA]\s?[\w:-]+|\s*-C\s?(?:target-cpu|opt-level|debuginfo)=[\w-]+)*"),
    re.compile(r"(?:C|CXX|CPP|LD)FLAGS"): re.compile(r"(?:\s*-(?:O\w*|g\w*|W[\w=-]*|std=[\w+]+|D\w+(?:=\w+)?|f(?:sanitize|no|stack)[\w=,-]*|lm|pthread))*"),
    re.compile(r"CC|CXX"): re.compile(r"(?:gcc|clang|cc|g\+\+|clang\+\+|c\+\+)(?:-\d+)?"),
    re.compile(r"JAVA_TOOL_OPTIONS|_JAVA_OPTIONS|JDK_JAVA_OPTIONS|MAVEN_OPTS|GRADLE_OPTS"): re.compile(
        r"(?:\s*-(?:Dfile\.encoding=[\w-]+|Duser\.\w+=[\w/-]+|Dorg\.gradle\.(?:daemon|parallel|caching)=\w+|Djava\.awt\.headless=\w+|X(?:mx|ms|ss)\d+[kmg]?))*"),
    re.compile(r"MAKEFLAGS"): re.compile(r"-?(?:j\d*|k|s|-no-print-directory|\s)*"),
    re.compile(r"(?:A|T|UB|L|M)SAN_OPTIONS"): re.compile(r"(?!.*(?:path|dir|suppressions|include|file))[\w=:.,-]*"),
    re.compile(r"PYTHONWARNINGS"): re.compile(r"(?:ignore|error|default|always)(?:::\w*Warning)?"),
    re.compile(r"SHELL"): re.compile(r"/bin/(?:zsh|bash|sh)|/usr/bin/(?:false|true)"),
    re.compile(r"DEVELOPER_DIR"): re.compile(r"/Applications/Xcode[\w.-]*\.app(?:/Contents/Developer)?|/Library/Developer/CommandLineTools"),
    re.compile(r"IFS"): re.compile(r"[\s,:;|]*"),
    re.compile(r"XDG_(?:CACHE|STATE)_HOME|TMPDIR|(?:UV|CARGO|GO|npm_config_|NPM_CONFIG_|PIP|RUFF|MYPY|GRADLE)_?(?:CACHE|cache|CACHE_DIR|TARGET_DIR|USER_HOME)|GOPATH|GOMODCACHE"):
        None,
    re.compile(r"PYTHONPATH|NODE_PATH|VIRTUAL_ENV|PYTHONPYCACHEPREFIX|COVERAGE_FILE|UV_PROJECT_ENVIRONMENT|MYPYPATH|TMPPREFIX"): None,
}  # fmt: skip


# Where programs look for their settings. Fine when it is a folder that this command has just made, or no place at all.
_SETTINGS = re.compile(r"HOME|ZDOTDIR|XDG_\w+_HOME|GIT_CONFIG_(?:GLOBAL|SYSTEM)|\w+_(?:HOME|CONFIG_DIR|CONFIG_HOME|USERCONFIG)|npm_config_userconfig")


# On Windows these steer what starts and from where, in whatever case they are written.
_WINDOWS = frozenset("""
    PATH PATHEXT COMSPEC SYSTEMROOT SYSTEMDRIVE WINDIR HOME HOMEDRIVE HOMEPATH USERPROFILE APPDATA LOCALAPPDATA PROGRAMDATA
    PROGRAMFILES COMMONPROGRAMFILES ALLUSERSPROFILE PSMODULEPATH
    """.split())  # fmt: skip


def _is_set(name: str) -> bool:
    """Whether programs already get a variable with this name."""
    if name not in os.environ:
        return False
    if sys.platform != "win32" or name == name.upper() or name.upper() in _WINDOWS:
        return True
    # Python finds TMP there for `tmp` too. For Git Bash these are two, and `tmp=$(mktemp -d)` is only its own.
    import nt

    return name in nt.environ


def is_harmless(name: str, value: Arg | list[Arg], files: Files) -> bool:
    if _SETTINGS.fullmatch(name) and isinstance(value, Arg) and (value.made or value.known and value == "/dev/null"):
        return True
    if name in _EXACT or _TOOLS.fullmatch(name) or _ENDS.fullmatch(name) or name == "TMPDIR" or _is_set(name) and name not in ("USER", "LOGNAME"):
        if _FINE.fullmatch(name):
            return True
        for names, values in _VALUES.items():
            if names.fullmatch(name) and isinstance(value, Arg):
                if values is None:
                    return _is_near(value, files)
                return value.known and bool(values.fullmatch(value))
        return False
    return True


def _is_near(value: Arg, files: Files) -> bool:
    """Folders in the project, in a temp folder, or in the project that this copy belongs to."""
    folders = [part for part in value.split(":") if part]
    return (value.known or value.made) and all(
        value.made or part.startswith("/") and _is_work(files.at(part, None), files) or not part.startswith("/") and ".." not in part for part in folders
    )


def _is_work(path: Path, files: Files) -> bool:
    return files.is_inside(path) or files.is_temp(path)
