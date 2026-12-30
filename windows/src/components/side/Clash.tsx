import { useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import { count } from "../../model/words";
import { wordsOf } from "../../state/app";
import type { Work } from "../../types/hypergravity";
import { useWorkerName } from "../SessionHeader";
import { stepsOn, take, useRunning, type PanelProps } from "./context";
import type { DiffLine } from "./diff";
import { difference, LineRows, numberWidth, type Mark } from "./LineRows";
import { MainButton, PlainButton, WorkButtons, WorkHead, WorkPage, WorkProblem } from "./Page";
import { Sideways } from "./parts";
import { Clash as Words } from "./words";

type Other = NonNullable<NonNullable<Work["clash"]>["with"]>[number];

interface RawPlace {
  path: string;
  /** Up to three lines that both have, just before and after. */
  before?: string[];
  after?: string[];
  base?: string[];
  first?: string[];
  second?: string[];
  first_start?: number | null;
  second_start?: number | null;
}

interface Side {
  lines: DiffLine[];
  /** Said in place of the lines where there are none. */
  words?: string;
}

interface Place {
  id: number;
  above: DiffLine[];
  below: DiffLine[];
  base: DiffLine[];
  ours: Side;
  theirs: Side;
}

interface ClashFile {
  path: string;
  name: string;
  /** None where it clashes as a whole. */
  places: Place[];
}

const isLines = (one: Other) => (one.kind ?? "lines") === "lines";
/** Tells the others of one session apart. */
const keyOf = (one: Other) => (one.is_main ? "main" : (one.id ?? one.title));

/** The other sides, the one with the main branch first. */
function othersOf(work: Work | null): Other[] {
  const all = work?.clash?.with ?? [];
  return [...all.filter((one) => one.is_main && isLines(one)), ...all.filter((one) => !one.is_main && isLines(one)), ...all.filter((one) => !isLines(one))];
}

function labelOf(one: Other, branch: string): string {
  if (one.is_main) return !one.title || one.title === branch ? branch : Words.label(one.title, branch);
  return one.title || Words.someone;
}

// Which lines differ

function linesOf(text: string[], start: number | undefined, kind: DiffLine["kind"], top = 0, bottom = 0): DiffLine[] {
  return text.map((line, index) => ({
    id: index,
    kind: index < top || index >= text.length - bottom ? "context" : kind,
    text: line,
    number: start === undefined ? undefined : start + index,
  }));
}

/** So many lines at the top and at the bottom are as they were before. */
function edgesOf(side: string[], base: string[]): [number, number] {
  const most = Math.min(side.length, base.length);
  let top = 0;
  while (top < most && side[top] === base[top]) top += 1;
  let bottom = 0;
  while (bottom < most - top && side.at(-1 - bottom) === base.at(-1 - bottom)) bottom += 1;
  return [top, bottom];
}

export function read(raw: RawPlace, id: number): Place {
  const { before = [], after = [], base = [], first = [], second = [] } = raw;
  const [ours, theirs] = [edgesOf(first, base), edgesOf(second, base)];
  const start = (value?: number | null) => (value == null ? undefined : value + before.length);
  const side = (text: string[], edges: [number, number], from?: number): Side => ({
    lines: linesOf(text, from, "added", ...edges),
    words: text.length ? undefined : base.length ? Words.removed : Words.unchanged,
  });
  const from = start(raw.first_start);
  return {
    id,
    above: linesOf(before, raw.first_start ?? undefined, "context"),
    below: linesOf(after, from === undefined ? undefined : from + first.length, "context"),
    // Only what both sides kept did not change.
    base: linesOf(base, undefined, "removed", Math.min(ours[0], theirs[0]), Math.min(ours[1], theirs[1])),
    ours: side(first, ours, from),
    theirs: side(second, theirs, start(raw.second_start)),
  };
}

const allOf = (place: Place) => [...place.above, ...place.ours.lines, ...place.below, ...place.theirs.lines, ...place.base];
const firstNumber = (place: Place) => allOf(place).find((line) => line.number !== undefined)?.number ?? Infinity;

/** The name of each file, with folders before it where two would look the same. */
function namesOf(paths: string[]): Map<string, string> {
  const parts = paths.map((path) => path.split("/"));
  const end = (one: string[], length: number) => one.slice(-length).join("/");
  return new Map(
    paths.map((path, index) => {
      const own = parts[index];
      const length = own.findIndex((_, at) => parts.filter((one) => end(one, at + 1) === end(own, at + 1)).length === 1) + 1;
      return [path, length > 0 ? end(own, length) : path];
    })
  );
}

function wordsFor(places: RawPlace[], whole: string[], other: Other, branch: string): { title: string; note?: string; files: ClashFile[] } {
  const byPath = new Map<string, Place[]>();
  places.forEach((place, index) => byPath.set(place.path, [...(byPath.get(place.path) ?? []), read(place, index)]));
  const alone = whole.filter((path) => !byPath.has(path));
  const names = namesOf([...byPath.keys(), ...alone]);
  const files: ClashFile[] = [
    ...[...byPath].map(([path, own]) => ({ path, name: names.get(path)!, places: own.sort((a, b) => firstNumber(a) - firstNumber(b) || a.id - b.id) })),
    ...alone.map((path) => ({ path, name: names.get(path)!, places: [] })),
  ];
  if (!isLines(other)) return { title: Words.sameFile(files.length === 1 ? files[0].name : count(files.length, "file")), note: Words.sameFileNote, files };
  if (!files.length) return { title: Words.gone, files };
  const inPlaces = byPath.size === 1 ? Words.placesIn(places.length, files[0].name) : Words.placesAcross(places.length, byPath.size);
  const asWhole = alone.length === 1 ? Words.wholeFile(names.get(alone[0])!) : Words.wholeFiles(alone.length);
  return {
    title: byPath.size && alone.length ? Words.both(inPlaces, asWhole) : byPath.size ? inPlaces : asWhole,
    note: other.is_main ? Words.fixNote(branch) : Words.laterNote(branch),
    files,
  };
}

/** Both sides of a clash: what stood there before, what this session made of it, and what the other side did. */
export function Clash({ session, work, isQuiet, elsewhere }: PanelProps) {
  const running = useRunning();
  const [chosen, setChosen] = useState<string | null>(null);
  const [found, setFound] = useState<{ places: RawPlace[]; whole: string[] } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const worker = useWorkerName(session);
  const others = othersOf(work);
  const other = others.find((one) => keyOf(one) === chosen) ?? others[0];
  const branch = work?.main?.branch || "main";
  const news = JSON.stringify(other);

  useEffect(() => {
    if (!other) return;
    // Different lines of one file join by themselves, and work that belongs to no session can't be asked for.
    if (!isLines(other) || (!other.is_main && !other.id)) {
      setFound({ places: [], whole: other.files ?? [] });
      return;
    }
    let isOver = false;
    api.getSessionClash(session.id, other.is_main ? undefined : { with_session: other.id! }).then(
      (raw) => {
        if (isOver) return;
        setFound({ places: (raw.places as RawPlace[]) ?? [], whole: (raw.whole_files as string[]) ?? [] });
        setProblem(null);
      },
      (error) => !isOver && setProblem(wordsOf(error))
    );
    return () => {
      isOver = true;
    };
  }, [session.id, news]);

  const words = useMemo(() => (other && found ? wordsFor(found.places, found.whole, other, branch) : null), [news, found, branch]);
  const fix = other?.is_main ? stepsOn("clash", work, elsewhere)[0] : undefined;
  const whole = words?.files.filter((file) => !file.places.length) ?? [];
  return (
    <WorkPage
      foot={
        (problem || fix) && (
          <>
            {problem && <WorkProblem text={problem} />}
            {fix && (
              <WorkButtons>
                <MainButton title={fix.title} isFilled={!isQuiet} disabled={running !== null} onClick={() => take(session, fix)} />
              </WorkButtons>
            )}
          </>
        )
      }
    >
      {others.length > 1 && (
        <div className="side-clash-sides" role="group" aria-label={Words.sides}>
          {others.map((one) => (
            <PlainButton key={keyOf(one)} title={labelOf(one, branch)} isStrong={one === other} onClick={() => setChosen(keyOf(one))} />
          ))}
        </div>
      )}
      <WorkHead title={words ? words.title : other ? Words.looking : Words.gone} note={words?.note} />
      {words?.files.map(
        (file) =>
          file.places.length > 0 && (
            <section key={file.path} className="side-band side-gap">
              <h3 className="side-path is-muted" title={file.path}>
                <bdi>{file.path}</bdi>
              </h3>
              {file.places.map((place) => (
                <OnePlace key={place.id} place={place} ourName={`${session.title}, ${worker}`} otherName={labelOf(other!, branch)} />
              ))}
            </section>
          )
      )}
      {whole.length > 0 && (
        <ul className="side-whole side-gap">
          {whole.map((file) => (
            <li key={file.path}>
              <code>{file.path}</code>
              {other && isLines(other) && <small>{Words.wholeNote}</small>}
            </li>
          ))}
        </ul>
      )}
    </WorkPage>
  );
}

/** One place. Long lines of all its parts scroll sideways together, as they do in a change. */
export function OnePlace({ place, ourName, otherName }: { place: Place; ourName: string; otherName: string }) {
  const [ours, theirs] = [place.ours.lines, place.theirs.lines];
  const pairs = ours.length === theirs.length ? ours.map((line, index) => difference(line.text, theirs[index].text)) : [];
  const width = numberWidth(Math.max(0, ...allOf(place).map((line) => line.number ?? 0)));
  const part = (name: string, side: Side, marks?: Mark[]) => (
    <div className="side-clash-part">
      <p>
        {name}
        {side.words && <span>{side.words}</span>}
      </p>
      {side.lines.length > 0 && <LineRows lines={side.lines} marks={marks} width={width} />}
    </div>
  );
  return (
    <div className="side-clash-place">
      <Sideways>
        <div className="side-clash-lines">
          {place.above.length > 0 && <LineRows lines={place.above} width={width} />}
          {part(Words.before, { lines: place.base, words: place.base.length ? undefined : Words.bothAdded })}
          {part(ourName, place.ours, pairs.map(([mark]) => mark))}
          {part(otherName, place.theirs, pairs.map(([, mark]) => mark))}
          {place.below.length > 0 && <LineRows lines={place.below} width={width} />}
        </div>
      </Sideways>
    </div>
  );
}
