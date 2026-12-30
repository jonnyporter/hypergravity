import { useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { useApp, wordsOf } from "../../state/app";
import { askSure } from "../../state/window";
import { HGIcon, HGIconButton } from "../Icons";
import { ChoiceMark, MacLabel, Pill, Quiet, Segments } from "../mac";
import { isRouteMissing, useEvery } from "./helper";
import { Note, Said } from "./parts";

/** `VoicesNow` of the helper. */
interface Voices {
  state: "missing" | "coming" | "ready" | "unavailable" | "none";
  why?: string | null;
  /** Empty for the voice of the system. */
  voice: string;
  speed: number;
  progress?: number;
  line?: string | null;
  download_bytes?: number;
  voices: Array<{ id: string; name: string; english: string; person: string }>;
}

const SPEEDS = [0.8, 1, 1.2, 1.5].map((value) => ({ value, title: `${value}×` }));

/** Which voice reads aloud, and how fast. A click chooses one and plays a few words of it. */
export function VoiceTab() {
  const isConnected = useApp((state) => state.isConnected);
  const [now, setNow] = useState<Voices | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [sampling, setSampling] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const sound = useRef<HTMLAudioElement | null>(null);
  const changes = useRef(0);

  const look = async () => {
    const before = changes.current;
    try {
      const answer = (await api.listVoices()) as unknown as Voices;
      if (before === changes.current) (setNow(answer), setProblem(null));
    } catch (error) {
      if (before === changes.current && !now) setProblem(isRouteMissing(error) ? "Update Hypergravity on your computer to choose a voice." : wordsOf(error));
    }
  };
  // Another device may change it at any time, and a download goes on by itself.
  useEvery(isConnected ? (now?.state === "coming" ? 1000 : 4000) : null, look);

  const stopSample = () => {
    sound.current?.pause();
    sound.current = null;
    setSampling(null);
  };
  useEffect(() => () => sound.current?.pause(), []);

  const play = async (voice: string, speed: number) => {
    stopSample();
    if (!voice) return;
    setSampling(voice);
    const mine = new Audio();
    sound.current = mine;
    try {
      const { mime_type, data_base64 } = await api.getVoiceSample(voice);
      if (sound.current !== mine) return;
      mine.src = `data:${mime_type};base64,${data_base64}`;
      mine.playbackRate = speed;
      mine.onended = () => sound.current === mine && stopSample();
      await mine.play();
    } catch {
      if (sound.current !== mine) return;
      stopSample();
      setProblem("Couldn’t play the sample. Click the voice to try again.");
    }
  };

  const send = async (call: () => Promise<unknown>) => {
    const mine = ++changes.current;
    setProblem(null);
    setIsSaving(true);
    try {
      const answer = (await call()) as Voices;
      if (mine === changes.current) setNow(answer);
    } catch (error) {
      if (mine !== changes.current) return;
      await look();
      setProblem(wordsOf(error));
    } finally {
      if (mine === changes.current) setIsSaving(false);
    }
  };
  const choose = (voice: string, speed: number) => {
    setNow((before) => before && { ...before, voice, speed });
    void play(now?.state === "unavailable" ? "" : voice, speed);
    void send(() => api.setVoiceChoice(voice, speed));
  };

  if (!isConnected) return <Said>Not connected</Said>;
  const isComing = now?.state === "missing" || now?.state === "coming";
  const row = (title: string, id: string, isOn: boolean, note?: string) => (
    <button
      key={id}
      type="button"
      role="radio"
      aria-checked={isOn}
      title={id ? "Chooses this voice and plays a sample" : undefined}
      className="set-voice"
      disabled={now!.state === "unavailable"}
      onClick={() => choose(id, now!.speed)}
    >
      <ChoiceMark isOn={isOn} size={18} />
      <span className="set-voice-name">
        {title}
        {note && <small>{note}</small>}
      </span>
      {id && sampling === id && <HGIcon name="speak" size={18} color="var(--hg-accent-text)" />}
    </button>
  );
  const group = (title: string, isWoman: boolean) => (
    <div>
      <MacLabel style={{ paddingBottom: 4 }}>{title}</MacLabel>
      {now!.voices
        .filter((one) => (one.person === "woman") === isWoman)
        .map((one) => row(one.name, one.id, one.id === now!.voice, one.english === "british" ? "British" : undefined))}
    </div>
  );

  return (
    <>
      <Note style={{ paddingBottom: 18 }}>
        {isComing ? "You can try voices now. The system voice reads until the download finishes." : "Reads answers aloud on your computer and iPhone."}
      </Note>
      {now && (
        <>
          <div role="radiogroup" aria-label="Voice">
            {now.state !== "unavailable" && (
              <div className="set-voices">
                {group("Women", true)}
                {group("Men", false)}
              </div>
            )}
            {row("System voice", "", now.voice === "" || now.state === "unavailable")}
          </div>
          <MacLabel style={{ padding: "22px 0 8px" }}>Speed</MacLabel>
          <Segments
            label="Speed"
            options={SPEEDS}
            value={SPEEDS.reduce((best, one) => (Math.abs(one.value - now.speed) < Math.abs(best.value - now.speed) ? one : best)).value}
            onChange={(speed) => choose(now.voice, speed)}
          />
        </>
      )}
      <div className="set-voices-foot">
        {(problem || (now?.why && now.state !== "unavailable")) && <Note tone="bad">{problem ?? now?.why}</Note>}
        {!problem && now?.state === "unavailable" && now.why && <Note>{now.why}</Note>}
        {!now && problem && <Quiet tone="accent" row onClick={() => void look()}>Try again</Quiet>}
        {now?.state === "missing" && (
          <>
            <Pill filled disabled={isSaving} onClick={() => void send(() => api.downloadVoices())}>Download voices</Pill>
            <Note>{Math.round((now.download_bytes ?? 0) / 1e6)} MB, once. They stay on your computer and need no internet.</Note>
          </>
        )}
        {now?.state === "coming" && (
          <div className="set-coming">
            <div>
              <Note>{now.line}</Note>
              <div role="progressbar" aria-label="Download voices" aria-valuenow={Math.round((now.progress ?? 0) * 100)} className="set-progress">
                <span style={{ width: `${(now.progress ?? 0) * 100}%` }} />
              </div>
            </div>
            <HGIconButton icon="stop" label="Stop" disabled={isSaving} onClick={() => void send(() => api.stopVoiceDownload())} />
          </div>
        )}
        {now?.state === "ready" && (
          <Quiet
            row
            disabled={isSaving}
            onClick={() =>
              askSure({
                title: "Remove these voices from your computer?",
                body: "You can download them again at any time.",
                confirmLabel: "Remove voices",
                destructive: true,
                onConfirm: () => send(() => api.deleteVoices()),
              })
            }
          >
            Remove voices
          </Quiet>
        )}
      </div>
    </>
  );
}
