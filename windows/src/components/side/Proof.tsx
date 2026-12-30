import { useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { shortTime } from "../../model/words";
import type { ProofSummary, Work } from "../../types/hypergravity";
import { MacLabel, Rule } from "../mac";
import { MainButton, PlainButton, WorkButtons, WorkHead, WorkPage, WorkProblem } from "./Page";
import { names } from "./parts";
import { Preview, Proof as Words } from "./words";

const MOST_BYTES = 20 * 1024 * 1024;
const PLACE = /^\/api\/sessions\/([^/\\?#\s]+)\/proof\/([^/\\?#\s]+)$/;

type Loaded = { url?: string; failed?: boolean };

/** Where a picture or a recording is, if it belongs to a session. Nothing else is asked for. */
function placeOf(path: string): [string, string] | null {
  const found = path.match(PLACE);
  if (!found) return null;
  try {
    const parts = [decodeURIComponent(found[1]), decodeURIComponent(found[2])] as [string, string];
    return parts.every((part) => part && part !== "." && part !== ".." && !/[/\\\p{Cc}]/u.test(part)) ? parts : null;
  } catch {
    return null;
  }
}

function useMedia(path: string | null | undefined, kind: "image" | "video"): Loaded {
  const [loaded, setLoaded] = useState<Loaded>({});
  useEffect(() => {
    let isOver = false;
    let made: string | undefined;
    setLoaded({});
    if (!path) return;
    if (kind === "image" && /^data:image\/[^;,]+;base64,/i.test(path)) return setLoaded(path.length < MOST_BYTES * 1.4 ? { url: path } : { failed: true });
    const place = placeOf(path);
    if (!place) return setLoaded({ failed: true });
    api
      .getProofArtifact(...place)
      .then(({ data_base64, mime_type }) => {
        const bytes = Uint8Array.from(atob(data_base64), (letter) => letter.charCodeAt(0));
        const isMovie = new TextDecoder().decode(bytes.slice(4, 8)) === "ftyp";
        if (!bytes.length || bytes.length > MOST_BYTES || (kind === "video" && !isMovie)) throw new Error();
        if (isOver) return;
        made = URL.createObjectURL(new Blob([bytes], { type: kind === "video" ? "video/mp4" : mime_type }));
        setLoaded({ url: made });
      })
      .catch(() => !isOver && setLoaded({ failed: true }));
    return () => {
      isOver = true;
      if (made) URL.revokeObjectURL(made);
    };
  }, [path, kind]);
  return loaded;
}

export interface ProofFacts {
  proof?: ProofSummary | null;
  status?: Work["proof"];
  checks?: Work["checks"];
}

function stateOf({ proof, status, checks }: ProofFacts) {
  const has = { before: proof?.before_url || null, after: proof?.after_url || null, recording: proof?.recording_url || null };
  const isEmpty = proof ? !(has.before || has.after || has.recording) : !(status?.has_proof ?? checks?.has_proof);
  return {
    ...has,
    isEmpty,
    isLoading: !proof && !isEmpty,
    isStale: Boolean(proof?.is_stale || status?.proof_stale || checks?.proof_stale),
    hadSignIn: Boolean(proof?.had_sign_in || status?.had_sign_in),
    at: proof?.captured_at ? shortTime(proof.captured_at) : "",
  };
}

export const hasProof = (facts: ProofFacts) => !stateOf(facts).isEmpty;

/** How the page looked before and after. */
export function Proof({ problem, ...facts }: ProofFacts & { problem?: string | null }) {
  const state = stateOf(facts);
  if (state.isEmpty) return null;
  return (
    <section className="side-proof side-gap">
      <Rule />
      <MacLabel trailing={state.at || undefined}>{Words.title}</MacLabel>
      {problem && <WorkProblem text={problem} />}
      <Pictures state={state} />
    </section>
  );
}

/** The same as a page of its own, where it can be taken as well. */
export function ProofPage({ isUnsupported = false, isBusy = false, problem, isQuiet = false, onSaveBefore, onCapture, ...facts }: ProofFacts & {
  isUnsupported?: boolean;
  isBusy?: boolean;
  problem?: string | null;
  isQuiet?: boolean;
  onSaveBefore?: () => void;
  onCapture?: () => void;
}) {
  const state = stateOf(facts);
  const foot = (
    <>
      {problem && <WorkProblem text={problem} />}
      {!isUnsupported && onCapture && (
        <WorkButtons>
          <MainButton title={state.isStale ? Words.captureAgain : Words.capture} isFilled={!isQuiet} disabled={isBusy} onClick={onCapture} />
          {onSaveBefore && <PlainButton title={Words.saveBefore} disabled={isBusy} onClick={onSaveBefore} />}
        </WorkButtons>
      )}
    </>
  );
  return (
    <WorkPage foot={problem || (!isUnsupported && onCapture) ? foot : null}>
      <WorkHead title={Words.title} note={isUnsupported ? Preview.updateMac : state.isEmpty ? Words.emptyNote : state.at} />
      {!isUnsupported && <div className="side-proof side-gap">{state.isEmpty ? <p className="side-row-note">{Words.empty}</p> : <Pictures state={state} />}</div>}
    </WorkPage>
  );
}

function Pictures({ state }: { state: ReturnType<typeof stateOf> }) {
  const before = useMedia(state.before, "image");
  const after = useMedia(state.after, "image");
  const single = after.url ? { label: Words.after, url: after.url } : before.url ? { label: Words.before, url: before.url } : null;
  const failed = before.failed || after.failed;
  const isLoading = state.isLoading || (state.before && !before.url && !before.failed) || (state.after && !after.url && !after.failed);
  return (
    <>
      {state.isStale && <p className="side-note">{Words.stale}</p>}
      {state.hadSignIn && <p className="side-note">{Words.signInWarn}</p>}
      {isLoading ? (
        <p className="side-note">{Words.loading}</p>
      ) : before.url && after.url ? (
        <Comparison before={before.url} after={after.url} isStale={state.isStale} />
      ) : (
        single && (
          <div className={names("side-proof-picture", state.isStale && "is-stale")}>
            <img src={single.url} alt={single.label} />
            <span aria-hidden="true">{single.label}</span>
          </div>
        )
      )}
      {failed && !isLoading && <p className="side-note is-bad">{Words.loadFailed}</p>}
      {state.recording && <Recording path={state.recording} isStale={state.isStale} />}
    </>
  );
}

function Comparison({ before, after, isStale }: { before: string; after: string; isStale: boolean }) {
  const [place, setPlace] = useState(0.5);
  const [isHeld, setHeld] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const move = (x: number) => {
    const frame = box.current!.getBoundingClientRect();
    setPlace(Math.min(Math.max((x - frame.left) / frame.width, 0), 1));
  };
  const step = (by: number) => setPlace((now) => Math.min(Math.max(Math.round((now + by) * 100) / 100, 0), 1));
  const percent = Math.round(place * 100);
  const end = (title: string, at: number, isOn: boolean): ReactNode => (
    <button type="button" className={isOn ? "is-on" : undefined} aria-pressed={isOn} onClick={() => setPlace(at)}>
      {title}
    </button>
  );
  return (
    <div>
      <div
        ref={box}
        className={names("side-proof-picture", isHeld && "is-held", isStale && "is-stale")}
        role="slider"
        tabIndex={0}
        aria-label={Words.sliderLabel}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        aria-valuetext={Words.sliderValue(percent, 100 - percent)}
        onKeyDown={(event) => {
          const by = { ArrowLeft: -0.05, ArrowRight: 0.05 }[event.key];
          if (!by) return;
          event.preventDefault();
          step(by);
        }}
        onPointerDown={(event) => {
          event.currentTarget.setPointerCapture(event.pointerId);
          setHeld(true);
          move(event.clientX);
        }}
        onPointerMove={(event) => isHeld && move(event.clientX)}
        onPointerUp={() => setHeld(false)}
        onPointerCancel={() => setHeld(false)}
      >
        <img src={after} alt="" />
        <img src={before} alt="" style={{ clipPath: `inset(0 ${100 - place * 100}% 0 0)` }} />
        <i style={{ left: `min(${place * 100}%, calc(100% - 1px))` }} />
        <span aria-hidden="true">{Words.before}</span>
        <span aria-hidden="true">{Words.after}</span>
      </div>
      <div className="side-proof-ends">
        {end(Words.before, 1, place >= 0.99)}
        {end(Words.after, 0, place <= 0.01)}
      </div>
    </div>
  );
}

function Recording({ path, isStale }: { path: string; isStale: boolean }) {
  const movie = useMedia(path, "video");
  const [broke, setBroke] = useState(false);
  return (
    <div>
      <h3 className="side-heading">{Words.recording}</h3>
      {movie.failed || broke ? (
        <p className="side-note is-bad">{Words.loadFailed}</p>
      ) : movie.url ? (
        <video src={movie.url} controls className={isStale ? "is-stale" : undefined} onError={() => setBroke(true)} />
      ) : (
        <p className="side-note">{Words.loading}</p>
      )}
    </div>
  );
}
