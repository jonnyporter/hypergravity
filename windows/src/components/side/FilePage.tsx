import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { onCommand } from "../../state/keymap";
import { api } from "../../api/client";
import { openPath, openWindow, revealPath } from "../../api/native";
import { app, useApp } from "../../state/app";
import { win } from "../../state/window";
import type { PlaceTarget } from "../../types/hypergravity";
import { Chevron, ChoiceMark, MenuButton, Pill, Quiet, Sheet, type MenuEntry } from "../mac";
import { act as open } from "../project/outside";
import { CodeView, isProse, widthOf } from "./CodeView";
import { OnePlace, read } from "./Clash";
import { EnvPage } from "./Env";
import { FileNotice } from "./FileNotice";
import { FilePreview } from "./FilePreview";
import { showFile, type ClashChoice, type FileClash, type FileWork, type OpenedFile } from "./openFiles";
import { WorkHead, WorkPage } from "./Page";
import { copy, names, under } from "./parts";
import { Env, Files, Sure } from "./words";
import { WhyLinePopover, type WhyTarget } from "./WhyLine";

/** So many letters of a line are in sight where the window has the room. */
const COLUMNS = 100;
/** One letter of `.side-code`. */
const LETTER = 7.5;

/** What other apps can do with the file. */
export const fileActions = (path: string): MenuEntry[] => [
  { title: Files.openOutside, onChoose: () => open(openPath(path)) },
  { title: Files.showInFinder, onChoose: () => open(revealPath(path)) },
  { title: Files.copyPath, onChoose: () => copy(path) },
];

/** One file. One can type in it right away, and it saves by itself. */
export function FilePage({ work, place, folder, onBack, onText, onTableText }: {
  work: FileWork;
  place: PlaceTarget;
  /** The folder of the place on this PC. */
  folder: string;
  /** Leads to the list. A window of its own has none. */
  onBack?: () => void;
  /** Shows a file with keys as it is. */
  onText: (line?: number) => void;
  /** Shows a table as text to type in. */
  onTableText: () => void;
}) {
  const state = work.use((now) => now);
  const { path, phase, file, text, question, target, asksForLine } = state;
  const isConnected = useApp((now) => now.isConnected);
  const [why, setWhy] = useState<WhyTarget | null>(null);
  const [hasWhy, setHasWhy] = useState(true);
  const page = useRef<HTMLDivElement>(null);
  const whole = under(folder, path);
  useEffect(() => {
    const hide = showFile(work);
    return () => {
      hide();
      work.set({ asksForLine: false });
    };
  }, [work]);
  const isInPanel = onBack !== undefined;
  const hasText = text !== null;
  useEffect(() => {
    const text = work.get().text;
    if (!isInPanel || !text || win.get().hasChosenWidth) return;
    // Beside the letters there are the numbers, the marks and the bar for scrolling.
    win.set({ wantedWidth: (isProse(path) ? 84 : Math.min(COLUMNS, widthOf(text))) * LETTER + 90 });
  }, [hasText, isInPanel, path, work]);
  useEffect(() => () => win.set({ wantedWidth: null }), []);
  useEffect(() => {
    const offs = [
      onCommand("save", () => work.save(true)),
      onCommand("goToLine", () => {
        if (!work.get().text) return false;
        work.set({ asksForLine: true });
      }),
    ];
    return () => offs.forEach((off) => off());
  }, [work]);

  const askWhy = (line: number) => {
    if (work.hasUnsaved || work.isAsText || !isConnected || !hasWhy) return;
    const session = place.session ? app.get().sessions.find((one) => one.id === place.session) : undefined;
    setWhy({ path: place.project ?? session?.copy_of ?? session?.workspace_path ?? folder, file: path, line, sessionId: place.session ?? "" });
  };
  const content = () => {
    if (phase.is === "opening") return <Opening />;
    if (phase.is === "failed") {
      return (
        <Words text={phase.why} isBad>
          <Quiet onClick={work.retry}>{Files.tryAgain}</Quiet>
        </Words>
      );
    }
    if (question?.is === "clash") return <FileClashView key={question.clash.version} clash={question.clash} onDecide={work.decide} />;
    if (text) return <CodeView key={path} work={work} file={text} path={path} canType={file?.can_write === true && !question} label={Files.textOf(nameOf(path))} target={target} onOrigin={askWhy} />;
    if (file?.kind === "env") return <EnvPage place={place} only={path} onText={(_, line) => onText(line)} />;
    if (file?.kind === "secret") {
      return (
        <Words text={Env.secretFile}>
          <Quiet onClick={() => onText()}>{Env.showText}</Quiet>
        </Words>
      );
    }
    if (file?.kind === "picture") return <Picture key={file.version} place={place} path={path} whole={whole} />;
    if (file && ["pdf", "document", "table", "archive", "audio", "video"].includes(file.kind)) {
      return <FilePreview key={file.version} place={place} path={path} file={file} onOutside={() => open(openPath(whole))} onEditAsText={onTableText} />;
    }
    return (
      <Words text={file?.kind === "large" ? Files.tooLarge : Files.noText}>
        <Quiet icon="outside" onClick={() => open(openPath(whole))}>{Files.openOutside}</Quiet>
        <Quiet onClick={() => open(revealPath(whole))}>{Files.showInFinder}</Quiet>
      </Words>
    );
  };
  return (
    <div ref={page} className="side-page">
      <FileHead work={work} place={place} folder={folder} onBack={onBack} />
      {asksForLine && text && (
        <LineField
          count={text.count}
          onGo={(line) => work.set({ asksForLine: false, target: line === null ? {} : { line } })}
          onLeave={() => work.set({ asksForLine: false })}
        />
      )}
      <Notices work={work} onClose={onBack} />
      {content()}
      {why && <WhyLinePopover target={why} page={page.current} onClose={() => setWhy(null)} onUnsupported={() => setHasWhy(false)} />}
    </div>
  );
}

