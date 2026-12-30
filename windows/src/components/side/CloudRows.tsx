import { useState } from "react";
import { useApp } from "../../state/app";
import { askSure } from "../../state/window";
import { HGIcon, HGIconButton } from "../Icons";
import { Menu } from "../mac";
import { CloudPage } from "./CloudPage";
import { forget, statusOf, useCloud, type CloudReceipt } from "./cloud";
import { Cloud } from "./words";
import "../../styles/side.css";

/** The sessions in Claude’s cloud of one folder, or of every folder that the list does not show already. */
export function CloudRows({ folder, excluding = [] }: { folder?: string; excluding?: string[] }) {
  const rows = useCloud(useApp((now) => now.isConnected));
  const [open, setOpen] = useState<{ folder: string; item: CloudReceipt } | null>(null);
  const [menu, setMenu] = useState<{ x: number; y: number; item: CloudReceipt } | null>(null);
  const folders = folder ? [folder] : Object.keys(rows).filter((one) => !excluding.includes(one));
  const nameOf = (item: CloudReceipt) => item.messages[0] ?? Cloud.cloud;
  const askToForget = (item: CloudReceipt) =>
    askSure({ title: Cloud.forgetTitle, body: "", facts: { facts: [nameOf(item), Cloud.forgetDetail] }, confirmLabel: Cloud.forget, onConfirm: () => forget(item.id) });
  return (
    <>
      {folders.map((path) => (
        <div key={path} className="side-cloud-rows">
          {!folder && rows[path] && <h3>{path.split(/[\\/]/).findLast(Boolean)}</h3>}
          {rows[path]?.map((item) => (
            <div
              key={item.id}
              className="side-cloud-row"
              onContextMenu={(event) => {
                event.preventDefault();
                setMenu({ x: event.clientX, y: event.clientY, item });
              }}
            >
              <button type="button" onClick={() => setOpen({ folder: path, item })}>
                <HGIcon name="cloud" size={16} />
                <span>
                  <b>{nameOf(item)}</b>
                  <small>{statusOf(item)}</small>
                </span>
              </button>
              <HGIconButton icon="trash" label={`${Cloud.forget}, ${nameOf(item)}`} onClick={() => askToForget(item)} />
            </div>
          ))}
        </div>
      ))}
      <Menu at={menu} onClose={() => setMenu(null)} entries={menu ? [{ title: Cloud.forget, icon: "trash", onChoose: () => askToForget(menu.item) }] : []} />
      {open && <CloudPage folder={open.folder} item={open.item} onClose={() => setOpen(null)} />}
    </>
  );
}
