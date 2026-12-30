import { useEffect, useState } from "react";
import { count, number } from "../../model/words";
import { documentsOf, type WaitingMessage } from "../../state/delivery";
import { approveWaiting, changeWaiting, goesByItself, holdWaiting, outbox, useWaiting, withdraw } from "../../state/outbox";
import { showSession } from "../../state/window";
import { editDraft, saidIn } from "../composer/draft";
import { GivenRow } from "../composer/GivenRow";
import { keysIn } from "../composer/keyFinder";
import { workerWords } from "../composer/references";
import { HGIcon } from "../Icons";
import { Quiet, Sheet } from "../mac";
import type { Live, LiveState } from "./live";
import "../../styles/conversation.css";

const REASONS: Record<WaitingMessage["state"], string> = {
  waiting: "Waiting for your computer",
  checking: "Checking whether your computer received this",
  old: "Over an hour has passed. Review before sending.",
  changed: "This conversation changed. Review before sending.",
  gone: "This session is no longer available. You can still copy your message.",
  blocked: "Couldn’t send. Check the message and try again.",
};

/** The messages of a session that were sent while the helper was away. */
export function WaitingMessages({ live, state }: { live: Live; state: LiveState }) {
  const rows = useWaiting(live.id);
  const first = rows[0];
  // What the person decides about depends on what the conversation is by now.
  const isStuck = Boolean(first && !goesByItself(first));
  useEffect(() => {
    if (isStuck) void live.load();
  }, [live, first?.id, first?.state, isStuck]);
  const { delivery } = state;
  const canConfirm = state.connection === "connected" && state.state === "idle" && delivery !== null;
  return rows.map((row) => (
    <WaitingRow key={row.id} row={row} onConfirm={row === first && canConfirm && isStuck ? () => approveWaiting(row, delivery!, state.messages.at(-1)?.id ?? null) : undefined} />
  ));
}

/** All of them, for the top of the list. The words stay reachable after their session has gone. */
export function WaitingList() {
  const [isOpen, setIsOpen] = useState(false);
  const rows = useWaiting();
  if (!rows.length) return null;
  return (
    <>
      <Quiet tone="accent" onClick={() => setIsOpen(true)}>{number(rows.length)} waiting for your computer</Quiet>
      <Sheet open={isOpen} onClose={() => setIsOpen(false)} width={460} padding={0} label="Waiting for your computer">
        <div className="talk-kept-list">
          <Quiet onClick={() => setIsOpen(false)}>Done</Quiet>
          {rows.map((row) => (
            <section key={row.id}>
              <Quiet
                disabled={row.state === "gone"}
                onClick={() => {
                  setIsOpen(false);
                  showSession(row.sessionId);
                }}
              >
                <HGIcon name="talk" size={16} />
                {row.title || row.sessionId}
              </Quiet>
              <WaitingRow row={row} />
            </section>
          ))}
        </div>
      </Sheet>
    </>
  );
}

function WaitingRow({ row, onConfirm }: { row: WaitingMessage; onConfirm?: () => void }) {
  const [edit, setEdit] = useState<string | null>(null);
  const saveFailed = outbox.use((all) => all.saveFailed);
  const isEditing = edit !== null;
  useEffect(() => {
    if (!isEditing) return;
    holdWaiting(row, true);
    return () => holdWaiting(row, false);
  }, [isEditing, row.id]);
  const hasKeys = isEditing && keysIn(edit).length > 0;
  const files = documentsOf(row);
  const said = saidIn(row.text);
  return (
    <div className="talk-kept">
      {row.worker && <small>{workerWords(row.worker)}</small>}
      <small role="status">{REASONS[row.state]}</small>
      {row.images.length > 0 && <div className="talk-kept-pictures">{row.images.map((image, index) => <img key={index} src={image} alt={`Image ${index + 1} of ${count(row.images.length, "image")}`} />)}</div>}
      <GivenRow files={files} />
      {isEditing ? (
        <>
          <textarea autoFocus rows={Math.min(10, Math.max(2, edit.split("\n").length))} value={edit} aria-label="Edit" onChange={(event) => setEdit(event.target.value)} />
          {hasKeys && <small>Remove any secrets before saving.</small>}
          <div>
            <Quiet tone="accent" onClick={() => setEdit(null)}>Cancel</Quiet>
            <Quiet tone="accent" disabled={hasKeys || (!edit.trim() && !row.images.length && !files.length)} onClick={() => changeWaiting(row, editDraft(row.text, () => ({ prompt: edit, files: [] }))) && setEdit(null)}>Save changes</Quiet>
          </div>
        </>
      ) : (
        <>
          {said && <p>{said}</p>}
          {row.state !== "checking" && (
            <div>
              <Quiet tone="accent" icon="edit" onClick={() => setEdit(said)}>Edit</Quiet>
              <Quiet tone="accent" onClick={() => withdraw(row)}>Take back</Quiet>
              {onConfirm && <Quiet tone="accent" onClick={onConfirm}>Send now</Quiet>}
            </div>
          )}
        </>
      )}
      {saveFailed && <small>Couldn’t save this change. Check free disk space.</small>}
    </div>
  );
}
