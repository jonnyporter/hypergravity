import { useEffect, useRef, useState } from "react";
import { hasPreviewBrowser } from "../../api/native";
import { useApp } from "../../state/app";
import { HGIconButton, HGMark } from "../Icons";
import { Chevron, MenuButton, Pill, ProblemLine, Quiet, Rule } from "../mac";
import type { PanelProps } from "./context";
import { RunningClock } from "./Page";
import { useReloads } from "./previewChanges";
import { isError, isFailure, recent } from "./previewEntries";
import { PreviewFrame } from "./PreviewFrame";
import { PreviewInspector } from "./PreviewInspector";
import { PreviewSignIn } from "./PreviewSignIn";
import { PreviewSurface } from "./PreviewSurface";
import { previewOf, runningPort, type PreviewSize, type PreviewWork } from "./previewWork";
import { ProofPage } from "./Proof";
import { Places, Preview as Words } from "./words";
import "../../styles/preview.css";

const SIZES: Array<{ id: PreviewSize; title: string }> = [
  { id: "window", title: Words.window },
  { id: "tablet", title: Words.tablet },
  { id: "phone", title: Words.phone },
];
const ZOOMS = [75, 100, 125, 150];

/** The running app of the project, beside the conversation that changes it. */
export function Preview(props: PanelProps) {
  return hasPreviewBrowser() ? <PreviewPage {...props} /> : <PreviewFrame {...props} />;
}

function PreviewPage({ session, live, work: facts, isQuiet }: PanelProps) {
  const work = previewOf(session);
  const state = work.use((now) => now);
  const { url, problem, showsProof } = state;
  const isGone = useApp((all) => all.hasLoaded && !all.isConnected);
  const address = useRef<HTMLInputElement>(null);

  useEffect(() => work.open(), [work]);
  useReloads(work.reloads, session.id, live.messages, state.isOpen && state.reloadsItself);

  const errors = recent(state.console).filter(isError).length;
  const failures = recent(state.network).filter(isFailure).length;
  const port = runningPort(state);
  const source = facts?.outside_read?.[0];
  const openProof = () => {
    work.set({ showsProof: true });
    void work.lookAtProof();
  };

  return (
    <div
      className="preview"
      onKeyDown={(event) => {
        if (event.key.toLowerCase() !== "f" || !event.ctrlKey || event.altKey || event.shiftKey || event.metaKey) return;
        event.preventDefault();
        work.set({ isFinding: true });
      }}
    >
      {/* It stays below the proof, so that a picture shows the page as it is. */}
      <div className="preview-page" inert={showsProof}>
        <AddressBar work={work} field={address} />
        <Rule />
        {(url || state.recordingSince) && (
          <>
            <Tools work={work} onProof={openProof} />
            <Rule />
          </>
        )}
        {state.isFinding && <FindBar work={work} />}
        {state.isUnsupported && <p className="preview-note">{Words.updateMac}</p>}
        {isGone && <p className="preview-note">{Words.helperGone}</p>}
        {problem && <div className="preview-note"><ProblemLine text={problem} onClose={() => work.set({ problem: null })} /></div>}
        {state.pinProblem && <div className="preview-note"><ProblemLine isNote text={state.pinProblem} onClose={() => work.set({ pinProblem: null })} /></div>}
        {state.recordingNote && <div className="preview-note"><ProblemLine isNote text={state.recordingNote} onClose={() => work.set({ recordingNote: null })} /></div>}
        <PreviewSurface work={work} isGone={isGone} />
        {!url && (
          <div className="preview-empty">
            {state.isLooking ? (
              <p><HGMark kind="working" size={16} />{Words.looking}</p>
            ) : (
              <>
                <p>{Words.empty}</p>
                <div>
                  <Pill small onClick={() => address.current?.focus()}>{Words.enterAddress}</Pill>
                  {!state.isProofUnsupported && <Quiet onClick={openProof}>{Words.proof}</Quiet>}
                </div>
              </>
            )}
          </div>
        )}
        <PreviewInspector work={work} />
        {(url || port || errors > 0 || failures > 0) && (
          <>
            <Rule />
            <div className="preview-status">
              <p>
                {port && <span className="is-running">{Words.runningOn(port)}</span>}
                {state.reloadNote && <span className="is-note" role="status">{state.reloadNote}</span>}
                <span className="preview-room" />
                {source && <span title={source}>{Words.afterReading(source)}</span>}
              </p>
              <button
                type="button"
                className={errors || failures ? "is-bad" : undefined}
                aria-expanded={state.inspector !== null}
                onClick={() => work.set({ inspector: state.inspector ? null : "console" })}
              >
                {Words.counts(errors, failures)}
              </button>
            </div>
          </>
        )}
      </div>
      {showsProof && (
        <div className="preview-proof">
          <div className="preview-bar is-back">
            <Quiet icon="back" row onClick={() => work.set({ showsProof: false })}>{Words.title}</Quiet>
          </div>
          <Rule />
          <ProofPage
            proof={state.proof}
            status={facts?.proof}
            checks={facts?.checks}
            isUnsupported={state.isProofUnsupported}
            isBusy={state.isCapturing || state.recordingSince !== null}
            problem={state.proofProblem}
            isQuiet={isQuiet}
            onSaveBefore={() => void work.capture("before")}
            onCapture={() => void work.capture("after")}
          />
        </div>
      )}
      <PreviewSignIn work={work} />
    </div>
  );
}

