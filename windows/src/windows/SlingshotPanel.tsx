import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type CSSProperties } from "react";
import { goTo, openWindow } from "../api/native";
import { ComputerCard } from "../components/ComputerCard";
import { HGIcon, HGIconButton } from "../components/Icons";
import { Pill, Quiet, RowText } from "../components/mac";
import { MarkdownContent } from "../components/MarkdownContent";
import { WorkerChoice } from "../components/composer/WorkerChoice";
import { BlackHole } from "../graphics/BlackHole";
import type { BlackHoleState } from "../graphics/dynamics";
import { startApp, useApp } from "../state/app";
import { useColors } from "../state/colors";
import { usePreferences } from "../state/preferences";
import { slingshot, type Slingshot, type SlingshotState } from "../state/slingshot";
import { isFromPerson } from "../state/slingshotSession";
import { suggestedWorker } from "../state/start";
import { GrowingField, PanelFrame } from "./PanelFrame";

const WIDTH = Math.min(340, window.screen.availWidth - 16);
const TALLEST = Math.min(560, window.screen.availHeight - 24);
const FEW = 24;

/** The panel of `SlingshotPanel.swift`. Its lower row stands still while the conversation grows above it. */
export default function SlingshotPanel() {
  useEffect(startApp, []);
  const sling = slingshot;
  useEffect(() => sling.run(), [sling]);
  const state = useSyncExternalStore(sling.subscribe, sling.get);
  const { palette, dot } = useColors();
  // What is missing and who can work come from the helper.
  useApp((now) => now);
  const isLate = useLate(state.isOffline);

  useEffect(() => {
    const back = () => sling.cameBack();
    window.addEventListener("focus", back);
    return () => window.removeEventListener("focus", back);
  }, [sling]);

  const isWaiting = state.approval !== null || state.hasQuestion;
  const { isBusy, setup } = sling;
  const status = statusOf(sling, state);
  const hole: BlackHoleState = isWaiting ? "waiting" : isBusy ? (state.action ? "running" : "thinking") : state.hears.isListening ? "opening" : "idle";
  const problem = isLate ? "The helper is unavailable. Waiting to reconnect." : (state.problem ?? state.failure);
  const now = !state.approval && (isBusy || state.action) ? state.action || state.thinking || (status === "Thinking" ? "" : "Thinking") : "";

  return (
    <PanelFrame width={WIDTH} label="Slingshot" className="hg-sling">
      <header className="hg-sling-head" data-tauri-drag-region>
        <BlackHole size={44} framing="open" state={hole} kelvin={palette.kelvin} dot={dot} />
        <h1 data-tauri-drag-region>{status}</h1>
        {state.sessionId ? (
          <HGIconButton icon="outside" size={16} label="Open in window" color="var(--hg-muted)" onClick={() => sling.openInWindow()} />
        ) : (
          sling.isReady && !state.isSending && (
            <WorkerChoice
              worker={state.worker || suggestedWorker()}
              effort={state.effort}
              context={state.context}
              isFast={state.isFast}
              onChange={(patch) => sling.choose(patch)}
              onOpenModels={() => void goTo({ to: "this-pc" })}
            />
          )
        )}
      </header>
      <Switches sling={sling} state={state} />
      {state.approval && state.question ? (
        <div className="hg-sling-card" style={{ "--most": `${TALLEST - 90 - 44 - 12}px` } as CSSProperties}>
          <ComputerCard
            compact
            approval={state.approval}
            question={state.question}
            pending={state.approvals}
            isSending={state.isDeciding}
            disabled={!sling.isReady}
            issue={problem ?? state.hears.error?.message}
            onDecide={(decision) => state.approval && void sling.decide(state.approval, decision)}
          />
        </div>
      ) : (
        <History sling={sling} state={state} isWaiting={isWaiting} setup={setup} problem={problem} />
      )}
      {now && (
        <p className="hg-sling-now" role="status">
          <i aria-hidden="true" />
          <span>{now}</span>
        </p>
      )}
      <Controls sling={sling} state={state} isWaiting={isWaiting} />
    </PanelFrame>
  );
}

