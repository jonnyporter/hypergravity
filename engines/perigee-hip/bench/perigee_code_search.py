"""Find function definitions in a fixed corpus of local CPython files.

Report evidence coverage independently from model accuracy. The target is
the line containing the definition. A docstring alone is insufficient.
No library text is written into the published results.
"""
import argparse
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import platform
import random
import sysconfig
import tempfile
import time

from perigee_duel import ENGINE, append, digest
from perigee_native import require, serve
import runtime


MODULES = """argparse ast asyncio/base_events asyncio/streams base64 bisect calendar
cmd code codeop collections/__init__ compileall concurrent/futures/_base configparser
contextlib copy csv ctypes/__init__ dataclasses datetime decimal difflib dis enum
email/message filecmp fileinput fnmatch fractions ftplib functools glob gzip hashlib heapq
hmac http/client http/cookiejar http/server importlib/metadata/__init__ importlib/_bootstrap_external importlib/util inspect ipaddress
json/__init__ json/decoder json/encoder linecache logging/__init__ logging/handlers
mimetypes multiprocessing/pool numbers operator os pathlib pickle pickletools pkgutil
platform plistlib pprint queue random re/__init__ runpy secrets selectors shutil shlex
signal site socket socketserver sqlite3/dbapi2 statistics string subprocess sysconfig
tarfile tempfile textwrap threading timeit traceback typing unittest/case urllib/parse
urllib/request uuid warnings wsgiref/simple_server xml/etree/ElementTree zipfile""".split()

# These questions contain no target name. A literal match is often hard.
# Do not tune on this set. Keep matches and misses in the output.
PARAPHRASES = (
    ("Create a human-readable multiline string representation of a nested dictionary with an optional width limit", "pformat"),
    ("Find which folder stores throwaway files on the current operating system", "gettempdir"),
    ("Tell me how much storage remains available on a volume", "disk_usage"),
    ("Return the nearest plausible spellings from a vocabulary for a mistyped input", "get_close_matches"),
    ("Where would I find the routine to delete a whole folder hierarchy recursively?", "rmtree"),
    ("How does the Python import system turn a source file path into the location for compiled bytecode?", "cache_from_source"),
    ("Convert an HTML form query into pairs while preserving repeated field names", "parse_qsl"),
    ("Add a prefix to each nonblank line of multiline text", "textwrap.indent"),
    ("Locate the specification for an importable module without executing the module itself", "importlib/util.find_spec"),
    ("How can I create an iterator that consumes successive file paths from the command line?", "input"),
    ("Recover a particular numbered source line from a file using a cache", "linecache.getline"),
    ("Return a number chosen from a Bell curve using a location and spread parameter", "gauss"),
    ("Remove the common leading whitespace before each line of a multiline string", "dedent"),
    ("Return the middle observation from sorted numerical data", "median"),
    ("Express a rational number as a tuple of two integers in lowest terms", "as_integer_ratio"),
    ("Resolve a shell command to its executable on the system PATH", "which"),
)


# New questions written after fixing the search prompt. Score this set
# separately. Module names disambiguate duplicate function names.
CHALLENGE = (
    ("Reverse the standard base-64 representation of a byte string", "base64.b64decode"),
    ("Turn a mapping of form field values into the string that follows a question mark in a web address", "urllib/parse.urlencode"),
    ("Combine six previously separated URL components back into a string", "urllib/parse.urlunparse"),
    ("Unzip the entire contents of a ZIP file to a destination folder", "zipfile.extractall"),
    ("Find the lowest few elements in a long iterable without sorting it all", "heapq.nsmallest"),
    ("Calculate the arithmetic average after converting the numbers to floats", "statistics.fmean"),
    ("Which source file defines a given Python object?", "inspect.getfile"),
    ("Find the parameter list and return annotation for a callable", "inspect.signature"),
    ("Clean up the indentation of a Python documentation string", "inspect.cleandoc"),
    ("Collect the attributes of an object without invoking descriptors or special attribute hooks", "inspect.getmembers_static"),
    ("Retrieve the currently handled exception and its call stack as a single printable string", "traceback.format_exc"),
    ("Randomly rearrange the elements of a list in place", "random.shuffle"),
    ("Pick several elements with replacement using relative probability weights", "random.choices"),
    ("Recursively match a file pattern under a Path object", "pathlib.rglob"),
    ("List the immediate children of a directory as Path objects", "pathlib.iterdir"),
    ("Delete a single file or symbolic link through a Path object", "pathlib.unlink"),
    ("Transfer the contents between two filenames without duplicating file metadata", "shutil.copyfile"),
    ("Run an external command and capture its standard output, raising an exception if it fails", "subprocess.check_output"),
    ("Memoize a function with eviction of the least recently used arguments", "functools.lru_cache"),
    ("Generate the remaining rich comparison methods on a class that implements equality and less-than", "functools.total_ordering"),
    ("Make a decorator preserve the original function's name and documentation", "functools.wraps"),
    ("Select a function implementation by the type of the first argument", "functools.singledispatch"),
    ("Build a dataclass dynamically by supplying the field specifications at runtime", "dataclasses.make_dataclass"),
    ("Get a record with one changed field while keeping the original frozen dataclass instance", "dataclasses.replace"),
    ("Return random bytes as a hexadecimal string suitable for an opaque identifier", "secrets.token_hex"),
    ("Retrieve information about the operating system, release, version and machine together", "platform.uname"),
    ("Establish a TCP connection with a hostname and port, trying the available network addresses", "socket.create_connection"),
    ("Turn regular expression metacharacters into literal characters in a pattern", "re/__init__.escape"),
    ("Delete an empty directory and successively remove its empty parents", "os.removedirs"),
    ("Parse a string of JSON into a Python data structure", "json/__init__.loads"),
    ("Convert a UTC time tuple to seconds since the Unix epoch", "calendar.timegm"),
    ("Fetch a named logger or the root logging object if no name was supplied", "logging/__init__.getLogger"),
)


