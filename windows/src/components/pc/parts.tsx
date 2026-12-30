import { useEffect, useRef, useState, type ReactNode } from "react";
import { HGIcon, HGIconButton } from "../Icons";
import { Quiet } from "../mac";
import "../../styles/pc.css";

/** The quiet way back in the upper line of a page that lies below another. */
export function BackLink({ title, onClick }: { title: string; onClick: () => void }) {
  return (
    <Quiet row className="pc-back" onClick={onClick}>
      <HGIcon name="back" size={16} />
      {title}
    </Quiet>
  );
}

const SHOWS_COPIED = 1400;

/** Copies something, and shows a check for a moment. */
export function CopyButton({ label, text, size = 18 }: { label: string; text: string; size?: number }) {
  const [isCopied, setIsCopied] = useState(false);
  const timer = useRef(0);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const copy = () => {
    void navigator.clipboard.writeText(text);
    setIsCopied(true);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setIsCopied(false), SHOWS_COPIED);
  };
  return <HGIconButton icon={isCopied ? "check" : "copy"} label={isCopied ? "Copied" : label} size={size} onClick={copy} />;
}

/** The middle of a page of This PC: it scrolls, and its column is centered. */
export function PcColumn({ children, width = 560, className }: { children: ReactNode; width?: number; className?: string }) {
  return (
    <div className="pc-scroll">
      <div className={`pc-column ${className ?? ""}`} style={{ maxWidth: width }}>
        {children}
      </div>
    </div>
  );
}
