/**
 * Finds the pieces of code that get a color, one line at a time, as `CodeColors.swift` does. Each
 * line leaves behind how it ended, so that after a letter was typed only its line has to be read
 * again. It does not understand the code: a mistake in it is worth a color, never a letter.
 */
export type CodePart = "comment" | "string" | "keyword" | "number" | "key";
export interface CodePiece {
  from: number;
  to: number;
  part: CodePart;
}

/** What is still open where a line ended, the innermost first. Nothing is an empty list. */
export type CodeEnd = ReadonlyArray<{ kind: "comment" | "quote" | "hole" | "tag" | "other"; n: number }>;
type Open = CodeEnd[number];
export const AT_START: CodeEnd = [];

interface Quote {
  open: string;
  close: string;
  /** What ends the text inside of it for a while, as `${` … `}` in JavaScript. */
  hole: string;
  hasEscapes: boolean;
  spansLines: boolean;
}

export interface CodeLanguage {
  name: string;
  kind: "code" | "data" | "tags" | "prose";
  keywords: Set<string>;
  values: Set<string>;
  lineComments: string[];
  blockOpen: string;
  blockClose: string;
  blocksNest?: boolean;
  quotes: Quote[];
  /** `#` is only a comment behind a space, as in a shell. */
  commentNeedsSpace?: boolean;
  ignoresCase?: boolean;
  /** A slash can open a pattern, which may hold quotes. */
  hasPatterns?: boolean;
  /** Signs that belong to words here. */
  wordSigns: string;
  /** A word behind `@` is an attribute. */
  hasAttributes: boolean;
}

const LONGEST = 2000;
const isSpace = (letter: string | undefined) => letter === " " || letter === "\t";
const isDigit = (letter: string | undefined) => letter !== undefined && letter >= "0" && letter <= "9";
const isLetter = (letter: string | undefined) => letter !== undefined && /^[a-z]$/i.test(letter);
const isWord = (language: CodeLanguage, letter: string | undefined) =>
  letter !== undefined && (isLetter(letter) || isDigit(letter) || letter > "\x7f" || language.wordSigns.includes(letter));

type Add = (from: number, to: number, part: CodePart) => void;

/** The pieces of one line, from left to right, and how it ended. */
export function readLine(language: CodeLanguage, line: string, end: CodeEnd): { pieces: CodePiece[]; end: CodeEnd } {
  if (line.length > LONGEST) return { pieces: [], end };
  const pieces: CodePiece[] = [];
  const add: Add = (from, to, part) => {
    if (to > from) pieces.push({ from, to, part });
  };
  if (language.kind === "code") return { pieces, end: readCode(language, line, 0, line.length, end, add) };
  const read = { data: readData, tags: readTags, prose: readProse }[language.kind];
  return { pieces, end: read(language, line, end, add) };
}

const BEFORE_PATTERN = "(,=:[!&|?{};+-*%<>~^";

