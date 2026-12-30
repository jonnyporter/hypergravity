"""The tools of a project: what builds, tests and checks it, packages, containers, and scripts that are looked into.

Tests, builds and checks run code of the project. That is `runs_project`: part of the work as long as nothing from outside
was read. Any other program of the project is only harmless when it can be read, and new code from strangers never is."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from . import code, texts
from .files import NAMES, NUMBER, UNKNOWN, Arg, is_whole
from .options import spec, split
from .shell import Unclear

if TYPE_CHECKING:
    from .programs import Call

# Names of scripts, targets and tasks. The first kind only makes or checks something here.
_GOALS = re.compile(
    r"all|default|help|usage|info|version|tests?|specs?|unit|integration|e2e|smoke|bench|benchmarks?|build|builds|compile|compiled?|assemble|bundle|package|dist|transpile|"
    r"lint|linting|linter|format|formatting|fmt|style|pretty|prettier|check|checks|checkstyle|typecheck|types?|typing|tsc|mypy|ruff|eslint|stylelint|verify|validate|ci|"
    r"coverage|cov|docs?|javadoc|dokka|watch|dev|develop|start|serve|server|preview|storybook|clean|cleanup|distclean|generate|gen|codegen|prepare|precommit|quality|"
    r"analy[sz]e|analysis|size|stats|report|snapshots?|debug|fix|audit|deps|dependencies|dependency|tree|list|tasks|projects|properties|classes|jar|sources|kotlin|java|"
    r"js|ts|css|web|api|app|core|client|main|release|unused|rerun|parallel|spotless|ktlint|detekt|pmd|spotbugs|jacoco|surefire|failsafe|enforcer|apply|resolve|display|updates|notes|routes|test-.*",
    re.I,
)
_STAKES = re.compile(r"publish(?:es|ing)?|deploy(?:s|ment)?|undeploy|upload|push|ship|submit|send|notify|announce|distribute|promote|rollout|sync-prod|prod|production", re.I)
_LOSES = re.compile(r"drop|destroy|wipe|purge|reset|erase|delete|remove|uninstall|truncate|nuke|teardown|down|seed|migrate|rollback|restore|revoke", re.I)


def words_of(name: str) -> list[str]:
    return [word for word in re.split(r"[^A-Za-z0-9]+|(?<=[a-z0-9])(?=[A-Z])", name) if word]


def is_goal(name: str) -> bool:
    """A name that says that something is built or checked, and nothing that would be a stake."""
    if ":" in name and re.fullmatch(r"status|list|help|info|validate|routes|notes|about|stats", name.rsplit(":", 1)[1]):  # db:migrate:status
        return True
    words = words_of(name)
    return any(_GOALS.fullmatch(word) for word in words) and not any(_STAKES.fullmatch(word) or _LOSES.fullmatch(word) for word in words)


# Subcommands. quiet only reads. runs is code of the project. made takes away what can be made again. program runs what was
# built. fetches loads what the project names. new brings in what it did not name before. asks is said as it is.
_LINES = """
cargo | -C@ --manifest-path@ --config! --color= -Z! --locked --offline --frozen -qv
  | quiet tree metadata locate-project version help search pkgid verify-project read-manifest info --list
  | runs build b check c test t clippy fmt bench doc d rustc rustdoc nextest fix llvm-cov miri expand udeps machete audit deny outdated hack insta tarpaulin semver-checks bloat
  | runs package msrv sort careful criterion mutants | fetches fetch update generate-lockfile vendor | made clean | program run r | new add install | edits remove rm init new
  | publishes publish yank | access login logout owner
go | -C@ | quiet version help list doc env | runs build test vet fmt fix generate tool | mod mod work | program run | new get install | made clean | access telemetry
rustup | | quiet show which toolchain target component doc help check | asks update install default override self
swift | | quiet --show-toolchain | runs build test format | package package | program run
docker | -c= --context= -l= -D | quiet ps images inspect stats history version info logs top port diff events search df ls manifest scout | sub network volume image container system context builder
  | compose compose | runs build buildx | fetches pull | exec exec | publishes push | access login logout | deletes rm rmi prune | stops stop kill restart pause | program run start create cp import load
docker-compose | | compose *
gradle gradlew | | gradle *
mvn mvnw mvnd | | maven *
cmake | | cmake *
mdbook | | runs build test | quiet help --version | server serve watch | edits init clean
alembic | -c= -n= -x= --name= --raiseerr --config= | quiet current heads history branches show check --version | asks upgrade downgrade stamp revision merge edit
flask | -A= -e= --app= --env-file= --debug --no-debug | quiet routes --version | program run shell
sqlc | -f= --file= | quiet version vet compile diff | runs generate
xcresulttool | | quiet get version formatDescription graph compare
llvm-profdata | | quiet show | runs merge
ctest | -S! -D! -T! -M! --submit! --build-and-test! --dashboard! --script! --build-run-dir! | runs *
ninja samu | -C@ -f= -j= -l= -k= -d= -t= -vnh --quiet --verbose | targets *
make gmake | | make *
npm | --prefix@ -C@ -w= --workspace= --loglevel= --registry! --userconfig! --globalconfig! --script-shell! --node-options! --cache@ --silent --workspaces -s --include-workspace-root --if-present --ws
  | quiet ls list ll la root prefix bin view info show v outdated explain why query help search doctor fund audit sbom ping diff pack docs repo bugs | quiet -v --version
  | script run run-script rum urn | goal test t tst start stop restart | exec exec x | fetches ci clean-install | install install i add in isntall update up upgrade | edits uninstall remove rm un r unlink dedupe prune version pkg init shrinkwrap rebuild link
  | publishes publish unpublish deprecate dist-tag | access login logout adduser token owner access team org hook profile whoami star | setting config set get c cache
pnpm | --filter= -F= -C@ --dir@ --registry! --config.= --loglevel= --reporter= --workspace-concurrency= --silent -rwsD --recursive --workspace-root --parallel --stream --no-bail --if-present --aggregate-output --color --no-color --offline
  | quiet ls list ll la root bin view info show outdated why help licenses audit doctor -v --version | script run run-script | goal test t start | exec exec dlx
  | fetches fetch | install install i add update up upgrade | edits remove rm uninstall un unlink dedupe prune init import rebuild link patch patch-commit | publishes publish deploy | access login logout | setting config set get store env setup self-update | bare *
yarn | --cwd@ --registry! --silent -s --verbose --json --offline | quiet list info why outdated licenses audit bin help versions config --version -v | script run | goal test start | exec exec dlx | workspace workspace
  | workspaces workspaces | install install add up upgrade | edits remove init dedupe link unlink version cache plugin constraints | publishes publish npm | access login logout | setting set policies global | bare *
bun | --cwd@ --filter= --silent --bun -b | quiet pm why outdated info --version -v | runs test build | script run | exec x exec | install install i add update ci | edits remove rm link unlink init patch | publishes publish | program repl create upgrade | bare *
npx bunx pnpx | | exec *
turbo | --filter= -F= --cwd@ --concurrency= --output-logs= --log-order= --log-prefix= --cache-dir@ --api! --token! --team= --force --no-cache --continue --parallel --dry-run? --graph? --affected --ui= --env-mode= | quiet ls query info scan bin config | tasks run watch | access login logout link unlink | edits prune gen | tasks *
nx | --base= --head= --files= --projects= -p= --exclude= --configuration= -c= --target= -t= --targets= --parallel= --skip-nx-cache --all --verbose --nx-bail --output-style= | quiet show graph list report format:check print-affected --version | nx run-many affected run | made reset | runs lint test build e2e typecheck format:write sync:check sync | program serve start generate g migrate add init connect release exec
lerna | --scope= --concurrency= --ignore= --since= --stream --parallel --no-bail | quiet ls list ll la changed diff info | tasks run | publishes publish version | edits clean bootstrap link | exec exec
deno | | quiet info doc types --version | runs test check lint fmt bench coverage compile | made clean | program run repl task serve | new add install cache | publishes publish deploy
uv | --directory@ --project@ --index! --default-index! --index-url! --extra-index-url! --find-links! --config-file! --color= -qvn --quiet --verbose --offline --no-progress --no-config --no-cache --native-tls
  | quiet tree version help export python self --version | uvrun run | exec tool x | pip pip | fetches sync lock | new add | edits remove init venv cache | runs build format | publishes publish | access auth
uvx pipx | | uvx *
poetry | -C@ --directory@ -P@ --project@ --no-interaction -nvq --no-ansi --no-plugins --no-cache
  | quiet show check env about help list search export --version version debug | exec run | fetches install lock sync update | new add | edits remove init new cache | runs build | publishes publish | setting config source self
pipenv | | quiet graph check --version --venv --where --py | exec run | fetches sync lock | install install | edits uninstall clean | program shell
pdm rye hatch | | quiet info list show --version | exec run | fetches install sync lock | runs build test check fmt lint | new add | edits remove | publishes publish
pip pip3 | --python= --disable-pip-version-check --no-input --require-virtualenv -qv --index-url! --extra-index-url! -i! --find-links! -f! --trusted-host! --proxy!
  | quiet list show freeze check help inspect debug index --version | pipinstall install | edits uninstall | new download wheel | made cache | setting config
brew | | quiet list ls info deps uses leaves outdated config doctor search desc cat formulae casks commands log audit style tap-info options missing livecheck home --version --prefix --cellar --cache --repository --caskroom --env shellenv which-formula
  | services services | asks install upgrade uninstall reinstall remove rm link unlink cleanup autoremove update tap untap pin unpin analytics tests postinstall bundle edit create extract developer
gem | | quiet list search info environment env outdated specification contents dependency which help --version sources | new install update fetch | edits uninstall cleanup build pristine | publishes push yank | access signin signout owner
bundle bundler | --gemfile= | quiet list info show outdated check doctor platform env licenses help --version -v version viz | exec exec | fetches install lock cache package update | new add | edits remove clean binstubs init pristine | setting config | program console open
composer | -d@ --working-dir@ -nqv --no-interaction --ansi --no-ansi --no-plugins --no-scripts
  | quiet show info outdated why depends why-not prohibits licenses diagnose about check-platform-reqs status validate audit fund search browse --version -V help list suggests | runs dump-autoload dumpautoload | fetches install update reinstall
  | new require create-project | edits remove init bump clear-cache | script run run-script | exec exec | setting config global self-update | bare *
