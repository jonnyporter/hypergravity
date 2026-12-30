import { useId, useRef, type ButtonHTMLAttributes, type InputHTMLAttributes, type KeyboardEvent, type ReactNode } from "react";
import { HGIcon, HGIconButton, StatusMark, type IconName } from "../Icons";
import "../../styles/rules.css";

/** The controls that the pages of the rules share with the phone, at the sizes of `Buttons.swift` and `Rows.swift`. */

const names = (...all: Array<string | false | null | undefined>) => all.filter(Boolean).join(" ");
type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement>;

export function BigPill({ look = "outlined", height = 44, fills = false, icon, className, children, style, ...rest }: ButtonProps & { look?: "filled" | "outlined" | "removing"; height?: number; fills?: boolean; icon?: IconName }) {
  return (
    <button type="button" {...rest} className={names("rl-pill", `is-${look}`, fills && "fills", (fills || height > 44) && "is-large", className)} style={{ ...style, minHeight: height }}>
      {icon && <HGIcon name={icon} size={16} inset={look !== "outlined"} />}
      {children}
    </button>
  );
}

/** Words that can be clicked, 44 high. */
export function Link({ tone = "muted", strong = false, icon, className, children, ...rest }: ButtonProps & { tone?: "muted" | "ink" | "accent" | "bad"; strong?: boolean; icon?: IconName }) {
  return (
    <button type="button" {...rest} className={names("rl-link", `is-${tone}`, strong && "is-strong", className)}>
      {icon && <HGIcon name={icon} size={16} />}
      {children}
    </button>
  );
}

export function BigSwitch({ label, isOn, onChange, disabled, children }: { label?: string; isOn: boolean; onChange: (isOn: boolean) => void; disabled?: boolean; children?: ReactNode }) {
  return (
    <button type="button" role="switch" aria-checked={isOn} aria-label={label} disabled={disabled} className="rl-switch" onClick={() => onChange(!isOn)}>
      {children && <span className="rl-switch-words">{children}</span>}
      <span className={names("rl-switch-body", isOn && "is-on")} aria-hidden="true" />
    </button>
  );
}

export function SectionLabel({ children }: { children: ReactNode }) {
  return <h3 className="rl-label">{children}</h3>;
}

export function NoteBox({ children }: { children: ReactNode }) {
  return (
    <div className="rl-note-box">
      <p className="rl-small">{children}</p>
    </div>
  );
}

export function Line() {
  return <div className="rl-line" aria-hidden="true" />;
}

export function Waiting({ children }: { children: string }) {
  return (
    <div className="rl-waiting" role="status">
      <StatusMark kind="working" size={18} working />
      <p className="rl-body is-muted">{children}</p>
    </div>
  );
}

/** A few choices over the whole width. Arrow keys go from one to the next. */
export function SegmentRow<T extends string>({ label, options, value, onChange, mono = false, disabled = false }: { label: string; options: ReadonlyArray<readonly [T, string]>; value: T; onChange: (value: T) => void; mono?: boolean; disabled?: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const onKeyDown = (event: KeyboardEvent) => {
    const by = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!by) return;
    event.preventDefault();
    const next = (options.findIndex(([one]) => one === value) + by + options.length) % options.length;
    onChange(options[next][0]);
    box.current?.querySelectorAll("button")[next]?.focus();
  };
  return (
    <div ref={box} role="radiogroup" aria-label={label} className={names("rl-segments", mono && "is-mono")} onKeyDown={onKeyDown}>
      {options.map(([one, title]) => (
        <button key={one} type="button" role="radio" aria-checked={one === value} tabIndex={one === value ? 0 : -1} disabled={disabled} onClick={() => onChange(one)}>
          {title}
        </button>
      ))}
    </div>
  );
}

export function TextLine({ label, value, onChange, mono = false, hint, ...rest }: Omit<InputHTMLAttributes<HTMLInputElement>, "onChange" | "value"> & { label: string; value: string; onChange: (value: string) => void; mono?: boolean; hint?: string }) {
  const id = useId();
  return (
    <div className="rl-field">
      <label className="rl-label" htmlFor={id}>
        {label}
      </label>
      <input {...rest} id={id} type="text" value={value} placeholder={hint ?? label} autoComplete="off" spellCheck={false} className={names("rl-input", mono && "is-mono")} onChange={(event) => onChange(event.target.value)} />
    </div>
  );
}

export function NumberLine({ label, value, onChange }: { label: string; value: number; onChange: (value: number) => void }) {
  return (
    <TextLine
      label={label}
      mono
      inputMode="numeric"
      value={String(value)}
      onChange={(text) => {
        const digits = text.replace(/\D/g, "");
        if (digits) onChange(Number(digits));
      }}
    />
  );
}

/** Code that keeps its lines and scrolls in both directions. */
export function MonoBlock({ children }: { children: string }) {
  return (
    <pre className="rl-code" tabIndex={0}>
      {children}
    </pre>
  );
}

export function BackButton({ onClick }: { onClick: () => void }) {
  return <HGIconButton icon="back" label="Rules" className="rl-back" onClick={onClick} />;
}
