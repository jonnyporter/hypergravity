import { useEffect, useId, useLayoutEffect, useRef, useState, type InputHTMLAttributes, type ReactNode } from "react";
import { pickFolder } from "../../../api/client";
import { useApp } from "../../../state/app";
import { Pill } from "../../mac";
import "../../../styles/pc-tools.css";
import { PROJECT_EXAMPLE, type ScopeForm } from "./forms";
import { shortPath } from "./model";

export const LOOKING = "Checking MCP servers and skills";
export const SCOPES = [{ value: "global", title: "Global" }, { value: "project", title: "Project" }] as const;

/** A quarter of a ring that goes round once in 1.6 seconds. Without motion it stands still. */
export function TurningArc({ size }: { size: number }) {
  return (
    <svg className="pt-arc" width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
      <circle cx={size / 2} cy={size / 2} r={size / 2 - 0.75} />
      <circle cx={size / 2} cy={size / 2} r={size / 2 - 0.75} pathLength={4} strokeDasharray="1 3" />
    </svg>
  );
}

export function NoteBox({ children, isBad = false }: { children: ReactNode; isBad?: boolean }) {
  return <p className={`pt-note-box ${isBad ? "is-bad" : ""}`}>{children}</p>;
}

/** Fills the page where there is nothing else to show. */
export function PageMessage({ children, isLooking = false }: { children: ReactNode; isLooking?: boolean }) {
  return (
    <div className={`pt-message ${isLooking ? "is-looking" : ""}`} role="status">
      {isLooking && <TurningArc size={14} />}
      <p>{children}</p>
    </div>
  );
}

/** A letter of the small code type. */
const LETTER = 7.2;

/** One line of code that loses its middle where there is no room, so that its beginning and its end stay. */
export function PathLine({ text }: { text: string }) {
  const line = useRef<HTMLSpanElement>(null);
  const [room, setRoom] = useState(text.length);
  useLayoutEffect(() => {
    const read = () => setRoom(Math.floor((line.current?.clientWidth ?? 0) / LETTER));
    read();
    const watch = new ResizeObserver(read);
    if (line.current) watch.observe(line.current);
    return () => watch.disconnect();
  }, []);
  const isCut = text.length > room;
  const end = Math.max(0, Math.floor((room - 1) / 2));
  return (
    <span
      ref={line}
      className="pt-path"
      title={isCut ? text : undefined}
      aria-label={isCut ? text : undefined}
      onCopy={(event) => {
        if (!isCut) return;
        event.clipboardData.setData("text/plain", text);
        event.preventDefault();
      }}
    >
      {isCut ? `${text.slice(0, Math.max(0, room - 1 - end))}…${text.slice(text.length - end)}` : text}
    </span>
  );
}

export function FieldLabel({ children, trailing, id }: { children: ReactNode; trailing?: ReactNode; id?: string }) {
  return (
    <div className="pt-field-label">
      {id ? <label htmlFor={id}>{children}</label> : <span>{children}</span>}
      {trailing}
    </div>
  );
}

interface TextFieldProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "onChange" | "value"> {
  label: string;
  value: string;
  onChange: (value: string) => void;
  /** Stands above the field. Without it the label is only read out. */
  isLabeled?: boolean;
  trailing?: ReactNode;
}

/** A field on the ground of code. It is a little higher in a sheet than on a page. */
export function TextField({ label, value, onChange, isLabeled = true, trailing, className = "", ...rest }: TextFieldProps) {
  const id = useId();
  return (
    <div className="pt-field">
      {isLabeled && <FieldLabel id={id} trailing={trailing}>{label}</FieldLabel>}
      <input
        id={id}
        type="text"
        autoComplete="off"
        spellCheck={false}
        aria-label={isLabeled ? undefined : label}
        {...rest}
        className={`pt-input ${className}`}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}

/** Two to four lines, then it scrolls. */
export function LinesField({ label, value, placeholder, onChange }: { label: string; value: string; placeholder: string; onChange: (value: string) => void }) {
  const id = useId();
  return (
    <div className="pt-field">
      <FieldLabel id={id}>{label}</FieldLabel>
      <textarea id={id} className="pt-input" rows={2} spellCheck={false} placeholder={placeholder} value={value} onChange={(event) => onChange(event.target.value)} />
    </div>
  );
}

export async function chooseFolder(take: (path: string) => void): Promise<void> {
  const path = await pickFolder();
  if (path) take(path);
}

/** The first folder can change here. The others only stand below it. */
export function ProjectField({ form, onChange, disabled, isLabeled = true }: { form: ScopeForm; onChange: (project: string) => void; disabled: boolean; isLabeled?: boolean }) {
  return (
    <div className="pt-folders">
      <div className="pt-beside">
        <TextField label="Project folder" isLabeled={isLabeled} placeholder={PROJECT_EXAMPLE} value={form.project} disabled={disabled} onChange={onChange} />
        <Pill small className={isLabeled ? "pt-below-label" : ""} disabled={disabled} onClick={() => void chooseFolder(onChange)}>Choose</Pill>
      </div>
      {form.others.map((path) => <PathLine key={path} text={shortPath(path)} />)}
    </div>
  );
}

/** A sheet opens with the focus in its first field, not on what stands above it. */
export function useFirstField() {
  const fields = useRef<HTMLDivElement>(null);
  useEffect(() => fields.current?.querySelector<HTMLElement>("input, textarea")?.focus(), []);
  return fields;
}

/** Reads it when the page opens and again once the helper is back. Esc leads back to the list. */
export function useDetail(load: () => void, back: () => void): void {
  const isConnected = useApp((state) => state.isConnected);
  useEffect(() => {
    if (isConnected) load();
  }, [isConnected]);
  useKeys((event) => {
    if (event.key !== "Escape") return;
    event.preventDefault();
    back();
  });
}

/** Keys for the page, unless something above it is open or another part of the window has the focus. */
export function useKeys(onKey: (event: KeyboardEvent) => void): void {
  useEffect(() => {
    const hear = (event: KeyboardEvent) => {
      const from = event.target as Element;
      if (event.defaultPrevented || document.querySelector("dialog[open], [data-popover]")) return;
      if (from === document.body || from.closest(".hg-column-middle")) onKey(event);
    };
    document.addEventListener("keydown", hear);
    return () => document.removeEventListener("keydown", hear);
  });
}
