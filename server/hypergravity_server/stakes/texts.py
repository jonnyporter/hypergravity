"""Small languages that come as an argument: sed, awk and SQL. Most of what is written in them only prints. A few words in
each of them write files or start programs, and those have to be found without taking a pattern for a command."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .files import UNKNOWN, Arg
from .shell import Unclear

if TYPE_CHECKING:
    from .programs import Call


class _Wrong(Exception):
    """The program itself would not take this either."""


# sed


def sed(call: Call) -> Arg:
    is_bsd = call.name == "sed"
    given = call.split("-nEruslaz -e= -f= -i? --quiet --silent --regexp-extended --separate --expression= --file= --in-place? --null-data --posix")
    script = [str(v) if v.known else None for v in given.values("-e", "--expression")]
    files, is_edit = list(given.rest), given.has("-i", "--in-place")
    for name in given.values("-f", "--file"):
        script.append(call.text_of(name))
    # The sed of the Mac takes the word behind -i as an ending for the old file, the one of GNU doesn't.
    tried = [(script, files)]
    if is_edit and is_bsd and given.value("-i") is None and files:
        words = [arg for arg in call.args[_place(call.args, "-i") + 1 :]]
        first = words[0] if words else Arg("")
        if first.known and not first:
            files = [f for f in files if f is not first]
            tried = [(script, files)]
        elif not script:
            tried.append((script, files[1:]))
    prints = False
    for index, (lines, names) in enumerate(tried):
        lines = list(lines)
        if not lines:
            if not names:
                raise Unclear("not_understood", call.where)
            lines, names = [str(names[0]) if names[0].known else None], names[1:]
        if None in lines:
            raise Unclear("unknown_value", call.where)
        text = "\n".join(line for line in lines if line is not None)
        try:
            prints = _sed_script(call, text, is_bsd) or prints
        except _Wrong as error:
            if index == 0:
                raise Unclear("not_understood", text) from error
            continue
        if is_edit:
            call.write(*names, edits=True)
        else:
            call.read(*names)
    return Arg("", False, many=True, safe=call.given.safe) if not prints and call.given.safe and not given.rest[1:] else UNKNOWN


def _place(args: list[Arg], option: str) -> int:
    return next((i for i, arg in enumerate(args) if arg == option or re.fullmatch(r"-[nEru]*i", arg)), len(args))


def _sed_script(call: Call, text: str, is_bsd: bool) -> bool:
    """Goes through the commands of a script. Both ways to read a slash between [ and ] have to be harmless when both work."""
    try:
        changes = _sed_read(call, text, is_bsd)
    except _Wrong:
        return _sed_read(call, text, not is_bsd)
    if "[" in text:
        try:
            _sed_read(call, text, not is_bsd)
        except _Wrong:
            pass
    return changes


def _sed_read(call: Call, text: str, has_sets: bool) -> bool:
    at, end, changes = 0, len(text), False

    def until(sign: str, start: int) -> int:
        """Where a pattern ends that began behind `sign`."""
        in_set = False
        while start < end:
            if text[start] == "\\":
                start += 1
            elif in_set:
                if text[start] == "]":
                    in_set = False
            elif text[start] == sign:
                return start
            elif text[start] == "[" and has_sets:
                in_set = True
                start += 2 if text[start + 1 : start + 2] == "^" else 1
                if text[start : start + 1] != "]":
                    continue
            elif text[start] == "\n":
                raise _Wrong
            start += 1
        raise _Wrong

    while at < end:
        if text[at] in " \t\n;":
            at += 1
            continue
        for part in (1, 2):  # addresses
            if match := re.compile(r"\d+(?:~\d+)?|\$|[+~]\d+").match(text, at):
                at = match.end()
            elif text[at] == "/" or text[at] == "\\" and at + 1 < end:
                sign = text[at] if text[at] == "/" else text[at + 1]
                at = until(sign, at + (1 if text[at] == "/" else 2)) + 1
                while at < end and text[at] in "IM":
                    at += 1
            elif part == 2:
                raise _Wrong
            while at < end and text[at] in " \t":
                at += 1
            if part == 1 and at < end and text[at] == ",":
                at += 1
                while at < end and text[at] in " \t":
                    at += 1
                continue
            break
        while at < end and text[at] in " \t!":
            at += 1
        if at >= end:
            raise _Wrong
        command = text[at]
        at += 1
        line = text.find("\n", at)
        line = end if line < 0 else line
        if command in "{}=dDgGhHnNpPxzF":
            continue
        if command in "lqQL":
            at = re.compile(r"\s*\d*").match(text, at).end()  # type: ignore[union-attr]
        elif command in "btT:":
            if match := re.compile(r"[ \t]*[\w.-]*(?=[ \t]*(?:[;}\n]|$))").match(text, at):
                at = match.end()
            else:
                raise _Wrong
        elif command == "#":
            at = line
        elif command in "aic":
            changes = True
            while line < end and text[line - 1] == "\\":
                line = text.find("\n", line + 1)
                line = end if line < 0 else line
            at = line
        elif command in "rR":
            call.read(Arg(text[at:line].strip()))
            at = line
        elif command in "wW":
            call.write(Arg(text[at:line].strip()))
            at = line
        elif command in "sy":
            sign = text[at : at + 1]
            if not sign or sign in "\n\\":
                raise _Wrong
            middle = until(sign, at + 1)
            sets, has_sets = has_sets, False  # The second half is no pattern.
            at = until(sign, middle + 1) + 1
            has_sets, changes = sets, True
            while command == "s" and at < end and text[at] in "gpiImMe0123456789w":
                if text[at] == "e":
                    raise Unclear("unseen_code", text)
                if text[at] == "w":
                    call.write(Arg(text[at + 1 : line].strip()))
                    at = line
                    break
                at += 1
        elif command == "e":
            raise Unclear("unseen_code", text)
        else:
            raise _Wrong
        while at < end and text[at] in " \t":
            at += 1
        if at < end and text[at] not in ";}\n#":
            raise _Wrong
    return changes


# awk


def awk(call: Call) -> Arg:
    given = call.split("-F= -v= -f= -h -V -b -c -C -S -s -n -N -r -P --field-separator= --assign= --file= --re-interval --posix --traditional --csv --sandbox", stops=True)
    rest = list(given.rest)
    programs = [call.text_of(name) for name in given.values("-f", "--file")]
    if not programs:
        if not rest:
            return UNKNOWN
        if not rest[0].known:
            raise Unclear("unknown_value", call.where)
        programs = [str(rest.pop(0))]
    for text in programs:
        _awk_read(call, text)
    names = [name for name in rest if not re.match(r"[A-Za-z_]\w*=", name)]
    call.read(*names)
    fields = r"\s*(?:\S*\s*)?\{\s*print\s+\$(?:\d+|NF)\s*;?\s*\}\s*"
    if call.given.safe == "name" and not names and re.fullmatch(fields, programs[0]) and "-F" not in call.args:
        return Arg("", False, many=True, safe="name")
    return UNKNOWN


_AWK = re.compile(
    r"""(?P<space>[ \t\r]+|\\\n|\#[^\n]*)|(?P<text>"(?:[^"\\\n]|\\.|\\\n)*")|(?P<number>\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+)|(?P<name>[A-Za-z_]\w*)|"""
    r"""(?P<sign>&&|\|\||\|&|>>|[<>=!]=|\+\+|--|\*\*=?|[-+*/%^]=|!~|[][(){},;\n+*%^!<>|?:~$=/@-])""",
    re.S,
)


