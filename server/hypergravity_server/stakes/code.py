"""Small pieces of code that come in a command, or in a short script. Python is read with a list of what is allowed: only
reading, working things out and printing, and changing files that are named. Everything else is unclear."""

from __future__ import annotations

import ast
import builtins
import itertools
import os
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from .files import Arg, Files, is_whole
from .places import fold
from .shell import Unclear
from .variables import is_harmless

if TYPE_CHECKING:
    from .programs import Call

# Modules of Python in which nothing on the list of attributes below does harm.
_PLAIN_MODULES = set("""
    json re collections collections.abc itertools functools math cmath statistics random string textwrap datetime time typing dataclasses enum decimal fractions copy pprint csv
    hashlib hmac base64 binascii struct unicodedata difflib ast tokenize token keyword glob fnmatch argparse configparser tomllib xml.etree.ElementTree xml.dom.minidom xml.etree xml
    html html.parser urllib urllib.parse uuid platform sysconfig locale calendar heapq bisect colorsys zlib contextlib abc numbers array types warnings traceback plistlib graphlib
    ipaddress zoneinfo email email.utils mimetypes reprlib secrets stat errno shlex linecache dis gc __future__ importlib
    """.split())  # fmt: skip
# For the others it is said name by name. What stands behind the bar has to be called on the spot, with files or words that are known.
_MODULES = {
    "os": "path environ getenv listdir walk scandir getcwd stat lstat sep linesep extsep curdir pardir cpu_count getpid getppid getuid uname name fspath fsencode fsdecode access R_OK W_OK X_OK F_OK "
          "devnull PathLike DirEntry error get_terminal_size readlink getloadavg | remove unlink makedirs mkdir",
    "os.path": "exists isfile isdir islink basename dirname splitext split abspath realpath relpath normpath expanduser getsize getmtime getctime commonpath commonprefix samefile lexists isabs join sep",
    "sys": "argv stdin stdout stderr exit path version version_info platform executable maxsize byteorder stdlib_module_names getrecursionlimit setrecursionlimit getsizeof flags implementation prefix "
           "base_prefix hexversion float_info getdefaultencoding getfilesystemencoding",
    "pathlib": "Path PurePath PurePosixPath", "pathlib.Path": "cwd home", "io": "StringIO BytesIO TextIOWrapper SEEK_SET SEEK_END | open", "codecs": "encode decode BOM_UTF8 | open",
    "tempfile": "gettempdir mkdtemp TemporaryDirectory", "logging": "getLogger INFO DEBUG WARNING ERROR CRITICAL NullHandler disable | basicConfig", "operator": "itemgetter add sub mul truediv floordiv mod neg "
    "eq ne lt le gt ge and_ or_ xor not_ contains concat index", "inspect": "signature getsource getsourcelines getsourcefile getdoc isfunction isclass ismethod iscoroutinefunction cleandoc Parameter",
    "importlib.metadata": "version metadata requires distributions distribution files PackageNotFoundError packages_distributions", "asyncio": "run gather sleep wait_for wait Queue Event Lock Semaphore "
    "create_task timeout TimeoutError CancelledError get_event_loop new_event_loop get_running_loop", "subprocess": "PIPE STDOUT DEVNULL CalledProcessError TimeoutExpired CompletedProcess | run check_output "
    "check_call call getoutput", "unittest.mock": "Mock MagicMock patch AsyncMock", "importlib.util": "find_spec",
}  # fmt: skip
# Packages that work things out. Where they write, the name of the function says so.
_PACKAGES = set("""
    numpy pandas scipy sklearn matplotlib seaborn PIL yaml toml tomli tomli_w tomlkit rich tabulate attr attrs pydantic jinja2 markdown markdown_it bs4 lxml regex tqdm packaging dateutil pytz
    sympy networkx msgpack orjson ujson jsonschema colorama termcolor pygments polars pyarrow h5py openpyxl docx pptx reportlab fitz cv2 imageio skimage tokenizers mlx numba typing_extensions
    more_itertools sortedcontainers cryptography pytest starlette fastapi flask django sqlalchemy click typer websockets httpx
    """.split())  # fmt: skip
_NAMES = set("""
    print len range enumerate zip map filter sorted reversed min max sum abs round int float str bool list dict set tuple frozenset bytes bytearray complex repr ascii chr ord hex oct
    bin format isinstance issubclass type hash id any all iter next slice divmod pow object super property staticmethod classmethod callable memoryview NotImplemented Ellipsis exit quit
    input __name__ __file__ __doc__ hasattr aiter anext
    """.split())  # fmt: skip
