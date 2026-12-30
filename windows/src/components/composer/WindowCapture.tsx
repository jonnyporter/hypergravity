import { useEffect, useId, useRef, useState } from "react";
import type { CapturedWindow } from "../../state/drafts";
import { HGIconButton } from "../Icons";
import { Chevron } from "../mac";
import { Capture, appOf, windowLabel, type Boxed } from "./captured";
import "../../styles/window-capture.css";

/** Only Windows lets the app look into the windows of others. */
const CAN_CAPTURE = /Windows/i.test(navigator.userAgent);

interface CaptureOptions extends Boxed {
  onWindows?: (windows: CapturedWindow[]) => void;
  onPictures: (pictures: string[]) => void;
}

export function useCapture({ onWindows, onPictures, ...boxed }: CaptureOptions) {
  const [capture] = useState(() => new Capture());
  const [, draw] = useState(0);
  const latest = useRef({ boxed, onWindows, onPictures });
  latest.current = { boxed, onWindows, onPictures };
  useEffect(() => {
    capture.onChange = () => draw((count) => count + 1);
    capture.look = () => latest.current.boxed;
    capture.onCaptured = (window, picture) => {
      const { boxed: now, onWindows: putWindows, onPictures: putPictures } = latest.current;
      if (!now.pictures.includes(picture)) putPictures([...now.pictures, picture]);
      putWindows?.([...now.windows, window]);
    };
    return () => {
      capture.onChange = () => {};
      capture.cancel();
    };
  }, [capture]);
  const isWaiting = capture.is === "waiting";
  useEffect(() => {
    document.documentElement.toggleAttribute("data-captures", isWaiting);
    return () => document.documentElement.removeAttribute("data-captures");
  }, [isWaiting]);
  return onWindows && CAN_CAPTURE ? capture : null;
}

export function CaptureButton({ capture }: { capture: Capture }) {
  const isOn = capture.is !== "idle";
  return (
    <HGIconButton
      icon={isOn ? "close" : "capture"}
      label={isOn ? "Cancel" : "Capture window"}
      title={isOn ? "Cancel" : "Capture window\nCtrl+Shift-click in capture mode, Esc cancels"}
      active={isOn}
      onClick={() => (isOn ? capture.cancel() : void capture.start())}
    />
  );
}

/** How to pick a window, for as long as one can be picked. */
export function CaptureHint({ capture }: { capture: Capture }) {
  if (capture.is !== "waiting") return null;
  return (
    <div className="box-window-hint">
      <span role="status">Ctrl+Shift-click a window, or press Esc.</span>
      <HGIconButton icon="close" size={16} label="Cancel" onClick={() => capture.cancel()} />
    </div>
  );
}

export function CapturedWindows({ windows, onChange }: { windows: CapturedWindow[]; onChange: (windows: CapturedWindow[]) => void }) {
  if (!windows.length) return null;
  return (
    <div className="box-windows">
      {windows.map((one, index) => (
        <CapturedChip key={one.id} window={one} number={index + 1} onRemove={() => onChange(windows.filter((other) => other !== one))} />
      ))}
    </div>
  );
}

function CapturedChip({ window: one, number, onRemove }: { window: CapturedWindow; number: number; onRemove: () => void }) {
  const [isOpen, setIsOpen] = useState(false);
  const id = useId();
  return (
    <div className="box-window">
      <div>
        <button type="button" aria-expanded={isOpen} aria-controls={id} title={one.title} onClick={() => setIsOpen(!isOpen)}>
          <Chevron to={isOpen ? "up" : "down"} width={7} />
          <span>{windowLabel(appOf(one.source) || one.title, one.text)}</span>
        </button>
        <HGIconButton icon="close" size={14} label={`Remove window capture ${number}`} onClick={onRemove} />
      </div>
      <pre id={id} hidden={!isOpen} tabIndex={0} className={one.text ? undefined : "is-empty"}>{one.text || "No readable text found."}</pre>
    </div>
  );
}