def _awk_read(call: Call, text: str) -> None:
    """Awk writes with `print > "file"` and starts programs with system() and |. Elsewhere > compares."""
    at, before, depth = 0, "\n", 0
    printing: int | None = None  # how deep the brackets are where the print stands
    waits = ""  # a > or a getline < was just read, and now its file has to come
    while at < len(text):
        if text[at] == "/" and before in ("(", ",", "!", "~", "!~", "&&", "||", "{", "}", ";", "\n", "?", ":", "=", "==", "!=", "return", "print", "+", "-", "*", "in", "&"):
            end = at + 1
            while end < len(text) and text[end] not in "/\n":
                end += 2 if text[end] == "\\" else 1
            inside = text[at + 1 : end]
            if end >= len(text) or text[end] == "\n" or re.search(r"\[[^\]]*$", re.sub(r"\\.", "", inside).replace("[]", "[").replace("[^]", "[")):
                raise Unclear("not_understood", text)  # Not every awk ends a pattern here.
            at, before = end + 1, "value"
            continue
        match = _AWK.match(text, at)
        if not match:
            raise Unclear("not_understood", text)
        at, kind, token = match.end(), match.lastgroup, match[0]
        if kind == "space":
            continue
        if waits:
            if kind != "text" or "\\" in token or re.compile(r"[ \t]*(?:[;}\n)]|$)").match(text, at) is None:
                raise Unclear("unknown_value", text)
            (call.read if waits == "<" else call.write)(Arg(token[1:-1]))
            waits, before = "", "value"
            continue
        if token in ("|", "|&", "@", "system", "extension", "include", "load"):
            raise Unclear("unseen_code", token)
        if token == "getline":
            if match := re.compile(r"\s*(?:[A-Za-z_]\w*(?:\[[^\]]*\])?|\$\d+)?\s*(<)?").match(text, at):
                at, waits = match.end(), match[1] or ""
            before = "value"
            continue
        if token in ("print", "printf"):
            printing, before = depth, "print"
            continue
        if token in ("(", "[", "{"):
            depth += 1
        elif token in (")", "]", "}"):
            depth -= 1
        if token in (";", "\n", "}", "{"):
            printing = None
        elif token in (">", ">>") and printing == depth:
            waits, printing = ">", None
        before = token if kind == "sign" and token not in (")", "]") or token in ("return", "in") else "value"
    if waits:
        raise Unclear("not_understood", text)


