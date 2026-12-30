import { api, ApiError } from "../api/client";
import { getIdleState } from "../api/native";
import { app } from "./app";
import { canAlertHere, inFront, onFront } from "./front";
import { onPreferences } from "./preferences";

/** Says whether somebody is at this PC, as `Presence.swift`, so that the phone does not ring for them too. */
const TICK = 10_000;
const HEARTBEAT = 20_000;
const RETRY = 15_000;
const IDLE = 60;

interface Presence {
  active: boolean;
  session_id?: string;
  idle_seconds: number;
}

/** What to tell now, or null when the helper knows it already. */
export function nextPresence(now: Presence, sent: { what: Presence; at: number } | null, failedAt: number | null, time: number): Presence | null {
  if (failedAt !== null && time - failedAt < RETRY) return null;
  if (!sent || now.active !== sent.what.active || now.session_id !== sent.what.session_id) return now;
  return now.active && time - sent.at >= HEARTBEAT ? now : null;
}

export function followPresence(): () => void {
  let sent: { what: Presence; at: number } | null = null;
  let failedAt: number | null = null;
  let isUnsupported = false;
  let isSending = false;
  let asksAgain = false;
  let wasConnected = false;
  let isOver = false;

  const tick = async (): Promise<void> => {
    const { isConnected } = app.get();
    if (isConnected && !wasConnected) {
      sent = null;
      failedAt = null;
      isUnsupported = false;
    }
    wasConnected = isConnected;
    if (!isConnected || isUnsupported || isOver) return;
    if (isSending) {
      asksAgain = true;
      return;
    }
    isSending = true;
    try {
      const idle = await getIdleState().catch(() => ({ idleSeconds: IDLE, isLocked: false, onPower: false }));
      const active = !idle.isLocked && idle.idleSeconds < IDLE && canAlertHere();
      const front = inFront();
      const now: Presence = { active, idle_seconds: idle.idleSeconds };
      if (active && front.isActive && front.session) now.session_id = front.session;
      const next = nextPresence(now, sent, failedAt, Date.now());
      if (!next) return;
      await api.reportPresence(next);
      sent = { what: next, at: Date.now() };
      failedAt = null;
    } catch (error) {
      if (error instanceof ApiError && (error.status === 404 || error.status === 405)) isUnsupported = true;
      else failedAt = Date.now();
    } finally {
      isSending = false;
      if (asksAgain && !isOver) {
        asksAgain = false;
        void tick();
      }
    }
  };

  const look = () => void tick();
  let connected = app.get().isConnected;
  const stops = [
    onFront(look),
    onPreferences(look),
    app.subscribe(() => {
      if (app.get().isConnected === connected) return;
      connected = app.get().isConnected;
      look();
    }),
  ];
  const timer = window.setInterval(look, TICK);
  look();
  return () => {
    isOver = true;
    window.clearInterval(timer);
    stops.forEach((stop) => stop());
    if (sent?.what.active && !isUnsupported) void api.reportPresence({ active: false, idle_seconds: 0 }).catch(() => {});
  };
}