function AddressBar({ work, field }: { work: PreviewWork; field: React.RefObject<HTMLInputElement | null> }) {
  const { url, address, canGoBack, canGoForward, isLoading, reloadsItself, recordingSince } = work.use((state) => state);
  return (
    <form
      className="preview-address"
      onSubmit={(event) => {
        event.preventDefault();
        void work.go(address);
      }}
    >
      <HGIconButton icon="back" label={Words.back} disabled={!canGoBack} onClick={() => work.tell("back")} />
      <HGIconButton icon="forward" label={Words.forward} disabled={!canGoForward} onClick={() => work.tell("forward")} />
      {isLoading && url
        ? <HGIconButton icon="close" label={Words.stop} onClick={() => work.tell("stop")} />
        : <HGIconButton icon="refresh" label={Words.reload} onClick={() => void work.reload()} />}
      <input
        ref={field}
        value={address}
        placeholder={Words.enterAddress}
        aria-label={Words.enterAddress}
        title={address || undefined}
        spellCheck={false}
        autoComplete="off"
        onChange={(event) => work.set({ address: event.target.value })}
      />
      <MenuButton
        label={Places.moreActions}
        entries={[
          { title: Words.find, icon: "search", onChoose: () => work.set({ isFinding: true }) },
          { title: Words.autoReload, icon: "refresh", isOn: reloadsItself, onChoose: () => work.set({ reloadsItself: !reloadsItself }) },
          "line",
          recordingSince
            ? { title: Words.stopRecording, icon: "stop", onChoose: () => void work.stopRecording() }
            : { title: Words.record, icon: "capture", onChoose: () => void work.record() },
          { title: Words.signIn, icon: "key", onChoose: () => work.set({ asksSignIn: true, signInProblem: null }) },
          ...(url ? [{ title: Words.openInBrowser, icon: "outside" as const, onChoose: () => work.tell("browse") }] : []),
        ]}
      />
    </form>
  );
}

function Tools({ work, onProof }: { work: PreviewWork; onProof: () => void }) {
  const { size, zoom, isPointing, recordingSince, isProofUnsupported } = work.use((state) => state);
  const point = () => {
    work.set({ isPointing: !isPointing });
    work.tell("point", { on: !isPointing });
  };
  return (
    <div className="preview-bar is-tools">
      <div role="group" aria-label={Words.sizeLabel}>
        {SIZES.map(({ id, title }) => (
          <Quiet key={id} className="preview-word" tone={size === id ? "ink" : "muted"} aria-pressed={size === id} onClick={() => work.set({ size: id })}>{title}</Quiet>
        ))}
      </div>
      <MenuButton label={Words.zoomLabel} entries={ZOOMS.map((stop) => ({ title: `${stop}%`, isOn: stop === zoom, onChoose: () => work.set({ zoom: stop }) }))}>
        <span className="preview-zoom">{zoom}%</span>
        <Chevron to="down" width={6} />
      </MenuButton>
      <Quiet className="preview-word" icon="point" tone={isPointing ? "accent" : "muted"} aria-pressed={isPointing} title={Words.pinHint} onClick={point}>{Words.point}</Quiet>
      {recordingSince && (
        <>
          <Quiet className="preview-word" icon="stop" tone="bad" onClick={() => void work.stopRecording()}>{Words.stopRecording}</Quiet>
          <span className="preview-recording" role="status">{Words.recording} <RunningClock since={recordingSince} /></span>
        </>
      )}
      {!isProofUnsupported && <Quiet className="preview-word" onClick={onProof}>{Words.proof}</Quiet>}
    </div>
  );
}

function FindBar({ work }: { work: PreviewWork }) {
  const { words, isMissing } = work.use((state) => state);
  const [field, setField] = useState<HTMLInputElement | null>(null);
  useEffect(() => field?.select(), [field]);
  return (
    <>
      <div className="preview-bar is-find" role="search">
        <input
          ref={setField}
          autoFocus
          value={words}
          placeholder={Words.findPlaceholder}
          aria-label={Words.findPlaceholder}
          spellCheck={false}
          autoComplete="off"
          onChange={(event) => {
            work.set({ words: event.target.value });
            void work.find(false, true);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") void work.find(event.shiftKey);
            else if (event.key === "Escape") work.endFind();
            else return;
            event.preventDefault();
            event.stopPropagation();
          }}
        />
        {isMissing && <span role="status">{Words.noMatches}</span>}
        <HGIconButton icon="up" size={16} label={Words.previousMatch} onClick={() => void work.find(true)} />
        <HGIconButton icon="down" size={16} label={Words.nextMatch} onClick={() => void work.find()} />
        <HGIconButton icon="close" label={Words.closeFind} onClick={work.endFind} />
      </div>
      <Rule />
    </>
  );
}