/** The helper usually answers within a second or two, which is not worth a word. */
function useLate(isOffline: boolean): boolean {
  const [isLate, setIsLate] = useState(false);
  useEffect(() => {
    if (!isOffline) return setIsLate(false);
    const timer = window.setTimeout(() => setIsLate(true), 4000);
    return () => window.clearTimeout(timer);
  }, [isOffline]);
  return isLate;
}

function statusOf(sling: Slingshot, state: SlingshotState): string {
  const { hears } = state;
  if (state.isPaused) return "Paused";
  if (hears.partial) return "Hearing you";
  if (state.approval || state.hasQuestion || sling.missing || sling.isOff || sling.setup === "choose") return "Waiting for you";
  if (sling.isBusy) return state.action ? "Working" : "Thinking";
  if (hears.isListening) return "Listening";
  return hears.isOn ? "Preparing speech recognition" : "Microphone off";
}

/** How much it asks, and whether it reads aloud. */
function Switches({ sling, state }: { sling: Slingshot; state: SlingshotState }) {
  const { slingshotStrict: isStrict, slingshotReadAloud: isLoud } = usePreferences();
  return (
    <div className="hg-sling-switches">
      <button
        type="button"
        className={isStrict ? "is-on" : ""}
        aria-label="Strict permissions"
        aria-pressed={isStrict}
        disabled={state.isChangingStrict}
        title={isStrict ? "Strict permissions on. Click to switch to proactive mode." : "Proactive mode on. Click to turn on strict permissions."}
        onClick={() => sling.toggleStrict()}
      >
        <HGIcon name="lock" size={12} />
        {isStrict ? "Strict" : "Auto"}
      </button>
      <button type="button" className={isLoud ? "is-on" : "is-muted"} aria-label={isLoud ? "Mute" : "Unmute"} title={isLoud ? "Mute" : "Unmute"} onClick={() => sling.toggleSound()}>
        <span className="hg-slashed">
          <HGIcon name="speak" size={13} />
        </span>
        {isLoud ? "Sound" : "Muted"}
      </button>
    </div>
  );
}