# SQL

_CHANGES = re.compile(r"insert|update|delete|drop|alter|create|replace|attach|detach|vacuum|reindex|truncate|merge|begin|commit|end|analyze|savepoint|release|rollback", re.I)
_LOSES = re.compile(r"delete|drop|update|replace|truncate|alter", re.I)
_SQL_READS = re.compile(
    r"count|sum|avg|min|max|total|median|mode|std\w*|var\w*|percentile\w*|corr|every|bool_\w+|bit_\w+|coalesce|ifnull|nullif|isnull|nvl|iif|if|cast|try_cast|convert|typeof|abs|round|ceil\w*|floor|trunc|mod|power|sqrt|"
    r"exp|ln|log\d*|sign|random|rand|greatest|least|lower|upper|[lu]case|initcap|length|len|char_length|octet_length|substr\w*|left|right|[lr]?trim|[lr]pad|concat\w*|group_concat|string_agg|listagg|replace|translate|reverse|"
    r"repeat|instr|position|locate|strpos|split_part|format|printf|quote\w*|hex|unhex|md5|sha\d*|soundex|ascii|char|chr|unicode|like|glob|regexp\w*|date\w*|time\w*|julianday|unixepoch|strftime|str_to_date|now|age|"
    r"extract|epoch|year|quarter|month|week\w*|day\w*|hour|minute|second|last_day|cur\w+|getdate|sysdate|to_\w+|from_unixtime|make_(?:date|time|interval)\w*|json\w*|xmlagg|array\w*|cardinality|unnest|generate_series|"
    r"row_number|rank|dense_rank|percent_rank|cume_dist|ntile|lag|lead|first_value|last_value|nth_value|grouping|rollup|cube|sets|over|filter|within|partition|exists|not|in|any|all|some|and|or|on|as|from|join|where|"
    r"having|then|else|when|case|between|select|with|values|using|by|distinct|union|except|intersect|limit|offset|returning|recursive|materialized|interval|row|tablesample|lateral|is|"
    r"pg_(?:size|get|total|relation|table|indexes|database|column|stat_get|is|backend_pid|encoding|typeof)\w*|version|sqlite_version|database|schema|user|current_\w+|has_\w+|col_description|obj_description|changes|"
    r"total_changes|last_insert_\w+|found_rows|uuid\w*|gen_random_uuid|newid|st_(?!as_raster)\w+|similarity|ts_\w+|plainto_\w+|websearch_\w+|numeric|decimal|varchar|int\w*|text|bigint|double|real|float|boolean",
    re.I)
_CODE = re.compile(r"writefile|edit|load_extension|zipfile|fts3_tokenizer|readfile|shell|system", re.I)
_QUIET_DOTS = re.compile(r"\.(?:tables|schema|indexes|indices|databases|dbinfo|headers?|mode|width|separator|nullvalue|timeout|show|stats|timer|eqp|"
                         r"dump|fullschema|echo|changes|quit|exit|help|print|limit|bail|expert)\b(?!.*\|).*")  # fmt: skip


