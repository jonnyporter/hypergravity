import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode, type TextareaHTMLAttributes } from "react";
import { number } from "../../model/words";
import { HGIconButton } from "../Icons";
import { ProblemLine } from "../mac";
import { Changes } from "./words";
import "../../styles/side.css";

/** Small things that several of the panels use. */
export const names = (...all: Array<string | false | null | undefined>) => all.filter(Boolean).join(" ");

export function Counts({ added, removed }: { added: number; removed: number }) {
  return (
    <span className="side-counts">
      {added > 0 && <span className="is-added">+{number(added)}</span>}
      {removed > 0 && <span className="is-removed">-{number(removed)}</span>}
    </span>
  );
}

/** Why something did not work, without a way to put it away. */
export function Problem({ text }: { text: string }) {
  return <ProblemLine text={text} />;
}

export function CloseButton({ label = Changes.close, onClose }: { label?: string; onClose: () => void }) {
  return <HGIconButton icon="close" label={label} onClick={onClose} />;
}

/** Code that is wider than its place scrolls sideways. A shade at the right edge says that it goes on there. */
export function Sideways({ className, style, children }: { className?: string; style?: CSSProperties; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const [goesOn, setGoesOn] = useState(false);
  const look = () => {
    const now = box.current;
    if (now) setGoesOn(now.scrollWidth - now.scrollLeft - now.clientWidth > 1);
  };
  useEffect(() => {
    look();
    const watch = new ResizeObserver(look);
    if (box.current) watch.observe(box.current);
    return () => watch.disconnect();
  }, [children]);
  return (
    <>
      <div ref={box} className={names("side-sideways", className)} style={style} onScroll={look}>
        {children}
      </div>
      {goesOn && <div className="side-shade" style={{ gridColumn: style?.gridColumn, gridRow: style?.gridRow }} aria-hidden="true" />}
    </>
  );
}

/** A field that grows with its text, up to so many lines. */
export function GrowingField({ least = 1, most, className, value, onEnter, onEscape, ...rest }: {
  least?: number;
  most: number;
  /** Enter alone does this. With Shift it makes a new line. */
  onEnter?: () => void;
  onEscape?: () => void;
} & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const field = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const box = field.current;
    if (!box) return;
    const look = getComputedStyle(box);
    const line = parseFloat(look.lineHeight);
    const around = parseFloat(look.paddingTop) + parseFloat(look.paddingBottom) + parseFloat(look.borderTopWidth) + parseFloat(look.borderBottomWidth);
    box.style.height = "0";
    box.style.height = `${Math.min(Math.max(box.scrollHeight + 2, least * line + around), most * line + around)}px`;
  }, [value, least, most]);
  return (
    <textarea
      {...rest}
      ref={field}
      rows={least}
      value={value}
      className={names("side-growing", className)}
      onKeyDown={(event) => {
        const act = event.key === "Escape" ? onEscape : event.key === "Enter" && !event.shiftKey ? onEnter : undefined;
        if (!act || event.nativeEvent.isComposing) return;
        event.preventDefault();
        event.stopPropagation();
        act();
      }}
    />
  );
}

export function copy(text: string): void {
  void navigator.clipboard.writeText(text);
}

/** A path of the helper below a folder, with the separators that Windows shows. */
export function under(folder: string, path: string): string {
  const isWindows = /^[a-z]:[\\/]|\\/i.test(folder);
  const whole = `${folder.replace(/[\\/]+$/, "")}/${path}`;
  return isWindows ? whole.replace(/\//g, "\\") : whole;
}
