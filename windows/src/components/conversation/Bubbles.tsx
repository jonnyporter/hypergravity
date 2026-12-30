import { useEffect, useRef, useState, type MouseEvent, type PointerEvent, type ReactNode } from "react";
import { count, number } from "../../model/words";
import type { AgentInfo, AskedFor, ChatMessage, MessageAttachment, QueuedSteer, Work } from "../../types/hypergravity";
import { appOf, windowLabel } from "../composer/captured";
import { GivenRow } from "../composer/GivenRow";
import { pasteName, readDraft, type GivenFile } from "../composer/draft";
import { keysIn } from "../composer/keyFinder";
import { HGIconButton } from "../Icons";
import { Chevron, Menu, Quiet, Rule, Sheet, type MenuEntry } from "../mac";
import { names } from "../side/parts";
import { PreviewPinned } from "../side/PreviewPinned";
import { FileLink } from "../side/spots";
import { askedIn, askedLine, handOverLine } from "./asked";
import "../../styles/conversation.css";

/** Something with a menu of its own on the right mouse button. */
export function WithMenu({ entries, className, children }: { entries: () => MenuEntry[]; className?: string; children: ReactNode }) {
  const [at, setAt] = useState<{ x: number; y: number; entries: MenuEntry[] } | null>(null);
  const open = (event: MouseEvent) => {
    const found = entries();
    if (!found.length) return;
    event.preventDefault();
    event.stopPropagation();
    setAt({ x: event.clientX, y: event.clientY, entries: found });
  };
  return (
    <div className={className} onContextMenu={open}>
      {children}
      <Menu at={at} entries={at?.entries ?? []} onClose={() => setAt(null)} />
    </div>
  );
}

