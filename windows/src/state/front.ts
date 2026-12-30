import { preferences } from "./preferences";
import { sessionOf, win } from "./window";

/**
 * Which session the person looks at, over all windows of the app. Each window tells the others, and
 * the main one uses it for notifications and presence.
 */
export interface Front {
  isActive: boolean;
  session: string | null;
}

const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("hypergravity.front");
const listeners = new Set<() => void>();
let front: Front = { isActive: false, session: null };
let mine: Front = front;
/** The browser of the preview is a window of its own. While somebody types there, this page has no focus. */
let previewHasKeys = false;
let lookAgain: (() => void) | null = null;

export function previewTookKeys(has: boolean): void {
  previewHasKeys = has;
  lookAgain?.();
}

function set(next: Front): void {
  if (next.isActive === front.isActive && next.session === front.session) return;
  front = next;
  listeners.forEach((listener) => listener());
}

channel?.addEventListener("message", (event: MessageEvent<Front>) => {
  // A window that lost the focus only speaks for itself.
  if (event.data.isActive || !mine.isActive) set(event.data);
});

export const inFront = (): Front => front;

export function onFront(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Tells for as long as this window is there. Returns what ends it. */
export function followFront(): () => void {
  const look = () => {
    const isActive = (document.hasFocus() || previewHasKeys) && document.visibilityState === "visible";
    const next: Front = { isActive, session: isActive ? sessionOf(win.get()) : null };
    if (next.isActive === mine.isActive && next.session === mine.session) return;
    mine = next;
    set(next);
    channel?.postMessage(next);
  };
  lookAgain = look;
  const stop = win.subscribe(look);
  window.addEventListener("focus", look);
  window.addEventListener("blur", look);
  document.addEventListener("visibilitychange", look);
  look();
  return () => {
    stop();
    window.removeEventListener("focus", look);
    window.removeEventListener("blur", look);
    document.removeEventListener("visibilitychange", look);
  };
}

/** The phone stays quiet only while this computer itself can say that something waits. */
export const canAlertHere = (): boolean => preferences().notificationsMode !== "off";
