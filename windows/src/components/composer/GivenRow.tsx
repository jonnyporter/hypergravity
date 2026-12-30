import { useEffect, useState } from "react";
import { given, type GivenState } from "../../state/given";
import { HGIcon, HGIconButton } from "../Icons";
import { names } from "../side/parts";
import type { GivenFile } from "./draft";
import "../../styles/composer.css";

export function bytes(size: number): string {
  if (size < 1000) return `${size} bytes`;
  const units = ["KB", "MB", "GB"];
  let value = size / 1000;
  let unit = 0;
  while (value >= 999.5 && unit < units.length - 1) {
    value /= 1000;
    unit += 1;
  }
  return `${value.toLocaleString("en-US", { maximumFractionDigits: value < 99.95 && unit > 0 ? 1 : 0 })} ${units[unit]}`;
}

function noteOf(file: GivenFile, state: GivenState | undefined): string {
  const kind = /\.([a-z0-9]{1,5})$/i.exec(file.name)?.[1].toUpperCase();
  const about = [kind, file.size > 0 ? bytes(file.size) : null].filter(Boolean).join(", ");
  if (state?.is === "sending") return `${Math.round(state.part * 100)}% of ${bytes(file.size)}`;
  if (state?.is === "failed") return "Not sent";
  return state?.is === "arrived" && state.hidesValues ? `${about}, secrets hidden` : about;
}

/** A document that goes along with a message: its name, what it is, and how far it is on its way. */
function GivenChip({ file, state, onRemove }: { file: GivenFile; state?: GivenState; onRemove?: () => void }) {
  // One that arrives at once doesn't count up first.
  const [isSlow, setIsSlow] = useState(false);
  const isSending = state?.is === "sending";
  useEffect(() => {
    setIsSlow(false);
    if (!isSending) return;
    const timer = window.setTimeout(() => setIsSlow(true), 400);
    return () => window.clearTimeout(timer);
  }, [isSending]);
  return (
    <span className={names("box-given", state?.is === "failed" && "is-failed", !onRemove && "is-sent")} title={file.name}>
      <HGIcon name="file" size={18} color="var(--hg-muted)" />
      <span>
        <b>{file.name}</b>
        <small>{noteOf(file, isSending && !isSlow ? undefined : state)}</small>
      </span>
      {onRemove && <HGIconButton icon="close" size={14} boxSize={26} label={`Remove ${file.name}`} onClick={onRemove} />}
    </span>
  );
}

/** All documents of a message side by side, and why one of them doesn't get there. */
export function GivenRow({ files, onRemove }: { files: GivenFile[]; onRemove?: (file: GivenFile) => void }) {
  const states = given.use((now) => now.states);
  if (!files.length) return null;
  const failed = files.map((file) => states[file.id]).find((state) => state?.is === "failed");
  return (
    <div className="box-given-row">
      <div>
        {files.map((file) => <GivenChip key={file.id} file={file} state={states[file.id]} onRemove={onRemove && (() => onRemove(file))} />)}
      </div>
      {failed?.is === "failed" && <p>{failed.why}</p>}
    </div>
  );
}
