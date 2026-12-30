import { useEffect, useState, type ReactNode } from "react";
import { MacLabel, Pill, Quiet } from "../mac";
import { retryConnection } from "../../state/app";
import { parseKeys, pressedKeys, showKeys } from "../../state/keymap";

/** The quiet heading of a group further down on a page. */
export function Heading({ children, trailing, isFirst = false }: { children: ReactNode; trailing?: ReactNode; isFirst?: boolean }) {
  return (
    <MacLabel trailing={trailing} style={{ paddingTop: isFirst ? 0 : 24, paddingBottom: 6 }}>
      {children}
    </MacLabel>
  );
}

/** A sentence instead of what the page would show. */
export function Said({ children }: { children: ReactNode }) {
  return <p className="set-said">{children}</p>;
}

export function Note({ children, tone, style }: { children: ReactNode; tone?: "bad" | "dim"; style?: React.CSSProperties }) {
  return (
    <p className={`set-note ${tone ? `is-${tone}` : ""}`} style={style}>
      {children}
    </p>
  );
}

/** For `ref`: where the keys go when a sheet opens. React sets no `autofocus` that a dialog would see. */
export const startsHere = (element: HTMLElement | null) => element?.setAttribute("autofocus", "");
/** The same for a row of answers, whose last one Enter takes. */
export const lastStartsHere = (answers: HTMLElement | null) => startsHere(answers?.lastElementChild as HTMLElement | null);

/** Something is on its way. */
export function Waits() {
  return <span className="set-waits" role="progressbar" aria-label="Loading" />;
}

/** Why the helper on this PC does not run. */
export function HelperNotice({ text }: { text: string }) {
  return (
    <section className="set-notice">
      <h2 className="mac-title">Hypergravity didn’t start</h2>
      <p>{text}</p>
      <Pill filled onClick={() => void retryConnection()}>Try again</Pill>
    </section>
  );
}

/** Words of the helper, with what stands between backticks as code. */
export function Marked({ text }: { text: string }) {
  return text.split("`").map((part, index) => (index % 2 ? <code key={index}>{part}</code> : part));
}

interface CopyButtonProps {
  title: string;
  text?: string;
  onCopy?: () => Promise<void>;
  tone?: "accent" | "ink";
  isPill?: boolean;
  hasIcon?: boolean;
  disabled?: boolean;
}

/** Says for a moment that it was copied. */
export function CopyButton({ title, text, onCopy, tone = "accent", isPill = false, hasIcon = false, disabled }: CopyButtonProps) {
  const [isDone, setIsDone] = useState(false);
  useEffect(() => {
    if (!isDone) return;
    const timer = window.setTimeout(() => setIsDone(false), 2000);
    return () => window.clearTimeout(timer);
  }, [isDone]);
  const copy = () => void (onCopy?.() ?? navigator.clipboard.writeText(text ?? "")).then(() => setIsDone(true));
  if (isPill) return <Pill small icon={isDone ? "check" : "copy"} disabled={disabled} onClick={copy}>{isDone ? "Copied" : title}</Pill>;
  return <Quiet tone={tone} icon={hasIcon ? (isDone ? "check" : "copy") : undefined} disabled={disabled} onClick={copy}>{isDone ? "Copied" : title}</Quiet>;
}

/** Shows the keys of a shortcut that works in every app, and takes new ones after a click. */
export function KeyRecorder({ keys, original, label, onChange }: { keys: string; original: string; label: string; onChange: (keys: string) => void }) {
  const [isRecording, setIsRecording] = useState(false);
  useEffect(() => {
    if (!isRecording) return;
    const stop = () => setIsRecording(false);
    const onKeyDown = (event: KeyboardEvent) => {
      event.preventDefault();
      event.stopPropagation();
      if (event.key === "Escape") return stop();
      const pressed = pressedKeys(event);
      // A key alone would get in the way of typing.
      if (!pressed || !pressed.modifiers.some((one) => one !== "shift")) return;
      onChange(showKeys(pressed));
      stop();
    };
    window.addEventListener("keydown", onKeyDown, true);
    window.addEventListener("blur", stop);
    return () => {
      window.removeEventListener("keydown", onKeyDown, true);
      window.removeEventListener("blur", stop);
    };
  }, [isRecording, onChange]);

  const shown = showKeys(parseKeys(keys));
  return (
    <>
      {!isRecording && keys !== original && <Quiet onClick={() => onChange(original)}>Reset to {showKeys(parseKeys(original))}</Quiet>}
      <Pill small aria-label={`${label}, ${isRecording ? "Press new shortcut" : shown}`} onClick={() => setIsRecording(!isRecording)}>
        {isRecording ? "Press new shortcut" : shown}
      </Pill>
    </>
  );
}