function History({ sling, state, isWaiting, setup, problem }: { sling: Slingshot; state: SlingshotState; isWaiting: boolean; setup: Slingshot["setup"]; problem: string | null }) {
  const box = useRef<HTMLDivElement>(null);
  const [most, setMost] = useState(FEW);
  const [isLong, setIsLong] = useState(false);
  const { hears, messages } = state;
  const rows = messages.filter((one) => (one.role === "assistant" || isFromPerson(one)) && one.content);
  const { isOff, missing } = sling;

  useLayoutEffect(() => {
    const scroll = box.current;
    if (!scroll) return;
    const follow = () => {
      setIsLong(scroll.scrollHeight > scroll.clientHeight + 1);
      scroll.scrollTop = scroll.scrollHeight;
    };
    const watch = new ResizeObserver(follow);
    if (scroll.firstElementChild) watch.observe(scroll.firstElementChild);
    return () => watch.disconnect();
  }, []);

  const isEmpty = !rows.length && !state.drafts.length && sling.isReady && !isWaiting && !sling.isBusy && !problem && !hears.error;
  return (
    <div ref={box} className={`hg-sling-history${isLong ? " is-long" : ""}`} style={{ maxHeight: Math.max(64, TALLEST - 184) }}>
      <div className="hg-sling-lines">
        {rows.length > most && (
          <Quiet tone="accent" onClick={() => setMost(most + FEW)}>
            Earlier messages
          </Quiet>
        )}
        {rows.slice(-most).map((message) =>
          isFromPerson(message) ? (
            <Said key={message.id} words={message.content} />
          ) : (
            <div key={message.id} aria-label="Slingshot">
              <MarkdownContent content={message.content} />
            </div>
          )
        )}
        {state.pending && <Said words={state.pending} />}
        {hears.partial ? (
          <Said words={hears.partial} />
        ) : setup === "choose" ? (
          <>
            <p>Sign in to an agent or download a model first.</p>
            <div className="hg-sling-row">
              <Quiet row tone="accent" onClick={() => void openWindow("settings", { path: "agents" })}>
                Agents
              </Quiet>
              <Quiet row tone="accent" onClick={() => void goTo({ to: "this-pc", page: "get-model" })}>
                Get a model
              </Quiet>
            </div>
          </>
        ) : setup === "checking" ? (
          <p>Looking for agents and models on this computer</p>
        ) : setup ? (
          <RowText title={setup.loading.display_name || setup.loading.id} note="Loading" />
        ) : (
          isEmpty && <p>Try “Open my calendar.”</p>
        )}
        {missing && !isOff && (
          <>
            <RowText title={missing.title} note={missing.text} />
            <Pill filled onClick={() => void sling.allow(missing)}>Allow</Pill>
          </>
        )}
        {isOff && (
          <>
            <RowText title="Work in other apps" note={state.about?.is_there === false ? state.about.text : "Agents can’t see or use your apps."} />
            {state.about?.is_there !== false && <Pill filled onClick={() => void openWindow("settings", { path: "computer" })}>Settings</Pill>}
          </>
        )}
        {isWaiting && (
          <Pill filled icon="outside" onClick={() => sling.openInWindow()}>
            Open in window
          </Pill>
        )}
        {hears.error && (
          <div>
            <p className="is-bad">{hears.error.message}</p>
            {hears.error.recovery === "openSettings" && (
              <Quiet tone="accent" onClick={() => void sling.recoverMic()}>
                Open Settings
              </Quiet>
            )}
          </div>
        )}
        {state.drafts.map((words) => (
          <div key={words} className="hg-sling-draft">
            <p>{words}</p>
            <div className="hg-sling-row">
              <Quiet row tone="accent" onClick={() => sling.openDraft(words)}>
                Open as draft
              </Quiet>
              <HGIconButton icon="close" size={16} label="Dismiss" color="var(--hg-muted)" onClick={() => sling.dismissDraft(words)} />
            </div>
          </div>
        ))}
        {problem && !(setup && problem.startsWith("Sign in to an agent")) ? <p className="is-bad">{problem}</p> : state.notice && <p>{state.notice}</p>}
      </div>
    </div>
  );
}

function Said({ words }: { words: string }) {
  return (
    <p className="hg-sling-said" aria-label={`You: ${words}`}>
      {words}
    </p>
  );
}

function Controls({ sling, state, isWaiting }: { sling: Slingshot; state: SlingshotState; isWaiting: boolean }) {
  const { isOn } = state.hears;
  const label = isWaiting ? "Draft only" : "Type a message";

  return (
    <footer className="hg-sling-controls">
      {!sling.isOff && !sling.missing && (
        <>
          <div className="hg-sling-box">
            <GrowingField text={state.text} label={label} most={68} disabled={!sling.isReady} onChange={(text) => sling.write(text)} onSend={() => sling.submit()} />
            {sling.canSend && <HGIconButton icon="send" size={17} label="Start" color="var(--hg-accent-text)" onClick={() => sling.submit()} />}
          </div>
          <button
            type="button"
            className={`hg-sling-mic${isOn ? " is-on" : ""}`}
            aria-label={isOn ? "Turn microphone off" : "Turn microphone on"}
            title={isOn ? "Turn microphone off" : "Turn microphone on"}
            disabled={!sling.isReady}
            onClick={() => sling.toggleMic()}
          >
            <span className="hg-slashed">
              <HGIcon name="dictate" size={22} />
            </span>
          </button>
        </>
      )}
      <button type="button" className="hg-sling-stop" aria-label="Stop Slingshot" onClick={() => sling.stop()}>
        <HGIcon name="stop" size={16} inset />
        Stop
      </button>
    </footer>
  );
}
