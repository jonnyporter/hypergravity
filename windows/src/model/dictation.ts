/**
 * Takes hesitation and stutter out of dictated words and writes the names of a project the way the project does. Words
 * with a meaning, such as “like”, stay.
 */

/** The names of a project, as the helper collects them. */
export interface Dictionary {
  branch?: string | null;
  files?: string[];
  terms?: string[];
}

export interface Dictation {
  /** Exactly what was heard, to undo the cleanup. */
  raw: string;
  cleaned: string;
}

const MOST_NAMES = 80;

const FILLER = "(?:[Uu]+m+|[Uu]+h+m+|[Uu]+h+|[Ee]+r+m+|[Hh]+m{2,}|[Ee]r)";
const FILLERS = new RegExp(`(?<![A-Za-z0-9_'’-])${FILLER}(?:(?:[ \\t]*,[ \\t]*|[ \\t]+)${FILLER})*(?![A-Za-z0-9_-])`, "g");
const REPEATED = /(?<![A-Za-z0-9_/'’-])([A-Za-z]+)(?:(?:[ \t]*,[ \t]*|[ \t]+)\1)+(?![A-Za-z0-9_/-])/gi;
const HYPHENATED = /(?<![\p{L}\p{N}_/.-])[A-Za-z]+(?:-[A-Za-z]+)+(?![\p{L}\p{N}_/-]|\.[\p{L}\p{N}])/gu;
const ADDRESS = /(?:https?|file|ssh):\/\/\S+|git@[^\s:]+:\S+/gi;

const setOf = (words: string) => new Set(words.split(" "));

/** Often said twice with a comma while somebody thinks. */
const COMMA_STUTTER = setOf("a an and but for he i in is it my of or our she the they this to we with you");
/** Said twice on purpose, or for grammar. */
const MAY_REPEAT = setOf("bad bye far good ha had long many much no okay really so that too very wait well yes");
const PREFIXES = setOf("co de ex in no non pre pro re sub un");
/** Names of files that are usual words too. Alone they do not mean the file. */
const USUAL_STEMS = setOf(
  "add all and any app audio back bar base box branch build but card check checks close code color colors commit common " +
    "config copy core count create data date default defaults delete edit env error errors file files first font for " +
    "form from get helper helpers here high home icon image index into item items key keys last less line lines link " +
    "list load log logs low main menu merge model models more move name new next not note notes old one open page pages " +
    "plan pull push read remove reset row rows run save send set size start state stop style tab task test tests text " +
    "that the theme there this time two type types update user users util utils value video view with word words work write"
);

/** Marks that no speech contains: where a capital letter belongs, and around the number of a code span. */
const CAPITAL = "\uE010";
const OPEN = "\uE020";
const CLOSE = "\uE021";

export function clean(raw: string, dictionary: Dictionary = {}): Dictation {
  const spans: string[] = [];
  let text = raw.replace(/[\uE010\uE020\uE021]/g, "").replace(/`[^`]*`/g, (span) => `${OPEN}${spans.push(span) - 1}${CLOSE}`);
  text = withoutFillers(text, protectedWords(dictionary));
  text = withoutHyphenStutter(text, exactNames(dictionary));
  text = withoutRepeats(text);
  text = withNames(text, dictionary);
  text = text.replace(/\uE010+([^\uE010]?)/g, (_, letter: string) => letter.toUpperCase());
  text = text.split("\n").map(tidy).join("\n");
  text = text.replace(/\uE020(\d+)\uE021/g, (_, index: string) => spans[Number(index)] ?? "");
  return { raw, cleaned: text.trim() };
}

/** `base` with dictated words after it. A new sentence gets its capital letter, which the recognizer leaves out. */
export function withWords(base: string, words: string): string {
  if (!words) return base;
  const isStart = /(?:^|[.?!\n])\s*$/.test(base);
  const added = isStart ? words[0].toUpperCase() + words.slice(1) : words;
  return !base || /\s$/.test(base) ? base + added : `${base} ${added}`;
}

/** The names of a project the way somebody says them, for the recognizer. */
export function sayableNames(dictionary: Dictionary): string[] {
  const names = [
    ...(dictionary.files ?? []).map((file) => identifierWords(stemOf(baseName(file)).stem)),
    ...(dictionary.terms ?? []).map(identifierWords),
  ];
  const sayable = names
    .filter((words) => words.length > 1 || (words[0]?.length > 3 && !USUAL_STEMS.has(words[0])))
    .map((words) => words.join(" "));
  return [...new Set(sayable)].slice(0, MOST_NAMES);
}

// Hesitation

const isGap = (letter: string | undefined) => letter === " " || letter === "\t";

function skipGaps(text: string, at: number): number {
  while (isGap(text[at])) at += 1;
  return at;
}

function isSentenceStart(text: string, at: number): boolean {
  return /(?:^|[\n.?!])[ \t]*$/.test(text.slice(0, at));
}

function isSentenceEnd(text: string, at: number): boolean {
  const next = text[skipGaps(text, at)];
  return next === undefined || "\n.?!:;".includes(next);
}

function withoutFillers(text: string, kept: Set<string>): string {
  for (const match of [...text.matchAll(FILLERS)].reverse()) {
    const [run] = match;
    const words = run.match(/[A-Za-z0-9_]+/g) ?? [];
    if (words.some((word) => kept.has(word.toLowerCase()))) continue;
    let start = match.index;
    let end = start + run.length;
    // “Er” inside a sentence can be a name.
    if (run === "Er" && !isSentenceStart(text, start)) continue;

    const before = text.slice(0, start).match(/,[ \t]*$/);
    const after = text.slice(end).match(/^[ \t]*,/);
    if (before) start -= before[0].length;
    const hasSpaces = isGap(text[start - 1]) && isGap(text[end]);
    if (after) end += after[0].length;
    const isStart = isSentenceStart(text, start);
    const isEnd = isSentenceEnd(text, end);
    const isCapital = /^\p{Lu}/u.test(run);

    let left = "";
    if (isStart && isEnd) {
      end = skipGaps(text, end);
      // The marks of a sentence that is gone go with it.
      while (end < text.length && ".?!…".includes(text[end])) end += 1;
      end = skipGaps(text, end);
      if (isCapital && end < text.length && text[end] !== "\n") left = CAPITAL;
    } else if (isStart) {
      end = skipGaps(text, end);
      if (isCapital) left = CAPITAL;
    } else if (before && (isEnd || !after)) {
      end = match.index + run.length;
    } else if (after) {
      end = skipGaps(text, end);
      if (before) left = " ";
    } else if (hasSpaces) {
      end += 1;
    }
    text = text.slice(0, start) + left + text.slice(end);
  }
  return text;
}

// Stutter

/** Inside the number that stands for a code span. */
function isInSpan(text: string, at: number): boolean {
  return text.lastIndexOf(OPEN, at - 1) > text.lastIndexOf(CLOSE, at - 1);
}

function withoutHyphenStutter(text: string, names: Set<string>): string {
  return text.replace(HYPHENATED, (word, index: number) =>
    names.has(word.toLowerCase()) || isInSpan(text, index) ? word : collapsed(word)
  );
}

/** “th-the” is “the”, but “re-read” and “win-win” stay. */
function collapsed(word: string): string {
  const parts = word.split("-");
  const last = parts[parts.length - 1];
  const leading = parts.slice(0, -1);
  const isCapital = /^\p{Lu}/u.test(word);
  const lower = parts.map((part) => part.toLowerCase());
  if (parts.every((part) => part.length === 1)) {
    const isSame = lower.every((part) => part === lower[0]);
    return isSame && (lower[0] === "i" || !isCapital) ? parts[0] : word;
  }
  if (last.length < 2) return word;

  const prefix = leading[leading.length - 1];
  const isPrefix = PREFIXES.has(prefix.toLowerCase());
  if (isPrefix && leading.length >= 2 && new Set(lower.slice(0, -1)).size === 1) {
    return `${isCapital ? prefix[0].toUpperCase() + prefix.slice(1).toLowerCase() : prefix}-${last}`;
  }
  const isStutter = leading.every((part) => part.length <= 3 && part.length < last.length && last.toLowerCase().startsWith(part.toLowerCase()));
  if (!isStutter || isPrefix) return word;
  return isCapital ? last[0].toUpperCase() + last.slice(1) : last;
}

function withoutRepeats(text: string): string {
  return text.replace(REPEATED, (run, word: string, index: number) => {
    const lower = word.toLowerCase();
    if (isInSpan(text, index) || MAY_REPEAT.has(lower)) return run;
    return run.includes(",") && !COMMA_STUTTER.has(lower) ? run : word;
  });
}

// The names of the project

interface Rule {
  words: string[];
  name: string;
  /** Files go before branches, those before parts of files, and terms come last. */
  rank: number;
  /** Only after the word “branch”. */
  afterBranch?: boolean;
  /** “main.py” is heard with its dot. */
  allowsDot?: boolean;
}

const baseName = (path: string) => path.split("/").filter(Boolean).pop() ?? path;

function stemOf(name: string): { stem: string; extension: string } {
  const dot = name.lastIndexOf(".");
  return dot > 0 ? { stem: name.slice(0, dot), extension: name.slice(dot + 1) } : { stem: name, extension: "" };
}

/** `applyDiscount` and `apply_discount` are said “apply discount”. */
function identifierWords(name: string): string[] {
  return name
    .replace(/([\p{Ll}\p{N}])(?=\p{Lu})/gu, "$1 ")
    .replace(/(\p{Lu})(?=\p{Lu}\p{Ll})/gu, "$1 ")
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean);
}

const lowerSet = (names: string[]) => new Set(names.map((name) => name.trim().toLowerCase()).filter(Boolean));

function protectedWords({ files = [], terms = [] }: Dictionary): Set<string> {
  const names = files.map(baseName);
  return lowerSet([...terms, ...names, ...names.map((name) => stemOf(name).stem)]);
}

function exactNames({ branch, files = [], terms = [] }: Dictionary): Set<string> {
  return lowerSet([...(branch ? [branch, baseName(branch)] : []), ...files, ...files.map(baseName), ...terms]);
}

function rulesOf(dictionary: Dictionary): { exact: string[]; rules: Rule[] } {
  const named = (text: string) => text.trim().replaceAll("`", "");
  const branch = named(dictionary.branch ?? "");
  const exact: string[] = [];
  const rules: Rule[] = [];
  if (branch) {
    if (/[/_-]/.test(branch)) exact.push(branch);
    rules.push({ words: identifierWords(baseName(branch)), name: branch, rank: 1, afterBranch: true });
  }

  for (const file of (dictionary.files ?? []).map(named).filter(Boolean)) {
    const name = baseName(file);
    const { stem, extension } = stemOf(name);
    const words = identifierWords(stem);
    if (!words.length) continue;
    if (file.includes("/")) exact.push(file);
    if (name.startsWith(".")) exact.push(name);
    const joined = stem.toLowerCase();
    const forms = words.length > 1 && /^[\p{L}\p{N}_]+$/u.test(joined) ? [words, [joined]] : [words];
    const isUsual = words.length === 1 && [words[0], joined].some((one) => USUAL_STEMS.has(one) || one === branch.toLowerCase());
    for (const form of forms) {
      if (extension) {
        const end = extension.toLowerCase();
        rules.push({ words: [...form, end], name, rank: 0, allowsDot: true }, { words: [...form, "dot", end], name, rank: 0 });
      }
      if (!isUsual) rules.push({ words: form, name, rank: 2 });
    }
  }

  for (const term of (dictionary.terms ?? []).map(named).filter((one) => one.length >= 2)) {
    const words = identifierWords(term);
    if (words.length >= 2 || (words.length && term.includes("_"))) rules.push({ words, name: term, rank: 3 });
    const isSpecial = /[_\p{N}]|(?<=.)\p{Lu}/u.test(term) && /^[\p{L}\p{N}_]+$/u.test(term);
    if (isSpecial) rules.push({ words: [term.toLowerCase()], name: term, rank: 3 });
  }
  // The longest match wins. Sorting keeps the order of equal ones.
  rules.sort((a, b) => b.words.length - a.words.length || a.rank - b.rank);
  return { exact, rules };
}

/** Whether the letters around a match belong to it, as in a path, a longer file name or an address. */
function isPartOfMore(text: string, start: number, end: number): boolean {
  return /[\p{L}\p{N}_/:.-]$/u.test(text.slice(0, start)) || /^(?:[\p{L}\p{N}_/:-]|\.[\p{L}\p{N}_])/u.test(text.slice(end));
}

function withNames(text: string, dictionary: Dictionary): string {
  const { exact, rules } = rulesOf(dictionary);
  if (!exact.length && !rules.length) return text;
  const words = [...text.matchAll(/[A-Za-z0-9_]+/g)].map((match) => ({
    start: match.index,
    end: match.index + match[0].length,
    lower: match[0].toLowerCase(),
  }));
  const addresses = [...text.matchAll(ADDRESS)].map((match) => [match.index, match.index + match[0].length]);
  const isOut = (at: number) => isInSpan(text, at) || addresses.some(([start, end]) => at >= start && at < end);
  const gap = (index: number) => text.slice(words[index - 1]?.end ?? 0, words[index].start);

  const fits = (rule: Rule, at: number): boolean => {
    if (at + rule.words.length > words.length) return false;
    if (rule.afterBranch && !(at > 0 && words[at - 1].lower === "branch" && /^[ \t]+$/.test(gap(at)))) return false;
    const isSaid = rule.words.every((word, offset) => {
      const heard = words[at + offset];
      if (heard.lower !== word || isOut(heard.start)) return false;
      return offset === 0 || /^[ \t]+$/.test(gap(at + offset)) || (rule.allowsDot === true && gap(at + offset) === ".");
    });
    return isSaid && !isPartOfMore(text, words[at].start, words[at + rule.words.length - 1].end);
  };

  let out = "";
  let done = 0;
  for (let at = 0; at < words.length; at += 1) {
    const { start } = words[at];
    if (start < done || isOut(start) || /['’]$/.test(text.slice(0, start))) continue;
    const written = exact.find((name) => {
      const from = name.startsWith(".") ? start - 1 : start;
      const end = from + name.length;
      return from >= 0 && text.slice(from, end).toLowerCase() === name.toLowerCase() && !isPartOfMore(text, from, end);
    });
    const rule = written === undefined ? rules.find((one) => fits(one, at)) : undefined;
    const name = written ?? rule?.name;
    if (name === undefined) continue;
    const from = written?.startsWith(".") ? start - 1 : start;
    out += `${text.slice(done, from)}\`${name}\``;
    done = rule ? words[at + rule.words.length - 1].end : from + name.length;
  }
  return out + text.slice(done);
}

// Marks and spaces

function tidy(line: string): string {
  const text = line
    .replace(/[ \t]+/g, " ")
    .replace(/ ([,.?!:;])/g, "$1")
    .replace(/,(?: ?,)+/g, ",")
    .trim()
    .replace(/^,\s*/, "");
  return /^[\p{P}\s]+$/u.test(text) ? "" : text;
}