/** Your words as you wrote them. Only code between fences or backticks looks like code. */
function SaidText({ text }: { text: string }) {
  return (
    <div className="talk-said">
      {partsOf(text).map((part, index) =>
        part.isCode ? <code key={index}>{part.text}</code> : <p key={index}>{part.text.split(/(`[^`\n]+`)/).map((one, at) => (at % 2 ? <code key={at}>{one.slice(1, -1)}</code> : one))}</p>
      )}
    </div>
  );
}

/** Without the fences and the empty lines around them. A fence that never closes is only text. */
function partsOf(text: string): Array<{ text: string; isCode?: boolean }> {
  if (!text.includes("```")) return [{ text }];
  const parts: Array<{ text: string; isCode?: boolean }> = [];
  let lines: string[] = [];
  let isCode = false;
  const close = () => {
    const inside = lines.join("\n").replace(/^(?:\s*\n)+|(?:\n\s*)+$/g, "");
    if (inside.trim()) parts.push({ text: inside, isCode });
    lines = [];
  };
  for (const line of text.split(/\r\n|\r|\n/)) {
    if (/^\s*```/.test(line)) {
      close();
      isCode = !isCode;
    } else lines.push(line);
  }
  if (isCode) return [{ text }];
  close();
  return parts;
}

/** What was said by the person: pictures, documents, long pasted text and the words themselves. */
export function OwnMessage({ content, pictures = [], attachments = [], clips = [], note }: {
  content: string;
  pictures?: string[];
  attachments?: MessageAttachment[];
  clips?: ChatMessage["audio_clips"];
  note?: string;
}) {
  const draft = readDraft(content);
  const windows = attachments.filter((one) => one.kind !== "file");
  const files = attachments.filter((one) => one.kind === "file").map((one): GivenFile => ({ id: one.id ?? one.title, name: one.title, size: one.size ?? 0 }));
  const pasted = draft.files.map((file) => (
    <details key={file.id} className="talk-paste">
      <summary>{pasteName(file)}</summary>
      <pre>{file.text}</pre>
    </details>
  ));
  return (
    <div className="talk-own">
      <Pictures pictures={pictures} />
      <Clips clips={clips} />
      {windows.map((one, index) => <WindowChip key={index} attachment={one} />)}
      {/* On its way it still stands in the words. */}
      <GivenRow files={[...files, ...draft.given]} />
      {pasted.length > 1 ? (
        <details className="talk-paste">
          <summary>{count(pasted.length, "file")}</summary>
          {pasted}
        </details>
      ) : (
        pasted
      )}
      {draft.prompt && <div className="talk-bubble"><SaidText text={draft.prompt} /></div>}
      {note && <small>{note}</small>}
    </div>
  );
}

function Pictures({ pictures }: { pictures: string[] }) {
  const [open, setOpen] = useState<number | null>(null);
  if (!pictures.length) return null;
  const go = (step: number) => setOpen((now) => (now === null ? now : (now + step + pictures.length) % pictures.length));
  return (
    <div className={names("talk-pictures", pictures.length === 1 && "is-one")}>
      {pictures.map((picture, index) => (
        <button key={index} type="button" aria-label={`Open image ${index + 1}`} onClick={() => setOpen(index)}><img src={picture} alt="" /></button>
      ))}
      <Sheet open={open !== null} onClose={() => setOpen(null)} width={Math.min(1100, window.innerWidth - 60)} label="Image">
        <div
          className="talk-picture"
          tabIndex={-1}
          ref={(element) => element?.focus()}
          onKeyDown={(event) => {
            if (event.key === "ArrowRight") go(1);
            if (event.key === "ArrowLeft") go(-1);
          }}
        >
          {open !== null && <img src={pictures[open]} alt={`Image ${open + 1}`} />}
          <HGIconButton icon="close" label="Close" onClick={() => setOpen(null)} />
        </div>
      </Sheet>
    </div>
  );
}

function Clips({ clips = [] }: { clips?: Array<{ id: string; duration_seconds: number }> }) {
  return clips.map((clip) => (
    <small key={clip.id} className="talk-clip">Audio clip, {Math.floor(clip.duration_seconds / 60)}:{String(Math.floor(clip.duration_seconds % 60)).padStart(2, "0")}</small>
  ));
}

/** Text that was taken from a window of another app. */
function WindowChip({ attachment }: { attachment: MessageAttachment }) {
  const [isOpen, setIsOpen] = useState(false);
  const text = attachment.text ?? "";
  const source = attachment.source.trim();
  // A title comes from another app, and signs that nobody sees could turn the words around.
  const label = windowLabel(attachment.title.replace(/[\p{Cc}\p{Cf}]/gu, "").trim() || appOf(source) || "App", text);
  return (
    <div className="talk-window">
      <button type="button" disabled={!text} aria-expanded={isOpen} title={label} onClick={() => setIsOpen(!isOpen)}>
        <span>{label}</span>
        {text && <Chevron to={isOpen ? "up" : "down"} width={7} />}
      </button>
      {isOpen && <div>{source && <small>{source}</small>}<pre>{text}</pre></div>}
    </div>
  );
}

/** Files that the person changed since the last message, which goes along with this one. */
export function ByHandLine({ paths }: { paths: string[] }) {
  const all = paths.filter(Boolean);
  if (!all.length) return null;
  if (all.length > 3) return <p className="talk-by-hand">You changed {count(all.length, "file")}</p>;
  const parts = all.map((path) => path.split(/[\\/]/).filter(Boolean));
  const nameOf = (own: string[]) => {
    for (let size = 1; size <= own.length; size += 1) if (parts.filter((other) => other.slice(-size).join("/") === own.slice(-size).join("/")).length === 1) return own.slice(-size).join("/");
    return own.join("/");
  };
  return (
    <p className="talk-by-hand">
      You changed{" "}
      {all.map((path, index) => (
        <span key={path}>
          {index > 0 && (index < all.length - 1 ? ", " : all.length > 2 ? ", and " : " and ")}
          <FileLink spot={{ path }}>{nameOf(parts[index])}</FileLink>
        </span>
      ))}
    </p>
  );
}

/** What was sent to the agent: your own words as a bubble, or what a button wrote as one line. */
export function SentMessage({ message, note }: { message: ChatMessage; note?: string }) {
  const asked = askedIn(message);
  const byHand = message.by_hand ?? [];
  if (asked) {
    return (
      <div className="talk-sent is-asked">
        <ByHandLine paths={byHand} />
        <AskedMessage asked={asked} text={message.content} />
      </div>
    );
  }
  return (
    <div className="talk-sent">
      {message.worker && <small>{message.worker.name}, one message</small>}
      {message.pins?.length ? <PreviewPinned pins={message.pins} /> : null}
      <ByHandLine paths={byHand} />
      <OwnMessage content={message.content} pictures={message.image_data_urls} attachments={message.attachments} clips={message.audio_clips} note={note} />
    </div>
  );
}

/** Stands across the conversation, because nobody typed it, and opens to the whole message. */
function AskedMessage({ asked, text }: { asked: AskedFor; text: string }) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <>
      <div className="talk-across">
        <Rule />
        {text ? <Quiet onClick={() => setIsOpen(!isOpen)}>{askedLine(asked)}<Chevron to={isOpen ? "up" : "down"} width={7} /></Quiet> : <span>{askedLine(asked)}</span>}
        <Rule />
      </div>
      {isOpen && <div className="talk-asked"><SaidText text={text} /></div>}
    </>
  );
}

/** Another agent went on here. The line opens to what it was told. */
export function HandOverLine({ message, asked, handover, isLatest, agents }: { message: ChatMessage; asked: AskedFor; handover: Work["handover"]; isLatest: boolean; agents: AgentInfo[] }) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <div className="talk-hand-over">
      <button type="button" aria-expanded={isOpen} disabled={!message.content} onClick={() => setIsOpen(!isOpen)}>
        <span>{handOverLine(asked, handover, isLatest, agents)}</span>
        {message.content && <Chevron to={isOpen ? "down" : "forward"} width={5} />}
      </button>
      {isOpen && <pre>{message.content}</pre>}
    </div>
  );
}

/** Above the newest part of a long conversation. */
export function EarlierMessages({ hidden, onShow }: { hidden: number; onShow: () => void }) {
  return (
    <div className="talk-across">
      <Rule />
      <Quiet onClick={onShow}>{hidden > 60 ? `Show earlier, ${number(hidden)} more` : `Show ${number(hidden)} earlier`}</Quiet>
      <Rule />
    </div>
  );
}

/** Drags with the pointer itself: files dropped from outside take the place of dragging within a page. */
function useQueueDrag(onLetGo: (target: string) => void) {
  const from = useRef<{ x: number; y: number } | null>(null);
  const moved = useRef(false);
  const [isHeld, setIsHeld] = useState(false);
  const mark = (id: string | null) =>
    document.querySelectorAll<HTMLElement>("[data-steer]").forEach((row) => row.classList.toggle("is-target", row.dataset.steer === id));
  const under = (event: PointerEvent) => document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>("[data-steer]")?.dataset.steer ?? null;
  const end = () => {
    from.current = null;
    setIsHeld(false);
    mark(null);
  };
  return {
    isHeld,
    hasMoved: () => moved.current,
    handle: {
      onPointerDown: (event: PointerEvent) => {
        if (event.button !== 0) return;
        moved.current = false;
        from.current = { x: event.clientX, y: event.clientY };
        event.currentTarget.setPointerCapture(event.pointerId);
      },
      onPointerMove: (event: PointerEvent) => {
        if (!from.current || (!moved.current && Math.hypot(event.clientX - from.current.x, event.clientY - from.current.y) < 5)) return;
        moved.current = true;
        setIsHeld(true);
        mark(under(event));
      },
      onPointerUp: (event: PointerEvent) => {
        const target = moved.current && from.current ? under(event) : null;
        end();
        if (target) onLetGo(target);
      },
      onPointerCancel: end,
    },
  };
}

/** A message that waits its turn. It has a broken outline until it is on its way. */
export function QueuedMessage({ steer, place, isBusy, canChange, order, onChange, onMove, onRemove, onRecover }: {
  steer: QueuedSteer;
  /** "Next in queue", or its place further back. */
  place: string;
  isBusy: boolean;
  canChange: boolean;
  /** The messages of its group in their order, where they can change places. */
  order: string[];
  onChange: (original: string, content: string | null) => Promise<boolean>;
  onMove: (target: string) => void;
  onRemove: () => void;
  /** What was being written when it went on its way. */
  onRecover: (text: string) => void;
}) {
  const [edit, setEdit] = useState<{ original: string; text: string } | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const latest = useRef({ edit, isSaving, onRecover });
  latest.current = { edit, isSaving, onRecover };
  useEffect(() => () => {
    const { edit: left, isSaving: wasSaving, onRecover: recover } = latest.current;
    if (left && !wasSaving && left.text !== left.original && left.text.trim()) recover(left.text);
  }, []);
  const save = async () => {
    if (!edit || !edit.text.trim() || keysIn(edit.text).length) return;
    setIsSaving(true);
    const isSaved = await onChange(edit.original, edit.text);
    setIsSaving(false);
    if (isSaved) setEdit(null);
  };
  const at = order.indexOf(steer.id);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const moves: MenuEntry[] = [
    ...(at > 0 ? [{ title: "Move up", onChoose: () => onMove(order[at - 1]) }] : []),
    ...(at >= 0 && at < order.length - 1 ? [{ title: "Move down", onChoose: () => onMove(order[at + 1]) }] : []),
  ];
  const drag = useQueueDrag((target) => target !== steer.id && order.includes(target) && onMove(target));
  const pictures = steer.image_data_urls?.length ?? 0;
  const files = (steer.attachments ?? []).filter((one) => one.kind === "file").map((one): GivenFile => ({ id: one.id ?? one.title, name: one.title, size: one.size ?? 0 }));
  const windows = (steer.attachments?.length ?? 0) - files.length;
  const isOff = isBusy || isSaving;
  return (
    <div
      className={names("talk-queued", drag.isHeld && "is-dragged")}
      data-steer={steer.id}
    >
      <div>
        {edit ? (
          <textarea
            autoFocus
            value={edit.text}
            disabled={isOff}
            aria-label="Edit"
            rows={Math.min(8, edit.text.split("\n").length + 1)}
            onChange={(event) => setEdit({ ...edit, text: event.target.value })}
            onKeyDown={(event) => {
              if (event.key === "Escape") setEdit(null);
              if (event.key === "Enter" && event.ctrlKey) void save();
            }}
          />
        ) : (
          steer.content && <p>{steer.content}</p>
        )}
        {pictures > 0 && <small>{count(pictures, "image")}</small>}
        <Clips clips={steer.audio_clips} />
        <GivenRow files={files} />
        {windows > 0 && <small>{count(windows, "window")}</small>}
      </div>
      <footer>
        {moves.length > 0 && !edit ? (
          <Quiet tone="dim" disabled={isOff} {...drag.handle} onClick={(event) => { if (drag.hasMoved()) return; const box = (event.currentTarget as HTMLElement).getBoundingClientRect(); setMenu({ x: box.left, y: box.bottom + 4 }); }}>{place}</Quiet>
        ) : (
          <span>{place}</span>
        )}
        {edit ? (
          <>
            <Quiet disabled={isOff} onClick={() => setEdit(null)}>Cancel</Quiet>
            <Quiet disabled={isOff || !edit.text.trim() || keysIn(edit.text).length > 0} onClick={() => void save()}>Save</Quiet>
          </>
        ) : (
          <>
            {canChange && <Quiet disabled={isOff} onClick={() => void onChange(steer.content, null)}>Send now</Quiet>}
            {canChange && <HGIconButton icon="edit" size={16} label="Edit" disabled={isOff} onClick={() => setEdit({ original: steer.content, text: steer.content })} />}
            <HGIconButton icon="close" size={16} label="Remove" disabled={isOff} onClick={onRemove} />
          </>
        )}
        <Menu at={menu} entries={moves} onClose={() => setMenu(null)} />
      </footer>
      {edit && keysIn(edit.text).length > 0 && <small>Not sent yet. Key: …</small>}
    </div>
  );
}
