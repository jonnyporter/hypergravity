import { api, ApiError } from "../api/client";
import { APP_EVENTS, onEvent, openWindow, removeNotice, showNotice } from "../api/native";
import { NoticeState, type Alert, type NoticeActionId } from "../model/notices";
import type { ApprovalDecision } from "../types/hypergravity";
import { app, refresh, wordsOf } from "./app";
import { inFront, onFront } from "./front";
import { onPreferences, preferences } from "./preferences";
import { showSession, win } from "./window";

/** Notifications of the system about sessions, as `Notifier.swift`. Returns what ends it. */
export function followNotices(): () => void {
  const state = new NoticeState();
  const names = new Map<string, string>();
  let timer = 0;

  const look = () => {
    const { sessions, pending, hasLoaded, isConnected } = app.get();
    if (!hasLoaded || !isConnected) return;
    const front = inFront();
    const { show, remove, waitsUntil } = state.next({
      sessions,
      pending,
      choice: preferences().notificationsMode,
      inFront: front.isActive ? front.session : null,
      now: Date.now(),
    });
    remove.forEach(takeBack);
    show.forEach(send);
    window.clearTimeout(timer);
    if (waitsUntil !== null) timer = window.setTimeout(look, Math.max(50, waitsUntil - Date.now()));
  };

  const send = (alert: Alert) => {
    const id = shortId(alert.eventId);
    names.set(id, alert.eventId);
    const body = [alert.subtitle, alert.body || "Open Hypergravity to view the update."].filter(Boolean).join("\n");
    const sound = alert.hasSound && preferences().notificationSounds;
    void showNotice({ id, title: alert.title, body, actions: alert.actions, sound }).catch(() => {});
  };

  const takeBack = (eventId: string) => {
    const id = shortId(eventId);
    names.delete(id);
    void removeNotice(id).catch(() => {});
  };

  const act = async (id: string, action: NoticeActionId | null) => {
    const eventId = names.get(id);
    const found = eventId ? state.find(eventId) : null;
    if (!eventId || !found) {
      void removeNotice(id).catch(() => {});
      return openWindow("main");
    }
    const { alert, isCurrent } = found;
    const decision = decisionOf(alert, action, isCurrent);
    if (!decision || !alert.approval) {
      await openWindow("main");
      showSession(alert.sessionId);
      if (alert.approval) win.set({ approval: alert.approval.id });
      return;
    }
    if (decision === "approve_always") {
      await openWindow("main");
      showSession(alert.sessionId);
      win.set({ approval: alert.approval.id });
      return;
    }
    try {
      await api.decideApproval(alert.approval.id, decision);
      takeBack(eventId);
    } catch (error) {
      // It was answered elsewhere.
      if (error instanceof ApiError && error.status === 409) takeBack(eventId);
      else app.set({ problem: wordsOf(error) });
    }
    void refresh();
  };

  const stops = [
    app.subscribe(look),
    onPreferences(look),
    onFront(look),
    onEvent<{ id: string; action: NoticeActionId | null }>(APP_EVENTS.notice, ({ id, action }) => void act(id, action)),
  ];
  look();
  return () => {
    window.clearTimeout(timer);
    stops.forEach((stop) => stop());
  };
}

/** What a button answers. Everything that is not harmless opens the app instead. */
export function decisionOf(alert: Alert, action: NoticeActionId | null, isCurrent: boolean): ApprovalDecision | null {
  if (!alert.approval) return null;
  if (action === "deny") return "reject";
  if (!isCurrent || !alert.isSafe) return null;
  if (action === "allow") return "approve";
  return action === "always" && alert.actions.some((one) => one.id === "always") ? "approve_always" : null;
}

/** Windows takes 60 characters as the name of a notification. */
function shortId(eventId: string): string {
  if (eventId.length <= 60 && /^[\w:.-]+$/.test(eventId)) return eventId;
  let hash = 0xcbf29ce484222325n;
  for (const letter of eventId) hash = BigInt.asUintN(64, (hash ^ BigInt(letter.codePointAt(0) ?? 0)) * 0x100000001b3n);
  return `e:${hash.toString(16)}`;
}
