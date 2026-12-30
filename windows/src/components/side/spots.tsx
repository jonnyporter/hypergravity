import { useMemo, type MouseEvent, type ReactNode } from "react";
import { openWindow } from "../../api/native";
import { openFile, win } from "../../state/window";
import { named } from "./codeColors";
import { Files } from "./words";

/** A file as something in the app names it: a step, a failed check, an answer. */
export interface Spot {
  path: string;
  line?: number;
  /** What to look for where nobody knows the line, such as the name of a test. */
  word?: string;
}

const NAME = String.raw`(?:~?/|\.{1,2}/|[A-Za-z]:[\\/])?(?:[\p{L}\p{N}_.@+\[\]-]+[\\/])*[\p{L}\p{N}_.@+\[\]-]+`;
const WHOLE = new RegExp(String.raw`^(${NAME})(?:::([\w:]+)(?:\[.*\])?)?(?::(\d+)(?:[:-]\d+)?|#L(\d+)(?:-L?\d+)?)?$`, "u");
const INSIDE = new RegExp(String.raw`(?<![\p{L}\p{N}_/\\.@+:-])(${NAME})(?:::([\w:]*\w)|:(\d+)(?::\d+)?|", line (\d+))`, "gu");
const NAMES = new Set(
  "makefile dockerfile gemfile rakefile procfile podfile license readme .gitignore .gitattributes .editorconfig .npmrc .nvmrc .prettierrc .eslintrc .dockerignore".split(" ")
);
const ENDINGS = new Set(
  "txt csv tsv lock svg png jpg jpeg gif webp ico icns pdf plist entitlements strings xcstrings pbxproj cfg conf ini properties gradle patch diff snap ipynb log map xcconfig storyboard xib".split(" ")
);
/** "console.log" and "process.env" are no files, "logs/build.log" is one. */
const DOUBTFUL = new Set("env log map c h m r d v s go text name class properties diff".split(" "));
const PRODUCTS = new Set("node.js next.js vue.js react.js three.js d3.js express.js nuxt.js ember.js alpine.js chart.js backbone.js p5.js".split(" "));

function isFile(path: string, isSure: boolean): boolean {
  const file = path.split(/[\\/]/).pop()!.toLowerCase();
  if (NAMES.has(file) || file === ".env" || file.startsWith(".env.")) return true;
  const ending = file.slice(file.lastIndexOf(".") + 1);
  if (!file.includes(".") || !ending || file.length <= ending.length + 1 || PRODUCTS.has(file)) return false;
  if (DOUBTFUL.has(ending) && !isSure && !/[\\/]/.test(path)) return false;
  return ENDINGS.has(ending) || named(ending) !== undefined;
}

function read(found: RegExpMatchArray): Spot | null {
  const [, path, word, line, other] = found;
  const at = line ?? other;
  if (!isFile(path, Boolean(at || word))) return null;
  // The last name counts: "TestDates::test_old_form".
  return { path, line: at ? Number(at) : undefined, word: word?.split(":").filter(Boolean).pop() };
}

/** Reads "src/dates.py", "src/dates.py:23" and "tests/test_dates.py::test_old_form". Other words are no file. */
export function spotIn(text: string): Spot | null {
  const found = text.length < 400 ? text.trim().match(WHOLE) : null;
  return found && read(found);
}

/** Opens a file beside the conversation, or with Ctrl in a window of its own. */
export function openSpot(spot: Spot, isAlone = false): void {
  const { place } = win.get();
  if (isAlone && place.to === "session") void openWindow("file", { path: spot.path, id: place.id, line: spot.line });
  else openFile(spot);
}

/** The name of a file, which opens it. */
export function FileLink({ spot, className, children }: { spot: Spot; className?: string; children: ReactNode }) {
  const open = (event: MouseEvent) => openSpot(spot, event.ctrlKey);
  return (
    <button type="button" role="link" className={`side-link ${className ?? ""}`} title={spot.path} aria-label={Files.open(spot.path.split(/[\\/]/).pop()!)} onClick={open}>
      {children}
    </button>
  );
}

/** The same text, in which every place in a file leads there. */
export function Linked({ text }: { text: string }) {
  const parts = useMemo(() => {
    const all: ReactNode[] = [];
    let from = 0;
    if (text.length < 60_000) {
      for (const found of text.matchAll(INSIDE)) {
        const spot = read(found);
        if (!spot) continue;
        all.push(text.slice(from, found.index));
        from = found.index + found[0].length;
        all.push(
          <button key={found.index} type="button" role="link" className="side-link is-inside" onClick={(event) => openSpot(spot, event.ctrlKey)}>
            {found[0]}
          </button>
        );
      }
    }
    all.push(text.slice(from));
    return all;
  }, [text]);
  return <>{parts}</>;
}