def sql_of(text: str) -> tuple[bool, bool]:
    """Whether a text in SQL changes something, and whether something can get lost by it."""
    if re.search(r"\\['\"`]|/\*[!+]", text):  # MySQL reads these in its own way, and runs what is in such a comment.
        raise Unclear("not_understood", text)
    bare = re.sub(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`[^`]*`|\[[^\]]*\]|--[^\n]*|/\*.*?\*/", " x ", text, flags=re.S)
    if re.search(r"['\"`\[]|/\*", bare):
        raise Unclear("not_understood", text)
    if match := re.search(r"\b(" + _CODE.pattern + r")\s*\(", bare, re.I):
        raise Unclear("unseen_code", match[1])
    changes = loses = False
    for one in filter(None, (piece.strip() for piece in bare.split(";"))):
        words = re.findall(r"\w+", one)
        first = words[0].lower() if words else ""
        if first == "explain" and re.match(r"explain\b(?:\s*\([^)]*)?[\s(]*analy[sz]e\b", one, re.I):  # It runs what it explains.
            words = [word for word in words[1:] if not re.fullmatch(r"analy[sz]e|verbose|buffers|format|json|text|true|false|on|off|costs|timing", word, re.I)]
            first = words[0].lower() if words else ""
        if first == "pragma" and re.fullmatch(r"pragma\s+(?:\w+\.)?(?:\w+|(?:table_x?info|table_list|index_x?info|index_list|foreign_key_list|foreign_key_check|integrity_check|quick_check)\s*\([^)]*\))", one, re.I):
            continue
        if re.search(r"\binto\s+(?:out|dump)file\b", one, re.I):
            raise Unclear("unseen_code", "outfile")
        if first in ("select", "with", "values", "show", "describe"):  # A function may do anything, unless it is one that everybody knows.
            named = {word.lower() for word in re.findall(r"(?:\bwith|,|\brecursive)\s+(\w+)\s*\([^)]*\)\s*as\b", one, re.I)}
            for word in re.findall(r"(\w+)\s*\(", one):
                if not _SQL_READS.fullmatch(word) and word.lower() not in named:
                    raise Unclear("unseen_code", word)
        if first not in ("select", "with", "explain", "values", "show", "describe") and not _CHANGES.fullmatch(first):
            raise Unclear("not_understood", text)
        if first not in ("select", "explain", "values", "show", "describe") or re.search(r"\binto\b", one, re.I):
            found = [word for word in words if _CHANGES.fullmatch(word)]
            changes = changes or bool(found)
            loses = loses or any(_LOSES.fullmatch(word) for word in found)
    return changes, loses


def sqlite(call: Call) -> Arg:
    given = call.split("-header -noheader -column -csv -json -line -list -box -table -markdown -html -tabs -quote -ascii -readonly -batch -bail -safe -echo -stats "
                       "-version -separator= -newline= -nullvalue= -cmd= -init! -mmap= -unsafe-testing!", is_long=True)  # fmt: skip
    if not given.rest:
        raise Unclear("not_understood", call.where)
    base, *texts = given.rest
    if not texts and not given.values("-cmd"):
        texts = [call.given]
    changes = loses = False
    for text in [*given.values("-cmd"), *texts]:
        if not text.known:
            raise Unclear("unknown_value", call.where)
        lines = [line for line in text.splitlines() if line.strip()]
        for dot in [line.strip() for line in lines if line.lstrip().startswith(".")]:
            if not _QUIET_DOTS.fullmatch(dot):
                raise Unclear("unknown_option", dot)
        one, other = sql_of("\n".join(line for line in lines if not line.lstrip().startswith(".")))
        changes, loses = changes or one, loses or other
    call.read(base) if base and base != ":memory:" else None
    if changes and base and base != ":memory:":
        call.write(base, edits=not loses)
    return UNKNOWN


# Perl, as people use it in a line


def perl_of(text: str) -> None:
    """Only s/this/that/, y/abc/def/ and print, each maybe with an if and a pattern. A pattern of Perl can hold code, so not with these."""
    if re.search(r"@\{|\$\{|\(\?\??\{|`|\$\(|@\(|<", text):
        raise Unclear("unseen_code", text)
    at, end = 0, len(text)

    def until(sign: str, start: int) -> int:
        while start < end and text[start] != sign:
            start += 2 if text[start] == "\\" else 1
        if start >= end:
            raise Unclear("not_understood", text)
        return start

    while at < end:
        if text[at] in " \t\n;":
            at += 1
            continue
        if match := re.compile(r"(s|y|tr|m)?\s*([/|#!,:~%{])").match(text, at):
            kind, sign, at = match[1] or "m", match[2], match.end()
            if sign == "{" and kind != "m":
                at = until("}", at) + 1
                match = re.compile(r"\s*\{").match(text, at)
                if not match:
                    raise Unclear("not_understood", text)
                at = until("}", match.end()) + 1
            elif sign == "{" or not match[1] and sign != "/":
                raise Unclear("not_understood", text)
            else:
                at = until(sign, at) + 1
                at = until(sign, at) + 1 if kind != "m" else at
            flags = re.compile(r"[a-z]*").match(text, at)
            assert flags is not None
            if set(flags[0]) - set("gimsxord"):
                raise Unclear("unseen_code", text)
            at = flags.end()
        elif match := re.compile(r"print(?:\s+\$[_&1-9])?|(?:if|unless|and|or|next|last)\b|\$\.?\s*(?:==|<=|>=|!=|\.\.)?\s*\d*|\d+(?:\s*\.\.\s*\d+)?|&&|\|\||!").match(text, at):
            if match.end() == at:
                raise Unclear("not_understood", text)
            at = match.end()
        else:
            raise Unclear("not_understood", text)


