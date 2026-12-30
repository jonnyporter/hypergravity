import { setStayInTray } from "../api/connection";
import { api, setAppIcon } from "../api/client";
import type { AppIconChoice } from "../types/hypergravity";
import { APP_EVENTS, getIdleState, keepAwake, onEvent, openWindow, setGlobalKeys, showWaiting } from "../api/native";
import { app } from "./app";
import { staysAwake } from "../model/awake";
import { listSessions } from "../model/sessions";
import { isWaiting, stateOf } from "../model/work";
import { followNotices } from "./notices";
import { onPreferences, preferences } from "./preferences";
import { followPresence } from "./presence";
import { showSlingshotIsOn } from "./slingshotKey";

const LOOK_AT_POWER = 15_000;
const LOOK_AT_NIGHT = 60_000;

/**
 * What the app does on its own while it runs, with or without a window on screen: the shortcuts
 * that work everywhere, the mark in the tray, staying awake and notifications. Only the main
 * window does this, and it stays loaded in the tray.
 */
export function runServices(): () => void {
  showSlingshotIsOn(false);
  let keys = "";
  let stays: boolean | null = null;
  let awake: boolean | null = null;
  let onPower = false;
  let night: { wants: boolean; shift: string | null } | null = null;
  let nightAt = 0;
  let waiting = "";

  const follow = () => {
    const chosen = preferences();
    const wanted = {
      slingshot: chosen.slingshotEnabled ? chosen.slingshotShortcut : null,
      quickQuestion: chosen.quickQuestionEnabled ? chosen.quickQuestionShortcut : null,
    };
    if (JSON.stringify(wanted) !== keys) {
      keys = JSON.stringify(wanted);
      void setGlobalKeys(wanted).then((taken) => {
        if (!taken.length) return;
        const text = taken.map((name) => wanted[name]).filter(Boolean).join(" and ");
        app.set({ problem: `Another app uses ${text}. Choose another shortcut for it in Settings.` });
      });
    }
    if (chosen.stayInTray !== stays) {
      stays = chosen.stayInTray;
      void setStayInTray(stays);
    }

    const { devices, isConnected, sessions } = app.get();
    const holds =
      isConnected &&
      staysAwake({
        onPower,
        // One that waits for the person does nothing meanwhile, so the PC may sleep.
        works: chosen.keepAwake && sessions.some((one) => one.is_active && !isWaiting(one)),
        phoneMayCall: chosen.awakeForPhone && devices.some((one) => one.kind === "phone"),
        night: chosen.keepAwake ? night : null,
      });
    if (holds !== awake) {
      awake = holds;
      void keepAwake(awake).catch(() => {});
    }
    const waits = chosen.notificationsMode === "off" ? 0 : sessions.filter((one) => stateOf(one) === "needs_you").length;
    const offered = listSessions(sessions, "state").waiting.slice(0, 5).map(({ id, title }) => ({ id, title }));
    const shown = JSON.stringify([waits, offered]);
    if (shown !== waiting) {
      waiting = shown;
      const label = waits === 0 ? "Hypergravity" : waits === 1 ? "1 session needs you" : `${waits} sessions need you`;
      void showWaiting(waits, label, badge(waits), offered);
    }
  };

  const lookAtPower = async () => {
    onPower = await getIdleState().then((now) => now.onPower, () => false);
    if (preferences().keepAwake && app.get().isConnected && Date.now() - nightAt >= LOOK_AT_NIGHT) {
      nightAt = Date.now();
      night = await api.getNightStatus().then(
        ({ night_keep_awake, shift }) => ({ wants: night_keep_awake, shift: typeof shift?.state === "string" ? shift.state : null }),
        () => null
      );
    }
    follow();
  };
  const power = window.setInterval(() => void lookAtPower(), LOOK_AT_POWER);
  void lookAtPower();

  // Windows that open later get the same icon.
  const icon = window.localStorage.getItem("hypergravity.app-icon.v1");
  if (icon && icon !== "original") void setAppIcon(icon as AppIconChoice).catch(() => {});

  const stops = [
    () => window.clearInterval(power),
    onPreferences(follow),
    app.subscribe(follow),
    followNotices(),
    followPresence(),
    // Its last window was closed. Once, the tray shows where the app went.
    onEvent(APP_EVENTS.leftAlone, () => {
      if (!preferences().knowsTray) void openWindow("tray", { path: "introduction" });
    }),
  ];
  follow();
  return () => stops.forEach((stop) => stop());
}

/** The number for the button in the taskbar, as a small picture. */
function badge(count: number): string | undefined {
  if (count === 0) return undefined;
  const side = 32;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = side;
  const context = canvas.getContext("2d");
  if (!context) return undefined;
  context.fillStyle = "#ff5a3c";
  context.beginPath();
  context.arc(side / 2, side / 2, side / 2, 0, 2 * Math.PI);
  context.fill();
  context.fillStyle = "#ffffff";
  context.font = `600 ${count > 9 ? 17 : 22}px Geist, "Segoe UI", sans-serif`;
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.fillText(count > 99 ? "99" : String(count), side / 2, side / 2 + 1);
  return canvas.toDataURL("image/png").split(",")[1];
}