gh | -R= --repo= | gh *
terraform tofu | -chdir@ | quiet version providers graph show output fmt validate state workspace | fetches init plan get | asks apply destroy import taint untaint force-unlock login logout
kubectl | -n= --namespace= --context= -o= --output= -l= --kubeconfig! | kube get describe logs top version explain api-resources api-versions cluster-info diff auth config events | asks apply delete create edit patch replace scale rollout exec run cp drain cordon label annotate expose set port-forward proxy
xcodebuild | | xcode *
xcrun | | xcrun *
simctl | | quiet list getenv help appinfo listapps get_app_container | runs boot shutdown bootstatus install launch terminate uninstall openurl addmedia io ui status_bar location create clone push privacy | simspawn spawn | deletes erase delete
dotnet | | quiet --info --list-sdks --version list | runs build test format msbuild pack restore | made clean | program run watch ef publish | new add tool new | publishes nuget
mix | | runs compile test format credo dialyzer docs deps.get xref | publishes hex.publish | program run phx.server ecto.migrate ecto.reset
flutter dart | | quiet --version doctor devices config channel info | runs analyze test build format compile gen-l10n pub fix | made clean | program run | publishes publish
rake | | targets *
artisan | | artisan *
rails | | rails *
manage.py | | manage *
pre-commit | | runs run validate-config validate-manifest | fetches autoupdate install-hooks | setting install uninstall | made clean gc
mkdocs hugo | * -f< --config-file< -s@ --source@ -d@ --destination@ -b= --baseURL= -e= --environment= --config! --themesDir! -t= --theme= | quiet version env config list get-deps | runs build * server serve | publishes gh-deploy deploy | edits new
fastlane | | asks *
twine | | runs check | publishes upload register
""".strip()  # fmt: skip
# Tools that check, test, build or format, and always the same: they run what the project says.
_RUNS = set("""
    pytest py.test tox nox coverage ruff black isort mypy pyright basedpyright flake8 pylint pyflakes pycodestyle pydocstyle bandit vulture autoflake pyupgrade ty pyre djlint
    codespell interrogate sphinx-build pdoc cython cibuildwheel jest vitest mocha ava tap c8 nyc karma playwright cypress eslint oxlint biome prettier stylelint tsc vue-tsc
    tsup rollup webpack esbuild parcel swc babel postcss sass tailwindcss svelte-check astro vite next nuxt knip depcheck madge size-limit markdownlint markdownlint-cli2
    cspell textlint remark typedoc api-extractor publint attw syncpack commitlint standard xo tsd c++ g++ gcc cc clang clang++ clang-format clang-tidy cppcheck cpplint meson bazel
    bazelisk buck2 rustfmt golangci-lint staticcheck gofmt goimports gofumpt govulncheck gosec gotestsum mockgen buf protoc swiftc swiftlint swiftformat swift-format xcbeautify
    xcpretty javac kotlinc ktlint detekt scalac sbt rspec rubocop standardrb steep srb brakeman reek erb erb_lint haml-lint phpunit pest phpstan psalm php-cs-fixer pint phpcs phpcbf
    rector infection deptrac busted luacheck stylua selene zig gleam vale lychee sips sphinx-autobuild unittest ditaa asciidoctor helm-docs tflint kubeconform hadolint dotenv-linter
    checkov dprint taplo nbqa lizard vitepress docusaurus redocly spectral radon mdformat doctest graphviz ajv jsonlint htmlhint html-validate linkinator lighthouse pa11y react-scripts ng
    vue-cli-service expo-doctor storybook build-storybook c++filt actool ibtool momc xctest jacococli nm otool lipo strip ar ranlib libtool install_name_tool dsymutil
""".split())  # fmt: skip
_PUBLISH = re.compile(r"(?:gh-)?deploy|publish|push|upload|release|login|link|open|ui|show-report|codegen|create|init|add|remote|--ui|--host|--open")
_CODE_OPTIONS = re.compile(
    r"--?(?:\w+-)*(?:config\w*|setup\w*|plugins?|require|import|loader|preload|script\w*|exec\w*|cmd|command|hooks?|preset|reporters?|formatter|resolver|transform\w*|runner|env-file|"
    r"rules-?dir|manifest-path|settings|init-script|rcfile|include|load|parser|processor|resolve-plugins-relative-to|r|p|c|I|e)"
)
# Options with which a compiler or a tool starts a program that the command names, loads code, or goes to another server.
_RISKY = re.compile(
    r"-(?:exec|toolexec|vettool|extld\w*|wrapper|specs|B|fplugin\w*|load|plugin|ld-path|fuse-ld|Xlinker|javaagent\S*|agentpath\S*|agentlib\S*|processor\w*|J\S*|Xplugin\S*|load-plugin-\w+|"
    r"tools-directory|overlay|modfile)(?:=.*)?|--(?:linker|exec|command|remote\S*|build-tool\S*|registry|index-url|extra-index-url|proxy|token|api-key|"
    r"trace-uploads|use-ld|python-executable|pythonpath|python-path|toolchain-dir|sysroot-exec|plugin-path|pid-exec|browser-path|watch-exec|on-success|on-failure|post-build|pre-build|globalPrefix)(?:=.*)?|-(?:C|-codegen)=?(?:linker|link-args?|ar)=.*|linker=.*|"
    r".*-extld.*|.*-javaagent.*|-D(?:maven\.ext|exec\.|org\.gradle\.(?:jvmargs|java\.home)|java\.(?:security|library)|jvmArgs?|argLine).*"
)


def _read_table() -> dict[str, tuple[str, dict[str, str]]]:
    tools: dict[str, tuple[str, dict[str, str]]] = {}
    for line in re.split(r"\n(?!\s)", _LINES):
        names, options, *kinds = (part.strip() for part in " ".join(line.split("\n")).split("|"))
        found = {word: kind for kind, *words in map(str.split, kinds) for word in words}
        tools.update(dict.fromkeys(names.split(), (options, found)))
    return tools


_TOOLS = _read_table()


# Arguments


def check(call: Call, args: list[Arg]) -> None:
    """What every tool that runs code of the project has to keep to: no code from elsewhere, and no command among its options."""
    files, folder = call.walk.files, call.state.folder
    before = ""
    for arg in args:
        if _RISKY.fullmatch(arg):
            raise Unclear("unknown_option", arg)
        name, has_value, _ = arg.partition("=") if arg.startswith("-") else ("", "", "")
        value = arg.rest(len(name) + 1) if has_value else arg
        if not value.known and not value.safe and not value.made:
            raise Unclear("unknown_value", arg)
        if (name or before) in ("-o", "--output", "--outfile", "--out-file", "--output-file") and folder and value and (folder / value).is_file():
            call.write(value)
        if re.fullmatch(r"/dev/(?:null|std(?:in|out|err))|/[^/]+/i?", value) and not os.path.isdir(value):  # nothing, or a pattern such as /name/
            continue
        if re.match(r"(?:\w+=)?(?:/|~|\.\.(?:/|$)|file:)", value) or "/../" in value or is_whole(value):
            path = files.at(re.sub(r"^\w+=|^file:(?://)?", "", value), folder)
            option = name or before
            is_code = bool(_CODE_OPTIONS.fullmatch(option)) or path.suffix in (".js", ".mjs", ".cjs", ".ts", ".py", ".rb", ".php", ".gradle", ".cmake", ".so", ".dylib", ".jar")
            if not files.is_inside(path) and not (files.is_temp(path) and not is_code) and not _is_system(path):
                raise Unclear("unknown_option", arg)
        elif re.match(r"\w[\w+.-]*://", value) and not re.match(r"https?://(?:localhost|127\.0\.0\.1)[:/]", value):
            raise Unclear("unknown_option", arg)
        before = arg if arg.startswith("-") and not has_value else ""


def _is_system(path: Path) -> bool:
    if os.name == "nt":
        return bool(re.match(r"[a-z]:/(?:windows|program files(?: \(x86\))?)/", path.as_posix(), re.I))
    return bool(re.match(r"/(?:usr/(?:lib|include|share)|System/Library|Applications/Xcode[^/]*\.app|Library/Developer|opt/homebrew|usr/local/(?:opt|include|lib|Cellar))/", str(path)))


def runs(call: Call, name: str = "", args: list[Arg] | None = None) -> None:
    """Builds, tests or checks the project, with whatever code that includes."""
    check(call, call.args if args is None else args)
    if call.state.folder is None:
        raise Unclear("unknown_folder", call.where)
    call.fact("runs_project", name or call.name)


def _tool(call: Call) -> Arg | None:
    options, kinds = _TOOLS[call.name]
    if set(kinds) == {"*"}:
        return _KINDS[kinds["*"]](call, "", call.args)
    if call.args and call.args[0].startswith("+") and call.name == "cargo":
        call = replace(call, args=call.args[1:])
    given = split(call.args, spec(options + " -h --help", call.name in ("terraform", "tofu")), call.walk.files, call.state.folder, stops=True) if not (
        call.args and call.args[0] in kinds) else None  # fmt: skip
    rest = given.rest if given else call.args
    if given:
        places = [value for name, value in given.options if given.kinds.get(name) == "@" and value is not None]
        for place in places:
            call.must_be_near(place)
            folder = None if place.made or not place.known else call.walk.files.at(place, call.state.folder)
            call = replace(call, state=replace(call.state, folder=folder.parent if folder and folder.suffix == ".toml" else folder))
        if any(re.match(r"-F|--filter|-w|--workspace|-r|--recursive", name) for name, _ in given.options):
            call = replace(call, env={**call.env, "\0elsewhere": Arg("yes")})
    if not rest:
        if kinds.get("*") == "runs":
            return runs(call, call.name, [])  # type: ignore[func-returns-value]
        if call.name in ("yarn", "bundle"):  # Without a word they install what the project names.
            call.fact("fetches", call.name)
        elif call.name in ("bun", "node", "deno", "pipenv") or given and not given.options:
            return None
        return None
    action, args = rest[0], rest[1:]
    if not action.known:
        raise Unclear("unknown_value", call.where)
    kind = kinds.get(action) or kinds.get("*")
    if kind is None:
        raise Unclear("unknown_option", f"{call.name} {action}")
    if args and args[0] in ("--help", "-h") and kind != "exec":
        return None
    return _KINDS[kind](call, str(action), args)


def _quiet(call: Call, action: str, args: list[Arg]) -> Arg | None:
    if call.name == "cargo" and action == "search" or call.name in ("npm", "pnpm") and action in ("view", "info", "show", "v", "outdated", "audit", "search", "ping"):
        call.fact("fetches", call.name)
    if call.name == "go" and action == "env" and any(arg in ("-w", "-u") for arg in args) or call.name == "npm" and action == "audit" and "fix" in args:
        raise Unclear("unknown_option", call.where)
    if call.name in ("rustup", "uv", "yarn", "poetry", "gem", "terraform", "tofu", "brew", "docker", "bun") and args and re.fullmatch(
            r"install|uninstall|add|remove|rm|set|unset|update|upgrade|use|link|--add|--remove|--clear-all|new|delete|push|mv|replace-provider|pin|prune|dir|off|on|cache|migrate|trust|untrusted", args[0]):  # fmt: skip
        raise Unclear("unknown_option", call.where)
    check(call, [arg for arg in args if not re.match(r"[\w./-]*[\w]\.[\w]", arg)])
    if call.name == "go" and action == "list" and not any(re.match(r"--?(?:f|json)\b", arg) for arg in args):
        return NAMES  # of packages, none can begin with a dash
    return UNKNOWN


def _runs(call: Call, action: str, args: list[Arg]) -> None:
    if call.name == "cargo" and any(re.match(r"--config\b|-Z", arg) for arg in args[: args.index("--") if "--" in args else None]):
        raise Unclear("unknown_option", call.where)
    if call.name == "go":
        for index, arg in enumerate(args[:-1]):
            if action == "build" and arg == "-o" and args[index + 1].known and call.state.folder:
                call.walk.files.built.add(call.walk.files.at(args[index + 1], call.state.folder))
        for index, arg in enumerate(args):
            if (match := re.match(r"--?(\w+)=?", arg)) and re.fullmatch(r"o|cpuprofile|memprofile|blockprofile|mutexprofile|trace|outputdir|coverprofile", match[1]):
                call.write(arg.rest(match.end()) if "=" in arg else args[index + 1] if index + 1 < len(args) else Arg(""))
        if action == "tool" and args and args[0] not in ("cover", "nm", "objdump", "pprof", "vet", "trace", "buildid", "addr2line", "covdata", "dist", "test2json", "api"):
            raise Unclear("unseen_code", call.where)
    if call.name in ("docker",) and (any(arg.startswith(("--push", "--output", "-o", "--secret", "--ssh", "--allow", "--entitlements")) for arg in args)
                                     or action == "buildx" and args[:1] and args[0] not in ("build", "ls", "du", "inspect", "version", "bake")):  # fmt: skip
        raise Unclear("unknown_option", call.where)
    if call.name in ("dart", "flutter") and action == "pub" and args[:1] and args[0] not in ("get", "deps", "outdated"):
        raise Unclear("unknown_option", call.where)
    runs(call, f"{call.name} {action}".strip(), args)


def _made(call: Call, action: str, args: list[Arg]) -> None:
    check(call, args)
    call.walk.effects.add("deletes", call.name, call.where, "cache", is_kept=True)


def _program(call: Call, action: str, args: list[Arg]) -> None:
    """Runs a program of the project. What it does isn't known, only that it says how it is used."""
    if any(arg in ("--help", "--version", "--dry-run", "--args=--help") for arg in args[-2:]) and call.state.folder:
        runs(call, call.where, [])
        return
    raise Unclear("unseen_code", call.where)


