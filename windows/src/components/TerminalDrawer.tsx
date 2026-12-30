import { useCallback, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { useApp } from "../state/app";
import { win } from "../state/window";
import { HGIconButton } from "./Icons";
import { Pill, Quiet } from "./mac";
import { names } from "./side/parts";
import { TerminalCanvas, TerminalWaits } from "./side/TerminalCanvas";
import { canFold, canOpenMore, heightIn, isEnded, labelOf, shownTabs, terminalOf } from "./side/terminalWork";
import { Changes, List, Terminal } from "./side/words";
import "../styles/side.css";

export interface TerminalDrawerProps {
  open: boolean;
  sessionId: string;
  onClose: () => void;
  onAskAboutExcerpt: (text: string) => void;
}

/** The shells of a session, below its message box. */
export function TerminalDrawer({ open, ...rest }: TerminalDrawerProps) {
  return open ? <Drawer key={rest.sessionId} {...rest} /> : null;
}

function Drawer({ sessionId, onClose, onAskAboutExcerpt }: Omit<TerminalDrawerProps, "open">) {
  const work = terminalOf(sessionId);
  const { height, tabs, selected, isOpening, closing, isAsking, problem } = work.store.use((now) => now);
  const isConnected = useApp((now) => now.isConnected);
  const [isCut, setIsCut] = useState(false);
  const [showsAll, setShowsAll] = useState(false);
  const [windowHeight, setWindowHeight] = useState(window.innerHeight);
  const [isDragging, setIsDragging] = useState(false);
  const box = useRef<HTMLElement>(null);
  const strip = useRef<HTMLDivElement>(null);
  const tab = tabs.find((one) => one.id === selected) ?? null;
  const isDisconnected = isCut || !isConnected;
  const shown = heightIn(height, windowHeight);
  const shownRef = useRef(shown);
  shownRef.current = shown;

  useLayoutEffect(() => {
    const look = () => setWindowHeight(window.innerHeight);
    window.addEventListener("resize", look);
    return () => window.removeEventListener("resize", look);
  }, []);

  useLayoutEffect(() => {
    work.room = { width: box.current!.clientWidth, height: box.current!.clientHeight };
  });

  useEffect(() => {
    if (isConnected) void work.load();
  }, [work, isConnected]);

  useEffect(() => setIsCut(false), [selected, isConnected]);
  useEffect(() => {
    strip.current?.querySelector(".side-terminal-tab.is-on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [selected, tabs.length]);

  const goHigher = (points: number) => work.store.set({ height: heightIn(shownRef.current + points, window.innerHeight) });

  const drag = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    const grip = event.currentTarget;
    const from = event.clientY;
    const before = shown;
    grip.setPointerCapture(event.pointerId);
    setIsDragging(true);
    const move = (next: globalThis.PointerEvent) => work.store.set({ height: heightIn(before + from - next.clientY, window.innerHeight) });
    const end = () => {
      setIsDragging(false);
      grip.removeEventListener("pointermove", move);
      grip.removeEventListener("lostpointercapture", end);
    };
    grip.addEventListener("pointermove", move);
    grip.addEventListener("lostpointercapture", end);
  };

  const onGripKey = (event: KeyboardEvent) => {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    event.preventDefault();
    goHigher(event.key === "ArrowUp" ? 24 : -24);
  };

  const close = () => {
    onClose();
    win.set((now) => ({ focus: now.focus + 1 }));
  };

  const ask = async () => {
    const text = await work.excerpt();
    if (text) onAskAboutExcerpt(text);
  };

  const onState = useCallback((isOut: boolean) => setIsCut(isOut), []);
  const visible = showsAll ? tabs : shownTabs(tabs, selected);
  const canOpen = canOpenMore(tabs) && !isOpening && !isDisconnected;

  return (
    <section ref={box} className="side-terminal" style={{ height: shown }} aria-label={Terminal.title}>
      <div
        className={names("side-terminal-grip", isDragging && "is-held")}
        role="separator"
        aria-orientation="horizontal"
        aria-label={Terminal.resize}
        aria-valuenow={Math.round(shown)}
        aria-valuemin={heightIn(0, windowHeight)}
        aria-valuemax={heightIn(Infinity, windowHeight)}
        tabIndex={0}
        onPointerDown={drag}
        onKeyDown={onGripKey}
      />
      <header className="side-terminal-head">
        <div ref={strip} className="side-terminal-tabs">
          <h2>{Terminal.title}</h2>
          <div role="tablist" aria-label={Terminal.title}>
            {visible.map((one) => (
              <span key={one.id} role="presentation" className={names("side-terminal-tab", one.id === selected && "is-on")} title={one.cwd || labelOf(one, tabs)}>
                <button type="button" role="tab" aria-selected={one.id === selected} onClick={() => work.select(one.id)}>
                  {labelOf(one, tabs)}
                </button>
                <HGIconButton
                  icon="close"
                  label={`${closing === one.id ? Terminal.closing : Terminal.closeTab}, ${labelOf(one, tabs)}`}
                  size={12}
                  color="var(--hg-dim)"
                  disabled={closing === one.id || isDisconnected}
                  onClick={() => void work.close(one.id)}
                />
              </span>
            ))}
          </div>
          {visible.length < tabs.length && <Quiet tone="dim" row onClick={() => setShowsAll(true)}>{List.all(tabs.length)}</Quiet>}
          {showsAll && canFold(tabs) && <Quiet tone="dim" row onClick={() => setShowsAll(false)}>{List.fewer}</Quiet>}
          <HGIconButton icon="new" label={Terminal.newTab} size={16} disabled={!canOpen} onClick={() => void work.create()} />
        </div>
        <Quiet row disabled={!tab || isAsking || isDisconnected} onClick={() => void ask()}>{isAsking ? Terminal.preparingExcerpt : Terminal.askAbout}</Quiet>
        <HGIconButton icon="close" label={Terminal.close} onClick={close} />
      </header>
      {isDisconnected ? (
        <div className="side-terminal-note is-bad" role="status">{Terminal.disconnected}</div>
      ) : (
        <>
          {problem && (
            <div className="side-terminal-note is-bad" role="alert">
              <span>{problem}</span>
              <HGIconButton icon="close" label={Changes.dismiss} size={16} onClick={() => work.store.set({ problem: null })} />
            </div>
          )}
          {tab && isEnded(tab) && (
            <div className="side-terminal-note">
              <span>{Terminal.previousOutput}</span>
              <Quiet tone="accent" row className="is-strong" disabled={!canOpen} onClick={() => void work.create()}>{Terminal.startShell}</Quiet>
            </div>
          )}
        </>
      )}
      {tab ? (
        <TerminalCanvas key={`${tab.id} ${isConnected}`} work={work} tab={tab} onState={onState} />
      ) : isOpening ? (
        <TerminalWaits words={Terminal.opening} />
      ) : (
        <div className="side-terminal-none">
          <p>{Terminal.empty}</p>
          <Pill small disabled={isDisconnected} onClick={() => void work.create()}>{Terminal.newTab}</Pill>
        </div>
      )}
    </section>
  );
}
