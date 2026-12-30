import type { ReactNode } from "react";
import { outdented } from "./lines";

/** A line above a file: what happened to it, and what can be done about it. */
export function FileNotice({ text, isBad = false, lines = [], children }: { text: string; isBad?: boolean; lines?: string[]; children?: ReactNode }) {
  return (
    <div className="side-notice" role={isBad ? "alert" : "status"}>
      <div>
        <span className={isBad ? "is-bad" : undefined}>{text}</span>
        {children && <span className="side-notice-buttons">{children}</span>}
      </div>
      {lines.length > 0 && <pre>{outdented(lines.slice(0, 4)).join("\n") + (lines.length > 4 ? "\n…" : "")}</pre>}
    </div>
  );
}
