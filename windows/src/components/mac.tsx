import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type CSSProperties,
  type InputHTMLAttributes,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import { HGIcon, HGIconButton, type IconName } from "./Icons";
import "../styles/mac.css";

/**
 * The controls of the Mac app at the sizes of the Mac app: `MacStyles.swift`, `MacParts.swift`
 * and `Buttons.swift`. Use these on every screen instead of a style of its own.
 */

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement>;
const names = (...all: Array<string | false | null | undefined>) => all.filter(Boolean).join(" ");

export interface PillProps extends ButtonProps {
  /** At most one filled pill on a screen. */
  filled?: boolean;
  /** It takes something away. */
  removes?: boolean;
  /** 28 instead of 32 high. */
  small?: boolean;
  icon?: IconName;
}

export function Pill({ filled = false, removes = false, small = false, icon, className, children, type = "button", ...rest }: PillProps) {
  return (
    <button {...rest} type={type} className={names("mac-pill", filled && "is-filled", removes && "is-removing", small && "is-small", className)}>
      {icon && <HGIcon name={icon} size={16} inset={filled || removes} />}
      {children}
    </button>
  );
}

export interface QuietProps extends ButtonProps {
  tone?: "muted" | "dim" | "ink" | "accent" | "bad";
  icon?: IconName;
  /** 14 instead of 13. */
  row?: boolean;
}

/** Words that can be clicked, in the height of a line of controls. */
export function Quiet({ tone = "muted", icon, row = false, className, children, type = "button", ...rest }: QuietProps) {
  return (
    <button {...rest} type={type} className={names("mac-quiet", `is-${tone}`, row && "is-row", className)}>
      {icon && <HGIcon name={icon} size={16} />}
      {children}
    </button>
  );
}

export function Rule({ style }: { style?: CSSProperties }) {
  return <div className="mac-rule" style={style} aria-hidden="true" />;
}

/** The quiet line above a group. */
export function MacLabel({ children, trailing, style }: { children: ReactNode; trailing?: ReactNode; style?: CSSProperties }) {
  return (
    <div className="mac-label" style={style}>
      <h3>{children}</h3>
      {trailing != null && <span>{trailing}</span>}
    </div>
  );
}

export function RowText({ title, note, strong = false, tone }: { title: ReactNode; note?: ReactNode; strong?: boolean; tone?: "bad" | "muted" }) {
  return (
    <span className="mac-row-text">
      <span className={names("mac-row-title", strong && "is-strong", tone && `is-${tone}`)}>{title}</span>
      {note != null && note !== "" && <span className="mac-row-note">{note}</span>}
    </span>
  );
}

export interface SwitchRowProps {
  title: ReactNode;
  note?: ReactNode;
  isOn: boolean;
  onChange: (isOn: boolean) => void;
  rule?: boolean;
  disabled?: boolean;
}

export function SwitchRow({ title, note, isOn, onChange, rule = true, disabled = false }: SwitchRowProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={isOn}
      disabled={disabled}
      className={names("mac-switch-row", rule && "has-rule")}
      onClick={() => onChange(!isOn)}
    >
      <RowText title={title} note={note} />
      <span className={names("mac-switch", isOn && "is-on")} aria-hidden="true">
        <span />
      </span>
    </button>
  );
}

/** A switch alone, where its words stand elsewhere. */
export function Switch({ label, isOn, onChange, disabled = false }: { label: string; isOn: boolean; onChange: (isOn: boolean) => void; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={isOn} aria-label={label} disabled={disabled} className={names("mac-switch", isOn && "is-on")} onClick={() => onChange(!isOn)}>
      <span />
    </button>
  );
}

export function ChoiceMark({ isOn, size = 14 }: { isOn: boolean; size?: number }) {
  return <span className={names("mac-choice-mark", isOn && "is-on")} style={{ width: size, height: size }} aria-hidden="true" />;
}

export interface ChoiceRowProps {
  title: ReactNode;
  note?: ReactNode;
  isOn: boolean;
  onChoose: () => void;
  trailing?: ReactNode;
  mono?: boolean;
  rule?: boolean;
  disabled?: boolean;
}