# Names behind a dot that only read or work something out, whatever they belong to.
_ATTRIBUTES = set("""
    __all__ __annotations__ __class__ __contains__ __doc__ __enter__ __eq__ __exit__ __file__ __getitem__ __hash__ __init__ __iter__ __len__ __lt__ __module__ __name__ __next__
    __qualname__ __repr__ __str__ __version__ _replace A ABC absolute abspath abstractmethod access accumulate aclose acos add add_argument add_mutually_exclusive_group
    add_note add_parser add_subparsers adler32 algorithms_available anchor AnnAssign annotation annotations Any append appendleft architecture arg args ArgumentParser array
    as_integer_ratio as_posix as_uri ASCII ascii_letters ascii_lowercase ascii_uppercase asctime asdict asin Assert Assign AST astimezone astuple AsyncFunctionDef atan atan2
    attr attrib Attribute AugAssign auto b16decode b16encode b32decode b32encode b64decode b64encode b85decode b85encode base_prefix basename basicConfig batched bidirectional
    BinOp bisect bisect_left bisect_right bit_count bit_length blake2b blake2s body BoolOp buffer byteorder BytesIO cache cached_property calcsize Call Callable called
    capitalize casefold cast catch_warnings category cbrt ceil center chain ChainMap childNodes choice choices ClassDef ClassVar clear close cmp_to_key col_offset comb
    combinations combinations_with_replacement combine combining COMMENT commonpath commonprefix comparators Compare compare_digest compile compress ConfigParser conjugate
    Constant context_diff contextmanager copy copysign correlation cos cosh count Counter cpu_count crc32 critical ctime curdir cwd cycle data dataclass date datetime day days
    debug DEBUG Decimal decode decompress decorator_list dedent deepcopy defaultdict degrees denominator deque Dict DictReader DictWriter difference digest digits dirname
    discard dist distribution distributions documentElement done DOTALL dropwhile dump dumps e east_asian_width elements ElementTree elts empty encode end end_col_offset
    end_lineno endswith Enum errno ERROR error escape exception exists exit exp expandtabs expanduser expm1 Expr expr extend extsep F_OK fabs factorial feed field fieldnames
    fields file_digest filemode filename files fill filterfalse filterwarnings Final find findall finditer findtext firstChild Flag flags floor flush fmean fmod FMT_BINARY
    FMT_XML For format format_exc format_map FormattedValue Fraction fragment from_bytes from_iterable fromhex fromisoformat fromkeys fromstring fromtimestamp fsdecode fsencode
    fspath fsum full fullmatch func FunctionDef gauss gcd generate_tokens Generic generic_visit geometric_mean get get_close_matches get_config_var get_config_vars
    get_docstring get_matching_blocks get_nowait get_opcodes get_path get_paths get_platform get_source_segment getAttribute getboolean getcontext getcwd getdoc
    getElementsByTagName getfloat getint getline getLogger getmtime getrecursionlimit getroot getsize getsizeof getsource geturl getvalue glob gmtime group groupby groupdict
    groups guess_type handlers harmonic_mean has_option has_section heapify heappop heappush heappushpop heapreplace hex hexdigest hexdigits hexlify hexversion home hostname
    hour HTMLParser hypot I id If IGNORECASE imag implementation Import ImportFrom indent index inf info INFO insert insort insort_left insort_right int IntEnum intersection
    ip_address ip_interface ip_network is_absolute is_dataclass is_dir is_file is_integer is_relative_to is_symlink isabs isalnum isalpha isascii isatty isclass isclose
    isdecimal isdigit isdir isdisjoint isfile isfinite isfunction isidentifier isinf islice islink islower ismethod isnan isnumeric isocalendar isoformat isoweekday isprintable
    isspace issubset issuperset istitle isupper itemgetter items iter iter_child_nodes iter_fields iter_unpack Iterable Iterator iterdir iterfind itertext join JoinedStr
    joinpath JSONDecodeError JSONEncoder keys keywords Lambda lastgroup lcm left level lexists line_num linear_regression lineno linesep List Literal literal_eval ljust load
    Load loads localtime log log10 log1p log2 lookup lower lru_cache lstat lstrip M mac_ver machine maketrans Mapping match maxlen maxsize md5 mean median merge metadata
    microsecond microseconds minute mktime mock_calls mode modf Module module monotonic month most_common msg MULTILINE multimode Name NAME name NamedTuple namedtuple names
    NAMESPACE_DNS NAMESPACE_URL nan ndiff netloc new NEWLINE nlargest node nodeName nodeType NodeVisitor normalize normalvariate normpath now nsmallest nullcontext Num NUMBER
    numerator OP op ops Optional options OrderedDict orelse overload owner pack PackageNotFoundError pairwise parameters params pardir parent parents parse parse_args
    parse_known_args parse_qs parse_qsl parseString partial partition parts Path path pattern perf_counter perm permutations pformat pi platform pop popitem popleft port pprint
    prec prefix PrettyPrinter print_exc print_help printable process_time processor prod product Protocol pstdev punctuation PurePath PurePosixPath put_nowait pvariance
    python_implementation python_version qsize quantiles quantize query quick_ratio quote QUOTE_ALL QUOTE_MINIMAL quote_plus R_OK radians Raise randint Random random randrange
    ratio RawConfigParser read read_bytes read_file read_string read_text reader readline readlines readlink real realpath reconfigure redirect_stderr redirect_stdout reduce
    relative_to release relpath remove removeprefix removesuffix repeat replace requires resolve result Return return_value returns reverse rfind rglob right rindex rjust root
    rotate ROUND_HALF_UP rpartition rsplit rstrip S S_IMODE S_ISDIR S_ISREG safe_substitute samefile sample scheme search second seconds sections seed sep Sequence
    SequenceMatcher Set set_defaults setdefault sha1 sha224 sha256 sha384 sha512 shlex shorten shuffle side_effect signature simplefilter SimpleNamespace sin singledispatch
    sinh sleep sniff Sniffer sort span split splitext splitlines sqrt st_ino st_mode st_mtime st_nlink st_size starmap start startswith stat static_order stderr stdev stdin
    stdlib_module_names stdout stem stmt Store Str StrEnum strerror strftime string STRING StringIO strip strptime sub subn Subscript substitute suffix suffixes suppress
    swapcase symmetric_difference system tag tail takewhile tan tanh target targets task_done tau tee Template test text TextIOWrapper time time_ns timedelta timestamp timezone
    title to_bytes tobytes today tok_name token_hex token_urlsafe tokenize tolist TopologicalSorter toprettyxml tostring total total_ordering total_seconds translate trunc Try
    Tuple TypedDict TypeVar tzinfo UnaryOp unescape unhexlify UNICODE unified_diff uniform union Union unpack unpack_from unparse unquote unquote_plus update upper urlencode
    urljoin urlparse urlsafe_b64decode urlsafe_b64encode urlsplit urlunparse urlunsplit UTC utc utcnow UUID uuid3 uuid4 uuid5 value values variance VERBOSE version version_info
    visit W_OK walk warn WARNING warning weekday While whitespace With with_name with_stem with_suffix with_traceback wrap wraps write writeheader writelines writer writerow
    writerows X X_OK year zfill zip_longest ZoneInfo
    """.split())  # fmt: skip
