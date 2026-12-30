import { useEffect, useMemo, useRef, useState } from "react";
import type { SessionGroup, SessionList } from "../model/sessions";
import type { SessionSummary } from "../types/hypergravity";

const COOLDOWN = 1500;

/**
 * Rows keep their places while someone points at them, scrolls or types, so that a click never
 * lands on another session. What moved meanwhile is counted, and falls into place later.
 */
export function useFrozenList(live: SessionList, order: string, openID: string | null) {
  const held = useRef(new Set<string>());
  const until = useRef(0);
  const kept = useRef<{ order: string; groups: SessionGroup[] } | null>(null);
  const [, redraw] = useState(0);
  const timer = useRef(0);

  const thaw = () => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => redraw((now) => now + 1), Math.max(0, until.current - Date.now()) + 10);
  };
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const control = useMemo(
    () => ({
      hold(reason: string) {
        held.current.add(reason);
      },
      release(reason: string) {
        if (!held.current.delete(reason)) return;
        until.current = Date.now() + COOLDOWN;
        thaw();
      },
      touch() {
        until.current = Date.now() + COOLDOWN;
        thaw();
      },
      /** The person did it, so it shows at once. */
      reorder() {
        kept.current = null;
        until.current = 0;
        redraw((now) => now + 1);
      },
    }),
    []
  );

  const isFrozen = held.current.size > 0 || Date.now() < until.current;
  if (!isFrozen || !kept.current || kept.current.order !== order || !kept.current.groups.length) {
    kept.current = { order, groups: live.groups };
    return { groups: live.groups, pending: 0, control };
  }
  const now = new Map(live.all.map((session) => [session.id, session]));
  const home = new Map(live.groups.flatMap((group) => group.sessions.map((session) => [session.id, group.id] as const)));
  const placed = new Set(kept.current.groups.flatMap((group) => group.sessions.map((session) => session.id)));
  const groups = kept.current.groups
    .map((group) => ({ ...group, sessions: group.sessions.map((session) => now.get(session.id)).filter((one): one is SessionSummary => one !== undefined) }))
    .filter((group) => group.sessions.length > 0);
  // The one that was just opened has to be seen, wherever it belongs.
  if (openID && now.has(openID) && !placed.has(openID)) {
    kept.current = { order, groups: live.groups };
    return { groups: live.groups, pending: 0, control };
  }
  kept.current = { order, groups };
  const arrived = live.all.filter((session) => !placed.has(session.id)).length;
  const moved = groups.reduce((sum, group) => sum + group.sessions.filter((session) => home.get(session.id) !== group.id).length, 0);
  return { groups, pending: arrived + moved, control };
}
