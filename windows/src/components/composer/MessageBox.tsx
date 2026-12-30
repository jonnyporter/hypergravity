import { useEffect, useLayoutEffect, useRef, useState, type ClipboardEvent, type DragEvent, type KeyboardEvent, type ReactNode } from "react";
import { giveFile, givePath, letGiven } from "../../state/given";
import { commandFor } from "../../state/keymap";
import { Preparation, type Coming } from "../../state/preparation";
import { useApp, wordsOf } from "../../state/app";
import { win } from "../../state/window";
import { HGIcon, HGIconButton } from "../Icons";
import { Pill, Sheet } from "../mac";
import { names } from "../side/parts";
import { PreviewPinned } from "../side/PreviewPinned";
import { MOST_GIVEN, changedPrompt, editDraft, inlined, pasteName, readDraft, type GivenFile } from "./draft";
import { GivenRow } from "./GivenRow";
import { HelperMenu, TeamPlan, type HelperLead } from "./HelperMenu";
import { taskOf, withTask } from "./helpers";
import { MOST_PICTURES, encodePicture, isPicture } from "./pictures";
import { CaptureButton, CaptureHint, CapturedWindows, useCapture } from "./WindowCapture";
import type { CapturedWindow } from "../../state/drafts";
import type { MessagePin } from "../../types/hypergravity";
import { isTauriRuntime } from "../../api/connection";
import { pickFiles, readGiven, takeDropped, type GivenPath } from "../../api/native";
import { nameInText, wayOf } from "../../model/dropped";
import { useDroppedPaths } from "./dropped";
import "../../styles/composer.css";

export interface MessageBoxProps {
  prompt: string;
  text: string;
  onText: (text: string) => void;
  pictures: string[];
  onPictures: (pictures: string[]) => void;
  /** Windows of other apps. Without `onWindows` none can be captured. */
  windows?: CapturedWindow[];
  onWindows?: (windows: CapturedWindow[]) => void;
  /** What was pointed at in Preview. */
  pins?: MessagePin[];
  onPins?: (pins: MessagePin[]) => void;
  /** File names are written relative to it. */
  folder?: string | null;
  /** The project that `folder` is a copy of. */
  copyOf?: string | null;
  /** Only some models can look at pictures. */
  seesPictures?: boolean;
  suggestion?: string | null;
  onDismissSuggestion?: () => void;
  /** The arrow keys go through what was said before. True when there was something. */
  recall?: (isOlder: boolean, isAtStart: boolean) => boolean;
  /** Where a folder says where to work. In a conversation it is a name in the text. */
  onFolder?: (path: string) => void;
  allowsHelpers?: boolean;
  /** Said when something other than words is added, where only words can be sent. */
  textOnly?: string | null;
  lead?: HelperLead | null;
  /** What stands in the way of sending. */
  note?: string | null;
  /** What a model or an agent gets ready for while the words are typed. */
  coming?: Coming | null;
  /** Stands above the words, such as a quoted message. */
  above?: ReactNode;
  /** The recording that goes along. */
  clip?: ReactNode;
  microphone?: ReactNode;
  voice?: ReactNode;
  choices: ReactNode;
  actions: ReactNode;
  onSend: () => void;
  onSteer?: () => void;
}

const NO_WINDOWS: CapturedWindow[] = [];
const PART = 4 << 20;

async function inParts({ path, size }: GivenPath): Promise<ArrayBuffer[]> {
  const parts: ArrayBuffer[] = [];
  for (let from = 0; from < size; from += PART) parts.push(await readGiven(path, from, PART));
  return parts;
}