# These change files, so they have to be called on the spot, and it has to be known on which ones.
_FILE_CALLS = {"write_text", "write_bytes", "open", "mkdir", "touch", "unlink", "rmdir", "rename", "replace"}
_SAVES = {"to_csv", "to_json", "to_parquet", "to_excel", "to_html", "to_markdown", "save", "savez", "savez_compressed", "savetxt", "savefig", "imwrite", "imsave", "tofile", "save_npz", "write_image", "write_html"}
# Words in a name that say that more happens than working something out.
_RISKY = set("""
    send sendall sendto post put patch request requests upload download publish deploy push submit pay payment charge refund transfer order buy purchase checkout delete del remove rm drop
    destroy wipe purge reset erase truncate kill terminate shutdown reboot stop unlink rmtree move rename execute executemany exec eval system popen spawn run main start launch boot login
    logout auth token secret secrets password passwd credential credentials write save store dump persist commit rollback migrate seed install uninstall mail email notify tweet message invite
    share grant revoke chmod chown link symlink fork invoke trigger dispatch fire emit serve listen insert create update sync flush pickle unsafe connect client session urlopen urlretrieve
    socket subprocess shell command process worker daemon cancel close_account book reserve
    """.split())  # fmt: skip
_NODES = (
    ast.Module, ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr, ast.For, ast.While, ast.If, ast.With, ast.Try, ast.TryStar, ast.ExceptHandler, ast.Pass, ast.Break, ast.Continue,
    ast.Return, ast.Raise, ast.Assert, ast.Delete, ast.FunctionDef, ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith, ast.ClassDef, ast.Lambda, ast.arguments, ast.arg, ast.keyword, ast.Import, ast.ImportFrom, ast.alias, ast.Name, ast.Attribute,
    ast.Constant, ast.Call, ast.Subscript, ast.Slice, ast.Starred, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.JoinedStr, ast.FormattedValue, ast.List, ast.Tuple, ast.Dict,
    ast.Set, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension, ast.Yield, ast.YieldFrom, ast.withitem, ast.Global, ast.Nonlocal, ast.Match, ast.match_case, ast.pattern,
    ast.expr_context, ast.operator, ast.unaryop, ast.boolop, ast.cmpop,
)  # fmt: skip


def is_clean(folder: Path | None, files: Files | None = None) -> bool:
    """Whether no file here is taken for a module of Python. A types.py beside the code would run in its place."""
    if folder is None:
        return False
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    if files is not None:  # also what this command has put there
        names += [os.path.basename(one) for one in files.changed.names if os.path.dirname(one) == fold(folder.as_posix())]
    for name in names:
        first = name.split(".")[0]
        if first in sys.stdlib_module_names and (name.endswith((".py", ".so", ".pyc")) or name == first and (folder / name / "__init__.py").exists()):
            return False
    return True


def python(call: Call, text: str, folder: Path | None, file: str = "", args: list[Arg] | None = None) -> None:
    """`folder` is where Python looks for modules first. None when it doesn't look into any folder of the project."""
    if len(text) > 30_000:
        raise Unclear("too_long", file or "python")
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return  # Python would not run it either.
    _Reader(call, tree, folder, file, args or []).read()


