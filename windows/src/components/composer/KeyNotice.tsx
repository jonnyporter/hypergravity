import { useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { wordsOf } from "../../state/app";
import type { PlaceTarget } from "../../types/hypergravity";
import { Quiet } from "../mac";
import { hiding, keysIn, type FoundKey } from "./keyFinder";
import "../../styles/composer.css";

type EnvFile = { path: string; names: Array<{ name: string }> };

export interface KeyWatch {
  found: FoundKey | null;
  /** It was about to be sent. */
  hasStopped: boolean;
  /** A message with a key in it waits for a word of the person, once. */
  maySend: (text: string) => boolean;
  /** This value may stay in the message. */
  leave: () => void;
}

/** Looks at a message for keys a moment after the last letter, and once more before it goes. */
export function useKeyWatch(text: string): KeyWatch {
  const left = useRef(new Set<string>());
  const [found, setFound] = useState<FoundKey | null>(null);
  const [hasStopped, setHasStopped] = useState(false);
  const read = (now: string) => {
    const next = keysIn(now).find((key) => !left.current.has(key.value)) ?? null;
    if (next?.value !== found?.value) setHasStopped(false);
    setFound(next);
    return next;
  };
  useEffect(() => {
    const timer = window.setTimeout(() => read(text), 120);
    return () => window.clearTimeout(timer);
  }, [text]);
  return {
    found,
    hasStopped,
    maySend: (now) => {
      const key = read(now);
      if (key) setHasStopped(true);
      else left.current.clear();
      return !key;
    },
    leave: () => {
      if (found) left.current.add(found.value);
      read(text);
    },
  };
}

/** Above a message that is not sent yet: there is a key in it, and one click puts it where it belongs. */
export function KeyNotice({ text, onText, keys, target, onSend }: { text: string; onText: (text: string) => void; keys: KeyWatch; target: PlaceTarget; onSend: () => void }) {
  const [names, setNames] = useState<Array<{ path: string; names: string[] }>>([]);
  const [isMoving, setIsMoving] = useState(false);
  const [isTaken, setIsTaken] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const latest = useRef(text);
  latest.current = text;
  const key = keys.found;
  const place = `${target.session ?? ""} ${target.project ?? ""}`;
  useEffect(() => {
    setIsTaken(false);
    setProblem(null);
    if (key) void api.getEnv(target).then(({ files }) => setNames(((files ?? []) as unknown as EnvFile[]).map((file) => ({ path: file.path, names: file.names.map((one) => one.name) })))).catch(() => setNames([]));
  }, [key?.value, place]);
  if (!key) return null;

  const all = new Set(names.flatMap((file) => file.names));
  let free = 2;
  while (all.has(`${key.name}_${free}`)) free += 1;
  const home = (name: string) => names.find((file) => file.names.includes(name))?.path ?? names.find((file) => file.path === ".env")?.path ?? names[0]?.path ?? ".env";
  // Only when the value is in the file, the name takes its place in the message.
  const move = async (name = key.name, replaces = false) => {
    setIsMoving(true);
    setProblem(null);
    try {
      const answer = (await api.saveEnv(target, { path: home(name), set: { [name]: key.value }, only_new: !replaces })) as { would_change?: string[] };
      if (answer.would_change?.includes(name)) setIsTaken(true);
      else {
        const now = keysIn(latest.current).find((one) => one.value === key.value);
        if (now) onText(hiding({ ...now, name }, latest.current));
      }
    } catch (error) {
      setProblem(wordsOf(error));
    }
    setIsMoving(false);
  };
  const shown = `${key.value.slice(0, 4)}…`;
  const line = isTaken
    ? keys.hasStopped ? `Not sent yet. ${key.name} exists.` : `${key.name} already exists.`
    : keys.hasStopped ? `Not sent yet. Key: ${shown}` : `${shown} looks like a key.`;
  return (
    <div className="box-key" role="status">
      <span>{line}</span>
      {isTaken ? (
        <>
          <Quiet tone="accent" disabled={isMoving} onClick={() => void move(key.name, true)}>Replace</Quiet>
          <Quiet tone="accent" disabled={isMoving} onClick={() => void move(`${key.name}_${free}`)}>Add as {key.name}_{free}</Quiet>
        </>
      ) : (
        <Quiet tone="accent" disabled={isMoving} onClick={() => void move()}>Move to {home(key.name)} as {key.name}</Quiet>
      )}
      <Quiet
        tone="accent"
        disabled={isMoving}
        onClick={() => {
          keys.leave();
          if (keys.hasStopped) onSend();
        }}
      >
        {keys.hasStopped ? "Send anyway" : "Keep as is"}
      </Quiet>
      {problem && <p>{problem}</p>}
    </div>
  );
}