function readCode(language: CodeLanguage, line: string, from: number, stop: number, start: CodeEnd, add: Add): CodeEnd {
  const { quotes, blockOpen, blockClose } = language;
  const end: Open[] = [...start];
  let at = from;
  /** The last letter that was no space, to tell a pattern from a division. */
  let before = "";
  let wasKeyword = false;
  const isHere = (letters: string, place: number) => letters !== "" && place + letters.length <= stop && line.startsWith(letters, place);

  while (at < stop || end.length > 0) {
    const open = end[0];
    if (open?.kind === "comment") {
      const begin = at;
      let depth = open.n;
      while (at < stop && depth > 0) {
        if (isHere(blockClose, at)) {
          at += blockClose.length;
          depth -= 1;
        } else if (language.blocksNest && isHere(blockOpen, at)) {
          at += blockOpen.length;
          depth += 1;
        } else at += 1;
      }
      add(begin, at, "comment");
      if (depth > 0) {
        end[0] = { kind: "comment", n: depth };
        return end;
      }
      end.shift();
      continue;
    }
    if (open?.kind === "quote") {
      const quote = quotes[open.n];
      const begin = at;
      let isOpen = true;
      while (at < stop) {
        if (quote.hasEscapes && line[at] === "\\" && !isHere(quote.hole, at)) at = Math.min(at + 2, stop);
        else if (isHere(quote.hole, at)) {
          at += quote.hole.length;
          end.unshift({ kind: "hole", n: 1 });
          break;
        } else if (isHere(quote.close, at)) {
          at += quote.close.length;
          end.shift();
          isOpen = false;
          break;
        } else at += 1;
      }
      add(begin, at, "string");
      before = '"';
      if (at === stop && isOpen) return closeWhatEndsWithTheLine(quotes, end);
      continue;
    }
    if (at >= stop) break;

    const letter = line[at];
    if (open?.kind === "hole") {
      // Back to the text around it with the bracket that closes the hole.
      const [up, down] = quotes[end[1]?.n]?.hole.endsWith("(") ? "()" : "{}";
      if (letter === up) end[0] = { kind: "hole", n: open.n + 1 };
      else if (letter === down) {
        if (open.n <= 1) {
          end.shift();
          add(at, at + 1, "string");
          at += 1;
          continue;
        }
        end[0] = { kind: "hole", n: open.n - 1 };
      }
    }
    if (isSpace(letter)) {
      at += 1;
      continue;
    }
    if (language.lineComments.some((one) => isHere(one, at)) && (!language.commentNeedsSpace || at === from || isSpace(line[at - 1]))) {
      add(at, stop, "comment");
      at = stop;
      break;
    }
    if (isHere(blockOpen, at)) {
      add(at, at + blockOpen.length, "comment");
      at += blockOpen.length;
      end.unshift({ kind: "comment", n: 1 });
      continue;
    }
    const quote = quotes.findIndex((one) => isHere(one.open, at));
    if (quote >= 0) {
      add(at, at + quotes[quote].open.length, "string");
      at += quotes[quote].open.length;
      end.unshift({ kind: "quote", n: quote });
      continue;
    }
    if (language.hasPatterns && letter === "/" && (wasKeyword || before === "" || BEFORE_PATTERN.includes(before))) {
      const close = patternEnd(language, line, at, stop);
      if (close !== null) {
        add(at, close, "string");
        [at, before, wasKeyword] = [close, "/", false];
        continue;
      }
    }
    if (isDigit(letter)) {
      const begin = at;
      at += 1;
      while (at < stop && (isWord(language, line[at]) || (line[at] === "." && at + 1 < stop && isDigit(line[at + 1])))) at += 1;
      add(begin, at, "number");
      [before, wasKeyword] = ["0", false];
      continue;
    }
    if (isWord(language, letter) || (letter === "@" && language.hasAttributes)) {
      const begin = at;
      at += 1;
      while (at < stop && isWord(language, line[at])) at += 1;
      const word = language.ignoresCase ? line.slice(begin, at).toLowerCase() : line.slice(begin, at);
      wasKeyword = false;
      if (letter === "@") {
        if (at > begin + 1) add(begin, at, "keyword");
      } else if (before === ".") {
        // A name behind a dot is a name, whatever it is called.
      } else if (language.keywords.has(word)) {
        add(begin, at, "keyword");
        wasKeyword = true;
      } else if (language.values.has(word)) add(begin, at, "number");
      before = "a";
      continue;
    }
    [before, wasKeyword] = [letter, false];
    at += 1;
  }
  return closeWhatEndsWithTheLine(quotes, end);
}

/** A text that nobody closed ends with its line, unless it may go on. */
function closeWhatEndsWithTheLine(quotes: Quote[], end: Open[]): CodeEnd {
  while (end.length > 0) {
    const ends = (one: Open | undefined) => one?.kind === "quote" && quotes[one.n] && !quotes[one.n].spansLines;
    if (ends(end[0])) end.shift();
    else if (end[0].kind === "hole" && ends(end[1])) end.splice(0, 2);
    else break;
  }
  return end;
}

function patternEnd(language: CodeLanguage, line: string, start: number, stop: number): number | null {
  let at = start + 1;
  let isInSet = false;
  while (at < stop) {
    if (line[at] === "\\") at += 1;
    else if (line[at] === "[") isInSet = true;
    else if (line[at] === "]") isInSet = false;
    else if (line[at] === "/" && !isInSet) {
      at += 1;
      while (at < stop && isWord(language, line[at])) at += 1;
      return at;
    }
    at += 1;
  }
  return null;
}

// JSON, YAML, TOML and the like: a name before a colon or an equals sign is a key