def _fetches(call: Call, action: str, args: list[Arg]) -> None:
    """Loads what the project already names, and may build it."""
    check(call, args)
    call.fact("fetches", f"{call.name} {action}")


def _kube(call: Call, action: str, args: list[Arg]) -> None:
    """Asks a cluster. What it keeps secret comes out as well, and config is the file with the ways in."""
    if action == "config":
        if not args or args[0] not in ("view", "get-contexts", "current-context", "get-clusters", "get-users") or "--raw" in args:
            call.fact("gives_access" if "--raw" in args else "changes_setting", "kubectl config", "secret" if "--raw" in args else "")
    elif action == "get" and any(re.fullmatch(r"(?:[\w,]+,)?secrets?(?:[,/].*)?", arg) for arg in args) and any(re.match(r"-o|--output|--template", arg) for arg in call.args):
        call.fact("gives_access", "kubectl get secret", "secret")
    _fetches(call, action, args)


def _sim_spawn(call: Call, action: str, args: list[Arg]) -> Arg | None:
    """A program in a simulator still sees the files of this Mac."""
    words = [arg for arg in args if not arg.startswith("-")]
    if len(args) > 1 and args[1] in ("log", "launchctl", "notifyutil", "defaults") and words[2:3] and words[2] not in ("config", "erase", "write", "delete", "import", "submit", "load", "bootstrap"):
        return runs(call, "simctl spawn", args)  # type: ignore[func-returns-value]
    raise Unclear("unseen_code", call.where)


def _new(call: Call, action: str, args: list[Arg]) -> None:
    names = [arg for arg in args if not arg.startswith("-")]
    if call.name == "go" and action == "install" and all(arg.startswith("./") or arg in (".", "...") for arg in names):
        return runs(call, "go install", args)
    if call.name == "cargo" and action == "install" and any(arg == "--path" for arg in args) and len(names) == 1:
        call.must_be_near(names[0])
        return runs(call, "cargo install", args)
    return call.fact("runs_unknown", " ".join(names) or call.name, "package")


def _install(call: Call, action: str, args: list[Arg]) -> None:
    """npm install and the like: without a name what the project says, with a name something new."""
    if any(re.match(r"--registry|--global$|-g$|--prefix|--location|--userconfig", arg) for arg in args):
        raise Unclear("unknown_option", call.where)
    names = [arg for arg in args if not arg.startswith("-")]
    if names and not action.startswith("up"):
        call.fact("runs_unknown", " ".join(names), "package")
    else:
        _fetches(call, action, args)


def _pip_install(call: Call, action: str, args: list[Arg]) -> None:
    given = replace(call, args=args).split("-qUvI -r< -c< -e= -t@ --requirement< --constraint< --editable= --upgrade --no-deps --no-cache-dir --pre --force-reinstall --dry-run --quiet --no-build-isolation "
                                           "--no-input --user --prefer-binary --only-binary= --no-binary= --progress-bar= --upgrade-strategy= --break-system-packages --group= --system --python=")  # fmt: skip
    names = [one for one in given.rest if not re.match(r"\.(?:$|/|\[)", one)]
    if given.has("--break-system-packages", "--user", "--system"):
        call.fact("changes_setting", "python")
    # Only a fresh project environment, never the system interpreter.
    commands = call.walk.effects.commands
    if names == ["pytest"] and call.name == "pip" and call.state.folder and len(commands) >= 2:
        program = commands[-1][0]
        if program and re.fullmatch(r"(?:\./)?\.venv/bin/pip" if os.name != "nt" else r"(?:\./)?\.venv/(?:bin|scripts)/pip(?:\.exe)?", program, re.I if os.name == "nt" else 0) and not os.path.lexists(call.state.folder / ".venv"):
            if commands[-2] in (["python3", "-m", "venv", ".venv"], *([["python", "-m", "venv", ".venv"]] if os.name == "nt" else []), ["uv", "venv"], ["uv", "venv", ".venv"]):
                names = []
    if names and not given.has("--dry-run") and not all(re.fullmatch(r"(?:pip|setuptools|wheel|build)(?:[<>=~!][\w.<>=,]*)?", one) for one in names):
        call.fact("runs_unknown", " ".join(names), "package")
    for one in given.values("-e", "--editable"):
        if "://" in one or not one.known:
            raise Unclear("unknown_option", one or call.where)
        call.must_be_near(Arg(re.sub(r"\[.*$", "", one)))
    for one in given.values("-r", "--requirement"):
        if one.known and re.search(r"^\s*(?:-i|--(?:extra-)?index-url|--find-links|-f|--trusted-host)\b", call.text_of(one), re.M):
            raise Unclear("unknown_option", one)
    call.fact("fetches", "pip")


def _edits(call: Call, action: str, args: list[Arg]) -> None:
    """Changes the list of packages, which is a file that Git has."""
    if any(arg in ("-g", "--global") for arg in args) or call.name in ("gem", "pip", "pip3") and action == "uninstall" or action in ("rebuild", "link", "plugin", "patch-commit"):
        raise Unclear("unknown_option", call.where)
    check(call, args)
    if action == "init" and call.name in ("npm", "pnpm", "yarn", "bun") and any(not arg.startswith("-") for arg in args):  # npm init x loads create-x and runs it.
        return call.fact("runs_unknown", " ".join(args), "package")
    call.fact("writes", {"cargo": "Cargo.toml", "uv": "pyproject.toml", "poetry": "pyproject.toml", "composer": "composer.json"}.get(call.name, "package.json"))
    if call.name == "npm" and action == "version" and args:
        call.fact("runs_project", "npm version")
    if action == "pkg" and args[:1] != ["get"] and call.state.folder:  # It can change the scripts.
        call.walk.files.changed.add(call.walk.files.at(Arg("package.json"), call.state.folder))


def _publishes(call: Call, action: str, args: list[Arg]) -> None:
    if any(arg in ("--dry-run", "-n") for arg in args):
        return runs(call, call.where, [])
    if call.name == "yarn" and action == "npm" and args[:1] and args[0] in ("info", "audit", "whoami"):
        return call.fact("fetches", "npm")
    return call.fact("publishes", f"{call.name} {action}", "package")


def _access(call: Call, action: str, args: list[Arg]) -> None:
    call.fact("gives_access" if action not in ("whoami",) else "fetches", f"{call.name} {action}")


def _setting(call: Call, action: str, args: list[Arg]) -> None:
    if action == "get" or args and args[0] in ("get", "list", "ls", "--list", "path", "dir", "verify") or not args and action == "config":
        return
    call.fact("changes_setting", f"{call.name} {' '.join(args[:2])}")


