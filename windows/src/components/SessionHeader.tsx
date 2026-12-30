import { useLayoutEffect, useRef, useState } from "react";
import { hasNoProject, folderName, isInCopy, projectOf } from "../model/sessions";
import { factsOf, type WorkFact } from "../model/work";
import { useApp } from "../state/app";
import { useKeys } from "../state/keymap";
import { isSingle, showProject, toggleSide, useWindow, win } from "../state/window";
import { goTo } from "../api/native";
import type { SessionSummary } from "../types/hypergravity";
import { AskedLine } from "./conversation/AskedLine";
import type { Live, LiveState } from "./conversation/live";
import { PlacesMenu } from "./conversation/Sharing";
import { HGIcon, HGIconButton } from "./Icons";
import { Menu, Quiet } from "./mac";
import { ChangeCounts, sessionMenu } from "./SessionRow";
import { TopBar } from "./TopBar";

const HINTS = { changes: "Shows changed files", checks: "Shows checks", clash: "Shows both versions", main: "Shows merge status" };

function Fact({ fact }: { fact: WorkFact }) {
  const words = fact.lines ? <ChangeCounts {...fact.lines} /> : <span title={fact.inFull}>{fact.text}</span>;
  const side = fact.opens;
  if (!side) return <span className={`hg-fact is-${fact.tone}`}>{words}</span>;
  return (
    <button type="button" className={`hg-fact is-${fact.tone}`} title={HINTS[side]} onClick={() => toggleSide(side)}>
      {words}
    </button>
  );
}

/** Who works in a session, by the name people know. */
export function useWorkerName(session: SessionSummary): string {
  const agents = useApp((state) => state.agents);
  const models = useApp((state) => state.models);
  if (session.agent_id === "phone") return "iPhone";
  if (session.agent_id && session.agent_id !== "local") return agents.find((one) => one.id === session.agent_id)?.name ?? session.agent_id;
  return models?.models.find((one) => one.id === session.model_id)?.display_name ?? "";
}

/** The upper line of a conversation: its title, where it works, and what opens beside it. */
export function SessionHeader({ session, live, state, onAsk }: { session: SessionSummary; live: Live; state: LiveState; onAsk: () => void }) {
  const work = state.work ?? session.work;
  const facts = factsOf(work);
  const worker = useWorkerName(session);
  const side = useWindow((state) => (state.approval ? null : state.side));
  const showsTerminal = useWindow((state) => state.showsTerminal);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const [changesKeys, filesKeys, terminalKeys] = [useKeys("changes"), useKeys("files"), useKeys("terminal")];
  const box = useRef<HTMLDivElement>(null);
  const [isNarrow, setIsNarrow] = useState(false);
  useLayoutEffect(() => {
    // The whole bar, since the room beside the title changes with these words.
    const bar = box.current?.parentElement;
    if (!bar) return;
    const watch = new ResizeObserver(([entry]) => setIsNarrow(entry.contentRect.width < 560));
    watch.observe(bar);
    return () => watch.disconnect();
  }, []);

  const place = [worker, session.fast ? "Fast" : ""].filter(Boolean).join(" · ");
  const suffix = [place, isInCopy(session) ? "in its own copy" : ""].filter(Boolean).join(", ");
  const isShut = side === null;
  const hasChanges = !hasNoProject(session);
  const path = projectOf(session);
  const changes = work?.changes;
  return (
    <TopBar height={facts.length ? 76 : 52}>
      <div
        ref={box}
        className="hg-session-head talk-head"
        data-tauri-drag-region
        onContextMenu={(event) => {
          event.preventDefault();
          setMenu({ x: event.clientX, y: event.clientY });
        }}
      >
        <h1 data-tauri-drag-region>
          <span data-tauri-drag-region>{session.title || "New session"}</span>
          {session.bypass && <em>Bypass</em>}
        </h1>
        <p data-tauri-drag-region>
          {hasNoProject(session) ? (
            suffix
          ) : (
            <>
              <button type="button" title="Open project" onClick={() => (isSingle() ? void goTo({ to: "project", path }) : showProject(path))}>
                {folderName(session)}
              </button>
              {suffix && `, ${suffix}`}
            </>
          )}
        </p>
        {facts.length > 0 && (
          <div className="hg-facts" aria-label="Session summary">
            {facts.map((fact) => (
              <Fact key={fact.id} fact={fact} />
            ))}
          </div>
        )}
        <AskedLine live={live} state={state} />
      </div>
      {state.state !== "idle" && <HGIconButton icon="ask" label="Side question" onClick={onAsk} />}
      <PlacesMenu session={session} />
      <div className={`hg-session-pages ${isNarrow ? "is-narrow" : ""}`}>
        {isShut && hasChanges &&
          (isNarrow ? (
            <HGIconButton icon="changes" label="Changes" shortcut={changesKeys} onClick={() => toggleSide("changes")} />
          ) : (
            <Quiet title={`Changes (${changesKeys})`} onClick={() => toggleSide("changes")}>
              <HGIcon name="changes" size={16} />
              Changes
              {!facts.length && changes && (changes.added || changes.removed) ? <ChangeCounts added={changes.added ?? 0} removed={changes.removed ?? 0} /> : null}
            </Quiet>
          ))}
        {isShut &&
          (isNarrow ? (
            <HGIconButton icon="folder" label="Files" shortcut={filesKeys} onClick={() => toggleSide("files")} />
          ) : (
            <Quiet title={`Files (${filesKeys})`} onClick={() => toggleSide("files")}>
              <HGIcon name="folder" size={16} />
              Files
            </Quiet>
          ))}
        <HGIconButton icon="terminal" label="Terminal" shortcut={terminalKeys} active={showsTerminal} onClick={() => win.set({ showsTerminal: !showsTerminal })} />
      </div>
      <Menu at={menu} entries={menu ? sessionMenu(session) : []} onClose={() => setMenu(null)} />
    </TopBar>
  );
}
