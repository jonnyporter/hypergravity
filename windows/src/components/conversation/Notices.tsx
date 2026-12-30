import { useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { nameOf } from "../../model/words";
import { wordsOf } from "../../state/app";
import { openFile } from "../../state/window";
import type { SecretRequest } from "../../types/hypergravity";
import { Pill, Quiet } from "../mac";
import { envOf } from "../side/envWork";
import { fileOf, lookForDropped, useDropped } from "../side/openFiles";
import { FileLink } from "../side/spots";
import { Env, Files } from "../side/words";

/** The copies of a .env that the app knew when the session was opened. Later ones are news. */
const known = new Map<string, Set<string>>();

/** What an agent did to the lines and values of a person. It stands above the message box at the end of a run. */
export function RunNotices({ sessionId, isIdle }: { sessionId: string; isIdle: boolean }) {
  const place = { session: sessionId };
  const env = envOf(place);
  const kept = env.use((state) => state.kept);
  const isLoaded = env.use((state) => state.env) !== null;
  const dropped = useDropped(place).filter((one) => one.path);
  const [, setSeen] = useState(0);
  useEffect(() => {
    if (!isIdle) return;
    env.load();
    lookForDropped(place);
  }, [sessionId, isIdle]);
  if (isLoaded && !known.has(sessionId)) known.set(sessionId, new Set(kept.map((one) => one.id)));
  const news = kept.filter((one) => known.get(sessionId)?.has(one.id) === false);
  if (!dropped.length && !news.length) return null;
  return (
    <div className="talk-notices">
      {dropped.map((lines) => (
        <p key={lines.id}>
          <span>{Files.droppedIn(lines.lines.length, lines.who ?? null, nameOf(lines.path!))}</span>
          <Quiet tone="accent" row onClick={() => { fileOf(place, lines.path!).putBack(lines); openFile({ path: lines.path! }); }}>{Files.putBack}</Quiet>
          <Quiet tone="accent" row onClick={() => openFile({ path: lines.path! })}>Open file</Quiet>
        </p>
      ))}
      {news.map((old) => (
        <p key={old.id}>
          <span>{Env.changed(old.names ?? [], old.who ?? null, old.is_gone === true)}</span>
          <Quiet tone="accent" row onClick={() => env.putBack(old)}>{Env.restore}</Quiet>
          <Quiet tone="accent" row onClick={() => { known.set(sessionId, new Set(kept.map((one) => one.id))); setSeen((count) => count + 1); }}>Dismiss</Quiet>
        </p>
      ))}
    </div>
  );
}

/** An agent needs a value that is not there. It is typed here and goes into the file, never into the conversation. */
export function SecretCard({ secret, sessionId, onDone }: { secret: SecretRequest; sessionId: string; onDone: () => void }) {
  const [value, setValue] = useState("");
  const [isSending, setIsSending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const env = envOf({ session: sessionId });
  const path = secret.path ?? ".env";
  // If a name appears more than once in the file, the last entry counts.
  const known = env.use((state) => state.env)?.files?.find((file) => file.path === path)?.names?.findLast((one) => one.name === secret.name);
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    field.current?.focus();
    env.load();
  }, [secret.id]);
  const who = secret.who ?? "The agent";
  const answer = async (given: string | null) => {
    setIsSending(true);
    setProblem(null);
    try {
      await api.answerSecret(secret.id, given === null ? { refused: true } : { value: given });
      onDone();
    } catch (error) {
      setProblem(wordsOf(error));
    }
    setIsSending(false);
  };
  return (
    <form className="talk-secret" onSubmit={(event) => { event.preventDefault(); if (value) void answer(value); }}>
      <div>
        <h3>{who} needs {secret.name}</h3>
        {secret.why && <p>{secret.why}</p>}
        {secret.seen_in && <FileLink spot={{ path: secret.seen_in.path, line: secret.seen_in.line ?? undefined, word: secret.name }}>{nameOf(secret.seen_in.path)} reads it</FileLink>}
      </div>
      <input ref={field} type="password" autoComplete="off" disabled={isSending} value={value} placeholder={known && !known.is_empty ? "New value" : "Value"} aria-label={`Value of ${secret.name}`} onChange={(event) => setValue(event.target.value)} />
      <small className={problem ? "is-bad" : undefined}>{problem ?? `Saves to ${path}. ${who} only sees that it’s set, not the value.`}</small>
      <footer>
        <Pill small type="submit" filled={value !== ""} disabled={isSending || !value}>Save</Pill>
        <Quiet row disabled={isSending} onClick={() => void answer(null)}>Skip</Quiet>
      </footer>
    </form>
  );
}