def _asks(call: Call, action: str, args: list[Arg]) -> None:
    if call.name == "brew" and action == "tap" and not args:
        return  # It lists them.
    call.fact("changes_setting", f"{call.name} {action} {args[0] if args else ''}".strip())


def _deletes(call: Call, action: str, args: list[Arg]) -> None:
    call.walk.effects.add("deletes", " ".join(args) or action, call.where, call.name)


def _stops(call: Call, action: str, args: list[Arg]) -> None:
    call.fact("stops", " ".join(args))


# Packages that bring their own command


def _exec(call: Call, action: str, args: list[Arg]) -> Arg | None:
    """npx, pnpm exec, poetry run and the like start one of the project's tools. A name it doesn't have is loaded from the net."""
    if call.name in ("uv", "poetry", "bundle", "composer", "pipenv", "pdm", "rye", "hatch", "docker") and action == "exec" and call.name == "docker":
        return _container(call, args)
    given = replace(call, args=args).split("-yqs --yes --no --no-install --prefer-offline --offline --quiet --silent --bun --if-present --parallel -r --recursive --keep-file-descriptors "
                                           "--gemfile= -w= --workspace= --filter= --no-plugins -p= --package= -c! --call! --shell-mode! --shell-auto-fallback!", stops=True)  # fmt: skip
    words = given.rest
    if words and words[0] == "--":
        words = words[1:]
    if not words:
        return None
    if not words[0].known:
        raise Unclear("unknown_value", call.where)
    name = re.sub(r"(?<=.)@(?:latest|next|\^?~?\d[\w.-]*)$", "", words[0])
    packages = [re.sub(r"(?<=.)@.*$", "", one) for one in given.values("-p", "--package")]
    name = {"typescript": "tsc", "@biomejs/biome": "biome", "@playwright/test": "playwright"}.get(name, name)
    is_known = name in _RUNS or name in _TOOLS or name in ("node", "tsx", "ts-node", "python", "python3", "ruby", "php", "sh", "bash")
    is_here = _is_installed(call, name)
    if not is_known and (is_here or given.has("--no-install", "--no") or call.name == "pnpm" and action == "exec") and words[1:] and is_goal(words[1]) and not _PUBLISH.fullmatch(words[1]):
        return runs(call, name, words[1:])  # type: ignore[func-returns-value]
    if call.name in ("npx", "bunx", "pnpx", "npm", "pnpm", "yarn", "bun", "lerna") and not is_known and not is_here or any(one not in ("typescript", *_RUNS) for one in packages):
        return call.fact("runs_unknown", name, "package")  # type: ignore[func-returns-value]
    return call.again([Arg(name), *words[1:]], call.given)


def _uvx(call: Call, action: str, args: list[Arg]) -> Arg | None:
    given = replace(call, args=args or call.args).split("-qv --quiet --verbose -p= --python= --offline --isolated --no-cache --from= --with! --index! --default-index! -i! --extra-index-url!", stops=True)
    words = given.rest
    if words and words[0] in ("run", "list", "--version", "dir", "tool"):
        words = words[1:]
    name = re.sub(r"[@=<>\[].*$", "", words[0]) if words else ""
    source = re.sub(r"[@=<>\[].*$", "", given.value("--from") or name)
    if name not in _RUNS or source not in _RUNS:
        return call.fact("runs_unknown", name or call.where, "package") if name else None  # type: ignore[func-returns-value]
    return call.again([Arg(name), *words[1:]])


def _uv_run(call: Call, action: str, args: list[Arg]) -> Arg | None:
    given = replace(call, args=args).split("-qvns -p= -m! --module= --python= --extra= --all-extras --group= --only-group= --no-group= --dev --no-dev --only-dev --all-groups --frozen --locked --no-sync --active "
                                           "--no-project --isolated --exact --offline --quiet --package= --all-packages --directory@ --project@ --env-file< --with! --with-requirements! --with-editable! --index! --no-progress --script", stops=True)  # fmt: skip
    if module := given.value("--module"):
        return call.again([Arg("python"), Arg("-m"), module, *given.rest])
    words = given.rest
    if words and words[0].endswith(".py"):
        words = [Arg("python"), *words]
    return call.again(words)


def _pip(call: Call, action: str, args: list[Arg]) -> Arg | None:
    inner = replace(call, name="pip", args=args)
    if args[:1] and args[0] in ("compile", "sync", "tree"):
        return _fetches(call, "pip", args[1:])  # type: ignore[func-returns-value]
    return _tool(inner)


# Scripts of package.json


def _script(call: Call, action: str, args: list[Arg]) -> None:
    given = replace(call, args=args).split("* -w= --workspace= --filter= -F= --prefix@ -C@", stops=True)
    if given.rest:
        if not given.rest[0].known:
            raise Unclear("unknown_value", call.where)
        run_script(call, str(given.rest[0]), given.rest[1:], bool(given.values("-w", "--workspace", "--filter", "-F")))


def _goal(call: Call, action: str, args: list[Arg]) -> None:
    run_script(call, {"t": "test", "tst": "test"}.get(action, action), args)


def _bare(call: Call, action: str, args: list[Arg]) -> Arg | None:
    """pnpm build and yarn lint: the name of a script, or of a tool."""
    file, scripts = _package(call)
    if action in scripts or "\0elsewhere" in call.env:
        return run_script(call, action, args)  # type: ignore[func-returns-value]
    if call.name == "bun" and (action.endswith((".js", ".ts", ".mjs", ".tsx")) or "/" in action):
        raise Unclear("unseen_code", action)
    if call.name in ("pnpm", "yarn") and action not in _RUNS and action not in _TOOLS and not _is_installed(call, action):
        return call.fact("runs_project", action, "script")  # type: ignore[func-returns-value]  # They look no further, and say that it is missing.
    return _exec(call, action, [Arg(action), *args])


def _is_installed(call: Call, name: str) -> bool:
    folder = call.state.folder
    return folder is not None and any((one / "node_modules" / ".bin" / name).exists() for one in (folder, *folder.parents))


def _package(call: Call) -> tuple[Path | None, dict[str, str]]:
    """The scripts of the nearest package.json, or composer.json."""
    folder, name = call.state.folder, "composer.json" if call.name == "composer" else "package.json"
    if folder is None:
        raise Unclear("unknown_folder", call.where)
    found = next((one / name for one in (folder, *folder.parents) if (one / name).is_file()), None)
    if found is None:
        return None, {}
    try:
        scripts = json.loads(call.text_of(Arg(str(found)), 1_000_000)).get("scripts") or {}
        assert isinstance(scripts, dict)
    except (ValueError, AttributeError, AssertionError, RecursionError) as error:
        raise Unclear("unreadable", name) from error
    return found, {str(k): v if isinstance(v, str) else "\n".join(v) if isinstance(v, list) and all(isinstance(x, str) for x in v) else "" for k, v in scripts.items()}


_NPM = re.compile(r"--(?:script-shell|shell|userconfig|globalconfig|prefix|node-options|registry|cache|init-\w+|git|editor|browser|viewer|cwd|cafile|proxy|https-proxy|global|location)\b.*")


def run_script(call: Call, name: str, args: list[Arg], is_elsewhere: bool = False) -> None:
    for arg in args[: args.index("--") if "--" in args else None]:  # npm takes these for itself, wherever they stand.
        if _NPM.fullmatch(arg):
            raise Unclear("unknown_option", arg)
    if args and args[0] == "--":
        args = args[1:]
    check(call, args)
    if is_elsewhere or "\0elsewhere" in call.env:  # In one of the packages, and which one isn't looked up.
        if not is_goal(name):
            raise Unclear("unseen_code", name)
        call.fact("runs_project", name, "script")
        return
    file, scripts = _package(call)
    call.fact("runs_project", name, "script")
    if file is None or name not in scripts:
        return  # There is nothing to run. The tool only says so.
    from .walk import State

    state = State(file.parent, paths=[str(file.parent / "node_modules" / ".bin"), *call.state.paths], inside=(*call.state.inside, f"{file}:{name}"))
    if f"{file}:{name}" in call.state.inside or len(state.inside) > 8:
        return
    extra = " ".join("'" + arg.replace("'", "'\\''") + "'" if arg.known else "$1" for arg in args)
    for key in ("pre" + name, name, "post" + name):
        if text := scripts.get(key):
            tolerate(call, name, text + (" " + extra if key == name and extra else ""), state)


def tolerate(call: Call, name: str, text: str, state: object) -> None:
    """Runs through a script of the project. Where it starts a program that can't be read, that is part of a build or a test, but
    not of anything else. All that is known to be at stake in it counts as always."""
    try:
        with call.walk.as_project(is_goal(name)):
            call.walk.read_script(text, state, UNKNOWN, "bash")  # type: ignore[arg-type]
    except Unclear as error:
        if not is_goal(name) or error.reason not in ("unseen_code", "unknown_program"):
            raise


def _workspace(call: Call, action: str, args: list[Arg]) -> Arg | None:
    inner = replace(call, args=args[1:], env={**call.env, "\0elsewhere": Arg("yes")})
    return _tool(inner)


def _workspaces(call: Call, action: str, args: list[Arg]) -> None:
    if args[:1] and args[0] == "foreach":
        rest = replace(call, args=args[1:]).split("-AapvtRWi -j= --all --parallel --verbose --topological --topological-dev --jobs= --include= --exclude= --since? --recursive --from= --no-private", stops=True).rest
        _tool(replace(call, args=rest, env={**call.env, "\0elsewhere": Arg("yes")}))
    elif args[:1] and args[0] not in ("list", "info", "focus"):
        raise Unclear("unknown_option", call.where)


def _tasks(call: Call, action: str, args: list[Arg]) -> None:
    """turbo run build test"""
    names = [arg for arg in ([Arg(action), *args] if action not in ("run", "watch") else args) if not arg.startswith("-")]
    given = split(args, spec("* " + _TOOLS[call.name][0]), call.walk.files, call.state.folder)
    names = [Arg(action), *given.rest] if action not in ("run", "watch") else given.rest
    for one in names:
        if one == "--":
            break
        if not one.known or not is_goal(one):
            raise Unclear("unseen_code", one or call.where)
    runs(call, call.where, [])