@dataclass
class _Reader:
    call: Call
    tree: ast.Module
    folder: Path | None
    file: str
    args: list[Arg]
    modules: dict[str, str] = field(default_factory=dict)  # a name in the code, and what was imported under it
    own: set[str] = field(default_factory=set)  # names that the code itself gives
    stored: dict[str, list[ast.AST]] = field(default_factory=dict)  # and all that they may hold
    is_loose: bool = False  # code of the project takes part

    def read(self) -> None:
        nodes = list(ast.walk(self.tree))
        if len(nodes) > 20_000:
            raise Unclear("too_long", self.file)
        self.above = {id(child): node for node in nodes for child in ast.iter_child_nodes(node)}
        roots = [self.folder] if self.folder else []
        value = self.call.env.get("PYTHONPATH") or self.call.state.vars.get("PYTHONPATH")
        if isinstance(value, Arg) and self.call.state.folder:
            roots += [self.call.walk.files.at(part, self.call.state.folder) for part in value.split(":") if part]
        self.roots = roots
        self._collect(nodes)
        for node in nodes:
            if not isinstance(node, _NODES):
                raise Unclear("unseen_code", type(node).__name__)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                self._name(node)
            elif isinstance(node, ast.Attribute):
                self._attribute(node)
            elif isinstance(node, ast.Call):
                self._call(node)
            elif isinstance(node, ast.Subscript) and not isinstance(node.ctx, ast.Load) and self.dotted(node.value) in ("sys.path", "sys.modules", "os.environ"):
                self._changes(node)
        if any(not is_clean(root, self.call.walk.files) for root in self.roots) and self.modules:
            raise Unclear("unseen_code", "a module of the project with the name of one of Python")

    # Names

    def _collect(self, nodes: list[ast.AST]) -> None:
        """What is imported, which names the code gives, and what they may hold."""
        def store(target: ast.AST, value: ast.AST) -> None:
            for name in ast.walk(target):
                if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Store):
                    self.stored.setdefault(name.id, []).append(value if name is target else self.tree)

        functions = {node.name: node for node in nodes if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.decorator_list}
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.own.add(node.name)
                self.stored.setdefault(node.name, []).append(self.tree)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    store(target, node.value)
            elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)):
                store(node.target, node.value or self.tree)
            elif isinstance(node, ast.AugAssign):
                store(node.target, self.tree)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                store(node.target, ast.Starred(node.iter))
            elif isinstance(node, ast.withitem) and node.optional_vars is not None:
                store(node.optional_vars, node.context_expr)
            elif isinstance(node, ast.arg):
                self.stored.setdefault(node.arg, []).extend(self._given(node, nodes, functions))
            elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
                self.stored.setdefault(node.name, []).append(self.tree)
        self.own |= set(self.stored)
        for node in nodes:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self._import(alias.name, alias.name)
                    self._bind(alias.asname or alias.name.split(".")[0], alias.name if alias.asname else alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    raise Unclear("unseen_code", node.module or ".")
                for alias in node.names:
                    self._import(node.module or "", alias.name)
                    self._bind(alias.asname or alias.name, f"{node.module}.{alias.name}")
        if self.own & ({"open", "getattr", "__file__"} | set(self.modules)):
            raise Unclear("unseen_code", "a name that is given twice")

    def _bind(self, name: str, what: str) -> None:
        if self.modules.setdefault(name, what) != what:
            raise Unclear("unseen_code", name)

    def _import(self, module: str, name: str) -> None:
        first = module.split(".")[0]
        if name == "*":
            raise Unclear("unseen_code", module)
        if module in _PLAIN_MODULES or module in _MODULES or f"{module}.{name}" in _MODULES or first in _PACKAGES and first not in ("httpx", "websockets"):
            self.is_loose = self.is_loose or first in _PACKAGES
            return
        if first not in sys.stdlib_module_names and any((root / f"{first}.py").is_file() or (root / first).is_dir() for root in self.roots):
            self.is_loose = True
            self.call.fact("runs_project", module, "module")
            return
        raise Unclear("unseen_code", module)

    def _given(self, arg: ast.arg, nodes: list[ast.AST], functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef]) -> list[ast.AST]:
        """What a function of the code itself is called with."""
        arguments = self.above.get(id(arg))
        function = self.above.get(id(arguments))
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) or functions.get(function.name) is not function or not isinstance(arguments, ast.arguments):
            return [self.tree]
        places = [*arguments.posonlyargs, *arguments.args]
        if arg not in places or arguments.vararg or arguments.kwarg or not isinstance(self.above.get(id(function)), ast.Module):
            return [self.tree]
        at, found = places.index(arg), []
        for node in nodes:
            if isinstance(node, ast.Name) and node.id == function.name and isinstance(node.ctx, ast.Load):
                made = self.above.get(id(node))
                if not isinstance(made, ast.Call) or made.func is not node or any(isinstance(one, ast.Starred) for one in made.args) or any(key.arg is None for key in made.keywords):
                    return [self.tree]
                found.append(made.args[at] if at < len(made.args) else next((key.value for key in made.keywords if key.arg == arg.arg), self.tree))
        return found or [self.tree]

    def dotted(self, node: ast.AST) -> str:
        """The full name of something imported, such as os.path.join, whatever it is called here."""
        if isinstance(node, ast.Name):
            return self.modules.get(node.id, "")
        if isinstance(node, ast.Attribute) and (base := self.dotted(node.value)):
            return f"{base}.{node.attr}"
        return ""

    def _is_called(self, node: ast.AST) -> bool:
        above = self.above.get(id(node))
        return isinstance(above, ast.Call) and above.func is node

    def _name(self, node: ast.Name) -> None:
        if node.id in self.modules:
            above = self.above.get(id(node))
            if isinstance(above, ast.Attribute):
                return
            self._full(self.modules[node.id], node)
        elif node.id in ("open", "getattr"):
            if not self._is_called(node):
                raise Unclear("unseen_code", node.id)
        elif node.id not in _NAMES and node.id not in self.own and not _is_error(node.id):
            raise Unclear("unseen_code", node.id)

    def _full(self, name: str, node: ast.AST) -> None:
        """Something imported, at the end of its dots. A module by itself is never allowed, it could go on under another name."""
        if name in _MODULES and name != "pathlib.Path" or name in _PLAIN_MODULES and name != "glob.glob" or "." not in name:
            raise Unclear("unseen_code", name)
        if name == "pathlib.Path" and not self._is_called(node):
            above = self.above.get(id(node))  # isinstance(x, Path) and what is said about types are fine
            if not (isinstance(above, (ast.arg, ast.AnnAssign, ast.BinOp, ast.Subscript, ast.FunctionDef)) or isinstance(above, ast.Call) and isinstance(above.func, ast.Name) and above.func.id in ("isinstance", "map")):
                raise Unclear("unseen_code", name)
        first = name.split(".")[0]
        for known in (".".join(name.split(".")[:n]) for n in range(name.count("."), 0, -1)):
            if name == "pathlib.Path":
                return
            if known in _MODULES:
                free, _, called = _MODULES[known].partition("|")
                attr, *more = name[len(known) + 1 :].split(".")
                if attr in called.split() and not more and self._is_called(node) or attr in free.split() and all(one in _ATTRIBUTES and one not in _FILE_CALLS for one in more):
                    return
                raise Unclear("unseen_code", name)
        if first in _PACKAGES or name.split(".")[0] not in sys.stdlib_module_names:
            if not all(self._is_quiet(one) for one in name.split(".")[1:]):
                raise Unclear("unseen_code", name)
        else:
            known = next(".".join(name.split(".")[:n]) for n in range(name.count("."), 0, -1) if ".".join(name.split(".")[:n]) in _PLAIN_MODULES or n == 1)
            if any(part not in _ATTRIBUTES or part in _FILE_CALLS and name != "dataclasses.replace" for part in name[len(known) + 1 :].split(".")):
                raise Unclear("unseen_code", name)

    def _is_quiet(self, name: str) -> bool:
        return name in _SAVES or not name.startswith("__") and not any(word.lower() in _RISKY for word in re.split(r"[^A-Za-z0-9]+|(?<=[a-z0-9])(?=[A-Z])", name)) or name in _ATTRIBUTES

    def _attribute(self, node: ast.Attribute) -> None:
        if name := self.dotted(node):
            if not isinstance(self.above.get(id(node)), ast.Attribute) or self._is_called(node):
                self._full(name, node)
            return
        attr, base = node.attr, node.value
        if isinstance(base, ast.Call) and isinstance(base.func, ast.Name) and base.func.id == "type" or isinstance(base, ast.Attribute) and base.attr == "__class__":
            if attr not in ("__name__", "__qualname__", "__module__"):
                raise Unclear("unseen_code", attr)
            return
        if attr in _FILE_CALLS:
            if not self._is_called(node) and attr not in self.own:
                raise Unclear("unseen_code", attr)
        elif attr in _SAVES and self.is_loose:
            if not self._is_called(node):
                raise Unclear("unseen_code", attr)
        elif attr not in _ATTRIBUTES and attr not in self.own and attr not in ("returncode", "output", "check_returncode") and not (self.is_loose and self._is_quiet(attr)):
            raise Unclear("unseen_code", attr)

    def _changes(self, node: ast.AST) -> None:
        """sys.path, sys.modules or the environment are set to something."""
        name = self.dotted(node.value) if isinstance(node, ast.Subscript) else ""
        if name != "os.environ" or "subprocess" in self.modules.values():
            raise Unclear("unseen_code", name)
        keys = self.value(node.slice) if isinstance(node, ast.Subscript) else None
        if keys is None or not all(key.known and is_harmless(key, Arg("1"), self.call.walk.files) for key in keys):
            raise Unclear("variable", ast.unparse(node)[:60])

    # Calls

    def _call(self, node: ast.Call) -> None:
        call, func, name = self.call, node.func, self.dotted(node.func)
        files, folder = call.walk.files, call.state.folder
        options = {key.arg: key.value for key in node.keywords}
        attr = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        is_open = bool(node.args and any(isinstance(one, ast.Starred) for one in node.args)) or None in options
        if name.startswith("subprocess."):
            return self._start(node, options)
        if name.startswith(("sys.path.", "sys.modules.")) and attr not in ("index", "count", "copy", "get", "keys", "items"):
            place = self.value(node.args[-1]) if node.args and name.startswith("sys.path.") and attr in ("insert", "append") else None
            if place is None or not all(one.known for one in place) or folder is None:
                raise Unclear("unseen_code", ast.unparse(node)[:80])
            self.roots += [files.at(one, folder) for one in place]
            return None
        if name.startswith("os.environ.") and attr in ("update", "setdefault", "pop", "clear", "popitem"):
            return self._changes(node)
        if name == "logging.basicConfig":
            if is_open or set(options) - {"level", "format", "force", "stream", "datefmt", "style"}:
                raise Unclear("unseen_code", name)
        elif isinstance(func, ast.Name) and func.id == "getattr" and not name:
            what = node.args[1].value if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) else None
            if what not in _ATTRIBUTES or what in _FILE_CALLS:
                raise Unclear("unseen_code", "getattr")
        elif isinstance(func, ast.Name) and func.id == "open" and not name or name in ("io.open", "codecs.open"):
            if is_open or "opener" in options:
                raise Unclear("unseen_code", ast.unparse(node)[:80])
            self._open(node.args[0] if node.args else options.get("file") or options.get("filename"), node.args[1] if len(node.args) > 1 else options.get("mode"))
        elif name in ("os.remove", "os.unlink"):
            for one in self._must(node.args[0] if node.args else options.get("path"), is_open):
                files.delete(one, folder, call.where)
        elif name in ("os.makedirs", "os.mkdir"):
            for one in self._must(node.args[0] if node.args else options.get("name") or options.get("path"), is_open):
                files.make_folder(one, folder, call.where)
        elif isinstance(func, ast.Attribute) and not name and attr not in self.own:
            self._method(node, func, options, is_open)
        return None

    def _method(self, node: ast.Call, func: ast.Attribute, options: dict[str | None, ast.expr], is_open: bool) -> None:
        """A method of something whose kind isn't known. The names that a Path has for changing files count as that."""
        call, attr = self.call, func.attr
        files, folder = call.walk.files, call.state.folder
        if attr in ("write_text", "write_bytes"):
            for one in self._must(func.value, is_open):
                files.write(one, folder, call.where, edits=self._reads_too(one))
        elif attr == "open":
            if is_open:
                raise Unclear("unseen_code", ast.unparse(node)[:80])
            self._open(func.value, node.args[0] if node.args else options.get("mode"))
        elif attr == "mkdir":
            for one in self._must(func.value, is_open):
                files.make_folder(one, folder, call.where)
        elif attr == "touch":
            for one in self._must(func.value, is_open):
                files.write(one, folder, call.where, adds=True)
        elif attr in ("unlink", "rmdir"):
            for one in self._must(func.value, is_open):
                files.delete(one, folder, call.where)
        elif attr == "rename" or attr == "replace" and (is_open or len(node.args) + len(node.keywords) < 2 or not node.args):
            if options or len(node.args) != 1 or is_open:  # Path.replace moves a file, str.replace needs two words.
                raise Unclear("unseen_code", ast.unparse(node)[:80])
            for one in self._must(func.value, False):
                files.delete(one, folder, call.where, moves=True)
            for one in self._must(node.args[0], False):
                files.write(one, folder, call.where)
        elif attr in _SAVES and self.is_loose:
            for one in self._must(node.args[0] if node.args else options.get("fp") or options.get("fname") or options.get("path"), is_open):
                files.write(one, folder, call.where)
        elif attr == "write" and any(module.startswith("xml") for module in self.modules.values()):
            found = self.value(node.args[0]) if node.args else None  # A tree writes to a file that it is given by name.
            if found is None:
                raise Unclear("unknown_value", ast.unparse(node)[:80])
            for one in found:
                if len(one) < 200 and "\n" not in one:
                    files.write(one, folder, call.where)
        elif attr in ("read_text", "read_bytes", "iterdir"):
            for one in self.value(func.value) or []:
                call.read(one)

    def _must(self, node: ast.expr | None, is_open: bool) -> list[Arg]:
        found = self.value(node) if node is not None and not is_open else None
        if not found:
            raise Unclear("unknown_value", ast.unparse(node)[:80] if node is not None else self.file)
        return found

    def _open(self, file: ast.expr | None, mode: ast.expr | None) -> None:
        modes = self.value(mode) if mode is not None else [Arg("r")]
        if not modes or not all(one.known for one in modes):
            raise Unclear("unknown_value", ast.unparse(mode)[:80] if mode is not None else "open")
        call = self.call
        for one in modes:
            if set(one) <= set("rbtU"):
                for name in (self.value(file) if file is not None else None) or []:
                    call.read(name)
                continue
            for name in self._must(file, False):
                call.walk.files.write(name, call.state.folder, call.where, adds="a" in one or "+" in one and "w" not in one, edits=self._reads_too(name))

    def _reads_too(self, file: Arg) -> bool:
        """A script that reads a file before it writes it changes a part of it."""
        return any(fact.kind == "reads" and fact.name == file[:300] for fact in self.call.walk.effects.why)

    def _start(self, node: ast.Call, options: dict[str | None, ast.expr]) -> None:
        """subprocess.run and its like: another command."""
        call, shown = self.call, ast.unparse(node)[:80]
        if set(options) - {"capture_output", "text", "check", "cwd", "timeout", "stdout", "stderr", "encoding", "errors", "universal_newlines", "shell", "stdin", "input"} or len(node.args) != 1:
            raise Unclear("unseen_code", shown)
        state = call.state.copy()
        if "cwd" in options:
            place = self.value(options["cwd"])
            state.folder = call.walk.files.at(place[0], state.folder) if place and len(place) == 1 and place[0].known else None
        given = Arg("", False) if "input" in options or "stdin" in options else Arg("")
        what, shell = node.args[0], options.get("shell")
        if shell is not None and not (isinstance(shell, ast.Constant) and shell.value is False) or self.dotted(node.func) == "subprocess.getoutput":
            for text in self._must(what, False):
                if not text.known:
                    raise Unclear("unseen_code", shown)
                call.walk.read_script(text, state, given, "bash")
            return
        parts = what
        if isinstance(parts, ast.Name) and len(self.stored.get(parts.id, [])) == 1 and isinstance(self.stored[parts.id][0], (ast.List, ast.Tuple)):
            parts = self.stored[parts.id][0]  # type: ignore[assignment]
        if not isinstance(parts, (ast.List, ast.Tuple)) or not parts.elts:
            raise Unclear("unseen_code", shown)
        words = [self.value(one) or [Arg("", False, many=isinstance(one, ast.Starred))] for one in parts.elts]
        for chosen in itertools.islice(itertools.product(*words), 40):
            call.walk.call([*chosen], state, given, shown)
        if len(list(itertools.islice(itertools.product(*words), 41))) > 40:
            raise Unclear("too_long")

    # Values

    def value(self, node: ast.AST, depth: int = 0) -> list[Arg] | None:
        """All texts and paths that a piece of code may stand for. For some only the beginning is known. None when nothing is."""
        if depth > 8:
            return None
        found: list[Arg] = []
        for one in self._value(node, depth) or [None]:
            if one is None:
                return None
            if one not in found:
                found.append(one)
        return found if len(found) <= 40 else None

    def _value(self, node: ast.AST, depth: int) -> Iterator[Arg] | list[Arg] | None:
        def of(what: ast.AST) -> list[Arg] | None:
            return self.value(what, depth + 1)

        if isinstance(node, ast.Constant):
            return [Arg(node.value)] if isinstance(node.value, str) and node.value else None
        if isinstance(node, ast.Name):
            if node.id == "__file__" and self.file and self.call.state.folder:
                return [Arg(str(self.call.walk.files.at(self.file, self.call.state.folder)))]
            parts = [of(one) for one in self.stored.get(node.id, [])]
            return [one for part in parts for one in part or []] if parts and all(parts) else None
        if isinstance(node, (ast.IfExp, ast.BoolOp)):
            parts = [of(one) for one in ([node.body, node.orelse] if isinstance(node, ast.IfExp) else node.values)]
            return [one for part in parts for one in part or []] if all(parts) else None
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
            return self._join([of(node.left), of(node.right)], isinstance(node.op, ast.Div))
        if isinstance(node, ast.JoinedStr):
            return self._join([of(one.value) if isinstance(one, ast.FormattedValue) and one.format_spec is None else of(one) for one in node.values], False)
        if isinstance(node, ast.Starred):
            return self._each(node.value, of)
        if isinstance(node, ast.Attribute) and node.attr == "parent":
            return [Arg(os.path.dirname(one) or ".") for one in of(node.value) or [] if one.known] or None
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int):
            if self.dotted(node.value) == "sys.argv" and 0 < node.slice.value <= len(self.args) and not any(one.many for one in self.args[: node.slice.value]):
                return [self.args[node.slice.value - 1]]
            if isinstance(node.value, ast.Attribute) and node.value.attr == "parents" and (base := of(node.value.value)) and all(one.known for one in base):
                return [Arg("/".join(one.rstrip("/").split("/")[: -1 - node.slice.value]) or ("/" if one.startswith("/") else ".")) for one in base]
            return None
        return self._made(node, of) if isinstance(node, ast.Call) else None

    @staticmethod
    def _join(parts: list[list[Arg] | None], is_path: bool) -> list[Arg] | None:
        """Pieces put together. From the first one that isn't known on, only the beginning counts."""
        whole = parts[0]
        for part in parts[1:]:
            if not whole:
                return None
            joined: list[Arg] = []
            for start in whole:
                if not start.known or start.made:
                    joined.append(start)
                    continue
                lead = start.rstrip("/") + "/" if is_path else str(start)
                joined += [end if is_path and is_whole(end) else Arg(lead + end, end.known, safe=end.safe) for end in part] if part else [Arg(lead, False)]
            whole = joined
        return whole

    def _each(self, node: ast.expr, of: object) -> list[Arg] | None:
        """One of those that a loop goes through."""
        value = self.value
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("sorted", "list", "set", "reversed", "tuple") and node.args:
            return self._each(node.args[0], of)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            parts = [value(one) for one in node.elts]
            return [one for part in parts for one in part or []] if parts and all(parts) else None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("glob", "rglob", "iterdir") and (self.dotted(node.func) or "glob.glob") == "glob.glob":
            is_module = bool(self.dotted(node.func))
            pattern = node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) else "*"
            bases = [Arg(re.split(r"[*?\[]", str(pattern))[0].rpartition("/")[0] or ".")] if is_module else value(node.func.value)
            if isinstance(pattern, str) and ".." not in pattern and (is_module or not is_whole(pattern)) and bases and all(one.known for one in bases):
                return [Arg(one.rstrip("/") + "/", False, safe="name") for one in bases]
        if isinstance(node, ast.Name) and len(self.stored.get(node.id, [])) == 1 and isinstance(self.stored[node.id][0], (ast.List, ast.Tuple, ast.Set, ast.Call)):
            return self._each(self.stored[node.id][0], of)  # type: ignore[arg-type]
        return None

    def _made(self, node: ast.Call, of: object) -> list[Arg] | None:
        value, name, func = self.value, self.dotted(node.func), node.func
        if name == "tempfile.mkdtemp" or name == "tempfile.TemporaryDirectory" and not node.args and not node.keywords:
            return [Arg("", False, made=True)] if not any(key.arg == "dir" for key in node.keywords) else None
        if name == "tempfile.gettempdir":
            return [Arg("/tmp")]
        if name in ("os.getcwd", "pathlib.Path.cwd"):
            return [Arg(".")]
        if name == "pathlib.Path.home":
            return [Arg(self.call.walk.files.home.as_posix())]
        if node.keywords:
            return None
        if name in ("pathlib.Path", "pathlib.PurePath", "os.path.join") or isinstance(func, ast.Name) and func.id == "str" and len(node.args) == 1:
            return self._join([value(one) for one in node.args], True) if node.args else [Arg(".")]
        if name in ("os.path.abspath", "os.path.realpath", "os.path.normpath", "os.path.dirname", "os.path.expanduser") and len(node.args) == 1:
            found = value(node.args[0])
            if name.endswith("dirname"):
                return [Arg(os.path.dirname(one) or ".") for one in found] if found and all(one.known for one in found) else None
            return [self._home(one) for one in found] if found and name.endswith("expanduser") else found
        if isinstance(func, ast.Attribute) and not name:
            base = value(func.value)
            if func.attr in ("resolve", "absolute") and not node.args:
                return base
            if func.attr == "expanduser" and base:
                return [self._home(one) for one in base]
            if func.attr == "joinpath":
                return self._join([base, *(value(one) for one in node.args)], True)
            if func.attr in ("with_suffix", "with_name") and base and all(one.known for one in base) and len(node.args) == 1:
                ends = value(node.args[0]) or [Arg("", False)]
                cut = (lambda one: os.path.splitext(one)[0]) if func.attr == "with_suffix" else (lambda one: os.path.join(os.path.dirname(one), ""))
                return [Arg(cut(one) + end, end.known) for one in base for end in ends]
        return None

    def _home(self, one: Arg) -> Arg:
        return Arg(self.call.walk.files.home.as_posix() + one[1:], one.known) if one.startswith("~/") or one == "~" else one


