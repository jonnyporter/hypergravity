import { useState } from "react";
import { api } from "../api/client";
import { app, putSession, useApp, wordsOf } from "../state/app";
import { useWindow, win } from "../state/window";
import { Field, Pill, Sheet } from "./mac";

/** Rename a session: one question, two answers. */
export function RenameSheet() {
  const id = useWindow((state) => state.renames);
  if (!id) return null;
  return <Rename key={id} id={id} />;
}

function Rename({ id }: { id: string }) {
  const session = useApp((state) => state.sessions.find((one) => one.id === id) ?? state.details[id]?.session);
  const [name, setName] = useState(session?.title ?? "");
  const close = () => win.set({ renames: null });
  const rename = () => {
    const title = name.trim();
    if (!title) return;
    close();
    void api.updateSession(id, { title }).then(putSession, (error) => app.set({ problem: wordsOf(error) }));
  };
  return (
    <Sheet open onClose={close} width={420} padding={26} label="Rename session">
      <form
        className="mac-ask"
        onSubmit={(event) => {
          event.preventDefault();
          rename();
        }}
      >
        <h2>Rename session</h2>
        <Field autoFocus aria-label="Session name" value={name} onChange={(event) => setName(event.target.value)} onFocus={(event) => event.target.select()} />
        <div className="mac-ask-answers">
          <Pill onClick={close}>Cancel</Pill>
          <Pill filled type="submit" disabled={!name.trim()}>
            Rename
          </Pill>
        </div>
      </form>
    </Sheet>
  );
}