function readData(language: CodeLanguage, line: string, start: CodeEnd, add: Add): CodeEnd {
  if (start.length > 0) return readCode(language, line, 0, line.length, start, add);
  let at = 0;
  while (at < line.length && (isSpace(line[at]) || (line[at] === "-" && isSpace(line[at + 1])))) at += 1;
  if (at >= line.length) return AT_START;
  if (language.lineComments.some((one) => line.startsWith(one, at))) {
    add(at, line.length, "comment");
    return AT_START;
  }
  // [section]
  const close = line.lastIndexOf("]");
  if (line[at] === "[" && language.name === "toml" && close >= 0) {
    add(at, close + 1, "key");
    return readCode(language, line, close + 1, line.length, AT_START, add);
  }
  let from = at;
  let end: CodeEnd = AT_START;
  while (from < line.length) {
    const key = keyEnd(language, line, from);
    if (!key) break;
    add(key.from, key.to, "key");
    from = key.next;
    // More than one of them in a line, as in { "a": 1, "b": 2 }.
    if (language.name !== "json") break;
    let next = from;
    let isText = false;
    while (next < line.length && (isText || line[next] !== ",")) {
      if (line[next] === "\\") next += 1;
      else if (line[next] === '"') isText = !isText;
      next += 1;
    }
    next = Math.min(next + 1, line.length);
    end = readCode(language, line, from, next, end, add);
    from = next;
    if (end.length > 0) break;
  }
  return from < line.length ? readCode(language, line, from, line.length, end, add) : end;
}

function keyEnd(language: CodeLanguage, line: string, start: number): { from: number; to: number; next: number } | null {
  let at = start;
  while (at < line.length && (isSpace(line[at]) || "{[,".includes(line[at]))) at += 1;
  if (at >= line.length) return null;
  const from = at;
  if (line[at] === '"' || line[at] === "'") {
    const quote = line[at];
    at += 1;
    while (at < line.length && line[at] !== quote) at += line[at] === "\\" ? 2 : 1;
    if (at >= line.length) return null;
    at += 1;
  } else {
    if (language.name === "json") return null;
    while (at < line.length && (isWord(language, line[at]) || line[at] === "." || line[at] === "/" || (line[at] === " " && language.name === "env"))) at += 1;
    if (at === from) return null;
  }
  const to = at;
  while (line[at] === " ") at += 1;
  if (line[at] !== ":" && line[at] !== "=") return null;
  // In YAML a colon needs a space behind it, else it is part of the value.
  if (language.name === "yaml" && line[at] === ":" && at + 1 < line.length && !isSpace(line[at + 1])) return null;
  return { from, to, next: at + 1 };
}

// HTML and XML, with other languages up to </script> or </style>

const INNER = [
  { open: "<script", close: "</script", language: "js" },
  { open: "<style", close: "</style", language: "css" },
];

function readTags(language: CodeLanguage, line: string, start: CodeEnd, add: Add): CodeEnd {
  const small = line.toLowerCase();
  let end = start;
  let at = 0;
  while (at < line.length) {
    const open = end[0];
    if (open?.kind === "other") {
      const inner = INNER[open.n];
      const found = small.indexOf(inner.close, at);
      const close = found < 0 ? line.length : found;
      const innerEnd = readCode(named(inner.language)!, line, at, close, end.slice(1), add);
      at = close;
      end = found >= 0 ? AT_START : [open, ...innerEnd];
      continue;
    }
    if (open?.kind === "comment") {
      const found = line.indexOf(language.blockClose, at);
      const close = found < 0 ? line.length : found + language.blockClose.length;
      add(at, close, "comment");
      if (found >= 0) end = AT_START;
      at = close;
      continue;
    }
    if (open?.kind === "tag") {
      const letter = line[at];
      if (letter === ">") {
        add(at, at + 1, "key");
        at += 1;
        end = open.n > 0 ? [{ kind: "other", n: open.n - 1 }] : AT_START;
      } else if (letter === '"' || letter === "'") {
        const found = line.indexOf(letter, at + 1);
        const close = found < 0 ? line.length : found + 1;
        add(at, close, "string");
        at = close;
      } else {
        if (letter === "/") add(at, at + 1, "key");
        at += 1;
      }
      continue;
    }
    if (line.startsWith(language.blockOpen, at)) {
      end = [{ kind: "comment", n: 1 }];
      continue;
    }
    if (line[at] === "<" && at + 1 < line.length && (isLetter(line[at + 1]) || "/!?".includes(line[at + 1]))) {
      const from = at;
      at += 2;
      while (at < line.length && (isWord(language, line[at]) || line[at] === ":" || line[at] === ".")) at += 1;
      add(from, at, "key");
      end = [{ kind: "tag", n: INNER.findIndex((one) => small.slice(from, at) === one.open) + 1 }];
      continue;
    }
    at += 1;
  }
  return end;
}

