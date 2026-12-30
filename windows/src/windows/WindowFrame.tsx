import { useEffect, useState, type ReactNode } from "react";
import { closeThisWindow } from "../api/native";
import { isTauriRuntime } from "../api/connection";

/** Runs something on the window that shows this page. Outside the shell nothing happens. */
async function onWindow(act: (window: import("@tauri-apps/api/window").Window) => Promise<unknown>) {
  if (!isTauriRuntime()) return;
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  await act(getCurrentWindow());
}

/** Minimize, maximize and close, in the place and size of Windows. */
export function CaptionButtons({ canResize = true }: { canResize?: boolean }) {
  const [isMaximized, setIsMaximized] = useState(false);
  useEffect(() => {
    if (!canResize) return;
    let stop: (() => void) | undefined;
    let isOver = false;
    void onWindow(async (window) => {
      const read = async () => setIsMaximized(await window.isMaximized());
      await read();
      const unlisten = await window.onResized(read);
      if (isOver) unlisten();
      else stop = unlisten;
    });
    return () => {
      isOver = true;
      stop?.();
    };
  }, [canResize]);
  return (
    <div className="hg-win-controls" role="group" aria-label="Window">
      {canResize && (
        <>
          <button type="button" className="hg-win-btn" aria-label="Minimize" onClick={() => void onWindow((window) => window.minimize())}>
            <Glyph path="M 0.5 5 L 9.5 5" />
          </button>
          <button
            type="button"
            className="hg-win-btn"
            aria-label={isMaximized ? "Restore" : "Maximize"}
            onClick={() => void onWindow((window) => window.toggleMaximize())}
          >
            <Glyph path={isMaximized ? "M 0.5 2.5 H 7.5 V 9.5 H 0.5 Z M 2.5 2.5 V 0.5 H 9.5 V 7.5 H 7.5" : "M 0.5 0.5 H 9.5 V 9.5 H 0.5 Z"} />
          </button>
        </>
      )}
      <button type="button" className="hg-win-btn hg-win-btn-close" aria-label="Close" onClick={() => void closeThisWindow()}>
        <Glyph path="M 0.5 0.5 L 9.5 9.5 M 9.5 0.5 L 0.5 9.5" />
      </button>
    </div>
  );
}

function Glyph({ path }: { path: string }) {
  return (
    <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
      <path d={path} fill="none" stroke="currentColor" strokeWidth="1" />
    </svg>
  );
}

/**
 * A window with one size, such as Settings or About. Its upper edge drags it. With `title` it has
 * a title bar of its own, without one the page reaches up to the edge.
 */
export function FixedWindow({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <div className={`hg-fixed-window ${title ? "has-title" : ""}`}>
      <header data-tauri-drag-region>
        {title && <h1 data-tauri-drag-region>{title}</h1>}
        <CaptionButtons canResize={false} />
      </header>
      <main>{children}</main>
    </div>
  );
}
