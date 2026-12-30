import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { wordsOf } from "../../state/app";
import { diffOf, type ChangedFile } from "./diff";
import { ReadAloud, Screen } from "./words";

const NUMBERS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"];
const spoken = (value: number) => NUMBERS[value] ?? String(value);
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

function nameOf(path: string): string {
  const last = path.split(/[\\/]/).pop() ?? "";
  if (last.toLowerCase().startsWith(".env")) return Screen.labelEnvironmentFile;
  return last.replace(/(?!^)\.[^.]*$/, "").replace(/[_-]+/g, " ").trim();
}

/** What is said of the changes, as `SpeechScript.changes` puts it. */
export function summaryOf(files: ChangedFile[]): string {
  if (files.length === 0) return Screen.labelNoChanges2;
  const all = files.map((file) => ({ name: nameOf(file.path), added: diffOf(file.diff).added, removed: diffOf(file.diff).removed }));
  const lines = (count: number) => ReadAloud.lines(count, spoken(count));
  if (all.length === 1) {
    const [{ name, added, removed }] = all;
    const subject = name ? ReadAloud.oneFileChangedOther(name) : ReadAloud.oneFileChanged;
    if (added > 0 && removed > 0) return Screen.labelAddedAndRemoved(subject, lines(added), spoken(removed));
    if (added > 0) return Screen.labelAdded(subject, lines(added));
    return removed > 0 ? Screen.labelRemoved(subject, lines(removed)) : `${subject}.`;
  }
  const count = capital(spoken(all.length));
  const biggest = all.reduce((best, one) => (one.added + one.removed > best.added + best.removed ? one : best));
  return biggest.name && biggest.added + biggest.removed > 0 ? Screen.labelFilesChangedTheBiggestIs(count, biggest.name) : Screen.labelFilesChanged(count);
}

/** Reads something aloud, until it is asked again. */
export function useReading(): { isReading: boolean; problem: string | null; dismiss: () => void; toggle: (text: string) => void } {
  const [isReading, setReading] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const audio = useRef<HTMLAudioElement | null>(null);
  const turn = useRef(0);
  const stop = useCallback(() => {
    turn.current += 1;
    audio.current?.pause();
    audio.current = null;
    setReading(false);
  }, []);
  useEffect(() => stop, [stop]);
  const toggle = async (text: string) => {
    if (isReading) return stop();
    const mine = (turn.current += 1);
    setReading(true);
    setProblem(null);
    try {
      const sound = await api.speakText(text);
      if (mine !== turn.current) return;
      const bytes = Uint8Array.from(atob(sound.data_base64), (one) => one.charCodeAt(0));
      const place = URL.createObjectURL(new Blob([bytes], { type: sound.mime_type || "audio/wav" }));
      const player = new Audio(place);
      player.onended = stop;
      player.onemptied = () => URL.revokeObjectURL(place);
      audio.current = player;
      await player.play();
    } catch (error) {
      if (mine !== turn.current) return;
      stop();
      setProblem(wordsOf(error));
    }
  };
  return { isReading, problem, dismiss: () => setProblem(null), toggle: (text) => void toggle(text) };
}
