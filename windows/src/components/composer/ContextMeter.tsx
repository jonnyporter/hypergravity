import { useEffect, useRef, useState } from "react";
import { api, type SessionContext } from "../../api/client";
import { Pill, Popover } from "../mac";

export function ContextMeter({ id, working, messages }: { id: string; working: boolean; messages: number }) {
  const anchor = useRef<HTMLButtonElement>(null);
  const [value, setValue] = useState<SessionContext | null>(null);
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const request = useRef(0);
  const count = working ? 0 : messages;
  useEffect(() => {
    if (pending) return;
    const version = ++request.current;
    let timer: number | undefined;
    async function refresh() {
      if (!document.hidden) {
        try {
          const next = await api.sessionContext(id);
          if (request.current === version) setValue(next.supported ? next : null);
        } catch {
          if (request.current === version && !open) setValue(null);
        }
      }
      if (version === request.current && (open || working)) timer = window.setTimeout(refresh, 6000);
    }
    const show = () => {
      window.clearTimeout(timer);
      void refresh();
    };
    void refresh();
    document.addEventListener("visibilitychange", show);
    return () => {
      ++request.current;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", show);
    };
  }, [id, count, working, open, pending]);

  if (!value || value.limit <= 0) return null;
  const fraction = Math.max(0, Math.min(1, value.used / value.limit));
  const percent = fraction && fraction < 0.01 ? "<1%" : Math.min(fraction < 1 ? 99 : 100, Math.round(fraction * 100)) + "%";
  const total = value.used.toLocaleString() + " of " + value.limit.toLocaleString() + " tokens";
  const busy = value.busy || working;
  const action = async (name: "compact" | "restore") => {
    if (pending || busy) return;
    ++request.current;
    setPending(true);
    setFailed(false);
    try {
      setValue(await api.changeContext(id, name, value.revision));
    } catch {
      setFailed(true);
    } finally {
      setPending(false);
    }
  };

  return (
    <>
      <button ref={anchor} type="button" className="context-meter" aria-expanded={open} title={total}
        aria-label={"Context window, " + percent + " used. " + total} onClick={() => setOpen(!open)}>
        <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
          <circle cx="8" cy="8" r="6.5" stroke="var(--hg-rule)" strokeWidth="2.5" fill="none" />
          <circle cx="8" cy="8" r="6.5" stroke={fraction >= 0.95 ? "var(--hg-bad)" : "var(--hg-accent-text)"} strokeWidth="2.5"
            fill="none" pathLength="1" strokeDasharray={fraction + " 1"} transform="rotate(-90 8 8)" />
        </svg>
        {percent}
      </button>
      <Popover anchor={anchor.current} open={open} onClose={() => setOpen(false)} width={340} label="Context window">
        <div className="context-panel">
          <strong>Context window <span>{percent}</span></strong>
          <progress aria-label="Context used" value={fraction} max={1} />
          <div>{total}</div>
          <small>{Math.max(0, value.limit - value.used).toLocaleString()} tokens left · {value.estimated ? "Estimate" : "Last model reading"}</small>
          {value.compacted && <strong>Using a short recap</strong>}
          <small>Hypergravity leaves out older messages when it needs room for a reply.</small>
          {(value.can_compact || value.compacted) && <small>Keep recent messages and short excerpts from earlier turns. Your full session stays here.</small>}
          {busy ? <small>You can change context once the session is idle.</small> : value.compact_estimate ?
            <small>About {value.compact_estimate.toLocaleString()} tokens after compaction</small> :
            !value.compacted && <small>There’s no older text to shorten yet.</small>}
          {failed && <small role="alert">Couldn’t change context. Check the session and try again.</small>}
          {(!value.compacted || value.can_compact) && <Pill filled disabled={busy || pending || !value.can_compact} onClick={() => void action("compact")}>Compact now</Pill>}
          {value.compacted && <Pill disabled={busy || pending} onClick={() => void action("restore")}>Undo compaction</Pill>}
        </div>
      </Popover>
    </>
  );
}