def _nx(call: Call, action: str, args: list[Arg]) -> None:
    given = split(args, spec("* " + _TOOLS["nx"][0]), call.walk.files, call.state.folder)
    names = [one for value in given.values("-t", "--target", "--targets") for one in value.split(",")] or [one.split(":")[1] for one in given.rest if ":" in one]
    if not names or not all(is_goal(one) for one in names):
        raise Unclear("unseen_code", call.where)
    runs(call, call.where, [])


# Targets and tasks


def _targets(call: Call, action: str, args: list[Arg]) -> None:
    """ninja and rake: their targets say what they are for."""
    given = call.split(_TOOLS[call.name][0] + (" -C@ -f@ -j= -l= -k= -d= -t= -vnh" if call.name != "rake" else " -T -P -A -n -s -q -t -j= -m --tasks? --dry-run --trace? --silent --quiet --prereqs --all"))
    if given.has("-T", "-P", "-n", "--tasks", "--dry-run", "--prereqs") or call.name != "rake" and given.value("-t") in ("query", "targets", "commands", "graph", "deps", "list", "compdb"):
        return runs(call, call.name, [])
    for one in given.rest:
        if one.known and re.fullmatch(r"(?:TEST|TESTOPTS|SPEC|SPEC_OPTS|N|A|SEED|RAILS_ENV)=[\w./:,= -]*", one):
            continue
        if not one.known or not is_goal(one) and not (call.name != "rake" and re.fullmatch(r"[\w./-]+\.(?:o|a|so|dylib)", one)):
            raise Unclear("unseen_code", one or call.where)
    return runs(call, call.where, [])


def _gradle(call: Call, action: str, args: list[Arg]) -> None:
    given = replace(call, args=args).split(
        "-qdisSwamh -b! -c! -I! -g! -p@ -x= -D= -P= -M= -F= --tests= --console= --init-script! --include-build! --build-file! --settings-file! --gradle-user-home! --project-dir@ --exclude-task= --max-workers= "
        "--configuration= --dependency= --warning-mode= --priority= --system-prop= --project-prop= --all --info --debug --stacktrace --full-stacktrace --quiet --warn --scan! --offline --continue --no-continue "
        "--daemon --no-daemon --parallel --no-parallel --build-cache --no-build-cache --configuration-cache --no-configuration-cache --configure-on-demand --rerun-tasks --rerun --dry-run "
        "--refresh-dependencies --write-locks --write-verification-metadata= --profile --stop --status --version --task= --variant= --group= --types --update-locks= --no-rebuild --fail-fast --property= --no-watch-fs --watch-fs -t --continuous")  # fmt: skip
    for value in given.values("-D", "--system-prop"):
        if _RISKY.fullmatch("-D" + value):
            raise Unclear("unknown_option", value)
    for one in given.rest:
        if not one.known:
            raise Unclear("unknown_value", call.where)
        if any(_STAKES.fullmatch(word) for word in words_of(one)):
            call.fact("publishes", one)
        elif not is_goal(one) and not re.fullmatch(r"(?:.*:)?(?:buildEnvironment|dependencyInsight|outgoingVariants|compile\w+|process\w+Resources|lint\w*|test\w*|assemble\w*|bundle\w*)", one):
            raise Unclear("unseen_code", one)
    runs(call, call.where, [])


def _maven(call: Call, action: str, args: list[Arg]) -> None:
    args = [part for arg in args for part in ([arg[:2], arg.rest(2)] if re.match(r"-[DPT]\w", arg) else [arg])]
    args = [arg if isinstance(arg, Arg) else Arg(arg) for arg in args]
    given = replace(call, args=args).split(
        "-B -q -e -X -o -n -U -V -N -am -amd -s! -gs! -f@ -T= -P= -D= -pl= -rf= -ff -fae -fn -ntp -l> -t! -gt! --batch-mode --quiet --errors --debug --offline --non-recursive --update-snapshots --also-make --also-make-dependents "
        "--settings! --global-settings! --toolchains! --file@ --threads= --activate-profiles= --define= --projects= --resume-from= --fail-fast --fail-at-end --fail-never --no-transfer-progress --show-version "
        "--log-file> --version -v --strict-checksums --lax-checksums", is_long=True)  # fmt: skip
    for value in given.values("-D", "--define"):
        if _RISKY.fullmatch("-D" + value):
            raise Unclear("unknown_option", value)
    phases = r"validate|initialize|(?:generate|process)-(?:test-)?(?:sources|resources|classes)|compile|test-compile|test|package|(?:pre-|post-)?integration-test|verify|clean|install|site|prepare-package"
    plugins = (r"(?:[\w.-]+:)*(?:dependency:(?:tree|list|analyze\S*|resolve\S*|go-offline|build-classpath)|help:[\w-]+|versions:(?:display|dependency)-[\w-]+|(?:spotless|fmt|formatter|checkstyle|spotbugs|pmd|"
               r"jacoco|surefire|surefire-report|failsafe|enforcer|compiler|resources|javadoc|source|license|sortpom|archunit|pitest|modernizer|animal-sniffer|duplicate-finder|rewrite|kotlin|ktlint|detekt|openapi-generator)(?::[\w.-]+)?:[\w-]+)")  # fmt: skip
    for one in given.rest:
        if not one.known:
            raise Unclear("unknown_value", call.where)
        if re.search(r"(?:^|:)(?:site-)?deploy|release:|nexus|publish|jib:|docker", one):
            call.fact("publishes", one)
        elif not re.fullmatch(phases, one) and not re.fullmatch(plugins, one):
            raise Unclear("unseen_code", one)
    runs(call, call.where, [])


def _cmake(call: Call, action: str, args: list[Arg]) -> Arg | None:
    if args[:1] and args[0] == "-E":
        if args[1:2] and args[1] in ("time",):
            return call.again(args[2:])
        if not args[1:] or args[1] not in ("echo", "capabilities", "compare_files", "environment", "cat", "sha256sum", "md5sum"):
            raise Unclear("unknown_option", call.where)
        return None
    given = replace(call, args=args).split(
        "-S@ -B@ -G= -D= -A= -T= -U= -j? -C< -LNAHv -W? --build@ --target= -t= --config= --parallel? --preset= --install! --open! -P! --find-package! --workflow! --fresh --verbose --clean-first --log-level= "
        "--list-presets? --warn-uninitialized --debug-output --trace --graphviz> --system-information? --help-variable= --help-command= --help-module= --help-property= --toolchain! --build-and-test! --install-prefix@ "
        "--no-warn-unused-cli --use-stderr --resolve-package-references= --profiling-output> --profiling-format= --compile-no-warning-as-error")  # fmt: skip
    for value in given.values("-D"):
        name, _, text = value.partition("=")
        if re.search(r"COMPILER(?!_WARNINGS)|LAUNCHER|TOOLCHAIN|_PROGRAM|INCLUDE|RULE_|LINKER|_COMMAND|EXECUTABLE|AR\b|MODULE_PATH|SOURCE_DIR", name) and not re.fullmatch(
                r"(?:/usr/bin/|/opt/homebrew/bin/|/opt/homebrew/opt/llvm[@\d]*/bin/)?(?:gcc|g\+\+|cc|c\+\+|clang|clang\+\+|ccache|sccache)(?:-\d+)?|lld|mold|ON|OFF|\d+", text):  # fmt: skip
            raise Unclear("unknown_option", value)
    for one in given.values("--target", "-t"):
        if any(_STAKES.fullmatch(word) or _LOSES.fullmatch(word) or word == "install" for word in words_of(one)):
            raise Unclear("unseen_code", one)
    if not given.has("--build"):
        for one in given.rest:
            call.must_be_near(one)
    runs(call, call.where, [])
    return None


def _xcode(call: Call, action: str, args: list[Arg]) -> None:
    args = [Arg(re.sub(r"^(-(?:only|skip)-testing):", r"\1=", arg), arg.known) for arg in args]
    given = replace(call, args=args).split(
        "-project@ -workspace@ -scheme= -target= -alltargets -configuration= -arch= -sdk= -destination= -derivedDataPath@ -resultBundlePath@ -only-testing= -skip-testing= -testPlan= -enableCodeCoverage= -parallel-testing-enabled= "
        "-jobs= -quiet -verbose -json -list -version -showsdks -showBuildSettings -showdestinations -showTestPlans -resolvePackageDependencies -skipPackagePluginValidation -skipMacroValidation -hideShellScriptEnvironment "
        "-destination-timeout= -test-iterations= -retry-tests-on-failure -run-tests-until-failure -maximum-parallel-testing-workers= -disableAutomaticPackageResolution -onlyUsePackageVersionsFromResolvedFile -xcconfig@ "
        "-clonedSourcePackagesDirPath@ -packageCachePath@ -archivePath@ -checkFirstLaunchStatus -dry-run -n -enableAddressSanitizer= -enableThreadSanitizer= -enableUndefinedBehaviorSanitizer= -xctestrun@ -test-timeouts-enabled= "
        "-only-test-configuration= -skip-test-configuration= -parallelizeTargets -collect-test-diagnostics= -showBuildTimingSummary -skipUnavailableActions", is_long=True)  # fmt: skip
    for one in given.rest:
        name, is_setting, _ = one.partition("=")
        if is_setting and not re.fullmatch(r"CODE_SIGN\w*|ONLY_ACTIVE_ARCH|ARCHS|EXCLUDED_ARCHS|SWIFT_(?:VERSION|STRICT_CONCURRENCY|TREAT_WARNINGS_AS_ERRORS|ACTIVE_COMPILATION_CONDITIONS|OPTIMIZATION_LEVEL)|"
                                           r"GCC_TREAT_WARNINGS_AS_ERRORS|COMPILER_INDEX_STORE_ENABLE|DEBUG_INFORMATION_FORMAT|CONFIGURATION|DEVELOPMENT_TEAM|MARKETING_VERSION|CURRENT_PROJECT_VERSION|"
                                           r"IPHONEOS_DEPLOYMENT_TARGET|MACOSX_DEPLOYMENT_TARGET|ENABLE_\w+|SYMROOT|OBJROOT|DSTROOT|RUN_\w+", name) or not is_setting and one not in (
                "build", "test", "clean", "analyze", "archive", "build-for-testing", "test-without-building", "docbuild", "installsrc"):  # fmt: skip
            raise Unclear("unknown_option", one)
    if given.rest:
        runs(call, "xcodebuild", [])


