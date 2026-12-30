import { useEffect, useRef, useState } from "react";
import { openSystemSettings } from "../../api/native";
import { withWords, type Dictionary } from "../../model/dictation";
import { useDictation } from "../../state/dictation";
import type { VoiceClip } from "../../state/drafts";
import { onCommand, useKeys } from "../../state/keymap";
import { HGIconButton, StatusMark } from "../Icons";
import { Chevron, Menu, ProblemLine, Quiet, type MenuEntry } from "../mac";
import { editDraft } from "./draft";
import { bytes } from "./GivenRow";
import { ClipRecorder, NOT_HEARD, clipLength } from "./recorder";
import "../../styles/voice.css";

export type Voice = ReturnType<typeof useVoice>;

interface VoiceOptions {
  clip: VoiceClip | null;
  onClip: (clip: VoiceClip | null) => void;
  /** The model that gets the message can hear. */
  hears: boolean;
  /** The names of the project, which are said like other words but written in their own way. */
  names: () => Promise<Dictionary>;
}

const add = (draft: string, words: string) => editDraft(draft, ({ prompt }) => ({ prompt: withWords(prompt, words) }));

/** Writes what is said behind what stands in the box already, or records it for a model that can hear. */
export function useVoice(text: string, onText: (text: string) => void, { clip, onClip, hears, names }: VoiceOptions) {
  const latest = useRef({ text, onClip });
  latest.current = { text, onClip };
  /** The last words that were cleaned, as long as the box still holds what came of them. */
  const [cleaned, setCleaned] = useState<{ before: string; after: string; raw: string } | null>(null);
  const [hasNames, setHasNames] = useState(false);
  const dictation = useDictation({
    names: async () => {
      const found = await names();
      setHasNames(Boolean(found.files?.length || found.terms?.length || found.branch));
      return found;
    },
    onWords: (words, raw) => {
      const before = latest.current.text;
      const after = add(before, words);
      setCleaned(raw.trim() === words ? null : { before, after, raw: raw.trim() });
      onText(after);
    },
  });

  const [recorder] = useState(() => new ClipRecorder());
  const [, draw] = useState(0);
  useEffect(() => {
    recorder.onChange = () => draw((count) => count + 1);
    recorder.onClip = (next) => latest.current.onClip(next);
    return () => {
      recorder.onChange = () => {};
      recorder.cancel();
    };
  }, [recorder]);

  // Whoever chooses a model that can't hear dictates again.
  const [wantsClip, setWantsClip] = useState(false);
  const records = hears && (wantsClip || !dictation.isThere);
  useEffect(() => {
    if (hears) return;
    setWantsClip(false);
    recorder.cancel();
  }, [hears, recorder]);

  const { is } = recorder;
  const isRecording = is === "recording" || is === "finishing";
  const isBusy = dictation.isListening || dictation.isPreparing || is !== "idle";
  const active = records ? recorder : dictation;
  return {
    ...dictation,
    isThere: dictation.isThere || hears,
    canDictate: dictation.isThere,
    isPreparing: dictation.isPreparing || is === "preparing",
    error: recorder.error ?? dictation.error,
    hears,
    hasNames,
    records,
    isRecording,
    isBusy,
    since: recorder.since,
    clip,
    setRecords: (next: boolean) => {
      if (isBusy) {
        recorder.cancel();
        dictation.cancel();
      }
      recorder.dismiss();
      dictation.dismiss();
      setWantsClip(next);
    },
    toggle: () => {
      if (!records) return dictation.toggle();
      if (is === "idle") return clip ? undefined : recorder.start();
      recorder.stop();
    },
    stop: () => active.stop(),
    cancel: () => active.cancel(),
    dismiss: () => {
      recorder.dismiss();
      dictation.dismiss();
    },
    removeClip: () => {
      recorder.dismiss();
      onClip(null);
    },
    undo: cleaned && cleaned.after === text ? () => {
      setCleaned(null);
      onText(add(cleaned.before, cleaned.raw));
    } : null,
  };
}

