import { useEffect, useState } from "react";
import { api, pickFolder } from "../../api/client";
import { openTerminalAt, revealPath } from "../../api/native";
import { folderName, isInCopy } from "../../model/sessions";
import { app, wordsOf } from "../../state/app";
import type { SessionSummary } from "../../types/hypergravity";
import { MacLabel, Quiet, Rule } from "../mac";
import { shortPath } from "../pc/tools/model";
import { ChoiceButton } from "./ModeChoice";

/** Where a session works, and what can be done with that folder. */
export function SessionFolder({ session, onProject, onChange }: { session: SessionSummary; onProject: () => void; onChange: (folder: string) => void }) {
  const copied = isInCopy(session);
  return (
    <ChoiceButton title={`${folderName(session)}${copied ? ", copy" : ""}`} label="Folder" width={280}>
      {(close) => <Places session={session} isCopy={copied} close={close} onProject={onProject} onChange={onChange} />}
    </ChoiceButton>
  );
}

function Places({ session, isCopy, close, onProject, onChange }: { session: SessionSummary; isCopy: boolean; close: () => void; onProject: () => void; onChange: (folder: string) => void }) {
  // The folder of work without a project comes with its first file.
  const [isThere, setIsThere] = useState(!session.without_project);
  useEffect(() => {
    if (session.without_project) void api.listFiles({ session: session.id }).then(() => setIsThere(true), () => setIsThere(false));
  }, [session.id, session.without_project]);
  const path = session.workspace_path;
  const say = (error: unknown) => app.set({ problem: wordsOf(error) });
  const after = (act: () => void) => () => {
    close();
    act();
  };
  return (
    <div className="pick-place">
      <MacLabel>{isCopy ? "Session copy on this computer" : "Folder on this computer"}</MacLabel>
      <code>{shortPath(path)}</code>
      {!isThere && <small>Created with the first file</small>}
      <Rule />
      <div>
        {isThere && <Quiet row onClick={after(() => void revealPath(path).catch(say))}>Show in File Explorer</Quiet>}
        {isThere && <Quiet row onClick={after(() => void openTerminalAt(path).catch(say))}>Open terminal here</Quiet>}
        {session.without_project && <Quiet row onClick={after(onProject)}>Make this a project</Quiet>}
        {!session.copy_of && <Quiet row disabled={session.is_active} onClick={after(() => void pickFolder().then((next) => next && onChange(next)).catch(say))}>Change folder</Quiet>}
      </div>
    </div>
  );
}