const nameOf = (path: string) => path.split("/").pop()!;

/** The name of the file, where it lies, and how it stands. */
function FileHead({ work, place, folder, onBack }: { work: FileWork; place: PlaceTarget; folder: string; onBack?: () => void }) {
  const { path, file, text } = work.use((now) => now);
  const inside = path.slice(0, Math.max(0, path.lastIndexOf("/")));
  const where = file?.why_not === "alone" ? Files.alone(folder) : file ? Files.place(inside, file.is_in_copy === true) : inside;
  return (
    <header className={names("side-file-head", !onBack && "is-alone")} data-tauri-drag-region={onBack ? undefined : true}>
      {onBack && (
        <button type="button" className="mac-quiet side-file-back" aria-label={Files.back} title={Files.back} onClick={onBack}>
          <Chevron to="back" width={5} />
        </button>
      )}
      <h2 data-tauri-drag-region={onBack ? undefined : true}>
        <span>{nameOf(path)}</span>
        <small>
          <bdi>{where}</bdi>
        </small>
      </h2>
      {text && <FileState work={work} />}
      <MenuButton
        label={Files.more}
        entries={[
          ...(onBack ? ([{ title: Files.ownWindow, onChoose: () => void openWindow("file", { ...(place.session ? { id: place.session } : {}), path }) }, "line"] as MenuEntry[]) : []),
          ...fileActions(under(folder, path)),
        ]}
      />
    </header>
  );
}

function FileState({ work }: { work: FileWork }) {
  const { saving, question, file } = work.use((now) => now);
  const isAlone = file?.why_not === "alone";
  const [word, look] = question
    ? [Files.notSaved, "is-muted"]
    : saving.is === "saved"
      ? [reasonOf(file) ? "" : Files.saved, ""]
      : saving.is === "stopped"
        ? [Files.notSaved, "is-bad"]
        : isAlone
          ? [Files.edited, "is-muted"]
          : [Files.saving, ""];
  return (
    <>
      {word && <span className={names("side-file-state", look)}>{word}</span>}
      {isAlone && saving.is !== "saved" && <Pill small onClick={() => work.save(true)}>{Files.save}</Pill>}
    </>
  );
}