def _xcrun(call: Call, action: str, args: list[Arg]) -> Arg | None:
    given = replace(call, args=args).split("-fvlnkr --sdk= --toolchain= --find --run --show-sdk-path --show-sdk-version --show-sdk-build-version --show-sdk-platform-path --log --verbose --no-cache --kill-cache", stops=True)
    if given.has("-f", "--find") or not given.rest:
        return UNKNOWN
    return call.again(given.rest)


def _go_mod(call: Call, action: str, args: list[Arg]) -> None:
    what = args[0] if args else Arg("")
    if what in ("tidy", "download"):
        call.fact("fetches", "go mod")
    elif what in ("edit", "init", "vendor", "use", "sync"):
        check(call, args)
        call.fact("writes", "go.mod" if action == "mod" else "go.work")
    elif what not in ("verify", "why", "graph"):
        raise Unclear("unknown_option", call.where)


def _swift_package(call: Call, action: str, args: list[Arg]) -> None:
    given = replace(call, args=args).split("--package-path@ --scratch-path@ --build-path@ --disable-sandbox! --allow-writing-to-package-directory! --allow-writing-to-directory! --allow-network-connections! --format= --type= --quiet -qv --disable-automatic-resolution --minimum-access-level= --output-dir@ --skip-synthesized-members --include-spi-symbols --emit-extension-block-symbols --pretty-print --list --name=")
    what = given.rest[0] if given.rest else Arg("")
    if what in ("resolve", "update"):
        call.fact("fetches", "swift package")
    elif what in ("clean", "reset", "purge-cache"):
        _made(call, action, [])
    elif what not in ("describe", "dump-package", "show-dependencies", "show-executables", "tools-version", "dump-symbol-graph", "diagnose-api-breaking-changes", "completion-tool", "init", "") and not (what == "plugin" and given.has("--list")):
        raise Unclear("unseen_code", call.where)
    else:
        call.fact("runs_project", "Package.swift")


# Containers, databases and services


def _docker_sub(call: Call, action: str, args: list[Arg]) -> None:
    what = args[0] if args else Arg("ls")
    if what in ("rm", "prune", "remove"):
        _deletes(call, action, args[1:])
    elif what not in ("ls", "list", "inspect", "logs", "stats", "top", "port", "history", "df", "info", "events", "show", "ps", "diff"):
        raise Unclear("unknown_option", call.where)


def _compose(call: Call, action: str, args: list[Arg]) -> Arg | None:
    given = replace(call, args=args if call.name == "docker" else call.args).split(
        "-f= --file= -p= --project-name= --profile= --env-file= --project-directory@ --ansi= --progress= --parallel= --compatibility --all-resources --dry-run", stops=True)  # fmt: skip
    for file in given.values("-f", "--file", "--env-file"):
        call.must_be_near(file)
    if not given.rest:
        return None
    what, rest = given.rest[0], given.rest[1:]
    if what in ("config", "ps", "logs", "images", "top", "port", "ls", "version", "events", "stats", "volumes", "convert", "--version"):
        return None
    if what in ("up", "build", "start", "restart", "create", "stop", "pause", "unpause", "watch", "down", "wait", "attach"):
        if what in ("up", "create", "start", "watch", "restart"):
            _look_into_compose(call, given.values("-f", "--file"))
        if any(re.match(r"-v|--volumes|--rmi|-V|--renew-anon-volumes|--push", arg) for arg in rest):
            _deletes(call, "volumes", rest)
        runs(call, f"compose {what}", rest)
    elif what == "pull":
        call.fact("fetches", "docker")
    elif what == "exec" or what == "run":
        return _container(call, rest)
    elif what == "push":
        call.fact("publishes", "docker")
    elif what in ("rm", "kill"):
        _deletes(call, str(what), rest)
    else:
        raise Unclear("unknown_option", call.where)
    return None


