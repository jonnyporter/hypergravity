import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { HGIcon, HGIconButton, type IconName } from "../Icons";
import { Chevron, Quiet, Rule } from "../mac";
import { names } from "../side/parts";
import { AgentSetup } from "../settings/AgentSetup";
import type { Agent } from "../settings/wire";
import { putAgent, readAgents } from "./agents";
import {
  RECENT, atSpot, filledChooser, isAtFold, isAtModel, isSearching, lookedAt, movedSpot, movedWho, openedChooser, rowsIn, spokenChoice, spokenLeft, spokenRow, toggledFold,
  tookModel, typedQuery, whoIn, type Choice, type Choices, type ChooserState, type Left, type Page, type Row, type Spot, type Who, type Worker,
} from "./choices";
import { Dials, dialsHeight, type DialsState } from "./Dials";
import { movedEffort } from "./efforts";
import { LengthPanel } from "./LengthPanel";

/** What else can be done from here than to choose. */
export interface Extra {
  title: string;
  icon?: IconName;
  disabled?: boolean;
  onChoose: () => void;
}

const ROW = 30;

function heightOf(choices: Choices, state: ChooserState, dials: DialsState, extrasOf: (who: Who) => Extra[], below?: Extra): number {
  const shown = whoIn(state, choices);
  if (shown && choices.page(shown).isLooking) return 400;
  const { able, others, hidden } = rowsIn(state, choices);
  const left = (able.length + others.length + (hidden ? 1 : 0)) * ROW + (others.length ? 12 : 0) + (below ? ROW + 9 : 0) + 12;
  const right = Math.max(0, ...able.map((row) => {
    const page = choices.page(row.who);
    const lines = page.choices.length + (page.folded.length ? 1 : 0) + (page.empty ? 1 : 0) + extrasOf(row.who).length;
    return 32 + (lines + (state.unfolded.includes(row.who) ? page.folded.length : 0)) * ROW + 14;
  }));
  return Math.min(Math.max(left, right, 190) + 43 + dialsHeight(dials), 460);
}

/**
 * Chooses who does the work, with which model, and how hard it thinks. Everything is there at once: who on one side, the
 * models on the other, the level below. A click chooses, and it stays open.
 */
