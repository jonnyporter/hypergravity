import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { parseTime } from "../../model/words";
import { openFile, useWindow } from "../../state/window";
import type { PlaceTarget } from "../../types/hypergravity";
import { HGIconButton } from "../Icons";
import { Chevron, MacLabel, Menu, Pill, Quiet } from "../mac";
import type { PanelProps } from "./context";
import { countLines, envOf, isName, ownFiles, placeOf, rowId, rowsOf, splitLine, type EnvFile, type EnvPlace, type EnvRow, type EnvWork, type MissingName } from "./envWork";
import { FileNotice } from "./FileNotice";
import { fileOf, showFile } from "./openFiles";
import { copy, names, GrowingField } from "./parts";
import { Env as Words, Files, Models } from "./words";

/** The keys of a session. */
export function Env({ session }: PanelProps) {
  const only = useWindow((now) => now.env);
  return <EnvPage place={{ session: session.id }} only={only ?? undefined} onText={(path, line) => openFile({ path, line, asText: true })} />;
}

type OnText = (path: string, line?: number) => void;

/** The names and values that programs read from the .env files of a place. */
export function EnvPage({ place, only, onText }: { place: PlaceTarget; only?: string; onText: OnText }) {
  const work = envOf(place);
  const env = work.use((now) => now.env);
  const kept = work.use((now) => now.kept);
  const problem = work.use((now) => now.problem);
  const page = useRef<HTMLDivElement>(null);
  const width = useWidth(page);
  useEffect(() => {
    work.load();
    return work.hide;
  }, [work]);
  useChanges(work, env);
  const projects = (env?.files ?? []).filter((file) => file.project);
  const section = (file: EnvFile, hasTitle: boolean) => <Section key={file.path} work={work} file={file} env={env!} hasTitle={hasTitle} width={width} onText={onText} />;
  return (
    <div ref={page} className="side-page side-env">
      <Notices work={work} />
      <div className="side-env-list">
        {!env && !problem && <Waiting />}
        {env && (
          <>
            {env.can_make && !only && env.example && (
              <div className="side-env-make">
                <strong>{Words.none}</strong>
                <p>{Words.fromExample(env.example)}</p>
                <Pill onClick={work.make}>{Words.make}</Pill>
              </div>
            )}
            {ownFiles(env, only).map((file) => section(file, !only))}
            {!only && projects.length > 0 && (
              <>
                <MacLabel>{Words.ofProjects}</MacLabel>
                {projects.map((file) => (
                  <ProjectFile key={file.path} file={file} missing={missingIn(env, file)}>
                    {section(file, false)}
                  </ProjectFile>
                ))}
              </>
            )}
            {kept.length > 0 && (
              <ul className="side-env-kept">
                {kept.map((old) => {
                  const at = parseTime(old.at);
                  return (
                    <li key={old.id}>
                      <span>
                        {Words.changed(old.names ?? [], old.who ?? null, old.is_gone === true)}
                        {at && <small>{`${at.toLocaleDateString("en-US", { month: "short", day: "numeric" })} at ${at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}`}</small>}
                      </span>
                      <Quiet row tone="accent" className="is-strong" onClick={() => work.putBack(old)}>{Words.restore}</Quiet>
                    </li>
                  );
                })}
              </ul>
            )}
            <p className="side-env-programs">{Words.programs}</p>
          </>
        )}
      </div>
    </div>
  );
}

function Waiting() {
  const [isLate, setLate] = useState(false);
  useEffect(() => {
    const wait = setTimeout(() => setLate(true), 400);
    return () => clearTimeout(wait);
  }, []);
  return isLate ? <p className="side-env-programs">{Models.loading}</p> : null;
}

function useWidth(box: { current: HTMLElement | null }): number {
  const [width, setWidth] = useState(440);
  useLayoutEffect(() => {
    const look = () => box.current && setWidth(box.current.clientWidth);
    look();
    const watch = new ResizeObserver(look);
    watch.observe(box.current!);
    return () => watch.disconnect();
  }, []);
  return width;
}

/** Looks again when one of the files was changed by somebody else. */
function useChanges(work: EnvWork, env: EnvPlace | null) {
  const paths = (env?.files ?? []).map((file) => file.path).join("\n");
  useEffect(() => {
    if (!paths) return;
    const offs = paths.split("\n").map((path) => {
      const file = fileOf(work.place, path);
      const hide = showFile(file);
      let version = file.get().file?.version;
      const off = file.subscribe(() => {
        const now = file.get().file?.version;
        if (now === version) return;
        if (version !== undefined) work.load();
        version = now;
      });
      return () => {
        off();
        hide();
      };
    });
    return () => offs.forEach((off) => off());
  }, [work, paths]);
}