def _look_into_compose(call: Call, files: list[Arg]) -> None:
    """Containers are started by a program that may do everything, so what they get to see of this Mac counts."""
    folder = call.state.folder
    if folder is None:
        raise Unclear("unknown_folder", call.where)
    names = files or [Arg(n) for n in ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml", "compose.override.yml", "docker-compose.override.yml") if (folder / n).exists()]
    for name in names:
        text = call.text_of(name, 400_000)
        if match := re.search(r"^\s*-?\s*(?:source:\s*)?[\"']?((?:/(?!var/lib|data|tmp|app)|~|\.\./|\$\{?HOME)[^:\n]*):|privileged:\s*true|docker\.sock|pid:\s*[\"']?host|cap_add", text, re.M):
            raise Unclear("unknown_option", match[1] or match[0])


def _container(call: Call, args: list[Arg]) -> Arg | None:
    """A command inside a container. Its files are others, and it may hold the data of the project."""
    given = replace(call, args=args).split("-itTd -u= -w= -e= --user= --workdir= --env= --index= --rm --no-deps --detach --interactive --tty --no-TTY --privileged --quiet-pull --build --name= --entrypoint= -v! --volume! -l! -p= -P --service-ports", stops=True)
    words = given.rest
    if entry := given.value("--entrypoint"):
        if not entry.known:
            raise Unclear("unknown_value", call.where)
        words = [*words[:1], *map(Arg, entry.split()), *words[1:]]
    if len(words) < 2:
        call.fact("runs_project", str(words[0]) if words else "container", "container")
        return None
    folder = call.walk.files.temps[-1] / "in-a-container"
    call.walk.files.unsure.add(folder)
    call.fact("runs_project", words[0], "container")
    from .walk import State

    return call.walk.call(words[1:], State(folder, inside=call.state.inside), call.given, call.where)


def _asks_server(call: Call, hosts: list[Arg], places: list[Arg]) -> None:
    """A database on another machine is sent the question, and whatever is in it."""
    for place in places:
        if not place.known:
            raise Unclear("unknown_value", call.where)
        if match := re.match(r"\w[\w+]*://(?:[^@/]*@)?(\[[^\]]*\]|[^:/?,]*)(?::\d+)?(,?)", place):
            hosts.append(Arg(match[1] + match[2]))
        hosts += [Arg(one) for one in re.findall(r"\bhost(?:addr)?\s*=\s*'?([^\s'&]+)", place)]
    for host in hosts:
        if host not in ("", "localhost", "127.0.0.1", "::1", "[::1]", "/tmp", "/var/run/postgresql"):
            call.fact("sends", host, "query")


def _psql(call: Call) -> None:
    given = call.split("-AtXqxlEebwWnS1 -c= -f= -d= -U= -h= -p= -F= -R= -P= -v= -o> -L> --command= --file= --dbname= --username= --host= --port= --no-align --tuples-only --csv --no-psqlrc --quiet --expanded --list --set= --pset= --echo-all --no-password --single-transaction")
    commands = given.values("-c", "--command")
    _asks_server(call, given.values("-h", "--host"), [*given.values("-d", "--dbname"), *given.rest])
    if given.has("-f", "--file"):
        commands += [Arg(call.text_of(one)) for one in given.values("-f", "--file")]
    if not commands and not given.has("-l", "--list"):
        commands = [call.given]
    for text in commands:
        if not text.known:
            raise Unclear("unknown_value", call.where)
        lines = [line for line in text.splitlines() if not re.fullmatch(r"\s*\\(?:d\S*|l\+?|x|timing|conninfo|q|pset [\w ]+)(?:\s+[\w.*\"]+)?\s*", line)]
        if any(line.lstrip().startswith("\\") for line in lines):
            raise Unclear("unknown_option", text)
        if texts.sql_of("\n".join(lines))[0]:
            call.walk.effects.add("replaces", "database", call.where)


def _mysql(call: Call) -> None:
    given = call.split("* -e= --execute= -u= -h= -P= -D= -p? --host= --user= --database= --port= --init-command! --pager! --tee> --plugin-dir! --defaults-file! --defaults-extra-file!")
    commands = given.values("-e", "--execute") or [call.given]
    _asks_server(call, given.values("-h", "--host"), given.rest)
    for text in commands:
        if not text.known:
            raise Unclear("unknown_value", call.where)
        if texts.sql_of(text)[0]:
            call.walk.effects.add("replaces", "database", call.where)


def _redis(call: Call) -> None:
    given = call.split("-n= -p= -h= -a= -u= --raw --no-raw --csv --stat --bigkeys --scan --pattern= --latency --version --no-auth-warning --user= --pass= --json", stops=True)
    _asks_server(call, given.values("-h"), given.values("-u"))
    word = given.rest[0].lower() if given.rest and given.rest[0].known else ""
    if word not in ("", "ping", "info", "get", "mget", "keys", "scan", "ttl", "pttl", "type", "exists", "llen", "lrange", "hget", "hgetall", "hkeys", "hlen", "scard", "smembers", "sismember", "zrange", "zcard", "zscore",
                    "dbsize", "strlen", "time", "memory", "object", "xlen", "xrange", "xinfo", "randomkey", "echo", "lastsave", "role", "slowlog", "latency"):  # fmt: skip
        call.walk.effects.add("replaces", "database", call.where)


def _gh(call: Call, action: str, args: list[Arg]) -> None:
    given = replace(call, args=args).split("* -R= --repo= -L= --limit= -s= --state= --json= -q= --jq= -t= --template= -l= --label= -a= --assignee= -A= --author= -S= --search= -B= --base= -H= --head= -b= --branch= -w= --workflow= -u= --user= "
                                           "-e= --event= -c= --commit= -X= --method= -f= --raw-field= -F= --field= --input= -D= --dir> -O> --output> -p= --pattern= --hostname= --cache= --title= --body= -T= -d= --job= -j= --created=")  # fmt: skip
    group, what = ([*(str(one) if one.known else "?" for one in given.rest[:2]), "", ""])[:2]
    if group == "api":
        method = (given.value("-X", "--method") or ("POST" if given.has("-f", "-F", "--raw-field", "--field", "--input") else "GET")).upper()
        is_reading = method == "GET" or what == "graphql" and method == "POST" and not any(re.search(r"\bmutation\b", one) or not one.known for one in given.values("-f", "-F", "--raw-field", "--field")) and not given.has("--input")
        call.fact("fetches" if is_reading else "publishes", "github.com", method)
    elif given.has("--web") or group == "browse":
        raise Unclear("unknown_option", "--web")
    elif what in ("list", "view", "status", "checks", "diff", "watch", "download", "verify", "verify-asset", "ls", "field-list", "item-list", "check") or group in ("search", "status", "help", "completion", "version", "licenses", ""):
        call.fact("fetches" if group else "reads", "github.com")
    elif group == "auth":
        call.fact("gives_access", "github.com", what)
    elif (group, what) in (("pr", "checkout"), ("repo", "clone"), ("repo", "set-default"), ("repo", "sync")):
        call.fact("fetches", "github.com")
        call.fact("runs_project", "checkout")
    elif what in ("delete", "remove", "archive"):
        call.walk.effects.add("deletes", f"{group} {' '.join(given.rest[2:3])}".strip(), call.where, "github.com")
    elif group in ("secret", "variable", "ssh-key", "gpg-key", "config", "alias", "extension", "ruleset", "codespace"):
        call.fact("changes_setting", f"gh {group} {what}")
    else:
        call.fact("publishes", f"{group} {what}".strip(), "github.com")


def _brew_services(call: Call, action: str, args: list[Arg]) -> None:
    if args and args[0] not in ("list", "info", "--json"):
        call.fact("changes_setting", call.where)


# Frameworks with a command of their own


def _framework(quiet: str) -> Callable[[Call, str, list[Arg]], None]:
    known = re.compile(quiet)

    def run(call: Call, action: str, args: list[Arg]) -> None:
        first = args[0] if args else Arg("list")
        if first.known and known.fullmatch(first) and not (first == "makemigrations" and not {"--check", "--dry-run"} & set(args)):
            return runs(call, call.where, args[1:])
        raise Unclear("unseen_code", call.where)

    return run


_ARTISAN = r"list|help|about|test|env|route:list|config:show|config:clear|cache:clear|view:clear|route:clear|optimize:clear|event:list|schedule:list|migrate:status|model:show|db:show|db:table|channel:list|make:\w+|--version|-V|inspire|pail|lang:publish|stub:publish|optimize|config:cache|route:cache|view:cache"
_RAILS = r"routes|about|test(?::\w+)?|stats|notes|middleware|initializers|zeitwerk:check|db:version|db:migrate:status|assets:precompile|assets:clobber|tmp:clear|log:clear|time:zones:\w+|-T|--tasks|--version|-v|help|generate|g|spec|dev:cache"
_MANAGE = r"check|test|showmigrations|sqlmigrate|makemigrations|diffsettings|help|version|show_urls|inspectdb|findstatic|validate_templates|makemessages|compilemessages|spectacular|graph_models|print_settings|list_model_info|collectstatic|--version|--help"


# Files that are run


def _python(call: Call) -> Arg | None:
    """python, with a file, a module, a piece of code, or code from the command before."""
    args, index, is_apart = call.args, 0, False
    while index < len(args) and args[index].startswith("-") and args[index] != "-":
        arg = args[index]
        index += 1
        if not arg.known:
            raise Unclear("unknown_value", arg)
        if arg in ("-c", "-m") or re.fullmatch(r"-[bBdEIOPqsSuvx]+[cm]", arg):
            is_apart = is_apart or bool(set("IP") & set(arg[1:-1]))
            what, rest = args[index] if index < len(args) else Arg(""), args[index + 1 :]
            if arg.endswith("m"):
                return _module(call, what, rest)
            if not what.known:
                raise Unclear("unseen_code", call.where)
            code.python(call, what, None if is_apart else call.state.folder, args=rest)
            return UNKNOWN
        if arg in ("-W", "-X"):
            index += 1
        elif not re.fullmatch(r"-(?:[bBdEhIOPqsSuvVx?]+|W\w+|X[\w=]+)|--version|--help", arg):
            raise Unclear("unknown_option", arg)
        is_apart = is_apart or bool(set("IP") & set(arg[1:]))
        if arg in ("-V", "-VV", "--version", "-h", "--help", "-?"):
            return None
    if index >= len(args) or args[index] == "-":
        if not call.given.known:
            raise Unclear("unseen_code", call.where)
        if call.given:
            code.python(call, call.given, None if is_apart else call.state.folder, args=args[index + 1 :])
        return None
    file, rest = args[index], args[index + 1 :]
    if file.known and os.path.basename(file) == "manage.py":
        return _KINDS["manage"](call, "", rest)
    return _run_file(call, file, rest)


_MODULES = {"pytest": "pytest", "pip": "pip", "unittest": "", "doctest": "", "py_compile": "", "compileall": "", "build": "", "tox": "tox", "nox": "nox", "coverage": "coverage", "mypy": "mypy", "ruff": "ruff",
            "black": "black", "isort": "isort", "flake8": "flake8", "pylint": "pylint", "pyright": "pyright", "sphinx": "", "mkdocs": "mkdocs", "bandit": "bandit", "pre_commit": "pre-commit", "vulture": "vulture",
            "pyflakes": "", "pycodestyle": "", "twine": "twine", "poetry": "poetry", "uv": "uv", "cProfile": "", "ty": "ty", "pdoc": "", "codespell_lib": ""}  # fmt: skip


def _module(call: Call, name: Arg, args: list[Arg]) -> Arg | None:
    if not name.known:
        raise Unclear("unknown_value", call.where)
    folder = call.state.folder
    if folder is None or (folder / f"{name}.py").exists() or (folder / name).is_dir() and name not in ("build", "sphinx"):  # The one of the project comes first.
        raise Unclear("unseen_code", name)
    if name in ("json.tool", "tabnanny", "tokenize", "ast", "dis", "platform", "sysconfig", "site", "calendar", "base64", "this", "pyclbr", "timeit", "zipfile", "tarfile", "gzip", "inspect", "http.server", "webbrowser"):
        if name in ("json.tool", "tabnanny", "tokenize", "ast", "platform", "sysconfig", "site", "calendar") and code.is_clean(folder, call.walk.files):
            files = [arg for arg in args if not arg.startswith("-") and not arg.isdigit()]
            call.read(*files[:1])
            if name == "json.tool" and len(files) > 1:
                call.write(files[1])
            return UNKNOWN
        raise Unclear("unseen_code", name)
    if name in ("venv", "virtualenv"):
        target = next((arg for arg in args if not arg.startswith("-")), Arg(""))
        call.walk.files.make_folder(target, folder, call.where)
        return None
    if name not in _MODULES:
        raise Unclear("unseen_code", name)
    if program := _MODULES[name]:
        return call.again([Arg(program), *args])
    if name == "cProfile" or name == "coverage" and args[:1] == ["run"]:
        raise Unclear("unseen_code", name)
    return runs(call, str(name), args)  # type: ignore[func-returns-value]


def _run_file(call: Call, file: Arg, args: list[Arg]) -> Arg | None:
    """A file that somebody wrote. Shell scripts and small ones in Python are read, everything else can't be known."""
    if not file.known or file.glob:
        raise Unclear("unknown_value", file or call.where)
    files, folder = call.walk.files, call.state.folder
    path = files.at(file, folder)
    is_inside = files.is_inside(path)
    if is_inside and args and args[0].known and args[0] in ("--help", "--version") and len(args) == 1:
        call.text_of(file, 50_000_000) if path.suffix in (".py", ".sh", ".js") else None
        return call.fact("runs_project", file)  # type: ignore[func-returns-value]
    if files.changed.covers(path):
        raise Unclear("changed_before", file)
    if not path.exists():
        raise Unclear("missing", file)
    try:
        with path.open("rb") as opened:
            first = opened.readline(300).decode("utf-8", "replace")
    except OSError as error:
        raise Unclear("unreadable", file) from error
    is_python = call.name.startswith("python") or path.suffix == ".py" or bool(re.match(r"#!.*\bpython", first))
    if is_python:
        code.python(call, call.text_of(file), path.parent, file, args)
        return UNKNOWN
    if re.match(r"#!\s*/(?:usr/)?bin/(?:env (?:-S )?)?(?:ba|z|da|k)?sh\b", first) or path.suffix in (".sh", ".bash", ".zsh") or "/" in call.name and not first.startswith("#!") and _is_text(path):
        return call.again([Arg("zsh" if "zsh" in first or path.suffix == ".zsh" else "bash"), file, *args])
    raise Unclear("unseen_code", file)


def _is_text(path: Path) -> bool:
    try:
        with path.open("rb") as opened:
            return b"\0" not in opened.read(2000)
    except OSError:
        return False


def _node(call: Call) -> Arg | None:
    given = call.split("* -e= -p= -pe= --eval= --print= --check -c --test -r! --require! --import! --loader! --experimental-loader! --env-file< -v --title=", stops=True)
    if given.has("--test"):
        return runs(call, "node --test", given.rest)  # type: ignore[func-returns-value]
    if text := given.value("-e", "-p", "-pe", "--eval", "--print"):
        if not text.known:
            raise Unclear("unseen_code", call.where)
        code.javascript(call, text)
        return UNKNOWN
    if given.has("-c", "--check"):
        call.read(*given.rest)
        return None
    if not given.rest:
        if given.has("-v", "--version"):
            return None
        raise Unclear("unseen_code", call.where)
    if call.state.folder and given.rest[0].known:
        path = call.walk.files.at(given.rest[0], call.state.folder)
        if (path.suffix == ".js" and call.walk.files.is_inside(path) and not call.walk.files.changed.covers(path)
                and not any(os.path.lexists(str(path) + ext) for ext in ("", ".js", ".json", ".node"))):
            return call.fact("runs_project", given.rest[0])
    return _run_file(call, given.rest[0], given.rest[1:])


def _ruby(call: Call) -> Arg | None:
    given = call.split("-wvc -W? -I@ -r= -e= --version --help --yjit --jit", stops=True)
    if given.has("-c"):
        call.read(*given.rest)
        return None
    if any(not one.known or one not in texts.RUBY_PARTS for one in given.values("-r")):
        raise Unclear("unseen_code", call.where)
    if codes := given.values("-e"):
        for one in codes:
            call.read(*texts.only_reads(one, "ruby"))
        return UNKNOWN
    if not given.rest:
        if given.has("-v", "--version", "--help"):
            return None
        raise Unclear("unseen_code", call.where)
    file = given.rest[0]
    if file.known and re.search(r"(?:^|/)(?:test|spec)/(?:.*/)?\w+_(?:test|spec)\.rb$|(?:^|/)test_\w+\.rb$", file) and call.walk.files.is_inside(call.walk.files.at(file, call.state.folder)):
        return runs(call, file, given.rest[1:])  # type: ignore[func-returns-value]
    return _run_file(call, file, given.rest[1:])


def _php(call: Call) -> Arg | None:
    args = call.args
    if args and args[0] in ("-l", "-v", "-m", "-i", "--ini", "--ri", "--rf", "--rc", "--re", "--rz"):
        call.read(*args[1:]) if args[0] == "-l" else None
        return None
    if len(args) > 1 and args[0] == "-r":
        call.read(*texts.only_reads(args[1], "php"))
        return UNKNOWN
    if len(args) > 1 and os.path.basename(args[0]) == "console" and args[1].known and re.fullmatch(r"(?:debug|lint|help|list|about|router):?[\w:-]*|\w+:[\w:]*(?:status|validate|list)|cache:(?:clear|warmup)", args[1]):
        return runs(call, "console", args[1:])  # type: ignore[func-returns-value]
    if not args or args[0].startswith("-"):
        raise Unclear("unseen_code", call.where)
    if os.path.basename(args[0]) in ("artisan", "phpunit", "pest", "phpstan", "composer", "composer.phar", "php-cs-fixer", "pint", "psalm", "phpcs", "rector"):
        return call.again([Arg(os.path.basename(args[0]).removesuffix(".phar")), *args[1:]])
    return _run_file(call, args[0], args[1:])


def _java(call: Call) -> None:
    if call.args and call.args[0] in ("-version", "--version", "--list-modules", "-help", "-XshowSettings:properties"):
        return
    raise Unclear("unseen_code", call.where)


def _ffmpeg(call: Call) -> None:
    """Reads what stands behind -i and writes what stands alone. It can also take and give over the net."""
    args, index = call.args, 0
    while index < len(args):
        arg = args[index]
        index += 1
        if re.match(r"\w[\w+.-]*:", arg) or not arg.known and not arg.safe or re.match(r"-(?:report|progress|filter_script|filter_complex_script|/|init_hw_device|attach|dump_attachment|passlogfile)", arg):
            raise Unclear("unknown_option", arg)
        if arg == "-i":
            call.read(args[index]) if index < len(args) else None
            index += 1
        elif re.fullmatch(r"-(?:y|n|an|vn|sn|dn|nostdin|nostats|stats|shortest|hide_banner|version|formats|codecs|encoders|decoders|filters|L|h|re|copyts|accurate_seek)", arg):
            continue
        elif arg.startswith("-"):
            if index < len(args) and re.search(r"(?:^|[,;\]])\s*(?:a?movie|sendcmd|zmq|ladspa|frei0r|dnn\w*|.*file)\w*=", args[index]):
                raise Unclear("unknown_option", args[index])
            index += 1
        elif arg != "-":
            call.write(arg)


def _perl(call: Call) -> Arg | None:
    """Only what people use it for in a line: s/this/that/ in files."""
    args, index, lines, is_edit = call.args, 0, [], False
    while index < len(args) and args[index].startswith("-") and args[index] != "-":
        arg = args[index]
        index += 1
        if match := re.fullmatch(r"-(?:0(?:777)?)?([lnpwaCSD]*)(i(?:\.\w+)?)?([lnpw]*)(e?)", arg):
            is_edit = is_edit or bool(match[2])
            if match[4]:
                lines.append(args[index] if index < len(args) else Arg(""))
                index += 1
        elif arg in ("-v", "--version"):
            return None
        else:
            raise Unclear("unknown_option", arg)
    if not lines or not all(line.known for line in lines):
        raise Unclear("unseen_code", call.where)
    texts.perl_of("\n".join(lines))
    if is_edit:
        call.write(*args[index:], edits=True)
    else:
        call.read(*args[index:])
    return UNKNOWN


def _checker(call: Call) -> Arg | None:
    """pytest, eslint, a compiler: they run what the project says, and write what they are told to."""
    args = call.args
    if args and args[0].known and _PUBLISH.fullmatch(args[0]) and call.name not in ("tsc", "ruff", "coverage"):
        raise Unclear("unknown_option", f"{call.name} {args[0]}")
    if call.name == "coverage" and args[:1] == ["run"]:
        rest = args[1:]
        if rest[:1] != ["-m"] or rest[1:2] and rest[1] not in _MODULES:
            raise Unclear("unseen_code", call.where)
    if call.name in ("c++", "g++", "gcc", "cc", "clang", "clang++", "swiftc", "rustc", "javac", "kotlinc", "tsc", "esbuild", "protoc"):
        for index, arg in enumerate(args[:-1]):
            if arg == "-o":
                call.write(args[index + 1])
                if args[index + 1].known and call.state.folder:
                    call.walk.files.built.add(call.walk.files.at(args[index + 1], call.state.folder))
        if call.name == "swiftc" and any(arg in ("-interpret", "-e") for arg in args) or any(arg.startswith("@") for arg in args):
            raise Unclear("unseen_code", call.where)
    if call.name in ("c++", "g++", "gcc", "cc", "clang", "clang++") and any(arg.startswith("-B") for arg in args):  # Where it looks for its own parts.
        raise Unclear("unknown_option", "-B")
    for index, arg in enumerate(args):
        if arg.startswith("--basetemp"):  # pytest empties this folder first.
            call.walk.files.delete(arg.rest(11) if "=" in arg else (args[index + 1 :] or [Arg("")])[0], call.state.folder, call.where)
    return runs(call)  # type: ignore[func-returns-value]


# With these words a program tells something or looks something over, whatever program it is. Not so with one that keeps secrets.
_ASKS_ABOUT = re.compile(r"list|ls|status|version|info|help|history|current|heads|routes|doctor|lint|check|validate|verify|typecheck|stats|about|diff")
_HOLDS_SECRETS = {"op", "pass", "gopass", "bw", "lpass", "vault", "keybase", "gpg", "age", "sops", "chamber", "doppler", "infisical", "aws-vault", "dashlane", "keepassxc-cli", "teller", "summon"}


def other(call: Call) -> Arg | None:
    """A program without a place in the lists: one of the project, a script, or nobody knows."""
    name = os.path.basename(call.name)
    if "/" in call.name:
        files, folder = call.walk.files, call.state.folder
        path = files.at(call.name, folder)
        if not files.is_inside(path):
            raise Unclear("unseen_code", call.name)
        place = os.path.basename(os.path.dirname(call.name))
        if len(call.args) == 1 and call.args[0] in ("--version", "--help") and path in files.built:
            return runs(call, call.name)  # type: ignore[func-returns-value]
        if name in _TOOLS and (name in ("gradlew", "mvnw", "manage.py") or place in ("bin", ".bin")) or name in _RUNS and place in ("bin", ".bin"):
            return call.again([Arg(name), *call.args])
        is_test = bool(re.search(r"(?:^|[_-])tests?$|^test[_-]", name))
        if is_test and (path in files.built or path.is_file() and path not in files.changed and not _is_text(path)):
            return runs(call, call.name)  # type: ignore[func-returns-value]  # the tests of a project, once they are built
        if path in files.changed or not path.exists() and call.walk.effects.of("runs_project"):  # Made by an earlier part of this command.
            if is_test and path not in files.changed:
                return runs(call, call.name)  # type: ignore[func-returns-value]
            raise Unclear("unseen_code", call.name)
        return _run_file(call, Arg(call.name), call.args)
    if any(_STAKES.fullmatch(word) or _LOSES.fullmatch(word) for arg in call.args[:3] if arg.known for word in words_of(arg)):
        raise Unclear("unknown_option", f"{call.name} {call.args[0]}")
    if call.args and call.args[0].known and call.name not in _HOLDS_SECRETS and (_ASKS_ABOUT.fullmatch(call.args[0]) or len(call.args) == 1 and call.args[0] in ("-V", "-h")):
        return runs(call, call.name)  # type: ignore[func-returns-value]
    raise Unclear("unknown_program", call.name)


def _make(call: Call, action: str, args: list[Arg]) -> None:
    from . import make

    make.make(call)


_KINDS: dict[str, Callable[[Call, str, list[Arg]], Arg | None]] = {
    "quiet": _quiet, "runs": _runs, "made": _made, "program": _program, "fetches": _fetches, "new": _new, "install": _install, "pipinstall": _pip_install, "edits": _edits, "publishes": _publishes,
    "access": _access, "setting": _setting, "asks": _asks, "deletes": _deletes, "stops": _stops, "exec": _exec, "uvx": _uvx, "uvrun": _uv_run, "pip": _pip, "script": _script, "goal": _goal, "bare": _bare,
    "workspace": _workspace, "workspaces": _workspaces, "tasks": _tasks, "nx": _nx, "targets": _targets, "gradle": _gradle, "maven": _maven, "cmake": _cmake, "xcode": _xcode, "xcrun": _xcrun, "mod": _go_mod,
    "kube": _kube, "simspawn": _sim_spawn, "package": _swift_package, "sub": _docker_sub, "compose": _compose, "gh": _gh, "services": _brew_services, "make": _make, "artisan": _framework(_ARTISAN), "rails": _framework(_RAILS), "manage": _framework(_MANAGE),
}  # fmt: skip
PROGRAMS: dict[str, Callable[[Call], Arg | None]] = {
    **dict.fromkeys(_RUNS, _checker), **dict.fromkeys(_TOOLS, _tool), "rustc": _checker,
    **dict.fromkeys(("python", "python3", *(f"python3.{n}" for n in range(8, 16))), _python),
    "node": _node, "ruby": _ruby, "ffmpeg": _ffmpeg, "php": _php, "java": _java, "perl": _perl, "psql": _psql, "mysql": _mysql, "mariadb": _mysql, "redis-cli": _redis, "valkey-cli": _redis,
    "pg_isready": lambda call: None, "jar": lambda call: call.read(*[a for a in call.args if a.endswith(".jar")]) if call.args[:1] and "t" in call.args[0] else _java(call),
    "javap": lambda call: call.read(*[a for a in call.args if a.endswith((".class", ".jar"))]), "pkg-config": lambda call: None, "tail-log": lambda call: None,
}  # fmt: skip
NUMBERS = NUMBER
