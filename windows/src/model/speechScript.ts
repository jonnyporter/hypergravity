/**
 * Turns an answer that still arrives into sentences for a voice. Steps, tables, code, paths and addresses are for the
 * eyes and are left out.
 */

const MOST_LETTERS = 4096;

const EXTENSIONS = new Set(
  (
    "c cjs cpp css csv docx entitlements go h hpp html java jpeg jpg js json jsx kt lock m m4a md mjs mm pdf plist png " +
    "pptx py rb rs scss sh sql svg swift toml ts tsx txt xcodeproj xlsx xml yaml yml"
  ).split(" ")
);

const BULLET = /^[ \t]*(?:[-*+]|\d+[.)])[ \t]+/;
const CODE = /\b\w+\(|^\s*(?:func|def|class|import|const|var|let)\s+\w+\s*[:=(]/;
const REMOVED = "\uE030";

const segmenter = new Intl.Segmenter("en", { granularity: "sentence" });

/** The complete sentences so far. The end of an answer completes the last one. */
export function liveSentences(text: string, isFinal: boolean): string[] {
  const isWhole = isFinal && text.length <= MOST_LETTERS;
  const sentences = Array.from(segmenter.segment(proseOf(text.slice(0, MOST_LETTERS))), ({ segment }) => segment.trim());
  // “1.” can become a step, “3.” can become “3.5” and “e.” can become “e.g.”.
  if (!isFinal && /(?:\d|\b\p{L})\.\s*$/u.test(text)) sentences.pop();
  return sentences.flatMap((sentence) => {
    const end = sentence.replace(/[\s"”’')*]+$/, "").slice(-1);
    if (!isWhole && !".?!。？！".includes(end || " ")) return [];
    if (/[`/\\[\]{}]| = |\(\)/.test(sentence) || CODE.test(sentence)) return [];
    const spoken = spokenSentence(sentence);
    return /[\p{L}\p{N}]/u.test(spoken) ? [spoken] : [];
  });
}

/** The plain lines of an answer. A line that was only full goes on in the next one. */
function proseOf(text: string): string {
  const out: string[] = [];
  let open: string | null = null;
  let fence: string | null = null;
  let isInDiff = false;
  const endParagraph = () => {
    open = null;
    if (out.length) out.push(out.pop()!.replace(/\n?$/, "\n"));
  };
  const beforeBlock = () => {
    if (out.length) out.push(out.pop()!.replace(/:\n?$/, "."));
    endParagraph();
  };

  const lines = text.trimEnd().split("\n");
  for (const [index, line] of lines.entries()) {
    const trimmed = line.trim();
    if (fence) {
      if (trimmed.startsWith(fence)) fence = null;
      continue;
    }
    if (/^(?:```|~~~)/.test(trimmed)) {
      fence = trimmed.slice(0, 3);
      beforeBlock();
      continue;
    }
    if (isInDiff && isDiffLine(line)) continue;
    isInDiff = line.startsWith("diff --git ") || (line.startsWith("--- ") && (lines[index + 1] ?? "").startsWith("+++ "));
    if (isInDiff) {
      beforeBlock();
      continue;
    }
    if (!trimmed || isTableRow(trimmed) || /^([-*_])(?:[ \t]*\1){2,}$/.test(trimmed)) {
      endParagraph();
      continue;
    }
    const words = line.replace(/^>+/, "").replace(/`[^`]+`/g, REMOVED).replace(/`.*/, "").trim();
    const isForEyes = /^(?: {4}|\t)/.test(line) || BULLET.test(words) || /^(?:•|#|\$ )/.test(trimmed);
    if (isForEyes) {
      endParagraph();
      continue;
    }
    if (!words) continue;
    const whole: string = open !== null && goesOn(open, words) ? `${open} ${words}` : words;
    if (whole !== words) out.pop();
    open = whole;
    out.push(/[.?!,:;。？！]$/.test(whole) ? whole : `${whole}.`);
  }
  // The last line of an answer that still arrives has no end yet.
  if (open !== null) out[out.length - 1] = open;
  return out.join(" ");
}

function goesOn(line: string, next: string): boolean {
  if (/[.?!:;]$/.test(line)) return false;
  return /^\p{Ll}/u.test(next) || line.endsWith(",") || line.length >= 60;
}

function isDiffLine(line: string): boolean {
  return /^(?:[-+ ]|@@ |\\ No newline|Binary files |(?:index|diff --git|new|deleted|old|similarity|dissimilarity|rename|copy) )/.test(line);
}

function isTableRow(line: string): boolean {
  if (!line.includes("|")) return false;
  if (line.startsWith("|")) return true;
  return line.split("|").every((cell) => /^[ \t]*[-:]+[ \t]*$/.test(cell));
}

/** Says a file by its name, and leaves out marks, hashes and small pictures. */
function spokenSentence(sentence: string): string {
  const text = sentence
    .replace(/<\/?[A-Za-z][^>]{0,120}>/g, " ")
    .replace(/\*\*|__|~~|\*/g, "")
    .replace(/\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b/gi, REMOVED)
    .replace(/\b(?:sha-?(?:1|256|512)|md5):[0-9a-f]{6,128}\b/gi, REMOVED)
    .replace(/(?<![\w.-])(\.env(?:\.[\w-]+)?|[\w-]+(?:\.[\w-]+)*\.([A-Za-z0-9]{1,12}))(?::\d+){0,2}(?![\w-]|\.[A-Za-z0-9])/g, spokenFile)
    .replace(/\b(?:0x[0-9a-f]{7,64}|[0-9a-f]{7,64})\b/gi, (word) => (isHash(word) ? REMOVED : word))
    .replace(/\([\s,;\uE030]*\)/g, "")
    .replace(/\b(?:(?:in|at|from|of|by|with|for)\s+)?(?:commit|revision|hash|sha)\s+\uE030/gi, REMOVED)
    .replace(/\b(?:in|at|from|with|for|of|by|on|to|is|was)\s+\uE030(?=[\s.,?!;:]|$)/gi, "")
    .replaceAll(REMOVED, "")
    .replace(/[—–]| -- /g, ", ")
    .replaceAll("!", ".")
    .replaceAll("→", " to ")
    .replace(/[\p{Emoji_Presentation}\u2700-\u27BF\uFE0F]/gu, "")
    .replace(/\s+/g, " ")
    .replace(/ ([,.?:;])/g, "$1")
    .replace(/,+(?=[.?])|[:;](?=\.)|:(?=,)/g, "")
    .replace(/,{2,}/g, ",")
    .replace(/\.{2,}/g, ".")
    .replace(/^[\s,.:;]+/, "")
    .replace(/[:,;]\s*$/, ".")
    .trim()
    .replace(/[\p{L}\p{N}]$/u, "$&.");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function spokenFile(written: string, name: string, extension: string | undefined): string {
  if (/^\.env/i.test(name)) return "environment file";
  if (/^[ap]\.m$/i.test(name) || !extension || !EXTENSIONS.has(extension.toLowerCase())) return written;
  return name.slice(0, name.lastIndexOf(".")).replace(/[_.-]+/g, " ").trim();
}

/** Digits and letters mixed, or very long. “facade” and 20261226 are none. */
function isHash(word: string): boolean {
  return /^0x/i.test(word) || word.length >= 32 || (/\d/.test(word) && /[a-f]/i.test(word));
}
