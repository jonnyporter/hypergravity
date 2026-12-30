import { useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { wordsOf } from "../../state/app";
import { askSure } from "../../state/window";
import type { SessionSummary, TurnWorker } from "../../types/hypergravity";
import { HGIconButton } from "../Icons";
import { Menu, MenuButton, Pill, ProblemLine, Quiet, Sheet } from "../mac";
import type { Live, LiveState } from "../conversation/live";
import { keysIn } from "./keyFinder";
import { find, inserted, keyOf, queryIn, tokenOf, workerWords, type Reference } from "./references";
import "../../styles/composer.css";

/** Above the box: another agent for this one message, and what an `@`, `#`, `$` or `/` can stand for. */
export function ReferenceList({ session, live, state, text, commands, onText }: {
  session: SessionSummary;
  live: Live;
  state: LiveState;
  text: string;
  commands: string[];
  onText: (text: string) => void;
}) {
  const query = queryIn(text);
  const key = query && `${query.marker}${query.search}\n${query.before}`;
  const [found, setFound] = useState<{ key: string; rows: Reference[] } | null>(null);
  const [menu, setMenu] = useState<{ x: number; y: number; row: Reference } | null>(null);
  useEffect(() => {
    if (!query || !key) return setFound(null);
    let isGone = false;
    const timer = window.setTimeout(() => {
      void find(query, session, commands).then((rows) => {
        if (isGone) return;
        const seen = new Set<string>();
        setFound({ key, rows: rows.filter((one) => !seen.has(keyOf(one)) && seen.add(keyOf(one))) });
      });
    }, query.marker === "/" ? 0 : 220);
    return () => {
      isGone = true;
      window.clearTimeout(timer);
    };
  }, [key, session.id]);

  const rows = found && found.key === key ? found.rows : [];
  const take = (one: Reference) => {
    if (!query) return;
    if (one.worker) live.set({ worker: one.worker });
    onText(inserted(query, one, text));
  };
  const latest = useRef({ rows, take });
  latest.current = { rows, take };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const at = /^Digit([1-9])$/.exec(event.code);
      if (!at || !event.ctrlKey || !event.altKey) return;
      const one = latest.current.rows[Number(at[1]) - 1];
      if (!one?.worker) return;
      event.preventDefault();
      event.stopPropagation();
      latest.current.take(one);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []);

  const remove = (one: Reference) => askSure({
    title: "Remove snippet?", confirmLabel: "Remove", body: one.title, destructive: true,
    onConfirm: async () => {
      await api.saveSnippet({ name: one.title, text: one.text, remove: true });
      setFound((now) => now && { ...now, rows: now.rows.filter((other) => other !== one) });
    },
  });
  return (
    <>
      {state.worker && <OneMessage worker={state.worker} live={live} sessionId={session.id} />}
      {rows.length > 0 && (
        <div className="refs" role="listbox" aria-label="Suggestions" style={{ maxHeight: Math.min(rows.length * 52, 190) }}>
          {rows.map((one, index) => (
            <button
              key={keyOf(one)}
              type="button"
              role="option"
              aria-selected={false}
              onClick={() => take(one)}
              onContextMenu={(event) => {
                if (!one.isSnippet) return;
                event.preventDefault();
                setMenu({ x: event.clientX, y: event.clientY, row: one });
              }}
            >
              <span>{one.kind}</span>
              {one.worker ? <span className="refs-worker">{one.title}<small>{one.worker.blocked ?? tokenOf(one.worker)}</small></span> : <b>{one.title}</b>}
              {one.worker && index < 9 && <kbd>Ctrl+Alt+{index + 1}</kbd>}
            </button>
          ))}
        </div>
      )}
      <Menu at={menu} entries={menu ? [{ title: "Remove", icon: "trash", removes: true, onChoose: () => remove(menu.row) }] : []} onClose={() => setMenu(null)} />
    </>
  );
}

function OneMessage({ worker, live, sessionId }: { worker: TurnWorker; live: Live; sessionId: string }) {
  const check = async () => {
    const all = await api.turnWorkers(sessionId).catch(() => []);
    if (live.get().worker !== worker) return;
    const now = all.find((one) => one.agent_id === worker.agent_id && one.model_id === worker.model_id);
    live.set({ worker: now ? { ...now, effort: worker.effort } : { ...worker, blocked: "This agent or model is unavailable. Check Hypergravity on your computer and try again." } });
  };
  return (
    <div className="refs-one">
      <div>
        <span>{workerWords(worker)} · Only this message</span>
        {worker.blocked && <><small>{worker.blocked}</small><Quiet onClick={() => void check()}>Retry</Quiet></>}
      </div>
      {worker.efforts?.length ? (
        <MenuButton label="Thinking effort" entries={worker.efforts.map((level) => ({ title: level, isOn: level === worker.effort, onChoose: () => live.set({ worker: { ...worker, effort: level } }) }))}>Thinking effort</MenuButton>
      ) : null}
      <HGIconButton icon="close" size={16} label="Dismiss" onClick={() => live.set({ worker: null })} />
    </div>
  );
}

/** A name for words that are used again. They come back with a slash. */
export function SnippetSheet({ text, onClose }: { text: string; onClose: () => void }) {
  const [name, setName] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const save = async () => {
    const key = keysIn(`${text}\n${name}`)[0];
    if (key) return setProblem(`Not sent yet. Key: ${key.name}`);
    try {
      await api.saveSnippet({ name, text });
      onClose();
    } catch (error) {
      setProblem(wordsOf(error));
    }
  };
  return (
    <Sheet open onClose={onClose} width={360} label="Save as snippet">
      <form className="refs-save" onSubmit={(event) => { event.preventDefault(); if (name) void save(); }}>
        <h2>Save as snippet</h2>
        <input value={name} autoFocus placeholder="Name without spaces" aria-label="Name without spaces" onChange={(event) => setName(event.target.value)} />
        {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
        <footer><Pill onClick={onClose}>Cancel</Pill><Pill filled disabled={!name} onClick={() => void save()}>Save</Pill></footer>
      </form>
    </Sheet>
  );
}