function reasonOf(file: OpenedFile | null): string | null {
  if (!file || file.can_write) return null;
  return { large: Files.large, encoding: Files.encoding, read_only: Files.readOnly, binary: null, alone: null }[file.why_not ?? "binary"];
}

function Notices({ work, onClose }: { work: FileWork; onClose?: () => void }) {
  const { question, saving, text, path, file, dropped, elsewhere } = work.use((now) => now);
  const [isDiscarding, setDiscarding] = useState(false);
  useEffect(() => setDiscarding(false), [question]);
  const why = reasonOf(file);
  const discard = <Quiet row tone="accent" onClick={() => setDiscarding(true)}>{Files.discard}</Quiet>;
  return (
    <>
      {question?.is === "branch" && (
        <FileNotice text={Files.otherBranch(question.branch)}>
          <Quiet row tone="accent" onClick={work.keepOnBranch}>{Files.intoBranch(question.branch)}</Quiet>
          {discard}
        </FileNotice>
      )}
      {question?.is === "replaced" && (
        <FileNotice text={question.kind === "large" ? Files.tooLarge : Files.noText}>
          <Quiet row tone="accent" onClick={() => void work.open()}>{Files.tryAgain}</Quiet>
          {discard}
        </FileNotice>
      )}
      {question?.is === "gone" && text && (
        <FileNotice text={Files.gone(nameOf(path))}>
          <Quiet row tone="accent" onClick={work.makeAgain}>{Files.makeAgain}</Quiet>
          {onClose && <Quiet row tone="accent" onClick={onClose}>{Files.letGo}</Quiet>}
        </FileNotice>
      )}
      {saving.is === "stopped" && (
        <FileNotice text={saving.why} isBad>
          {!question && <Quiet row tone="accent" onClick={work.retry}>{Files.tryAgain}</Quiet>}
        </FileNotice>
      )}
      {why && <FileNotice text={why} />}
      {dropped.map((lines) => {
        const branch = elsewhere[lines.id];
        return (
          <FileNotice key={lines.id} text={branch ? Files.droppedElsewhere(branch) : Files.dropped(lines.lines.length, lines.who ?? null)} lines={lines.lines}>
            {!branch && <Quiet row tone="accent" onClick={() => work.putBack(lines)}>{Files.putBack}</Quiet>}
            <Quiet row tone="accent" onClick={() => work.letGo(lines)}>{Files.letGo}</Quiet>
          </FileNotice>
        );
      })}
      <Sheet open={isDiscarding} onClose={() => setDiscarding(false)} label={Sure.question(Files.discard)}>
        <div className="mac-ask">
          <h2>{Sure.question(Files.discard)}</h2>
          <p>{path}</p>
          <div className="mac-ask-answers">
            <Pill onClick={() => setDiscarding(false)}>{Files.cancel}</Pill>
            <Pill
              removes
              onClick={() => {
                setDiscarding(false);
                work.discardEdits();
              }}
            >
              {Files.discard}
            </Pill>
          </div>
        </div>
      </Sheet>
    </>
  );
}

/** Asks for the number of a line and goes there. */
function LineField({ count, onGo, onLeave }: { count: number; onGo: (line: number | null) => void; onLeave: () => void }) {
  const [number, setNumber] = useState("");
  return (
    <label className="side-line-field">
      {Files.goToLine}
      <input
        autoFocus
        value={number}
        placeholder={`1–${count}`}
        inputMode="numeric"
        onChange={(event) => setNumber(event.target.value)}
        onBlur={onLeave}
        onKeyDown={(event) => {
          if (event.key !== "Enter" && event.key !== "Escape") return;
          event.preventDefault();
          event.stopPropagation();
          // "120:4" is written by many tools.
          const line = event.key === "Enter" ? number.match(/\d+/) : null;
          onGo(line ? Math.min(Math.max(Number(line[0]), 1), count) : null);
        }}
      />
    </label>
  );
}

/** Nothing at first, since most files are there at once. */
function Opening() {
  const [isLate, setLate] = useState(false);
  useEffect(() => {
    const wait = setTimeout(() => setLate(true), 400);
    return () => clearTimeout(wait);
  }, []);
  return <p className="side-words side-row-note">{isLate && Files.opening}</p>;
}

