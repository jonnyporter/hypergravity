import { useLayoutEffect, useRef, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import "../../styles/search.css";

const FIELD = "input";

interface OverlayProps {
  label: string;
  width: number;
  /** In the middle, and a click beside it does not close it. */
  isSheet?: boolean;
  onClose: () => void;
  children: ReactNode;
}

/** A panel high in the window, over everything else in it. The cursor stays in its field. */
export function Overlay({ label, width, isSheet = false, onClose, children }: OverlayProps) {
  const panel = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const before = document.activeElement;
    panel.current?.querySelector<HTMLInputElement>(FIELD)?.focus();
    return () => {
      if (document.activeElement === document.body && before instanceof HTMLElement && before.isConnected) before.focus({ preventScroll: true });
    };
  }, []);

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "Escape") {
      event.preventDefault();
      onClose();
    } else if (event.key === "Tab" && panel.current?.contains(event.target as Node)) {
      const stops = [...panel.current.querySelectorAll<HTMLElement>("input:enabled, button:enabled:not([tabindex='-1'])")];
      const last = event.shiftKey ? stops[0] : stops[stops.length - 1];
      if (document.activeElement !== last) return;
      event.preventDefault();
      (event.shiftKey ? stops[stops.length - 1] : stops[0]).focus();
    }
  };
  const keepCursor = (event: MouseEvent) => {
    if (!(event.target as Element).closest(FIELD)) event.preventDefault();
  };

  return (
    <div
      className={isSheet ? "sr-shade is-sheet" : "sr-shade"}
      onKeyDown={onKeyDown}
      onClick={(event) => !isSheet && event.target === event.currentTarget && onClose()}
      onMouseDown={keepCursor}
    >
      <div ref={panel} className="sr-panel" role="dialog" aria-modal="true" aria-label={label} data-popover style={{ maxWidth: width }}>
        {children}
      </div>
    </div>
  );
}

/** Keeps the row that is chosen in sight, and gives the list a name for the field above it. */
export function FoundList({ id, label, chosen, children }: { id: string; label: string; chosen: string | null; children: ReactNode }) {
  const list = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (chosen !== null) list.current?.querySelector("[aria-selected=true]")?.scrollIntoView({ block: "nearest" });
  }, [chosen]);
  return (
    <div ref={list} id={id} className="sr-list" role="listbox" aria-label={label}>
      {children}
    </div>
  );
}
