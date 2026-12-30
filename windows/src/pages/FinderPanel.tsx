import { useEffect, useState, type KeyboardEvent } from "react";
import { api } from "../api/client";
import { openWindow } from "../api/native";
import { Rule } from "../components/mac";
import { parts, pieces, readFiles, readLines, shownLine, spotOf, type Found, type FoundFile, type FoundLine, type WordSearch } from "../components/search/files";
import { FoundList, Overlay } from "../components/search/Overlay";
import { wordsOf } from "../state/app";
import { openFile, sessionOf, useWindow, win, type FileSpot } from "../state/window";

const MOST_FILES = 60;
const MOST_LINES = 200;
const LIST = "found-list";

/** What was looked for last. It is there again the next time. */
let lastSearch: WordSearch = { words: "", matchesCase: false, isWhole: false, isPattern: false };

const CHOICES = [
  ["Aa", "Match case", "matchesCase"],
  ["ab|", "Whole words", "isWhole"],
  [".*", "Regular expression", "isPattern"],
] as const;

/** Finds a file by its name, or words in all files of the session. */
export function FinderPanel({ kind }: { kind: "files" | "words" }) {
  const session = useWindow(sessionOf);
  const [name, setName] = useState("");
  const [search, setSearch] = useState(lastSearch);
  const [files, setFiles] = useState<Found<FoundFile> | null>(null);
  const [lines, setLines] = useState<Found<FoundLine> | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [chosen, setChosen] = useState(0);

  const isWords = kind === "words";
  const title = isWords ? "Find in files" : "Go to file";
  const found = files?.items ?? lines?.items ?? [];
  const close = () => win.set({ finding: null });

  useEffect(() => {
    lastSearch = search;
  }, [search]);

  useEffect(() => {
    if (!session) return;
    let isOver = false;
    const take = <T,>(reading: Promise<T>, keep: (answer: T) => void) =>
      reading.then(
        (answer) => {
          if (isOver) return;
          keep(answer);
          setProblem(null);
          setChosen(0);
        },
        (error) => !isOver && setProblem(wordsOf(error))
      );
    let timer = 0;
    if (!isWords) void take(api.searchFileNames({ session }, name.trim(), MOST_FILES).then(readFiles), setFiles);
    else if (search.words.trim()) {
      const { words, matchesCase, isPattern, isWhole } = search;
      // Somebody is still typing.
      timer = window.setTimeout(() => {
        void take(api.searchFileWords({ session }, words, { case: matchesCase, regex: isPattern, whole: isWhole, limit: MOST_LINES }).then(readLines), setLines);
      }, 120);
    } else {
      setLines(null);
      setProblem(null);
    }
    return () => {
      isOver = true;
      window.clearTimeout(timer);
    };
  }, [isWords, name, search, session]);

  const open = (index: number, isAlone: boolean) => {
    const file = files?.items[index];
    const line = lines?.items[index];
    const spot: FileSpot | null = file ? { path: file.path } : line ? spotOf(line) : null;
    if (!spot || !session) return;
    if (!isAlone) return openFile(spot);
    close();
    void openWindow("file", { id: session, path: spot.path, line: spot.line });
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (step) setChosen((now) => Math.min(Math.max(now + step, 0), Math.max(found.length - 1, 0)));
    else if (event.key === "Enter") open(chosen, event.ctrlKey);
    else return;
    event.preventDefault();
  };

  const row = (index: number) => ({
    id: `${LIST}-${index}`,
    type: "button" as const,
    role: "option",
    tabIndex: -1,
    "aria-selected": index === chosen,
    className: "sr-file",
    onClick: (event: { ctrlKey: boolean }) => {
      setChosen(index);
      open(index, event.ctrlKey);
    },
  });

  return (
    <Overlay label={title} width={isWords ? 680 : 560} onClose={close}>
      <div className="sr-field is-finder">
        <input
          type="text"
          autoComplete="off"
          spellCheck={false}
          placeholder={title}
          aria-label={title}
          role="combobox"
          aria-expanded={found.length > 0}
          aria-controls={LIST}
          aria-activedescendant={found.length > 0 ? `${LIST}-${chosen}` : undefined}
          value={isWords ? search.words : name}
          onChange={({ target }) => (isWords ? setSearch({ ...search, words: target.value }) : setName(target.value))}
          onKeyDown={onKeyDown}
        />
        {isWords && (
          <div className="sr-choices">
            {CHOICES.map(([sign, label, key]) => (
              <button key={key} type="button" aria-label={label} aria-pressed={search[key]} title={label} onClick={() => setSearch({ ...search, [key]: !search[key] })}>
                {sign}
              </button>
            ))}
          </div>
        )}
      </div>
      <Rule />
      {problem ? (
        <p className="sr-quiet is-bad" role="alert">
          {problem}
        </p>
      ) : files && !files.items.length ? (
        <p className="sr-quiet">No matching files</p>
      ) : lines && !lines.items.length ? (
        <p className="sr-quiet">No matches</p>
      ) : files ? (
        <FoundList id={LIST} label={title} chosen={String(chosen)}>
          {files.items.map((file, index) => {
            const { folder, name } = parts(file.path);
            return (
              <button key={file.path} {...row(index)} aria-label={file.isChanged ? `${file.path}, Changed` : file.path}>
                <span className={file.at.length ? "sr-name is-searched" : "sr-name"}>
                  <Letters text={name} at={file.at.map((place) => place - (folder ? folder.length + 1 : 0))} />
                </span>
                <span className="sr-folder">
                  <bdi>
                    <Letters text={folder} at={file.at} />
                  </bdi>
                </span>
                {file.isChanged && <span className="sr-changed">Changed</span>}
              </button>
            );
          })}
        </FoundList>
      ) : lines ? (
        <FoundList id={LIST} label={title} chosen={String(chosen)}>
          {lines.items.map((line, index) => {
            const isFirst = lines.items[index - 1]?.path !== line.path;
            const { folder, name } = parts(line.path);
            const { before, match, after } = shownLine(line);
            return [
              isFirst && (
                <p key={`${line.path}:${index}`} className="sr-path" role="presentation">
                  <span>{name}</span>
                  <span className="sr-folder">
                    <bdi>{folder}</bdi>
                  </span>
                </p>
              ),
              <button key={`${line.path}:${line.line}:${line.from}`} {...row(index)} aria-label={`Line ${line.line}: ${line.text.trim()}`}>
                <span className="sr-number">{line.line}</span>
                <span className="sr-line">
                  {before}
                  <mark>{match}</mark>
                  {after}
                </span>
              </button>,
            ];
          })}
          {lines.hasMore && <p className="sr-quiet">First {lines.items.length} matches. Keep typing to narrow results.</p>}
        </FoundList>
      ) : null}
    </Overlay>
  );
}

function Letters({ text, at }: { text: string; at: number[] }) {
  return (
    <>
      {pieces(text, at).map((piece, index) => (piece.isFound ? <b key={index}>{piece.text}</b> : piece.text))}
    </>
  );
}