/** A tap starts and stops, holding it dictates until it is let go. The arrow beside it says what it does. */
export function VoiceButton({ voice, hasModes = true, disabled = false }: { voice: Voice; hasModes?: boolean; disabled?: boolean }) {
  const keys = useKeys("dictate");
  const toggle = useRef(voice.toggle);
  toggle.current = disabled ? () => {} : voice.toggle;
  useEffect(() => onCommand("dictate", () => toggle.current()), []);
  if (!voice.isThere) return null;
  const { records, isBusy } = voice;
  const name = isBusy ? "Stop" : records ? "Record audio" : "Dictate";
  return (
    <span className="voice-control">
      <HGIconButton
        icon={records || voice.isListening ? "wave" : "dictate"}
        label={name}
        title={isBusy ? "Stop" : records ? "Record audio\nAudio clip, leaves this device when sent" : `Dictate (${keys})\nHold to speak, or tap to start and stop`}
        active={isBusy}
        disabled={disabled || (records && voice.clip !== null)}
        boxSize={26}
        onPointerDown={(event) => {
          if (event.button !== 0 || records) return;
          event.currentTarget.setPointerCapture(event.pointerId);
          voice.hold();
        }}
        onPointerUp={records ? undefined : voice.release}
        onPointerCancel={records ? undefined : voice.cancel}
        onClick={(event) => (records || event.detail === 0) && voice.toggle()}
      />
      {hasModes && !disabled && <ModeButton voice={voice} />}
    </span>
  );
}

function ModeButton({ voice }: { voice: Voice }) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const { records, hears, canDictate, isBusy } = voice;
  const entries: MenuEntry[] = [
    { title: "Dictate on this device", isOn: !records, disabled: !canDictate, onChoose: () => voice.setRecords(false) },
    { title: "Record audio", isOn: records, disabled: !hears, onChoose: () => voice.setRecords(true) },
    ...(hears ? [] : [{ title: NOT_HEARD, disabled: true, onChoose: () => {} }]),
  ];
  return (
    <>
      <button
        ref={button}
        type="button"
        className="voice-mode"
        aria-label="Microphone mode"
        aria-haspopup="menu"
        aria-expanded={at !== null}
        title={hears ? "Record audio" : NOT_HEARD}
        disabled={isBusy}
        onClick={() => {
          const place = button.current!.getBoundingClientRect();
          setAt({ x: place.left, y: place.bottom + 4 });
        }}
      >
        <Chevron to="down" width={7} />
      </button>
      <Menu at={at} entries={entries} onClose={() => setAt(null)} />
    </>
  );
}

/** Below the words: what it does or has understood so far, what went wrong, and how to get back the words as they were said. */
export function VoiceLine({ voice }: { voice: Voice }) {
  if (voice.error) {
    return (
      <div className="voice-problem">
        <ProblemLine text={voice.error.message} onClose={voice.dismiss} />
        {voice.error.recovery === "openSettings" && <Quiet tone="accent" onClick={() => void openSystemSettings("microphone")}>Open Settings</Quiet>}
      </div>
    );
  }
  if (voice.isPreparing) {
    return (
      <div className="voice-line">
        <StatusMark kind="working" size={12} />
        <span role="status">{voice.records ? "Record audio" : "Preparing speech recognition"}</span>
        <HGIconButton icon="close" size={16} label="Cancel" onClick={voice.cancel} />
      </div>
    );
  }
  if (voice.isRecording || voice.isListening) {
    return (
      <>
        <div className="voice-line">
          <StatusMark kind="working" size={12} />
          <span role="status">{voice.isRecording ? "Recording audio," : voice.isHeld ? "Release to finish" : voice.hasNames ? "Listening, project dictionary active" : "Listening"}</span>
          {voice.isRecording && <Elapsed since={voice.since} />}
          <HGIconButton icon="stop" size={16} label="Stop" onClick={voice.stop} />
          {voice.isRecording && <HGIconButton icon="close" size={16} label="Cancel" onClick={voice.cancel} />}
        </div>
        {voice.partial && <p className="voice-heard"><bdi>{voice.partial}</bdi></p>}
      </>
    );
  }
  if (!voice.undo) return null;
  return <div className="voice-line is-end"><Quiet tone="accent" icon="undo" onClick={voice.undo}>Undo cleanup</Quiet></div>;
}

function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 250);
    return () => window.clearInterval(timer);
  }, []);
  return <time>{clipLength((now - since) / 1000)}</time>;
}

/** The recording that goes along with the message. */
export function ClipRow({ voice }: { voice: Voice }) {
  const { clip, hears } = voice;
  if (!clip) return null;
  return (
    <div className={`voice-clip${hears ? "" : " is-unheard"}`}>
      <span>Audio clip, leaves this device when sent, {clipLength(clip.duration_seconds)}, {bytes(clip.size_bytes)}</span>
      <HGIconButton icon="close" size={16} label="Remove audio clip" title={"Remove audio clip\nDeletes the attached audio clip"} onClick={voice.removeClip} />
      {!hears && <p role="status">{NOT_HEARD}</p>}
    </div>
  );
}