def _is_error(name: str) -> bool:
    found = getattr(builtins, name, None)
    return isinstance(found, type) and issubclass(found, BaseException)


# JavaScript, for `node -e` and `node -p`

_QUIET_JS = re.compile(
    r"""(?:\s+|//[^\n]*|/\*.*?\*/|'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\$]|\\.)*`|\d[\w.]*|=>|\.\.\.|[-+*/%<>=!&|?:;,.(){}\[\]]|[A-Za-z_$][\w$]*)*""", re.S
)
_JS_WORDS = set("""
    const let var if else for of in while do return function new typeof null undefined true false this break continue switch case default try catch finally throw async await
    console log error table dir JSON parse stringify Object keys values entries fromEntries assign Array isArray from length map filter reduce forEach join split slice splice sort reverse
    includes indexOf lastIndexOf find findIndex findLast some every flat flatMap concat push pop shift unshift fill at String Number Boolean parseInt parseFloat toString toFixed trim trimStart
    trimEnd replace replaceAll match matchAll test exec startsWith endsWith padStart padEnd toLowerCase toUpperCase charAt charCodeAt fromCharCode substring substr repeat localeCompare
    Math max min round floor ceil abs sqrt pow random PI Date now toISOString getTime Map Set WeakMap has get set add delete clear size Symbol iterator Promise resolve all then
    process argv version versions platform arch exit cwd memoryUsage uptime env NODE_ENV
    require fs path os url util semver readFileSync existsSync readdirSync statSync isDirectory isFile basename dirname extname relative normalize inspect format utf8 URL URLSearchParams
    searchParams hostname pathname cpus totalmem Intl NumberFormat DateTimeFormat RegExp Error BigInt isInteger isNaN Infinity NaN dependencies devDependencies scripts name
    """.split())  # fmt: skip