# New, non-overlapping definitions selected after freezing the language
# detector and symbol expansion. Do not use these questions to tune it.
TRANSFER = [
    ("Get a random version-four universally unique identifier", "uuid.uuid4"),
    ("Create an identifier deterministically from a namespace and a name using version five", "uuid.uuid5"),
    ("Generate a secure random token that can go directly into a web address", "secrets.token_urlsafe"),
    ("Choose a cryptographically strong random integer from zero up to an exclusive limit", "secrets.randbelow"),
    ("Find the slope and intercept of the best straight line through paired observations", "statistics.linear_regression"),
    ("Give all values tied for the highest frequency in a collection", "statistics.multimode"),
    ("Compute the population standard deviation instead of the sample statistic", "statistics.pstdev"),
    ("How can I estimate the average speed over equal distances travelled at different speeds?", "statistics.harmonic_mean"),
    ("Return the starting day of the week and total days in the requested month", "calendar.monthrange"),
    ("Count the leap years from a starting year up to an exclusive final year", "calendar.leapdays"),
    ("Pick five different indices with no replacement from a population", "random.sample"),
    ("Draw from a continuous distribution with minimum, maximum and most likely value", "random.triangular"),
    ("Recover the exact slice of original code that corresponds to a syntax tree node", "ast.get_source_segment"),
    ("Convert a tree of syntax nodes back to equivalent Python source text", "ast.unparse"),
    ("Fill in absent line numbers and column offsets throughout a generated syntax tree", "ast.fix_missing_locations"),
    ("Read the documentation string associated with a class syntax node", "ast.get_docstring"),
    ("Determine whether an object can be used in an await expression", "inspect.isawaitable"),
    ("Obtain the live stack frame in which my Python code is executing", "inspect.currentframe"),
    ("Obtain the text defining a live function as a list of lines and its starting line number", "inspect.getsourcelines"),
    ("Check if a callable was declared with async def and yields values", "inspect.isasyncgenfunction"),
    ("Retrieve type hints without automatically evaluating string annotations", "inspect.get_annotations"),
    ("How do I pack a whole directory into a named compressed file?", "shutil.make_archive"),
    ("Recover files from a compressed bundle based on its name or format", "shutil.unpack_archive"),
    ("Recursively duplicate the whole contents of one directory in another directory", "shutil.copytree"),
    ("Determine the width and height of the console with a default if probing fails", "shutil.get_terminal_size"),
    ("Get the list of directories the operating system searches for programs", "os.get_exec_path"),
    ("Encode a path using the file system encoding and error handling policy", "os.fsencode"),
    ("Visit a directory tree and obtain a descriptor for every directory visited", "os.fwalk"),
    ("Create an entire hierarchy of absent parent directories", "os.makedirs"),
    ("Report which compiler built the running Python interpreter", "platform.python_compiler"),
    ("Find out if my Python runtime is CPython, PyPy or another implementation", "platform.python_implementation"),
    ("Identify the bitness and binary linkage format for an executable", "platform.architecture"),
    ("Resolve a short host name to a fully qualified domain name", "socket.getfqdn"),
    ("Create two connected sockets for local two-way traffic", "socket.socketpair"),
    ("Turn the address of a host and port into the possible socket address records", "socket.getaddrinfo"),
    ("Tell whether the machine can accept IPv4 and IPv6 on a single IPv6 socket", "socket.has_dualstack_ipv6"),
    ("Where can I find the actual implementation of matching a single filename against a shell pattern without case folding?", "fnmatch.fnmatchcase"),
    ("List wildcard paths one by one instead of allocating the full list", "glob.iglob"),
    ("Build a lazy iterator over matching text split by a regular expression", "re/__init__.finditer"),
    ("Where are repeated regular expression matches replaced along with returning the substitution count?", "re/__init__.subn"),
    ("Trim a one-line summary to a given width with a placeholder for missing words", "textwrap.shorten"),
    ("Find which dynamic fields occur in a dollar-based substitution template", "string.get_identifiers"),
    ("Combine already sorted input streams in order without loading all their items", "heapq.merge"),
    ("Convert a dataclass instance to a dictionary, descending into nested instances", "dataclasses.asdict"),
    ("List the attributes described by a dataclass, excluding class variables and constructor-only parameters", "dataclasses.fields"),
    ("Run a module found by its import name as if it were a script", "runpy.run_module"),
    ("Run code in an anonymous temporary module given a script filename", "runpy.run_path"),
    ("Convert a shell command to a list of separate arguments while respecting quotes", "shlex.split"),
]