/** The box at the bottom of a conversation and on the start page: text, pictures, a line of quiet choices and what can be done. */
export function MessageBox({
  prompt, text, onText, pictures, onPictures, windows = NO_WINDOWS, onWindows, pins, onPins, folder, copyOf, seesPictures = true, suggestion, onDismissSuggestion, recall, onFolder, allowsHelpers: allowsTeam = true, textOnly = null, lead = null, note: own = null, coming = null,
  above, clip, microphone, voice, choices, actions, onSend, onSteer,
}: MessageBoxProps) {
  const allowsHelpers = allowsTeam && !textOnly;
  const agents = useApp((state) => state.agents);
  const field = useRef<HTMLTextAreaElement>(null);
  const files = useRef<HTMLInputElement>(null);
  const [isTyping, setIsTyping] = useState(false);
  const [isOver, setIsOver] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);

  const draft = readDraft(text);
  const words = allowsHelpers ? taskOf(draft.prompt) : draft.prompt;
  const change = (next: string) => {
    const whole = allowsHelpers ? withTask(draft.prompt, next) : next;
    onText(changedPrompt(text, whole));
  };
  const latest = useRef({ text, pictures });
  latest.current = { text, pictures };

  useLayoutEffect(() => {
    const element = field.current;
    if (!element) return;
    element.style.height = "0";
    element.style.height = `${Math.min(Math.max(element.scrollHeight, 20), 220)}px`;
  }, [words]);

  const focus = win.use((state) => state.focus);
  useEffect(() => {
    const element = field.current;
    if (!element || document.querySelector("[role=dialog]")) return;
    element.focus({ preventScroll: true });
    element.setSelectionRange(element.value.length, element.value.length);
  }, [focus]);

  const preparation = useRef<Preparation>(null);
  preparation.current ??= new Preparation();
  const comingKey = JSON.stringify(coming);
  useEffect(() => preparation.current?.tell(coming, text), [comingKey, text]);
  useEffect(() => () => preparation.current?.close(), []);
  useEffect(() => setProblem(null), [pictures, textOnly]);
  const capture = useCapture({ text, pictures, windows, onPictures, onWindows });

  const addPictures = async (found: Blob[]) => {
    for (const one of found) {
      if (latest.current.pictures.length >= MOST_PICTURES) return setProblem(`A message can include at most ${MOST_PICTURES} images.`);
      const encoded = await encodePicture(one);
      if (!encoded) setProblem("Couldn’t read this image.");
      else if (!latest.current.pictures.includes(encoded)) onPictures([...latest.current.pictures, encoded]);
    }
  };
  const addFiles = (found: File[]) => {
    setProblem(textOnly);
    if (textOnly) return;
    void addPictures(found.filter(isPicture));
    const documents = found.filter((one) => !isPicture(one));
    const room = MOST_GIVEN - readDraft(latest.current.text).given.length;
    if (documents.length > room) setProblem(`A message can include at most ${MOST_GIVEN} files.`);
    const taken = documents.slice(0, Math.max(0, room)).map(giveFile);
    if (taken.length) onText(editDraft(latest.current.text, ({ given }) => ({ given: [...given, ...taken] })));
  };
  /** Pictures and documents are attached. Of a folder, and of what lies where the agent works, the name goes into the text. */
  const addPaths = async (found: Promise<GivenPath[]>) => {
    setProblem(null);
    try {
      const all = await found;
      if (onFolder && all.length === 1 && all[0].isFolder) return onFolder(all[0].path);
      if (textOnly) return setProblem(textOnly);
      const ways = all.map((file) => ({ file, way: wayOf(file) }));
      const documents = ways.filter(({ way }) => way === "document");
      const room = Math.max(0, MOST_GIVEN - readDraft(latest.current.text).given.length);
      if (documents.length > room) setProblem(`A message can include at most ${MOST_GIVEN} files.`);
      const taken = documents.slice(0, room).map(({ file }) => givePath(file));
      const said = ways.flatMap(({ file, way }) => (way === "name" ? [nameInText(file)] : way === "in-place" ? [`Use on the computer without copying ${nameInText(file)}`] : []));
      if (taken.length || said.length) {
        onText(editDraft(latest.current.text, ({ given, prompt: now }) => ({
          given: [...given, ...taken],
          prompt: said.length ? `${now}${!now || /\s$/.test(now) ? "" : " "}${said.join(" ")} ` : now,
        })));
      }
      const images = ways.filter(({ way }) => way === "picture");
      if (images.length) await addPictures(await Promise.all(images.map(async ({ file }) => new Blob(await inParts(file)))));
    } catch (error) {
      setProblem(wordsOf(error));
    }
    field.current?.focus();
  };
  const box = useRef<HTMLDivElement>(null);
  const held = useDroppedPaths(box, (paths) => void addPaths(takeDropped(paths, folder, copyOf)));
  const chooseFiles = () => (isTauriRuntime() ? void addPaths(pickFiles(folder, copyOf)) : files.current?.click());

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing) return;
    const isPlain = !event.shiftKey && !event.ctrlKey && !event.altKey && !event.metaKey;
    if (suggestion && !text) {
      const takes = event.key === "Tab" && isPlain;
      if (takes) {
        event.preventDefault();
        onText(suggestion);
      }
      if (takes || !["Shift", "Control", "Alt", "Meta"].includes(event.key)) onDismissSuggestion?.();
      if (takes) return;
    }
    const element = event.currentTarget;
    if ((event.key === "ArrowUp" || event.key === "ArrowDown") && isPlain && element.selectionStart === element.selectionEnd) {
      if (recall?.(event.key === "ArrowUp", element.selectionStart === 0)) event.preventDefault();
      return;
    }
    if (event.key !== "Enter") return;
    const command = commandFor(event.nativeEvent, "composer");
    if (command === "steerNow" && onSteer) {
      event.preventDefault();
      onSteer();
    } else if (command === "send" || (isPlain && command !== "steerNow")) {
      event.preventDefault();
      capture?.cancel();
      onSend();
    } else if (!event.shiftKey) {
      // Every other way to press Enter goes to the next line.
      event.preventDefault();
      document.execCommand("insertText", false, "\n");
    }
  };
  const onPaste = (event: ClipboardEvent) => {
    const found = [...event.clipboardData.files];
    if (!found.length || event.clipboardData.getData("text/plain")) return;
    event.preventDefault();
    addFiles(found);
  };
  const onDrop = (event: DragEvent) => {
    setIsOver(false);
    if (!event.dataTransfer.files.length) return;
    event.preventDefault();
    addFiles([...event.dataTransfer.files]);
  };

  const shown = draft.files.find((file) => file.id === open);
  const note = problem ?? capture?.problem ?? own ?? (pictures.length > 0 && !seesPictures ? "This model doesn’t support images. Choose another model." : null);
  return (
    <div
      ref={box}
      data-takes-files
      className={names("box", (isOver || held) && "is-held")}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        setIsOver(true);
      }}
      onDragLeave={(event) => !event.currentTarget.contains(event.relatedTarget as Node) && setIsOver(false)}
      onDrop={onDrop}
      onPointerDown={(event) => {
        if (event.target === event.currentTarget) {
          event.preventDefault();
          field.current?.focus();
        }
      }}
    >
      {above}
      {pins && pins.length > 0 && <PreviewPinned pins={pins} onRemove={(pin) => onPins?.(pins.filter((one) => one !== pin))} />}
      {pictures.length > 0 && <DraftPictures pictures={pictures} onChange={onPictures} />}
      {onWindows && <CapturedWindows windows={windows} onChange={onWindows} />}
      {clip}
      {draft.given.length > 0 && (
        <GivenRow
          files={draft.given}
          onRemove={(file: GivenFile) => {
            onText(editDraft(text, ({ given }) => ({ given: given.filter((one) => one.id !== file.id) })));
            letGiven(file);
          }}
        />
      )}
      {draft.files.map((file) => (
        <div key={file.id} className="box-paste">
          <button type="button" onClick={() => setOpen(file.id)}><HGIcon name="file" size={16} />{pasteName(file)}</button>
          <button type="button" onClick={() => onText(inlined(text, file.id))}>As text</button>
          <HGIconButton icon="close" size={16} label="Remove" onClick={() => onText(editDraft(text, ({ files: all }) => ({ files: all.filter((one) => one.id !== file.id) })))} />
        </div>
      ))}
      {allowsHelpers && <TeamPlan agents={agents} lead={lead} prompt={draft.prompt} onPrompt={(next) => onText(editDraft(text, () => ({ prompt: next })))} />}
      <div className="box-field">
        <textarea
          ref={field}
          data-message-field
          rows={1}
          value={words}
          aria-label={prompt}
          spellCheck
          onChange={(event) => change(event.target.value)}
          onKeyDown={onKeyDown}
          onPaste={onPaste}
          onFocus={() => setIsTyping(true)}
          onBlur={() => setIsTyping(false)}
        />
        {!words && (
          <div className="box-prompt" aria-hidden="true">
            <span>{suggestion ?? prompt}</span>
            {suggestion && isTyping && <kbd>tab</kbd>}
          </div>
        )}
      </div>
      {voice}
      {capture && <CaptureHint capture={capture} />}
      {note && <p className="box-note" role="status">{note}</p>}
      <div className="box-foot">
        <div className="box-choices">{choices}</div>
        <div className="box-actions">
          {allowsHelpers && <HelperMenu agents={agents} lead={lead} prompt={draft.prompt} onPrompt={(next) => onText(editDraft(text, () => ({ prompt: next })))} />}
          <HGIconButton icon="attach" label={textOnly ?? "Attach files or images"} onClick={() => (textOnly ? setProblem(textOnly) : chooseFiles())} />
          <input
            ref={files}
            type="file"
            multiple
            hidden
            onChange={(event) => {
              addFiles([...(event.target.files ?? [])]);
              event.target.value = "";
            }}
          />
          {capture && !textOnly && <CaptureButton capture={capture} />}
          {microphone}
          <div className="box-do">{actions}</div>
        </div>
      </div>
      <Sheet open={Boolean(shown)} onClose={() => setOpen(null)} width={560} padding={0} label={shown ? pasteName(shown) : ""}>
        {shown && (
          <div className="box-paste-sheet">
            <strong>{pasteName(shown)}</strong>
            <textarea
              value={shown.text}
              spellCheck={false}
              aria-label={pasteName(shown)}
              onChange={(event) => onText(editDraft(text, ({ files: all }) => ({ files: all.map((one) => (one.id === shown.id ? { ...one, text: event.target.value } : one)) })))}
            />
            <Pill filled onClick={() => setOpen(null)}>Done</Pill>
          </div>
        )}
      </Sheet>
    </div>
  );
}

/** The pictures that go along, small, each with a way to take it out. */
function DraftPictures({ pictures, onChange }: { pictures: string[]; onChange: (pictures: string[]) => void }) {
  return (
    <div className="box-pictures">
      {pictures.map((picture, index) => (
        <span key={picture.slice(-64)}>
          <img src={picture} alt={`Image ${index + 1}`} draggable={false} />
          <button type="button" aria-label={`Remove image ${index + 1}`} title="Remove" onClick={() => onChange(pictures.filter((one) => one !== picture))}>
            <HGIcon name="close" size={12} />
          </button>
        </span>
      ))}
    </div>
  );
}