/** One of several, with a mark that fills when it is chosen. */
export function ChoiceRow({ title, note, isOn, onChoose, trailing, mono = true, rule = true, disabled = false }: ChoiceRowProps) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={isOn}
      disabled={disabled}
      className={names("mac-choice-row", rule && "has-rule", note != null && "has-note")}
      onClick={onChoose}
    >
      <ChoiceMark isOn={isOn} />
      <RowText title={title} note={note} strong={isOn} />
      {trailing != null && <span className={names("mac-trailing", mono && "is-mono")}>{trailing}</span>}
    </button>
  );
}

export interface LinkRowProps {
  title: ReactNode;
  note?: ReactNode;
  trailing?: ReactNode;
  onOpen?: () => void;
  rule?: boolean;
  disabled?: boolean;
}

/** Leads somewhere: a title, what is set there now, an arrow. */
export function LinkRow({ title, note, trailing, onOpen, rule = true, disabled = false }: LinkRowProps) {
  return (
    <button type="button" disabled={disabled} className={names("mac-link-row", rule && "has-rule", note != null && "has-note")} onClick={onOpen}>
      <RowText title={title} note={note} />
      {trailing != null && <span className="mac-trailing">{trailing}</span>}
      <Chevron />
    </button>
  );
}

/** A line of a page with its controls at the right. */
export function Row({ title, note, children, rule = true, tone }: { title: ReactNode; note?: ReactNode; children?: ReactNode; rule?: boolean; tone?: "bad" | "muted" }) {
  return (
    <div className={names("mac-row", rule && "has-rule")}>
      <RowText title={title} note={note} tone={tone} />
      {children != null && <span className="mac-row-controls">{children}</span>}
    </div>
  );
}