function Words({ text, isBad = false, children }: { text: string; isBad?: boolean; children: ReactNode }) {
  return (
    <div className="side-words">
      <p className={isBad ? "is-bad" : undefined}>{text}</p>
      <div>{children}</div>
    </div>
  );
}

/** A picture in its own size, or as large as there is room. */
function Picture({ place, path, whole }: { place: PlaceTarget; path: string; whole: string }) {
  const [picture, setPicture] = useState<string | null>(null);
  const [size, setSize] = useState<[number, number] | null>(null);
  const [isUnreadable, setUnreadable] = useState(false);
  useEffect(() => {
    let isOld = false;
    api.getRawFile(place, path).then(
      (raw) => !isOld && setPicture(`data:${raw.mime_type};base64,${raw.data_base64}`),
      () => !isOld && setUnreadable(true)
    );
    return () => void (isOld = true);
  }, [path]);
  if (isUnreadable) {
    return (
      <Words text={Files.noPicture}>
        <Quiet icon="outside" onClick={() => open(openPath(whole))}>{Files.openOutside}</Quiet>
      </Words>
    );
  }
  return (
    <figure className="side-picture">
      {picture && <img src={picture} alt={nameOf(path)} onLoad={({ currentTarget }) => setSize([currentTarget.naturalWidth, currentTarget.naturalHeight])} onError={() => setUnreadable(true)} />}
      {size && <figcaption>{Files.size(size)}</figcaption>}
    </figure>
  );
}

/** The same lines were changed in two places, so somebody says which ones stay. */
function FileClashView({ clash, onDecide }: { clash: FileClash; onDecide: (choices: Record<number, ClashChoice>) => void }) {
  const [chosen, setChosen] = useState<Record<number, ClashChoice>>({});
  const { merge, who } = clash;
  const isOne = merge.places.length === 1;
  const titles: Record<ClashChoice, string> = { mine: Files.keepMine, theirs: Files.useTheirs(who), both: Files.keepBoth };
  const choices = Object.keys(titles) as ClashChoice[];
  const places = useMemo(
    () =>
      merge.places.map(({ id, base, mine, theirs }) => {
        const above = merge.mine.slice(Math.max(0, mine.from - 3), mine.from);
        const start = mine.from - above.length + 1;
        return read(
          {
            path: "",
            before: above,
            after: merge.mine.slice(mine.to, mine.to + 3),
            base: merge.base.slice(base.from, base.to),
            first: merge.mine.slice(mine.from, mine.to),
            second: merge.theirs.slice(theirs.from, theirs.to),
            first_start: start,
            second_start: Math.max(0, theirs.from - above.length) + 1,
          },
          id
        );
      }),
    [merge]
  );
  return (
    <WorkPage
      foot={
        isOne ? (
          <div className="side-choices is-foot">
            {choices.map((choice) => (
              <Pill key={choice} onClick={() => onDecide({ [merge.places[0].id]: choice })}>{titles[choice]}</Pill>
            ))}
          </div>
        ) : (
          <Pill filled disabled={Object.keys(chosen).length < merge.places.length} onClick={() => onDecide(chosen)}>{Files.save}</Pill>
        )
      }
    >
      <WorkHead title={Files.clash(who)} note={Files.clashNote(merge.places.length)} />
      <div className="side-file-clash">
        {places.map((place) => (
          <div key={place.id}>
            <OnePlace place={place} ourName={Files.you} otherName={who ?? Files.onDisk} />
            {!isOne && (
              <div className="side-choices" role="radiogroup">
                {choices.map((choice) => {
                  const isOn = chosen[place.id] === choice;
                  return (
                    <button key={choice} type="button" role="radio" aria-checked={isOn} className={names("mac-quiet is-row", isOn && "is-ink")} onClick={() => setChosen({ ...chosen, [place.id]: choice })}>
                      <ChoiceMark isOn={isOn} />
                      {titles[choice]}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        ))}
      </div>
    </WorkPage>
  );
}