// Markdown

function readProse(_: CodeLanguage, line: string, start: CodeEnd, add: Add): CodeEnd {
  const at = line.search(/[^ \t]/);
  const isFence = at >= 0 && /^(```|~~~)/.test(line.slice(at));
  const open = start[0];
  if (open?.kind === "other") {
    if (isFence) {
      add(at, line.length, "comment");
      return AT_START;
    }
    const inner = LANGUAGES[open.n];
    if (!inner) return start;
    const read = readLine(inner, line, start.slice(1));
    read.pieces.forEach((one) => add(one.from, one.to, one.part));
    return [open, ...read.end];
  }
  if (at < 0) return start;
  if (isFence) {
    const word = line.slice(at).replace(/^(`+|~+)/, "").match(/^[a-z0-9_$]*/i)?.[0] ?? "";
    const inner = named(word);
    add(at, line.length, "comment");
    return [{ kind: "other", n: inner && inner.kind !== "prose" ? LANGUAGES.indexOf(inner) : -1 }];
  }
  if (/^#{1,6}[ \t]/.test(line.slice(at))) add(at, line.length, "key");
  else if (line[at] === ">") add(at, line.length, "comment");
  // `code`, and nothing else in a text that is meant to be read.
  else for (const found of line.matchAll(/`[^`]*`/g)) add(found.index, found.index + found[0].length, "string");
  return start;
}

// The languages

const quote = (open: string, close = open, more: Partial<Quote> = {}): Quote => ({ open, close, hole: "", hasEscapes: true, spansLines: false, ...more });
const lines = { spansLines: true };
const raw = { hasEscapes: false };
const words = (text: string) => new Set(text.split(" ").filter(Boolean));

function language(
  name: string,
  kind: CodeLanguage["kind"],
  keywords = "",
  {
    values = "true false null",
    line = ["//"],
    block = ["/*", "*/"],
    quotes = [quote('"'), quote("'")],
    ...more
  }: { values?: string; line?: string[]; block?: [string, string] | null; quotes?: Quote[] } & Partial<
    Pick<CodeLanguage, "blocksNest" | "commentNeedsSpace" | "ignoresCase" | "hasPatterns" | "wordSigns" | "hasAttributes">
  > = {}
): CodeLanguage {
  return {
    name, kind, keywords: words(keywords), values: words(values), lineComments: line, blockOpen: block?.[0] ?? "", blockClose: block?.[1] ?? "",
    quotes, wordSigns: "_$", hasAttributes: true, ...more,
  };
}

const C_LIKE =
  "alignas auto bool break case catch char class const constexpr continue decltype default delete do double else enum explicit extern final float for friend goto if inline int long namespace new noexcept operator override private protected public register return short signed sizeof static struct switch template this throw try typedef typename union unsigned using virtual void volatile while";
const three = [quote('"""', '"""', lines), quote('"'), quote("'")];

const LANGUAGES: CodeLanguage[] = [
  language(
    "swift", "code",
    "actor any as associatedtype async await borrowing break case catch class consuming continue convenience default defer deinit didSet do dynamic else enum extension fallthrough fileprivate final for func get guard if import in indirect infix init inout internal is isolated lazy let macro mutating nonisolated nonmutating open operator optional override package postfix precedencegroup prefix private protocol public repeat required rethrows return self Self sending set some static struct subscript super switch throw throws try typealias unowned var weak where while willSet",
    { values: "true false nil", quotes: [quote('"""', '"""', { hole: "\\(", ...lines }), quote('#"', '"#', raw), quote('"', '"', { hole: "\\(" })], blocksNest: true, wordSigns: "_" }
  ),
  language(
    "py", "code",
    "and as assert async await break case class continue def del elif else except finally for from global if import in is lambda match nonlocal not or pass raise return self try type while with yield",
    { values: "True False None", line: ["#"], block: null, quotes: [quote('"""', '"""', lines), quote("'''", "'''", lines), quote('"'), quote("'")] }
  ),
  language(
    "js", "code",
    "as async await break case catch class const continue debugger default delete do else enum export extends finally for from function get if implements import in infer instanceof interface keyof let namespace new of package private protected public readonly return satisfies set static super switch this throw try type typeof var void while with yield abstract declare is",
    { values: "true false null undefined NaN Infinity", quotes: [quote("`", "`", { hole: "${", ...lines }), quote('"'), quote("'")], hasPatterns: true }
  ),
  language("json", "data", "", { quotes: [quote('"')] }),
  language("yaml", "data", "", { values: "true false null yes no on off True False", line: ["#"], block: null, commentNeedsSpace: true, wordSigns: "_-$*&" }),
  language("toml", "data", "", {
    values: "true false", line: ["#", ";"], block: null, wordSigns: "_-", commentNeedsSpace: true,
    quotes: [quote('"""', '"""', lines), quote("'''", "'''", { ...raw, ...lines }), quote('"'), quote("'", "'", raw)],
  }),
  language("env", "data", "", { values: "true false", line: ["#"], block: null, commentNeedsSpace: true, hasAttributes: false }),
  language(
    "sh", "code",
    "alias break case cd continue declare do done echo elif else esac eval exec exit export fi for function if in local read readonly return set shift source then trap unset until while",
    { values: "true false", line: ["#"], block: null, commentNeedsSpace: true, wordSigns: "_-", hasAttributes: false }
  ),
  language("html", "tags", "", { line: [], block: ["<!--", "-->"], wordSigns: "_-" }),
  language("css", "code", "important media import keyframes supports font-face layer container include mixin extend use if else each for function return", {
    values: "none auto inherit initial unset", wordSigns: "_-",
  }),
  language("md", "prose", "", { line: [], block: null, quotes: [] }),
  language(
    "go", "code",
    "any bool break byte case chan const continue default defer else error fallthrough float32 float64 for func go goto if import int int32 int64 interface map package range return rune select string struct switch type uint uint32 uint64 var",
    { values: "true false nil iota", quotes: [quote("`", "`", { ...raw, ...lines }), quote('"'), quote("'")] }
  ),
  language(
    "rs", "code",
    "as async await break const continue crate dyn else enum extern fn for if impl in let loop macro match mod move mut pub ref return self Self static struct super trait type unsafe use where while",
    { values: "true false None", quotes: [quote('r#"', '"#', { ...raw, ...lines }), quote('"', '"', lines)], blocksNest: true, wordSigns: "_" }
  ),
  language(
    "rb", "code",
    "alias and begin break case class def defined do else elsif end ensure for if in module next not or redo rescue retry return self super then undef unless until when while yield require attr_accessor attr_reader private",
    { values: "true false nil", line: ["#"], block: null, quotes: [quote('"', '"', { hole: "#{" }), quote("'")], wordSigns: "_?" }
  ),
  language(
    "php", "code",
    "abstract and array as break callable case catch class clone const continue declare default do echo else elseif enum extends final finally fn for foreach function global if implements include instanceof interface match namespace new or private protected public readonly require require_once return static switch throw trait try use var while yield",
    { line: ["//", "#"] }
  ),
  language("c", "code", `${C_LIKE} include define ifdef ifndef endif elif pragma undef nil self interface implementation property end selector`, {
    values: "true false NULL nullptr YES NO", wordSigns: "_",
  }),
  language(
    "java", "code",
    "abstract as boolean break byte case catch char class companion const constructor continue data default do double else enum extends final finally float for fun if implements import in init inline instanceof int interface internal is lateinit long native new object open override package private protected public record return sealed short static super suspend switch synchronized this throw throws transient try typealias val var void volatile when where while yield",
    { quotes: three }
  ),
  language(
    "cs", "code",
    "abstract as async await base bool break byte case catch char checked class const continue decimal default delegate do double else enum event explicit extern finally fixed float for foreach get if implicit in int interface internal is lock long namespace new object operator out override params partial private protected public readonly record ref return sbyte sealed set short sizeof static string struct switch this throw try typeof uint ulong unsafe ushort using var virtual void volatile where while yield",
    { quotes: [quote('@"', '"', { ...raw, ...lines }), quote('"'), quote("'")] }
  ),
  language(
    "gd", "code",
    "and as assert await break breakpoint class class_name const continue elif else enum extends for func if in is match not or pass return self signal static super var void while",
    { values: "true false null PI TAU INF NAN", line: ["#"], block: null, quotes: three }
  ),
  language(
    "sql", "code",
    "add all alter and as asc begin between by cascade case check column commit constraint create cross default delete desc distinct drop else end exists foreign from full group having if in index inner insert into is join key left like limit not offset on or order outer primary references returning right rollback select set table then transaction union unique update using values view when where with",
    { line: ["--"], quotes: [quote("'", "'", { ...raw, ...lines }), quote('"')], ignoresCase: true }
  ),
  language("docker", "code", "add arg as cmd copy entrypoint env expose from healthcheck label maintainer onbuild run shell stopsignal user volume workdir", {
    values: "", line: ["#"], block: null, ignoresCase: true, commentNeedsSpace: true, wordSigns: "_-",
  }),
  language("make", "code", "define else endef endif export ifdef ifeq ifndef ifneq include override unexport", { values: "", line: ["#"], block: null, wordSigns: "_-" }),
  language("lua", "code", "and break do else elseif end for function goto if in local not or repeat return then until while", {
    values: "true false nil", line: ["--"], block: ["--[[", "]]"], quotes: [quote("[[", "]]", { ...raw, ...lines }), quote('"'), quote("'")],
  }),
  language("hcl", "code", "data dynamic for for_each in locals module output provider resource terraform variable if else", { line: ["#", "//"], wordSigns: "_-" }),
  language(
    "metal", "code",
    `${C_LIKE} constant device fragment half half2 half3 half4 float2 float3 float4 float4x4 uint uint2 kernel sampler texture2d thread threadgroup vertex vec2 vec3 vec4 mat3 mat4 uniform varying in out inout layout`,
    { values: "true false" }
  ),
];

const NAMES: Record<string, string> = {
  swift: "swift", py: "py pyi python python3 pyw", js: "js mjs cjs jsx ts tsx mts cts javascript typescript",
  json: "json jsonc json5 webmanifest resolved ipynb jsonl", yaml: "yaml yml", toml: "toml ini cfg conf properties editorconfig gitconfig godot tscn tres import",
  env: "env envrc", sh: "sh bash zsh fish shell console zshrc bashrc profile zprofile command",
  html: "html htm xml svg plist vue svelte xhtml storyboard xib entitlements xcscheme", css: "css scss sass less", md: "md markdown mdx", go: "go",
  rs: "rs rust ron", rb: "rb ruby gemfile rakefile podfile fastfile brewfile podspec gemspec", php: "php", c: "c h cc cpp cxx hpp hh m mm ino",
  java: "java kt kts kotlin scala groovy gradle dart", cs: "cs csharp", gd: "gd gdscript", sql: "sql", docker: "dockerfile containerfile",
  make: "makefile mk gnumakefile justfile", lua: "lua", hcl: "tf hcl tfvars", metal: "metal glsl frag vert wgsl hlsl gdshader shader",
};
const BY_NAME = new Map(LANGUAGES.flatMap((one) => (NAMES[one.name] ?? "").split(" ").map((name) => [name, one] as const)));

/** By what stands behind the three signs that open code in a conversation. */
export function named(name: string): CodeLanguage | undefined {
  return BY_NAME.get(name.toLowerCase());
}

export function languageOf(path: string): CodeLanguage | undefined {
  const name = (path.split(/[\\/]/).pop() ?? "").toLowerCase();
  if (name.startsWith(".env") || name.endsWith(".env")) return BY_NAME.get("env");
  if (name.startsWith("dockerfile")) return BY_NAME.get("dockerfile");
  const dot = name.lastIndexOf(".");
  const ending = dot > 0 ? name.slice(dot + 1) : "";
  return BY_NAME.get(ending || name.replace(/^\.+|\.+$/g, "")) ?? BY_NAME.get(name);
}

/** A line cut into plain and colored pieces. */
export interface CodeRun {
  text: string;
  part?: CodePart;
}

export function runsOf(line: string, pieces: CodePiece[]): CodeRun[] {
  const runs: CodeRun[] = [];
  let last = 0;
  for (const { from, to, part } of pieces) {
    if (from < last || to === from) continue;
    if (from > last) runs.push({ text: line.slice(last, from) });
    runs.push({ text: line.slice(from, to), part });
    last = to;
  }
  if (last < line.length || runs.length === 0) runs.push({ text: line.slice(last) });
  return runs;
}

/** Reads lines one after the other. A comment that began in one before goes on. */
export class CodeReader {
  private end: CodeEnd = AT_START;
  constructor(private language: CodeLanguage | undefined) {}

  line(text: string): CodeRun[] {
    if (!this.language || text.length >= 4000) return [{ text }];
    const read = readLine(this.language, text, this.end);
    this.end = read.end;
    return runsOf(text, read.pieces);
  }
}