# Short code in Ruby and PHP

RUBY_PARTS = {"json", "yaml", "csv", "date", "time", "set", "pp", "digest", "bigdecimal", "pathname", "psych"}
_WORDS = {
    "ruby": set("""
        puts print p pp do end if unless else elsif then and or not nil true false in while next break JSON YAML CSV Date Time File Dir Hash Array String Integer Float Set ARGV STDIN
        parse load_file safe_load_file safe_load generate pretty_generate dump read readlines foreach exist basename dirname extname join glob each each_with_index each_with_object
        each_line map flat_map select reject filter_map filter find sort sort_by uniq keys values dig fetch count size length first last sum min max min_by max_by to_s to_i to_f to_a to_h
        inspect split strip chomp start_with end_with include match gsub sub upcase downcase capitalize format round zip group_by transform_values partition tally reduce inject with_index
        empty any all none key has_key ljust rjust center reverse take drop slice compact merge headers row new to_yaml to_json iso8601 now today strftime RUBY_VERSION symbolize_names aliases
        permitted_classes Symbol headers col_sep file dir entries children lines bytes index values_at each_slice each_cons cycle step upto downto times
        """.split()),  # fmt: skip
    "php": set("""
        echo print printf sprintf print_r var_dump var_export json_decode json_encode file_get_contents file count array_keys array_values array_column array_unique array_merge array_slice
        array_sum array_diff array_flip in_array implode explode join str_replace preg_match preg_match_all preg_split strlen strtolower strtoupper trim ltrim rtrim substr strpos str_contains
        str_starts_with str_ends_with sort ksort asort arsort krsort rsort isset empty is_array is_string is_file is_dir file_exists filesize filemtime basename dirname pathinfo foreach as
        if else elseif for while true false null array PHP_EOL PHP_VERSION PHP_OS PHP_INT_MAX phpversion extension_loaded get_loaded_extensions ini_get function_exists class_exists
        max min round number_format date time JSON_PRETTY_PRINT JSON_UNESCAPED_SLASHES JSON_THROW_ON_ERROR int string bool float simplexml_load_file md5_file sha1_file hash_file
        """.split()),  # fmt: skip
}


def only_reads(text: Arg, kind: str) -> list[Arg]:
    """Short code in which every name is one that reads or prints, or that is given a value right there. Gives back what may be names of files."""
    strings = [one[1:-1] for one in re.findall(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"", text)]
    bare = re.sub(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"", " ", text)
    risky = r"[`'\"\\]|%[A-Za-z(\[{<|!/]|<<|\$\w+\s*\(|&\w|&:(?!(?:to_\w|size|length|first|last|strip|upcase|downcase|chomp|empty|inspect)\b)|->\s*\w|::|__\w+|<\?"
    if not text.known or len(text) > 4000 or re.search(risky, bare) or any(re.search(r"#\{|\{\$|\$\{|^\s*\||\w:/|\bphp:", one) or kind == "php" and re.search(r"(?<!\\)\$\w", one) and "->" in one for one in strings):
        raise Unclear("unseen_code", text or kind)
    own = set(re.findall(r"([A-Za-z_]\w*)\s*(?:=(?![=~])|,\s*\w+\s*=(?!=))", bare)) | {name for group in re.findall(r"\|([\w\s,()*]*)\|", bare) for name in re.findall(r"\w+", group)}
    used = {word for word in re.findall(r"(?<![\w$])[A-Za-z_]\w*" if kind == "php" else r"(?<!\w)[A-Za-z_]\w*", re.sub(r"\b[a-z_]\w*:(?!:)", " ", bare) if kind == "ruby" else bare)}
    if used - own - _WORDS[kind] or own & _WORDS[kind]:
        raise Unclear("unseen_code", text)
    return [Arg(one) for one in strings if re.fullmatch(r"[\w.@~/-]+", one) and re.search(r"[./~]", one)]