const missingIn = (env: EnvPlace, file: EnvFile) => (env.missing ?? []).filter((name) => placeOf(name) === file.path);
const aboutGit = (file: EnvFile) => (file.is_in_git ? Words.inGit : file.is_ignored === false ? Words.goesToGit : null);

function Notices({ work }: { work: EnvWork }) {
  const { env, problem, note, changes, replacement } = work.use((now) => now);
  const stopped = Object.values(changes).find((change) => change.problem)?.problem;
  const isNew = replacement !== null && replacement.risky.length === replacement.names.length;
  return (
    <>
      {!env && problem && (
        <FileNotice text={problem} isBad>
          <Quiet row tone="accent" onClick={work.load}>{Files.tryAgain}</Quiet>
        </FileNotice>
      )}
      {stopped && (
        <FileNotice text={stopped} isBad>
          <Quiet row tone="accent" onClick={work.retry}>{Files.tryAgain}</Quiet>
        </FileNotice>
      )}
      {note && (
        <FileNotice text={note} isBad>
          <HGIconButton icon="close" label={Files.letGo} onClick={() => work.set({ note: null })} />
        </FileNotice>
      )}
      {replacement && (
        <FileNotice text={Words.replace(replacement.names.filter((name) => !replacement.risky.includes(name)), replacement.risky)}>
          <Quiet row tone="accent" onClick={() => work.replace(true)}>{isNew ? Words.addButton : Words.replaceButton}</Quiet>
          <Quiet row tone="accent" onClick={() => work.replace(false)}>{isNew ? Words.leaveOut : Words.keepOld(replacement.names.length)}</Quiet>
        </FileNotice>
      )}
    </>
  );
}

/** A file of one of the projects in this folder, closed at first. */
function ProjectFile({ file, missing, children }: { file: EnvFile; missing: MissingName[]; children: ReactNode }) {
  const [isOpen, setOpen] = useState(false);
  const words = aboutGit(file);
  return (
    <>
      <button type="button" className={names("side-env-project", isOpen && "is-open")} aria-expanded={isOpen} onClick={() => setOpen(!isOpen)}>
        <span>
          <code>
            <bdi>{file.path}</bdi>
          </code>
          {!isOpen && missing.length > 0 && <small>{Words.missing(missing.length)}</small>}
          <Chevron to={isOpen ? "up" : "down"} width={7} />
        </span>
        {!isOpen && words && <small className="is-bad">{words}</small>}
      </button>
      {isOpen && children}
    </>
  );
}

function Section({ work, file, env, hasTitle, width, onText }: { work: EnvWork; file: EnvFile; env: EnvPlace; hasTitle: boolean; width: number; onText: OnText }) {
  const { before, changes, isEdited, alsoIn } = work.use((now) => now);
  const missing = missingIn(env, file);
  const rows = rowsOf(file);
  const all = Object.values(changes);
  const isBlank = !file.problem && !rows.length && !missing.length && !file.odd_lines?.length && !all.length && !isEdited && !before;
  const longest = Math.max(0, ...rows.map((row) => row.name.name.length), ...missing.map((one) => one.name.length));
  const nameWidth = width < 340 ? undefined : Math.min(Math.max(longest * 7.9 + 4, 110), (width - 40) / 2);
  const state = all.some((change) => change.problem)
    ? { word: Files.notSaved, look: "is-bad" }
    : all.length
      ? { word: Files.saving }
      : isEdited
        ? { word: Files.edited, look: "is-muted" }
        : { word: alsoIn ? Words.savedToo(alsoIn) : Files.saved };
  const warnings = [file.problem, aboutGit(file)].filter(Boolean);
  return (
    <section className={names("side-env-file", nameWidth === undefined && "is-stacked")} style={{ ["--name" as string]: `${nameWidth}px` }}>
      <header>
        {hasTitle && (
          <h3>
            <bdi>{file.path}</bdi>
          </h3>
        )}
        {!isBlank && <small className={state.look}>{state.word}</small>}
        {before?.file === file.path && <Quiet row icon="undo" aria-label={Words.undo(before.name)} onClick={work.undo}>{Files.undo}</Quiet>}
        <span />
        {missing.length > 0 && <small className="is-accent">{Words.missing(missing.length)}</small>}
        <Quiet row onClick={() => onText(file.path)}>{Words.asText}</Quiet>
      </header>
      {warnings.map((text) => <p key={text} className="is-bad">{text}</p>)}
      {isBlank && <p>{Words.whatItIs}</p>}
      <fieldset disabled={file.can_write === false}>
        {rows.map((row) => <Row key={row.id} work={work} row={row} />)}
        {missing.map((one) => <MissingRow key={one.name} work={work} missing={one} />)}
        {!file.problem && <NewName work={work} file={file.path} />}
      </fieldset>
      {file.odd_lines?.map((line) => (
        <div key={line} className="side-env-odd">
          {Words.oddLine(line)}
          <Quiet row onClick={() => onText(file.path, line)}>{Files.look}</Quiet>
        </div>
      ))}
    </section>
  );
}

