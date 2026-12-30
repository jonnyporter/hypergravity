import { createContext, useContext, type ReactNode } from "react";
import { HGIconButton } from "./Icons";
import { useKeys } from "../state/keymap";
import { closeSide, win } from "../state/window";

/** Where a column stands in the window, so that its upper line leaves room for what lies over it. */
export interface Column {
  /** The list is not shown at its left, so the button that brings it back stands here. */
  isFirst: boolean;
  /** The window's own buttons lie over its right end. */
  isLast: boolean;
  /** An open panel left no room for the list. */
  givesUpList: boolean;
  /** A window for one session has no list at all. */
  isSingle: boolean;
}

export const ColumnContext = createContext<Column>({ isFirst: false, isLast: true, givesUpList: false, isSingle: false });

export function SidebarButton({ isOpen, onClick }: { isOpen: boolean; onClick: () => void }) {
  const keys = useKeys("sidebar");
  return <HGIconButton icon="sidebar" label={isOpen ? "Hide sidebar" : "Show sidebar"} shortcut={keys} onClick={onClick} />;
}

/**
 * The line at the top of the middle and of the side panel. It drags the window. Texts in it need
 * `data-tauri-drag-region` too, since the shell only looks at the element under the pointer.
 */
export function TopBar({ rule = true, height = 52, children }: { rule?: boolean; height?: number; children?: ReactNode }) {
  const column = useContext(ColumnContext);
  return (
    <header className={`hg-topbar ${rule ? "has-rule" : ""} ${column.isLast ? "is-last" : ""}`} style={{ minHeight: height }} data-tauri-drag-region>
      {column.isFirst && !column.isSingle && (
        <SidebarButton
          isOpen={false}
          onClick={() => {
            win.set({ showsSidebar: true });
            if (column.givesUpList) closeSide();
          }}
        />
      )}
      {children}
    </header>
  );
}

/** A page with a few words and nothing to do. */
export function PlainPage({ title, text, children }: { title: string; text: string; children?: ReactNode }) {
  return (
    <div className="hg-column-page">
      <TopBar rule={false} />
      <div className="hg-plain-page">
        <h1>{title}</h1>
        <p>{text}</p>
        {children}
      </div>
    </div>
  );
}
