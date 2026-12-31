import { useSyncExternalStore } from "react";
import type { ComposerMode } from "../types/hypergravity";

/**
 * What the person chose for this app on this PC. Nothing here concerns the phone.
 * All windows share it, and a change in one shows in the others at once.
 */
export interface AppPreferences {
  /** The mode of the last new session, for the next one. */
  defaultMode: ComposerMode;
  suggestNextMessage: boolean;
  /** Stays in the system tray when the last window closes. */
  stayInTray: boolean;
  checkReleases: boolean;
  /** This PC stays awake while an agent works. */
  keepAwake: boolean;
  awakeForPhone: boolean;
  notificationsMode: "needs_you" | "all" | "off";
  notificationSounds: boolean;
  slingshotEnabled: boolean;
  slingshotListenOnOpen: boolean;
  slingshotReadAloud: boolean;
  slingshotStrict: boolean;
  slingshotShortcut: string;
  quickQuestionEnabled: boolean;
  quickQuestionShortcut: string;
  listOrder: "state" | "project";
  lastFolder: string | null;
  recentFolders: string[];
  sideWidth: number;
  sideBySide: boolean;
  showsWhitespace: boolean;
  /** Steps of finished answers stay behind one line. */
  quietSteps: boolean;
  /** Has been told once where the app goes when its window closes. */
  knowsTray: boolean;
  offeredPermissions: boolean;
  hidesReachHint: boolean;
}

export const DEFAULT_APP_PREFERENCES: AppPreferences = {
  defaultMode: "auto",
  suggestNextMessage: true,
  stayInTray: true,
  checkReleases: true,
  keepAwake: true,
  awakeForPhone: false,
  notificationsMode: "needs_you",
  notificationSounds: true,
  slingshotEnabled: true,
  slingshotListenOnOpen: true,
  slingshotReadAloud: true,
  slingshotStrict: false,
  slingshotShortcut: "Alt+Shift+Space",
  quickQuestionEnabled: false,
  quickQuestionShortcut: "Ctrl+Alt+Space",
  listOrder: "state",
  lastFolder: null,
  recentFolders: [],
  sideWidth: 440,
  sideBySide: true,
  showsWhitespace: false,
  quietSteps: false,
  knowsTray: false,
  offeredPermissions: false,
  hidesReachHint: false,
};

const KEY = "hypergravity.prefs.v1";
const listeners = new Set<() => void>();
let current = read();

function read(): AppPreferences {
  try {
    const kept = JSON.parse(window.localStorage.getItem(KEY) ?? "{}") as Partial<AppPreferences>;
    // Alt+Space belongs to the window menu of Windows and was never usable.
    if (kept.quickQuestionShortcut === "Alt+Space") delete kept.quickQuestionShortcut;
    return { ...DEFAULT_APP_PREFERENCES, ...kept };
  } catch {
    return DEFAULT_APP_PREFERENCES;
  }
}

if (typeof window !== "undefined") {
  window.addEventListener("storage", (event) => {
    if (event.key !== KEY && event.key !== null) return;
    current = read();
    listeners.forEach((listener) => listener());
  });
}

export function preferences(): AppPreferences {
  return current;
}

export function setPreferences(patch: Partial<AppPreferences>): void {
  current = { ...current, ...patch };
  try {
    window.localStorage.setItem(KEY, JSON.stringify(current));
  } catch {
    // It still holds for this run.
  }
  listeners.forEach((listener) => listener());
}

export function onPreferences(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function usePreferences(): AppPreferences {
  return useSyncExternalStore(onPreferences, preferences);
}

/** Remembers the folder for the next new session. */
export function usedFolder(folder: string): void {
  if (!folder) return;
  setPreferences({
    lastFolder: folder,
    recentFolders: [folder, ...current.recentFolders.filter((one) => one !== folder)].slice(0, 8),
  });
}