_JS_MODULES = re.compile(r"(?:node:)?(?:fs|path|os|url|util)|\.{1,2}/[\w./-]+\.json")


def javascript(call: Call, text: str) -> None:
    """Every word has to be one that only reads or prints, or a name that the code itself sets."""
    # import { a as b } from "x" is const { a: b } = require("x")
    text = re.sub(r"\bimport\s+(?:\*\s*as\s+)?([\w$]+|\{[\w$,\s]*\})\s+from\s+(['\"][^'\"\n]*['\"])", lambda m: f"const {re.sub(r' +as +', ': ', m[1])} = require({m[2]})", text)
    if len(text) > 20_000 or not _QUIET_JS.fullmatch(text) or re.search(r"\\[ux]|\[\s*[^\]\d'\"\w\s]", text):
        raise Unclear("unseen_code", "node -e")
    bare = re.sub(r"//[^\n]*|/\*.*?\*/|'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"|`(?:[^`\\$]|\\.)*`", " \0 ", text, flags=re.S)
    own = set(re.findall(r"\b(?:const|let|var|function)\s+([A-Za-z_$][\w$]*)", bare)) | {
        name for group in re.findall(r"(?:\b(?:const|let|var)\s*[{\[]|\()([\w$,\s:]*)[)}\]]\s*(?:=>|=|\{|of\b)|\b([\w$]+)\s*=>", bare) for part in group for name in re.findall(r"[\w$]+", part)
    }
    loose = {word for word in re.findall(r"(?<![\w$.])[A-Za-z_$][\w$]*", re.sub(r"[A-Za-z_$][\w$]*\s*:(?!:)", " ", bare))}
    risky = {"constructor", "prototype", "mainModule", "binding", "dlopen", "Function", "eval", "globalThis", "global", "module", "process", "require", "child_process", "import"} - {"process", "require"}
    if loose - own - _JS_WORDS or set(re.findall(r"[A-Za-z_$][\w$]*", bare)) & risky or own & {"require", "process", "console"}:
        raise Unclear("unseen_code", "node -e")
    if re.search(r"\b(?:process|fs|require\([^)]*\)|os)\s*(?:\?\.)?\s*\[", text) or re.search(r"\brequire\b(?!\s*\()", bare):
        raise Unclear("unseen_code", "node -e")
    for name in re.findall(r"\brequire\s*\(([^)]*)\)", text):
        if not (match := re.fullmatch(r"\s*(['\"])(.*)\1\s*", name)) or not _JS_MODULES.fullmatch(match[2]):
            raise Unclear("unseen_code", f"require({name})")
        if match[2].startswith("."):
            call.read(Arg(match[2]))
    allowed = _JS_WORDS | own
    for owner, name in re.findall(r"\b(fs|process|os)\s*\??\.\s*([\w$]+)", bare):
        if name not in allowed:
            raise Unclear("unseen_code", f"{owner}.{name}")
    if re.search(r"\b(?:writeFile\w*|appendFile\w*|unlink\w*|rm\w*|rename\w*|copyFile\w*|mkdir\w*|symlink\w*|link\w*|chmod\w*|chown\w*|exec\w*Sync|spawn\w*|fork|kill|createWriteStream|open\w*|write|cp\w*|truncate\w*|utimes\w*|fetch|promises)\b", bare):
        raise Unclear("unseen_code", "node -e")
