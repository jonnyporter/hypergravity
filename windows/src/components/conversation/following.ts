import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";

/** The person wants to see as little movement as possible. */
export const isStill = (): boolean => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Whoever scrolls down gets caught this far before the end. */
const SLACK = 44;

/** Keeps a page at its end while it grows, and finds the way back there. `PageEnd` on the Mac. */
export class PageEnd {
  isFollowing = true;
  private isPaused = false;
  private page: HTMLElement | null = null;
  private last = { offset: 0, length: 0, height: 0 };
  private listeners = new Set<() => void>();
  /** What stood below the top edge before earlier lines were put above it. */
  private keptBelow: number | null = null;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };
  isAtEnd = (): boolean => this.isFollowing;

  attach(page: HTMLElement, column: HTMLElement): () => void {
    this.page = page;
    const watch = new ResizeObserver(() => this.resized());
    watch.observe(page);
    watch.observe(column);
    const moved = () => this.moved();
    page.addEventListener("scroll", moved, { passive: true });
    this.resized();
    return () => {
      watch.disconnect();
      page.removeEventListener("scroll", moved);
      this.page = null;
    };
  }

  go(isRolling: boolean): void {
    this.isPaused = false;
    this.follow(true);
    const page = this.page;
    if (!page) return;
    const end = page.scrollHeight - page.clientHeight;
    // From far up it starts close to the end, so that the way there is short.
    if (isRolling && end - page.scrollTop > page.clientHeight * 1.5) page.scrollTop = end - page.clientHeight;
    page.scrollTo({ top: end, behavior: isRolling ? "smooth" : "instant" });
  }

  /** Call it before earlier lines are added on top. What is being read stays where it is. */
  keepPlace(): void {
    if (this.page) this.keptBelow = this.page.scrollHeight - this.page.scrollTop;
  }

  /** For the way to a message further up: it does not stick to the end any more. */
  pause(): void {
    this.isPaused = true;
    this.follow(false);
  }

  private follow(isOn: boolean): void {
    if (this.isFollowing === isOn) return;
    this.isFollowing = isOn;
    this.listeners.forEach((listener) => listener());
  }

  private measure(page: HTMLElement) {
    return { offset: page.scrollTop, length: page.scrollHeight, height: page.clientHeight };
  }

  private moved(): void {
    const page = this.page;
    if (!page) return;
    const now = this.measure(page);
    const { last } = this;
    this.last = now;
    const [end, below] = [now.length - now.height, now.length - now.height - now.offset];
    // A page that got shorter moves by itself. That is nobody's wish.
    const isByHand = now.length === last.length && now.height === last.height;
    const isDown = now.offset > last.offset + 1;
    if (this.isPaused) {
      if (isByHand && end >= 10 && isDown && below <= SLACK) {
        this.isPaused = false;
        this.follow(true);
      }
    } else if (end < 10 || below <= 4) this.follow(true);
    else if (isByHand && now.offset < last.offset - 1) this.follow(false);
    else if (isByHand && isDown && below <= SLACK) this.follow(true);
  }

  private resized(): void {
    const page = this.page;
    if (!page) return;
    if (this.keptBelow !== null) {
      page.scrollTop = page.scrollHeight - this.keptBelow;
      this.keptBelow = null;
    } else if (this.isFollowing) page.scrollTop = page.scrollHeight - page.clientHeight;
    else if (page.scrollHeight - page.clientHeight < 10) {
      this.isPaused = false;
      this.follow(true);
    }
    this.last = this.measure(page);
  }
}

export function usePageEnd(): { end: PageEnd; isAtEnd: boolean; page: (element: HTMLElement | null) => void; column: (element: HTMLElement | null) => void } {
  const end = useRef<PageEnd>(null);
  end.current ??= new PageEnd();
  const parts = useRef<{ page: HTMLElement | null; column: HTMLElement | null; detach?: () => void }>({ page: null, column: null });
  const connect = useCallback((part: "page" | "column", element: HTMLElement | null) => {
    parts.current.detach?.();
    parts.current = { ...parts.current, detach: undefined, [part]: element };
    const { page, column } = parts.current;
    if (page && column) parts.current.detach = end.current!.attach(page, column);
  }, []);
  useEffect(() => () => parts.current.detach?.(), []);
  const page = useCallback((element: HTMLElement | null) => connect("page", element), [connect]);
  const column = useCallback((element: HTMLElement | null) => connect("column", element), [connect]);
  return { end: end.current, isAtEnd: useSyncExternalStore(end.current.subscribe, end.current.isAtEnd), page, column };
}

const PART = 60;
/** Above this it is cut back to the newest part, but only while someone is at the end. */
const LIMIT = 180;

/** How much of a long conversation is not on the page. It starts with the newest part. */
export const TranscriptPart = {
  of: (hidden: number | null, count: number): number => Math.min(hidden ?? Math.max(0, count - PART), Math.max(0, count - 1)),
  changed(hidden: number | null, count: number, isAtEnd: boolean): number | null {
    if (!count) return null;
    const now = this.of(hidden, count);
    return isAtEnd && count - now > LIMIT ? count - PART : now;
  },
  earlier(hidden: number | null, count: number): number {
    return Math.max(0, this.of(hidden, count) - PART);
  },
  reveal(hidden: number | null, count: number, index: number): number {
    return Math.min(this.of(hidden, count), Math.max(0, index));
  },
};
