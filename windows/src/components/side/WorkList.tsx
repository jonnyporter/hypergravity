import type { ReactNode } from "react";
import { MacLabel, RowText } from "../mac";
import type { PanelProps } from "./context";
import { WorkPage } from "./Page";
import { Computer } from "./words";

/** What an agent has to do in other apps, as it wrote it down. */
export function WorkList({ live: { computer } }: PanelProps) {
  const list = computer?.work_list;
  if (!list) return null;
  const open = list.items.filter((one) => one.state === "open");
  const now = computer.is_working ? open.splice(0, 1) : [];
  const group = (title: string, items: typeof open): ReactNode =>
    items.length > 0 && (
      <section className="side-todo-group">
        <MacLabel>{title}</MacLabel>
        {/* A skipped or failed one says why. */}
        {items.map((one, index) => (
          <RowText key={index} title={one.text} note={one.note} />
        ))}
      </section>
    );
  return (
    <WorkPage>
      <div className="side-todo">
        <p>{list.words}</p>
        {group(Computer.now, now)}
        {group(Computer.open, open)}
        {group(Computer.done, list.items.filter((one) => one.state !== "open"))}
      </div>
    </WorkPage>
  );
}