export function Chevron({ to = "forward", width = 6 }: { to?: "back" | "forward" | "down" | "up"; width?: number }) {
  const upright = to === "down" || to === "up";
  const [w, h] = upright ? [width, width / 2] : [width, width * 2];
  const path = {
    back: `M ${w} 0 L 0 ${h / 2} L ${w} ${h}`,
    forward: `M 0 0 L ${w} ${h / 2} L 0 ${h}`,
    down: `M 0 0 L ${w / 2} ${h} L ${w} 0`,
    up: `M 0 ${h} L ${w / 2} 0 L ${w} ${h}`,
  }[to];
  return (
    <svg className="mac-chevron" width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true">
      <path d={path} fill="none" stroke="currentColor" strokeWidth={upright ? 1.5 : 1.6} strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export interface SegmentsProps<T extends string | number> {
  label: string;
  options: ReadonlyArray<{ value: T; title: ReactNode }>;
  value: T;
  onChange: (value: T) => void;
  mono?: boolean;
  /** 28 on a page of the Mac, 24 in a panel. */
  height?: number;
  disabled?: boolean;
}

/** A few short choices side by side. Arrow keys go from one to the next. */
export function Segments<T extends string | number>({ label, options, value, onChange, mono = false, height = 28, disabled = false }: SegmentsProps<T>) {
  const box = useRef<HTMLDivElement>(null);
  const onKeyDown = (event: ReactKeyboardEvent) => {
    const by = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!by) return;
    event.preventDefault();
    const next = (options.findIndex((one) => one.value === value) + by + options.length) % options.length;
    onChange(options[next].value);
    box.current?.querySelectorAll("button")[next]?.focus();
  };
  return (
    <div ref={box} role="radiogroup" aria-label={label} className={names("mac-segments", mono && "is-mono")} onKeyDown={onKeyDown}>
      {options.map((one) => (
        <button
          key={one.value}
          type="button"
          role="radio"
          aria-checked={one.value === value}
          tabIndex={one.value === value ? 0 : -1}
          disabled={disabled}
          style={{ minHeight: height }}
          onClick={() => onChange(one.value)}
        >
          {one.title}
        </button>
      ))}
    </div>
  );
}

export interface FieldProps extends InputHTMLAttributes<HTMLInputElement> {
  mono?: boolean;
  inputRef?: RefObject<HTMLInputElement | null>;
}

export function Field({ mono = false, className, inputRef, ...rest }: FieldProps) {
  return <input ref={inputRef} type="text" autoComplete="off" spellCheck={false} {...rest} className={names("mac-field", mono && "is-mono", className)} />;
}

/** What went wrong, or `isNote` for something that is only said, with a cross that takes it away. */
export function ProblemLine({ text, isNote = false, onClose }: { text: string; isNote?: boolean; onClose?: () => void }) {
  return (
    <div className={names("mac-problem", isNote && "is-note")} role={isNote ? "status" : "alert"}>
      <span>{text}</span>
      {onClose && <HGIconButton icon="close" label="Dismiss" onClick={onClose} />}
    </div>
  );
}

/** A page of a window: it scrolls, with a margin of 28 around it. */
export function PageScroll({ children, padding = 28, className }: { children: ReactNode; padding?: number | string; className?: string }) {
  return (
    <div className={names("mac-page", className)}>
      <div style={{ padding }}>{children}</div>
    </div>
  );
}

// Panels that open from a button

interface Spot {
  left: number;
  top?: number;
  bottom?: number;
  maxHeight: number;
}

export interface PopoverProps {
  /** The button that it opens from. */
  anchor: HTMLElement | null;
  open: boolean;
  onClose: () => void;
  width?: number;
  /** Which side of the button it lines up with. */
  align?: "start" | "center" | "end";
  prefer?: "below" | "above";
  /** The page brings its own margins. */
  bare?: boolean;
  label?: string;
  children: ReactNode;
}

/** Opens above or below its button, wherever there is room, and closes on a click elsewhere or Esc. */
export function Popover({ anchor, open, onClose, width = 320, align = "start", prefer = "below", bare = false, label, children }: PopoverProps) {
  const box = useRef<HTMLDivElement>(null);
  const [spot, setSpot] = useState<Spot | null>(null);

  const place = useCallback(() => {
    if (!anchor || !box.current) return;
    const at = anchor.getBoundingClientRect();
    const edge = 8;
    const gap = 6;
    const height = box.current.scrollHeight;
    const below = window.innerHeight - at.bottom - gap - edge;
    const above = at.top - gap - edge;
    const goesBelow = prefer === "below" ? height <= below || below >= above : !(height <= above || above >= below);
    const wanted = align === "start" ? at.left : align === "end" ? at.right - width : (at.left + at.right - width) / 2;
    const left = Math.max(edge, Math.min(wanted, window.innerWidth - width - edge));
    setSpot(goesBelow ? { left, top: at.bottom + gap, maxHeight: below } : { left, bottom: window.innerHeight - at.top + gap, maxHeight: above });
  }, [align, anchor, prefer, width]);

  useLayoutEffect(() => {
    if (!open) {
      setSpot(null);
      return;
    }
    place();
    const watch = new ResizeObserver(place);
    if (box.current?.firstElementChild) watch.observe(box.current.firstElementChild);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      watch.disconnect();
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, place]);

  useEffect(() => {
    if (!open) return;
    const before = document.activeElement as HTMLElement | null;
    const first = box.current?.querySelector<HTMLElement>("[autofocus], [data-autofocus], [aria-checked=true], button, input");
    first?.focus({ preventScroll: true });
    const onPointer = (event: PointerEvent) => {
      const target = event.target as Node;
      if (box.current?.contains(target) || anchor?.contains(target)) return;
      // A panel that opened from this one belongs to it.
      if (target instanceof Element && target.closest("[data-popover]") && !box.current?.closest("[data-popover]")?.contains(target)) {
        const all = [...document.querySelectorAll("[data-popover]")];
        const mine = box.current ? all.indexOf(box.current) : -1;
        if (all.indexOf(target.closest("[data-popover]")!) > mine) return;
      }
      onClose();
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      const all = document.querySelectorAll("[data-popover]");
      if (all[all.length - 1] !== box.current) return;
      event.preventDefault();
      event.stopPropagation();
      onClose();
      before?.focus({ preventScroll: true });
    };
    document.addEventListener("pointerdown", onPointer, true);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("pointerdown", onPointer, true);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [anchor, onClose, open]);

  if (!open) return null;
  return createPortal(
    <div
      ref={box}
      data-popover
      role="dialog"
      aria-label={label}
      className="mac-popover"
      style={{ width, ...(spot ?? { left: 0, top: 0, visibility: "hidden" as const }) }}
    >
      <div className={bare ? undefined : "mac-popover-page"}>{children}</div>
    </div>,
    document.body
  );
}

export type MenuEntry =
  | {
      title: string;
      onChoose: () => void;
      icon?: IconName;
      keys?: string;
      isOn?: boolean;
      removes?: boolean;
      disabled?: boolean;
      /** Opens these beside it instead. */
      entries?: MenuEntry[];
    }
  | "line";

function Submenu({ entries, onBack, onClose }: { entries: MenuEntry[]; onBack: () => void; onClose: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [goesLeft, setGoesLeft] = useState(false);
  useLayoutEffect(() => {
    if (box.current && box.current.getBoundingClientRect().right > window.innerWidth - 8) setGoesLeft(true);
  }, []);
  const onKeyDown = (event: ReactKeyboardEvent) => {
    event.stopPropagation();
    event.preventDefault();
    if (event.key === "Escape") return onClose();
    const items = [...(box.current?.querySelectorAll("button") ?? [])];
    const now = items.indexOf(document.activeElement as HTMLButtonElement);
    if (event.key === "ArrowLeft") {
      (box.current?.previousElementSibling as HTMLElement | null)?.focus();
      onBack();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      items[(now + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length]?.focus();
    } else if (event.key === "Enter" || event.key === " ") {
      items[now]?.click();
    }
  };
  return (
    <div ref={box} role="menu" className={names("mac-menu", goesLeft && "goes-left")} onKeyDown={onKeyDown}>
      {entries.map((entry, index) =>
        entry === "line" ? (
          <Rule key={index} />
        ) : (
          <button
            key={index}
            type="button"
            role="menuitem"
            autoFocus={index === 0}
            disabled={entry.disabled}
            onPointerEnter={(event) => event.currentTarget.focus({ preventScroll: true })}
            onClick={() => {
              onClose();
              entry.onChoose();
            }}
          >
            {entry.icon && <HGIcon name={entry.icon} size={16} />}
            <span>{entry.title}</span>
          </button>
        )
      )}
    </div>
  );
}

/** A list of actions at a point: the right-click menu, or the one of a button with dots. */
export function Menu({ at, entries, onClose }: { at: { x: number; y: number } | null; entries: MenuEntry[]; onClose: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState<number | null>(null);
  useEffect(() => setOpen(null), [at]);
  const [spot, setSpot] = useState<{ left: number; top: number } | null>(null);

  useLayoutEffect(() => {
    if (!at || !box.current) {
      setSpot(null);
      return;
    }
    const size = box.current.getBoundingClientRect();
    setSpot({
      left: Math.max(8, Math.min(at.x, window.innerWidth - size.width - 8)),
      top: at.y + size.height + 8 > window.innerHeight ? Math.max(8, at.y - size.height) : at.y,
    });
    box.current.focus({ preventScroll: true });
  }, [at]);

  useEffect(() => {
    if (!at) return;
    const before = document.activeElement as HTMLElement | null;
    const close = (event: Event) => {
      if (event.type === "pointerdown" && event.target instanceof Element && event.target.closest(".mac-menu")) return;
      onClose();
    };
    document.addEventListener("pointerdown", close, true);
    window.addEventListener("blur", close);
    window.addEventListener("resize", close);
    return () => {
      document.removeEventListener("pointerdown", close, true);
      window.removeEventListener("blur", close);
      window.removeEventListener("resize", close);
      if (before?.isConnected) before.focus({ preventScroll: true });
    };
  }, [at, onClose]);

  if (!at) return null;
  const onKeyDown = (event: ReactKeyboardEvent) => {
    event.stopPropagation();
    if (event.key === "Escape" || event.key === "Tab") {
      event.preventDefault();
      return onClose();
    }
    const items = [...(box.current?.querySelectorAll<HTMLButtonElement>(":scope > button:not(:disabled), :scope > .mac-submenu > button") ?? [])];
    if (event.key === "ArrowRight" && document.activeElement?.getAttribute("aria-haspopup")) {
      event.preventDefault();
      return (document.activeElement as HTMLButtonElement).click();
    }
    const now = items.indexOf(document.activeElement as HTMLButtonElement);
    const next = { ArrowDown: now + 1, ArrowUp: now < 0 ? items.length - 1 : now - 1, Home: 0, End: items.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    items[(next + items.length) % items.length]?.focus();
  };
  return createPortal(
    <div
      ref={box}
      data-popover
      role="menu"
      tabIndex={-1}
      className="mac-menu"
      style={spot ?? { left: 0, top: 0, visibility: "hidden" }}
      onKeyDown={onKeyDown}
      onContextMenu={(event) => event.preventDefault()}
    >
      {entries.map((entry, index) => {
        if (entry === "line") return <Rule key={index} />;
        const words = (
          <>
            {entry.isOn !== undefined && <span className="mac-menu-check">{entry.isOn && <HGIcon name="check" size={12} />}</span>}
            {entry.icon && <HGIcon name={entry.icon} size={16} />}
            <span>{entry.title}</span>
            {entry.keys && <kbd>{entry.keys}</kbd>}
          </>
        );
        if (entry.entries) {
          return (
            <div key={index} className="mac-submenu" onPointerEnter={() => setOpen(index)} onPointerLeave={() => setOpen(null)}>
              <button type="button" role="menuitem" aria-haspopup="menu" aria-expanded={open === index} onClick={() => setOpen(index)}>
                {words}
                <Chevron width={5} />
              </button>
              {open === index && <Submenu entries={entry.entries} onBack={() => setOpen(null)} onClose={onClose} />}
            </div>
          );
        }
        return (
          <button
            key={index}
            type="button"
            role={entry.isOn === undefined ? "menuitem" : "menuitemcheckbox"}
            aria-checked={entry.isOn}
            disabled={entry.disabled}
            className={names(entry.removes && "is-removing")}
            onPointerEnter={(event) => event.currentTarget.focus({ preventScroll: true })}
            onClick={() => {
              onClose();
              entry.onChoose();
            }}
          >
            {words}
          </button>
        );
      })}
    </div>,
    document.body
  );
}

/** A button that opens a menu under itself. */
export function MenuButton({ label, icon = "more", entries, children }: { label: string; icon?: IconName; entries: MenuEntry[]; children?: ReactNode }) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const close = useCallback(() => setAt(null), []);
  const open = (event: { currentTarget: HTMLElement }) => {
    const place = event.currentTarget.getBoundingClientRect();
    setAt({ x: place.left, y: place.bottom + 4 });
  };
  return (
    <>
      {children ? (
        <Quiet aria-haspopup="menu" aria-expanded={at !== null} aria-label={label} onClick={open}>
          {children}
        </Quiet>
      ) : (
        <HGIconButton icon={icon} label={label} aria-haspopup="menu" aria-expanded={at !== null} onClick={open} />
      )}
      <Menu at={at} entries={entries} onClose={close} />
    </>
  );
}

/** A dialog over the window. It settles into place and keeps the keys to itself. */
export function Sheet({
  open,
  onClose,
  width = 460,
  label,
  padding = 24,
  children,
}: {
  open: boolean;
  onClose: () => void;
  width?: number;
  label: string;
  padding?: number | string;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const box = dialog.current;
    if (open && box && !box.open) box.showModal();
    return () => box?.close();
  }, [open]);
  if (!open) return null;
  return (
    <dialog
      ref={dialog}
      aria-label={label}
      className="mac-sheet"
      style={{ width }}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <div style={{ padding }}>{children}</div>
    </dialog>
  );
}

/** Tells the name of an input that stands above it. */
export function Labeled({ title, note, children }: { title: string; note?: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="mac-labeled">
      <label htmlFor={id}>{title}</label>
      {children(id)}
      {note && <span className="mac-row-note">{note}</span>}
    </div>
  );
}
