import { useEffect, useRef, useState, type RefObject } from "react";
import { isTauriRuntime } from "../../api/connection";

/** Where files may be let go. What is let go elsewhere in the window can only be a folder to work in. */
export const DROP_ZONE = "[data-takes-files]";

interface Drop {
  type: "enter" | "over" | "drop" | "leave";
  paths?: string[];
  position?: { x: number; y: number };
}

function onDrag(take: (drop: Drop, zone: Element | null) => void): () => void {
  if (!isTauriRuntime()) return () => {};
  let stop: (() => void) | undefined;
  let isGone = false;
  void import("@tauri-apps/api/webview").then(({ getCurrentWebview }) =>
    getCurrentWebview().onDragDropEvent(({ payload }) => {
      const { position } = payload as Drop;
      const at = position && document.elementFromPoint(position.x / window.devicePixelRatio, position.y / window.devicePixelRatio);
      take(payload as Drop, at?.closest(DROP_ZONE) ?? null);
    })
  ).then((end) => (isGone ? end() : (stop = end))).catch(() => {});
  return () => {
    isGone = true;
    stop?.();
  };
}

/** Files that somebody lets go over the place that this box belongs to. True while something is held over it. */
export function useDroppedPaths(box: RefObject<HTMLElement | null>, onPaths: (paths: string[]) => void): boolean {
  const [isHeld, setIsHeld] = useState(false);
  const latest = useRef(onPaths);
  latest.current = onPaths;
  useEffect(
    () =>
      onDrag(({ type, paths }, zone) => {
        const isHere = Boolean(box.current && zone?.contains(box.current)) && !document.querySelector("[role=dialog], dialog[open]");
        setIsHeld(isHere && (type === "enter" || type === "over"));
        if (isHere && type === "drop" && paths?.length) latest.current(paths);
      }),
    [box]
  );
  return isHeld;
}

/** What is let go where no file belongs. */
export function onDroppedElsewhere(take: (paths: string[]) => void): () => void {
  return onDrag(({ type, paths }, zone) => {
    if (type === "drop" && !zone && paths?.length) take(paths);
  });
}
