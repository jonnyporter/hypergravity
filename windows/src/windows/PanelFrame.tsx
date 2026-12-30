import { useEffect, useLayoutEffect, useRef, type CSSProperties, type ReactNode } from "react";
import { APP_EVENTS, closeThisWindow, fitThisWindow, onEvent } from "../api/native";
import "../styles/panels.css";

/**
 * What a panel shows, in a window that is always as large as that, up to the height of the screen. The window has room around it for
 * the shadow, which the page draws.
 */
export function PanelFrame({ width, label, className, isStill = false, children }: { width: number; label: string; className?: string; isStill?: boolean; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const panel = box.current;
    if (!panel) return;
    let was = 0;
    const fit = () => {
      const height = Math.ceil(panel.getBoundingClientRect().height);
      if (height === was || height === 0) return;
      was = height;
      void fitThisWindow(width, height).catch(() => {});
    };
    const watch = new ResizeObserver(fit);
    watch.observe(panel);
    fit();
    return () => watch.disconnect();
  }, [width]);

  // The panel stays loaded, so each time it is shown it comes in anew.
  useEffect(
    () =>
      onEvent(APP_EVENTS.panelShown, () => {
        const panel = box.current;
        if (!panel || isStill || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
        panel.animate([{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }], { duration: 160, easing: "ease-out" });
      }),
    [isStill]
  );

  return (
    <div className="hg-panel-space">
      <div ref={box} role="region" aria-label={label} className={`hg-panel${className ? ` ${className}` : ""}`} style={{ "--panel-width": `${width}px`, "--panel-most": `${window.screen.availHeight - 24}px` } as CSSProperties}>
        {children}
      </div>
    </div>
  );
}

/** Closes the panel with Esc, unless something in it needs the key first. */
export function useEscape(close: () => void = () => void closeThisWindow()): void {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented && !document.querySelector("dialog[open], [popover]:popover-open, .mac-popover, .mac-menu")) close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [close]);
}

/** A box for words that grows with them up to `most`. */
export function GrowingField({
  text,
  label,
  most,
  className,
  focus = 0,
  disabled = false,
  onChange,
  onSend,
}: {
  text: string;
  label: string;
  most: number;
  className?: string;
  /** Goes up whenever the cursor belongs in here. */
  focus?: number;
  disabled?: boolean;
  onChange: (text: string) => void;
  onSend: () => void;
}) {
  const field = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const box = field.current;
    if (!box) return;
    box.style.height = "0";
    box.style.height = `${Math.min(box.scrollHeight, most)}px`;
  }, [text, most]);
  useEffect(() => {
    if (focus > 0) field.current?.focus();
  }, [focus]);
  return (
    <textarea
      ref={field}
      rows={1}
      className={`hg-growing${className ? ` ${className}` : ""}`}
      value={text}
      placeholder={label}
      aria-label={label}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value)}
      onKeyDown={(event) => {
        if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
        event.preventDefault();
        onSend();
      }}
    />
  );
}