function Row({ work, row }: { work: EnvWork; row: EnvRow }) {
  const { seen, copied } = work.use((now) => now);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const { name } = row;
  const visible = work.visible(row);
  const isSecret = name.value == null && !name.is_empty;
  const isSeen = row.id in seen;
  const isProjects = name.differs_in?.length === 1 && name.differs_in[0] === "project";
  return (
    <div
      onContextMenu={(event) => {
        if (event.target instanceof HTMLTextAreaElement) return;
        event.preventDefault();
        setMenu({ x: event.clientX, y: event.clientY });
      }}
    >
      {name.note && <p className="side-env-about">{name.note}</p>}
      <div className="side-env-row">
        <code title={name.name}>{name.name}</code>
        <ValueField work={work} label={Words.value(name.name)} visible={visible} prompt={visible === null ? DOTS : Words.empty} onPaste={(text) => work.paste(text, row.file)} onSave={(value) => work.save(row, value)} />
        <span className="side-env-signs">
          {isSecret && <HGIconButton icon={isSeen ? "eyeOff" : "eye"} label={isSeen ? Words.hide(name.name) : Words.show(name.name)} onClick={() => work.look(row)} />}
          {visible !== "" && <HGIconButton icon={copied === row.id ? "check" : "copy"} label={Words.copy(name.name)} onClick={() => work.copy(row)} />}
        </span>
      </div>
      {name.is_public && <p className="is-bad">{Words.isPublic}</p>}
      {name.is_risky && <p>{Words.risky}</p>}
      {name.has_unseen && <p className="is-bad">{Words.unseen}</p>}
      {name.is_twice && <p>{Words.twice}</p>}
      {name.differs_in && name.differs_in.length > 0 && (
        <div className="side-env-more">
          <span>{isProjects ? Words.projectDiffers : Words.differs(name.differs_in.length)}</span>
          {isProjects && <Quiet row onClick={() => work.takeFrom(name.name, "project", row.file)}>{Words.takeIt}</Quiet>}
          <Quiet row onClick={() => work.useEverywhere(name.name, row.file)}>{Words.everywhere}</Quiet>
        </div>
      )}
      <Menu
        at={menu}
        entries={[
          { title: Words.copyName, icon: "copy", onChoose: () => copy(name.name) },
          { title: Words.remove, icon: "trash", removes: true, onChoose: () => work.remove(row) },
        ]}
        onClose={() => setMenu(null)}
      />
    </div>
  );
}

const DOTS = "••••••••••••";

/** A value to type over. It is saved when the person leaves it, and Escape takes it back. */
function ValueField({ work, label, visible, prompt, onPaste, onSave }: {
  work: EnvWork;
  label: string;
  /** Null where it is hidden. */
  visible: string | null;
  prompt: string;
  onPaste: (text: string) => void;
  onSave: (value: string) => void;
}) {
  const [text, setText] = useState(visible ?? "");
  const [isTyping, setTyping] = useState(false);
  const now = useRef({ text, visible, given: null as string | null, onPaste, onSave });
  Object.assign(now.current, { text, visible, onPaste, onSave });
  useEffect(() => {
    if (!isTyping) setText(visible ?? "");
  }, [visible, isTyping]);

  const leave = () => {
    const { text, visible, given } = now.current;
    if (text === (visible ?? "") || text === given) return;
    now.current.given = text;
    work.set({ isEdited: false });
    if (countLines(text) > 1) {
      now.current.onPaste(text);
      setText(visible ?? "");
    } else now.current.onSave(text);
  };
  useEffect(() => leave, []);
  return (
    <GrowingField
      most={8}
      className="side-env-value"
      value={text}
      aria-label={label}
      aria-description={visible === null && !text ? Words.hidden : undefined}
      placeholder={isTyping && visible === null ? Words.newValue : prompt}
      spellCheck={false}
      autoComplete="off"
      onChange={(event) => {
        setText(event.target.value);
        work.set({ isEdited: event.target.value !== (visible ?? "") && event.target.value !== now.current.given });
      }}
      onFocus={() => setTyping(true)}
      onBlur={() => {
        // Another window is in front now, and may start the program that reads the file.
        leave();
        if (!document.hasFocus()) return;
        now.current.given = null;
        setTyping(false);
        work.set({ isEdited: false });
      }}
      onEnter={blur}
      onEscape={() => {
        now.current.text = visible ?? "";
        setText(visible ?? "");
        blur();
      }}
    />
  );
}