def corpus(lib, methods=None):
    sources = []
    rows = []
    start = 1
    for module in MODULES:
        text = (lib/(module+".py")).read_text(encoding="utf8")
        banner = f"# File {module}.py\n"
        sources.extend([banner,text,"\n\n"])
        for node in ast.walk(ast.parse(text,filename=module)):
            if methods is not None and isinstance(node,ast.ClassDef):
                for member in node.body:
                    if isinstance(member,(ast.FunctionDef,ast.AsyncFunctionDef)):
                        methods.append((module,node.name,member.name,start+node.lineno,start+member.lineno))
            if not isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):
                continue
            rows.append((module,node.name,start+node.lineno,ast.get_docstring(node) or ""))
        start += text.count("\n")+3
    return "".join(sources), rows


def method_tasks(methods, count, seed):
    """Only the second half of the shuffled set is used for evaluation."""
    freq=Counter(r[2] for r in methods)
    pairs=Counter(r[1:3] for r in methods)
    pool=[r for r in methods if freq[r[2]]>=3 and pairs[r[1:3]]==1 and not r[2].startswith("_")]
    random.Random(25718).shuffle(pool)
    held_out=pool[len(pool)//2:]
    if count>len(held_out):
        raise ValueError(f"Only {len(held_out)} held-out qualified methods in this Python installation")
    for module,owner,name,a,b in random.Random(seed).sample(held_out,count):
        yield "qualified",module,f"{owner}.{name}",(a,b),f"Where is the method {owner}.{name} defined?"


def tasks(rows, count, seed, challenge=False, transfer=False):
    rng = random.Random(seed)
    freq = Counter(r[1] for r in rows)
    unique = [r for r in rows if freq[r[1]]==1 and not r[1].startswith("_") and len(r[1])>=5]
    examples = [r for r in unique if len(r[3].split())>=10 and r[1].lower() not in r[3].lower()]
    for module,name,line,_ in rng.sample(unique,count):
        yield "identifier",module,name,line,f"Where is the function {name} defined?"
    for module,name,line,desc in rng.sample(examples,count):
        words = ' '.join(desc.split()[:10])
        yield "docstring",module,name,line,f'Which function starts its documentation with "{words}"?'
    questions=list(PARAPHRASES)
    if challenge:
        questions.extend(CHALLENGE)
    if transfer:
        questions=list(TRANSFER)
    for i,(question, target) in enumerate(questions):
        source,_,name=target.rpartition(".")
        match = [r for r in rows if r[1]==name and (not source or source==r[0])]
        modules={m[0] for m in match}
        if len(modules)!=1:
            raise RuntimeError(f"{name} has {len(modules)} source modules")
        group="paraphrase" if i<len(PARAPHRASES) else "challenge"
        yield ("transfer" if transfer else group),match[0][0],name,tuple(r[2] for r in match),question


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe",type=Path,default=ENGINE/"bin/perigee.exe")
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--budget",type=int,default=512)
    parser.add_argument("--count",type=int,default=128)
    parser.add_argument("--seed",type=int,default=12042)
    parser.add_argument("--cpu",action="store_true",help="Use --search-only and check exact excerpt text")
    kind=parser.add_mutually_exclusive_group()
    kind.add_argument("--qualified",action="store_true",help="Test class and method coverage on held-out names")
    kind.add_argument("--skip-paraphrases",action="store_true")
    kind.add_argument("--paraphrases-only",action="store_true")
    parser.add_argument("--challenge",action="store_true")
    parser.add_argument("--transfer",action="store_true",help="Use the independent set of 48 definitions")
    expansion=parser.add_mutually_exclusive_group()
    expansion.add_argument("--expand",action="store_true",help="Ask Muse for query suggestions")
    expansion.add_argument("--auto",action="store_true",help="Skip suggestions on literal source requests")
    args=parser.parse_args()
    args.expand=args.expand or args.auto
    if args.cpu and args.expand:
        parser.error("CPU search does not generate suggestions")
    if args.qualified and (args.challenge or args.transfer):
        parser.error("--qualified is a separate method test")
    methods=[]
    text,defs=corpus(Path(sysconfig.get_path("stdlib")),methods)
    source=text.encode("utf8")
    if args.skip_paraphrases and args.challenge:
        parser.error("--challenge includes paraphrases")
    if args.transfer and (args.challenge or args.skip_paraphrases):
        parser.error("--transfer replaces --challenge and cannot skip paraphrases")
    if args.count<=0 or not 64<=args.budget<=16384:
        parser.error("use a positive sample count and 64 to 16384 source tokens")
    if args.qualified:
        try:
            cases=list(method_tasks(methods,args.count,args.seed))
        except ValueError as ex:
            parser.error(str(ex))
    else:
        cases=list(tasks(defs,0 if args.paraphrases_only else args.count,args.seed,args.challenge,args.transfer))
    if args.skip_paraphrases:
        cases=[x for x in cases if x[0] in ("identifier","docstring")]
    args.output.mkdir(parents=True)
    env=runtime.environment("rocm-10.0")
    if args.cpu:
        env.update(HIP_VISIBLE_DEVICES="-1",CUDA_VISIBLE_DEVICES="-1")
    sha=digest(args.exe)
    (args.output/"settings.json").write_text(json.dumps(dict(vars(args),exe_sha256=sha,
        python=platform.python_version(),corpus_sha256=hashlib.sha256(source).hexdigest(),
        corpus_lines=text.count("\n"),definitions=len(defs)),default=str,indent=2), encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"stdlib.txt"
        path.write_bytes(source)
        extra=["--search-auto" if args.auto else "--search-expand"] if args.expand else []
        if args.cpu:
            extra.append("--search-only")
        started=time.perf_counter_ns()
        with serve(args.exe,env,Path(tmp),"--document",path,"--search-tokens",args.budget,*extra,
                   timeout=max(240,10*len(cases) if args.expand else 240)) as (p,info):
            ready_ms=(time.perf_counter_ns()-started)/1e6
            if args.cpu:
                require(info.get("search_only") and info.get("vram_mib")==0 and
                        info.get("engine")=="perigee-search","wrong CPU engine")
            require(info.get("search_expand",False)==args.expand and
                    info.get("search_auto",False)==args.auto,"wrong expansion mode")
            print(f"Indexed {info['document_bytes']} bytes in {info['index_ms']} ms")
            totals=Counter()
            for i,(mode,module,name,line,query) in enumerate(cases):
                a=time.perf_counter_ns()
                p.send(dict(id=i,cmd="search",prompt=query))
                meta=p.receive()
                ms=(time.perf_counter_ns()-a)/1e6
                require(meta.get("id")==i and meta["event"] in ("sources","error"),"Bad search event")
                if meta["event"]=="error":
                    require("No matching passage" in meta["message"],"Unhandled error")
                allowed=line if isinstance(line,tuple) else (line,)
                spans=meta.get("sources",[])
                if args.cpu and spans:
                    excerpts="\n\n".join(f"[Source lines {s['first_line']}-{s['last_line']}]\n"+
                        source[s["begin"]:s["end"]].decode("utf-8") for s in spans)
                    require(meta.get("excerpts")==excerpts,"returned excerpts differ from document")
                hits=[any(s["first_line"]<=n<=s["last_line"] for s in spans) for n in allowed]
                hit=all(hits) if mode=="qualified" else any(hits)
                terms=meta.get("source_tokens",0)
                require(0<=terms<=args.budget,"selection budget exceeded")
                totals[mode]+=hit
                append(args.output/"samples.csv",dict(case=mode,i=i,module=module,name=name,line="/".join(map(str,allowed)),
                         coverage=int(hit),method=int(hits[-1]) if mode=="qualified" else "",
                         tokens=terms,wall_ms=round(ms,3),ready_ms=round(ready_ms,3),
                         index_ms=info["index_ms"],search_ms=meta.get("search_ms",""),
                         ranges='|'.join(f"{s['first_line']}-{s['last_line']}"
                                         for s in meta.get("sources",[])),
                         expanded=int(meta.get("expanded",False)),expand_ms=meta.get("expansion_ms",0),
                         locator=int(meta.get("literal_locator",False)),
                         language=info.get("search_language",""),symbols=int(meta.get("symbol_search",False)),
                         expansion_output=meta.get("expansion_output",0),
                         query_sha256=hashlib.sha256(query.encode()).hexdigest()))
            print(totals, Counter(row[0] for row in cases))


if __name__=="__main__":
    main()