export function ModelChooser({ choices, dials, extrasOf, below, onTake, onClose, onLength }: {
  choices: Choices;
  dials: DialsState;
  extrasOf: (who: Who) => Extra[];
  below?: Extra;
  onTake: (worker: Worker) => void;
  onLength: (tokens: number) => void;
  onClose: () => void;
}) {
  const [state, setState] = useState(() => openedChooser(choices));
  const [height, setHeight] = useState(() => heightOf(choices, state, dials, extrasOf, below));
  const root = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const pointer = usePointer();

  useEffect(() => {
    const next = filledChooser(state, choices);
    setState(next);
    // It may grow when more has become known. It never shrinks below somebody's pointer.
    setHeight((now) => Math.max(now, heightOf(choices, next, dials, extrasOf, below)));
    // Only what is known makes it read everything again.
  }, [choices]);

  const take = (worker: Worker) => {
    setState((now) => tookModel(now, worker, choices));
    onTake(worker);
  };
  const press = (event: KeyboardEvent): boolean => {
    const isField = event.target === field.current;
    const inside = root.current?.contains(event.target as Node);
    if (!inside) return false;
    if (event.key === "Escape") {
      if (state.showsLength) setState({ ...state, showsLength: false });
      else if (state.query) setState(typedQuery(state, "", choices));
      else onClose();
      return true;
    }
    if (!isField || event.ctrlKey || event.metaKey) return false;
    pointer.keyed();
    const step = { ArrowUp: -1, ArrowDown: 1 }[event.key] as 1 | -1 | undefined;
    if (step) {
      setState(event.altKey ? movedWho(state, step, choices) : movedSpot(state, step, choices));
      return true;
    }
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      if (state.query) return false;
      const level = movedEffort(dials.effort, dials.levels, event.key === "ArrowRight" ? 1 : -1);
      if (level) dials.onEffort(level);
      return true;
    }
    if (event.key !== "Enter") return false;
    const spot = atSpot(state, choices);
    if (!spot) return true;
    if ("fold" in spot) setState(toggledFold(state, spot.fold));
    else if (choices.isChosen(spot.model) && !isSearching(state)) onClose();
    else take(spot.model);
    return true;
  };
  const latest = useRef(press);
  latest.current = press;
  useEffect(() => {
    // Before the popover hears of it, which would close at the first Escape.
    const onKey = (event: KeyboardEvent) => {
      if (event.isComposing || !latest.current(event)) return;
      event.preventDefault();
      event.stopPropagation();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []);

  const stand = (spot: Spot) => pointer.isMeant() && setState((now) => ({ ...now, spot }));
  const look = (who: Who) => setState((now) => lookedAt(now, who, choices));
  const shown = whoIn(state, choices);
  const isFound = isSearching(state);

  return (
    <div ref={root} className="pick" style={{ height }} onPointerMove={pointer.moved}>
      <div className="pick-search">
        <HGIcon name="search" size={16} color="var(--hg-muted)" />
        <input
          ref={field}
          data-autofocus
          value={state.query}
          placeholder="Search models"
          aria-label="Search models"
          spellCheck={false}
          onChange={(event) => setState(typedQuery(state, event.target.value, choices))}
        />
        {state.query && (
          <HGIconButton icon="close" size={16} label="Clear" onClick={() => {
            setState(typedQuery(state, "", choices));
            field.current?.focus();
          }} />
        )}
      </div>
      <Rule />
      <div className="pick-body">
        {state.showsLength && dials.scale ? (
          <LengthPanel value={dials.length} scale={dials.scale} onChange={onLength} />
        ) : isFound ? (
          <Results choices={choices} state={state} onLook={look} onTake={take} onStand={stand} />
        ) : (
          <>
            <WhoColumn
              choices={choices}
              state={state}
              shown={shown}
              below={below}
              onLook={look}
              onPoint={(who) => pointer.at(who, look)}
              onMissing={() => setState({ ...state, showsMissing: true })}
            />
            {shown && (
              <PageColumn
                key={shown}
                page={choices.page(shown)}
                left={choices.row(shown)?.left ?? null}
                state={state}
                extras={extrasOf(shown)}
                onTake={take}
                onStand={stand}
                onFold={() => setState(toggledFold(state, shown))}
              />
            )}
          </>
        )}
      </div>
      <Dials
        dials={dials}
        showsLength={state.showsLength}
        onLength={() => setState({ ...state, showsLength: !state.showsLength })}
      />
    </div>
  );
}

/**
 * Where the pointer goes. On the way from an agent to its models it crosses others, who aren't meant. Neither is a line
 * that only slid below a pointer at rest after a key.
 */
function usePointer() {
  const at = useRef<Array<{ x: number; y: number; time: number }>>([]);
  const isResting = useRef(false);
  const turn = useRef(0);
  useEffect(() => () => window.clearTimeout(turn.current), []);
  return useMemo(() => {
    const isOnItsWay = () => {
      const all = at.current;
      const first = all[0];
      const last = all[all.length - 1];
      if (!first || last.x - first.x < 2) return false;
      // Whoever goes more to the right than up or down goes to the models.
      return last.x - first.x > Math.abs(last.y - first.y) * 0.4;
    };
    return {
      moved: (event: { clientX: number; clientY: number }) => {
        const time = performance.now();
        const last = at.current[at.current.length - 1];
        if (last && last.x === event.clientX && last.y === event.clientY) return;
        isResting.current = false;
        at.current = [...at.current.filter((one) => time - one.time < 120), { x: event.clientX, y: event.clientY, time }];
      },
      keyed: () => {
        isResting.current = true;
      },
      isMeant: () => !isResting.current,
      at: (who: Who | null, look: (who: Who) => void) => {
        window.clearTimeout(turn.current);
        if (!who || isResting.current) return;
        if (isOnItsWay()) turn.current = window.setTimeout(() => look(who), 140);
        else look(who);
      },
    };
  }, []);
}

function WhoColumn({ choices, state, shown, below, onLook, onPoint, onMissing }: {
  choices: Choices;
  state: ChooserState;
  shown: Who | null;
  below?: Extra;
  onLook: (who: Who) => void;
  onPoint: (who: Who | null) => void;
  onMissing: () => void;
}) {
  const { able, others, hidden } = rowsIn(state, choices);
  const line = (row: Row) => (
    <WhoLine key={row.who} row={row} isShown={row.who === shown} onLook={() => onLook(row.who)} onPoint={(isOver) => onPoint(isOver ? row.who : null)} />
  );
  return (
    <div className="pick-who">
      <ListArea>
        {able.map(line)}
        {others.length > 0 && <div style={{ height: 12 }} />}
        {others.map(line)}
        {hidden > 0 && <button type="button" className="pick-more" onClick={onMissing}>{hidden} more</button>}
      </ListArea>
      {below && (
        <>
          <Rule />
          <div className="pick-below"><ExtraLine extra={below} /></div>
        </>
      )}
    </div>
  );
}

function WhoLine({ row, isShown = false, onLook, onPoint }: { row: Row; isShown?: boolean; onLook: () => void; onPoint?: (isOver: boolean) => void }) {
  return (
    <button
      type="button"
      className={names("pick-who-line", isShown && "is-shown", row.holdsChosen && "is-chosen", Boolean(row.need) && "is-unable")}
      title={spokenLeft(row.left) ?? row.name}
      aria-label={spokenRow(row)}
      aria-pressed={isShown}
      onClick={onLook}
      onPointerEnter={() => onPoint?.(true)}
      onPointerLeave={() => onPoint?.(false)}
    >
      {row.isLooking ? <TurningArc size={14} width={2} /> : row.who === RECENT ? <HGIcon name="clock" size={18} style={{ margin: -2 }} /> : <LeftRing left={row.left} isAble={!row.need} />}
      <span>{row.name}</span>
      {row.need ? <small>{row.need}</small> : row.left?.number && <small className={row.left.isLow ? "is-low" : undefined}>{row.left.number}</small>}
    </button>
  );
}

/** How much is left of a plan. An agent that can't work has a dashed one. */
function LeftRing({ left, size = 14, width = 2, isAble = true }: { left: Left | null; size?: number; width?: number; isAble?: boolean }) {
  const r = (size - width) / 2;
  const round = 2 * Math.PI * r;
  const share = left?.share ?? null;
  return (
    <svg className="pick-ring" width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={isAble ? width : 1.2} strokeDasharray={isAble ? undefined : "2 2.6"} />
      {isAble && share !== null && share > 0 && (
        <circle
          className={left?.isLow ? "is-low" : "is-left"} cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={width} strokeLinecap="round"
          strokeDasharray={`${round * share} ${round}`} transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
      )}
    </svg>
  );
}

export function TurningArc({ size, width }: { size: number; width: number }) {
  const r = (size - width) / 2;
  return (
    <svg className="pick-arc" width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={width} />
      <circle className="is-turning" cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={width} strokeLinecap="round" strokeDasharray={`${r * 1.7} ${r * 7}`} />
    </svg>
  );
}

function PageColumn({ page, left, state, extras, onTake, onStand, onFold }: {
  page: Page;
  left: Left | null;
  state: ChooserState;
  extras: Extra[];
  onTake: (worker: Worker) => void;
  onStand: (spot: Spot) => void;
  onFold: () => void;
}) {
  const isUnfolded = state.unfolded.includes(page.who);
  const all = [...page.choices, ...(isUnfolded ? page.folded : [])];
  const row = (choice: Choice) => <ModelRow key={`${choice.worker.agent} ${choice.worker.model}`} choice={choice} state={state} onTake={onTake} onStand={onStand} />;
  return (
    <div className="pick-page">
      {page.line ? <p className={names("pick-page-line", left?.isLow && "is-low")} title={spokenLeft(left) ?? undefined}>{page.line}</p> : <div style={{ height: 6 }} />}
      {page.setup ? (
        <div className="pick-setup"><AgentSetup agent={page.setup as unknown as Agent} onChange={putAgent} lookAgain={readAgents} /></div>
      ) : (
        <ListArea spot={state.spot}>
          <Columns choices={all}>{page.choices.map(row)}</Columns>
          {page.isLooking && !page.choices.length && <p className="pick-looking"><TurningArc size={14} width={2} />Looking for models</p>}
          {page.empty && <p className="pick-empty">{page.empty}</p>}
          {page.folded.length > 0 && (
            <button
              type="button"
              className={names("pick-fold", isAtFold(state.spot, page.who) && "is-here")}
              aria-expanded={isUnfolded}
              onClick={onFold}
              onPointerEnter={() => onStand({ fold: page.who })}
            >
              {page.foldTitle}
              <Chevron to={isUnfolded ? "up" : "down"} width={8} />
            </button>
          )}
          {isUnfolded && <Columns choices={all}>{page.folded.map(row)}</Columns>}
          {extras.length > 0 && <div className="pick-extras">{extras.map((extra) => <ExtraLine key={extra.title} extra={extra} />)}</div>}
        </ListArea>
      )}
    </div>
  );
}

/** The names of a list are as wide as the longest of them, so that what stands beside them begins at one place. */
function Columns({ choices, children }: { choices: Choice[]; children: ReactNode }) {
  const longest = choices.reduce((best, one) => (one.size === null && one.name.length > best.length ? one.name : best), "");
  return <div className="pick-list" data-name={longest} style={{ "--name": `${Math.min(longest.length * 0.56, 17)}em` } as CSSProperties}>{children}</div>;
}

function ModelRow({ choice, state, onTake, onStand }: { choice: Choice; state: ChooserState; onTake: (worker: Worker) => void; onStand: (spot: Spot) => void }) {
  const isHere = isAtModel(state.spot, choice.worker);
  return (
    <button
      type="button"
      role="radio"
      aria-checked={choice.isChosen}
      aria-label={spokenChoice(choice)}
      disabled={!choice.canTake}
      data-spot={isHere || undefined}
      className={names("pick-model", choice.isChosen && "is-chosen", isHere && "is-here", choice.size !== null && "has-size")}
      title={choice.notes[0]}
      onClick={() => onTake(choice.worker)}
      onPointerMove={() => !isHere && onStand({ model: choice.worker })}
    >
      <span className="pick-model-name">{choice.name}</span>
      {choice.notes.length > 0 && <FittingNote cuts={choice.notes} isBad={choice.isUsedUp} />}
      {choice.size && <span className="pick-model-size">{choice.size}</span>}
      <span className="pick-model-check">{choice.isChosen && <HGIcon name="check" size={16} />}</span>
    </button>
  );
}

/** The first of the cuts that has room, so that it never ends in the middle of a thought. */
function FittingNote({ cuts, isBad }: { cuts: string[]; isBad: boolean }) {
  const box = useRef<HTMLSpanElement>(null);
  const [index, setIndex] = useState(0);
  const key = cuts.join("|");
  useLayoutEffect(() => {
    const element = box.current;
    if (!element) return;
    let at = 0;
    element.textContent = cuts[0];
    while (at < cuts.length - 1 && element.scrollWidth > element.clientWidth) element.textContent = cuts[(at += 1)];
    setIndex(at);
  }, [key]);
  return <span ref={box} className={names("pick-model-note", isBad && "is-low")}>{cuts[Math.min(index, cuts.length - 1)]}</span>;
}

function ExtraLine({ extra }: { extra: Extra }) {
  return <Quiet icon={extra.icon} disabled={extra.disabled} onClick={extra.onChoose}>{extra.title}</Quiet>;
}

/** The same two sides: who stands beside the first of their models that was found. */
function Results({ choices, state, onLook, onTake, onStand }: {
  choices: Choices;
  state: ChooserState;
  onLook: (who: Who) => void;
  onTake: (worker: Worker) => void;
  onStand: (spot: Spot) => void;
}) {
  const found = useMemo(() => choices.search(state.query), [choices, state.query]);
  if (!found.length) return <p className="pick-none">No matching agents or models.</p>;
  const all = found.flatMap((one) => one.choices);
  return (
    <div className="pick-found">
      <ListArea spot={state.spot}>
        {found.map(({ row, choices: models }) => (
          <div key={row.who} className="pick-found-who">
            <WhoLine row={row} onLook={() => onLook(row.who)} />
            <Columns choices={all}>
              {models.map((choice) => <ModelRow key={choice.worker.model} choice={choice} state={state} onTake={onTake} onStand={onStand} />)}
            </Columns>
          </div>
        ))}
      </ListArea>
    </div>
  );
}

/** A list that fades where more of it is hidden. */
function ListArea({ spot, children }: { spot?: Spot | null; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const [hidden, setHidden] = useState({ above: false, below: false });
  const measure = () => {
    const { scrollTop = 0, scrollHeight = 0, clientHeight = 0 } = box.current ?? {};
    const next = { above: scrollTop > 1, below: scrollTop + clientHeight < scrollHeight - 1 };
    setHidden((now) => (now.above === next.above && now.below === next.below ? now : next));
  };
  useLayoutEffect(measure);
  useLayoutEffect(() => {
    box.current?.querySelector("[data-spot]")?.scrollIntoView({ block: "nearest" });
  }, [spot]);
  return (
    <div className={names("pick-area", hidden.above && "has-above", hidden.below && "has-below")}>
      <div ref={box} className="pick-scroll" onScroll={measure}>{children}</div>
      {hidden.below && <span className="pick-area-more"><Chevron to="down" width={9} /></span>}
    </div>
  );
}