const blur = () => (document.activeElement as HTMLElement | null)?.blur();

function MissingRow({ work, missing }: { work: EnvWork; missing: MissingName }) {
  const file = placeOf(missing);
  const change = work.use((now) => now.changes)[rowId(file, missing.name)];
  const { path, line, from } = missing;
  return (
    <div>
      <div className="side-env-row">
        <code title={missing.name}>{missing.name}</code>
        <ValueField work={work} label={Words.value(missing.name)} visible={change?.value ?? ""} prompt={Words.isMissing} onPaste={(text) => work.paste(text, file)} onSave={(value) => work.fill(missing, value)} />
        <span className="side-env-signs" />
      </div>
      {missing.is_risky && <p>{Words.risky}</p>}
      {(path || from) && (
        <div className="side-env-more">
          {path && <Quiet tone="accent" onClick={() => openFile({ path, line: line ?? undefined, word: missing.name })}>{Words.reason(path.split("/").pop()!, missing.why ?? "code")}</Quiet>}
          {from && <Quiet row onClick={() => work.takeFrom(missing.name, from, file)}>{from === "project" ? Words.takeFromProject : Words.takeFromCopy}</Quiet>}
        </div>
      )}
    </div>
  );
}

/** A name with its value, or lines that were copied somewhere else. */
function NewName({ work, file }: { work: EnvWork; file: string }) {
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const row = useRef<HTMLDivElement>(null);
  const now = useRef({ name, value });
  now.current = { name, value };
  const goTo = (index: number) => requestAnimationFrame(() => row.current?.querySelectorAll("textarea")[index]?.focus());
  const edit = (text: string) => {
    setValue(text);
    work.set({ isEdited: text !== "" });
  };
  const finish = () => {
    const { name, value } = now.current;
    if (!isName(name) || !value) return;
    now.current = { name: "", value: "" };
    setName("");
    edit("");
    work.add(name, value, file);
  };
  useEffect(() => finish, []);
  const type = (text: string) => {
    const line = splitLine(text);
    if (!line) return setName(text);
    if (/[\r\n]/.test(text)) {
      finish();
      work.paste(text, file);
      return setName("");
    }
    // Typed by hand: what follows the sign stays as it is.
    const at = text.indexOf("=");
    const isTyped = isName(text.slice(0, at));
    setName(isTyped ? text.slice(0, at) : line.name);
    const rest = isTyped ? text.slice(at + 1) : line.value;
    if (rest) edit(rest);
    goTo(1);
  };
  const onBlur = () => requestAnimationFrame(() => (!row.current?.contains(document.activeElement) || !document.hasFocus()) && finish());
  const field = { most: 8, spellCheck: false, autoComplete: "off", onBlur };
  return (
    <div>
      <div ref={row} className="side-env-row is-new">
        <GrowingField {...field} value={name} aria-label={Words.newName} placeholder={Words.newName} onChange={(event) => type(event.target.value)} onEnter={() => (name && !value ? goTo(1) : blur())} onEscape={blur} />
        {name || value ? (
          <GrowingField
            {...field}
            value={value}
            aria-label={Words.newValue}
            placeholder={Words.newValue}
            onChange={(event) => edit(event.target.value)}
            onEnter={blur}
            onEscape={() => {
              now.current.value = "";
              edit("");
              blur();
            }}
          />
        ) : (
          <span className="side-env-or">{Words.orLines}</span>
        )}
      </div>
      {name && !isName(name) && <p className="is-bad">{Words.wrongName}</p>}
    </div>
  );
}
