import { useEffect, useRef } from "react";
import { APP_EVENTS, closeThisWindow, fitThisWindow, onEvent } from "../api/native";

interface WindowKeys {
  onEnter?: () => void;
  onEscape?: () => void;
  onClose?: () => void;
}

/**
 * Ctrl+W and the close button of the frame go through `onClose`. Enter and Esc stand for the main
 * button and for leaving.
 */
export function useWindowKeys({ onEnter, onEscape, onClose = () => void closeThisWindow() }: WindowKeys = {}): void {
  const latest = useRef({ onEnter, onEscape, onClose });
  latest.current = { onEnter, onEscape, onClose };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || document.querySelector("dialog[open], .mac-popover, .mac-menu")) return;
      const isPlain = !event.ctrlKey && !event.altKey && !event.shiftKey && !event.metaKey;
      const isOnControl = event.target instanceof Element && event.target.closest("button, input, a");
      const { onEnter, onEscape, onClose } = latest.current;
      const act = event.key === "Escape" && isPlain ? onEscape : event.key === "Enter" && isPlain && !isOnControl ? onEnter : event.key === "w" && event.ctrlKey && !event.altKey ? onClose : undefined;
      if (!act) return;
      event.preventDefault();
      act();
    };
    const onClick = (event: MouseEvent) => {
      if (!(event.target instanceof Element && event.target.closest(".hg-win-btn-close"))) return;
      event.stopPropagation();
      latest.current.onClose();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("click", onClick, true);
    const stop = onEvent(APP_EVENTS.closeAsked, () => latest.current.onClose());
    return () => {
      stop();
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("click", onClick, true);
    };
  }, []);
}

/** For `ref`: the window becomes as high as this, and at least `least`. */
export function useFittingWindow(width: number, least = 0) {
  const page = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = page.current;
    if (!element) return;
    const watch = new ResizeObserver(() => void fitThisWindow(width, Math.max(least, element.offsetHeight)).catch(() => {}));
    watch.observe(element);
    return () => watch.disconnect();
  }, [width, least]);
  return page;
}
