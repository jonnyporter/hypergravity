import { isTauriRuntime } from "./connection";

/**
 * Everything the interface asks of the desktop itself: windows, the tray, shortcuts that work in
 * every app, login, sleep and File Explorer. The commands live in `src-tauri/src/native.rs`.
 */

export type WindowKind =
  | "main"
  | "settings"
  | "about"
  | "pair"
  | "welcome"
  | "slingshot"
  | "quick"
  | "tray"
  | "session"
  | "file"
  | "request";

/** What this webview shows. The shell sets it before the page loads. */
export interface WindowPlace {
  kind: WindowKind;
  /** A session for `session`, `request` and `file`. */
  id?: string;
  /** A file for `file`, a section for `settings`. */
  path?: string;
  line?: number;
  /** A message that a session shows first. */
  message?: string;
}

declare global {
  interface Window {
    __HG_WINDOW__?: WindowPlace;
  }
}

export function windowPlace(): WindowPlace {
  return window.__HG_WINDOW__ ?? { kind: "main" };
}

async function call<T>(command: string, args: Record<string, unknown> = {}): Promise<T> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<T>(command, args);
}

/** Outside the desktop shell nothing happens, so pages can be drawn in a browser. */
async function tell(command: string, args: Record<string, unknown> = {}): Promise<void> {
  if (isTauriRuntime()) await call<void>(command, args);
}

/** Opens a window or brings the one that is open to the front. */
export function openWindow(kind: WindowKind, place: Omit<WindowPlace, "kind"> = {}): Promise<void> {
  return tell("open_window", { place: { kind, ...place } });
}

/** Closes this window. Panels are only hidden and come back as they were. */
export function closeThisWindow(): Promise<void> {
  return tell("close_this_window");
}

/**
 * Gives a panel (`slingshot`, `quick`, `tray`) or a fixed window the size of what it shows.
 * `slingshot` and `tray` keep their lower edge, the others their upper one.
 */
export function fitThisWindow(width: number, height: number): Promise<void> {
  return tell("fit_this_window", { width: Math.ceil(width), height: Math.ceil(height) });
}

export interface LoginState {
  /** The system starts Hypergravity at login. */
  isOn: boolean;
  /** Turned off in Task Manager, which only the person can undo there. */
  isBlocked: boolean;
}

/** `hyg` and where it is. Null where the app has none inside, as while it is developed. */
export interface TerminalTool {
  state: "missing" | "installed" | "taken";
  place: string | null;
  command: string | null;
}

export async function getTerminalTool(): Promise<TerminalTool | null> {
  if (!isTauriRuntime()) return null;
  return call<TerminalTool | null>("get_terminal_tool");
}

export function changeTerminalTool(install: boolean): Promise<TerminalTool | null> {
  return call<TerminalTool | null>("change_terminal_tool", { install });
}

export async function getOpenAtLogin(): Promise<LoginState> {
  if (!isTauriRuntime()) return { isOn: false, isBlocked: false };
  return call<LoginState>("get_open_at_login");
}

export function setOpenAtLogin(enabled: boolean): Promise<LoginState> {
  if (!isTauriRuntime()) return Promise.resolve({ isOn: enabled, isBlocked: false });
  return call<LoginState>("set_open_at_login", { enabled });
}

/** Shortcuts that work in every app, such as `Alt+Shift+Space`. `null` turns one off. */
export interface GlobalKeys {
  slingshot: string | null;
  quickQuestion: string | null;
}

/** The names of those that another program already holds. */
export async function setGlobalKeys(keys: GlobalKeys): Promise<Array<keyof GlobalKeys>> {
  if (!isTauriRuntime()) return [];
  return call<Array<keyof GlobalKeys>>("set_global_keys", { keys });
}

/** While Slingshot works, Esc three times or Ctrl+Alt+Esc stops it from any app (`hg-emergency-stop`). */
export function watchEmergencyStop(active: boolean): Promise<void> {
  return tell("watch_emergency_stop", { active });
}

/** The mark in the tray, the number on the taskbar button, for which `badge` is a PNG in base64, and the sessions in its menu. */
export function showWaiting(count: number, label: string, badge: string | undefined, sessions: { id: string; title: string }[]): Promise<void> {
  return tell("show_waiting", { count, label, badge, sessions });
}

export function keepAwake(active: boolean): Promise<void> {
  return tell("keep_awake", { active });
}

export interface IdleState {
  idleSeconds: number;
  isLocked: boolean;
  /** Not running on a battery. */
  onPower: boolean;
}

export async function getIdleState(): Promise<IdleState> {
  if (!isTauriRuntime()) return { idleSeconds: 0, isLocked: false, onPower: true };
  return call<IdleState>("get_idle_state");
}

/** Shows a file or folder selected in File Explorer. */
export function revealPath(path: string): Promise<void> {
  return tell("reveal_path", { path });
}

/** Opens a file with the app that belongs to it. A program or script is only shown in its folder. */
export function openPath(path: string): Promise<void> {
  return tell("open_path", { path });
}

export function openTerminalAt(path: string): Promise<void> {
  return tell("open_terminal_at", { path });
}

export type SystemSettings = "microphone" | "notifications" | "startup" | "network" | "power";

/** Whether the system lets this app show notifications at all. */
export async function noticesAllowed(): Promise<boolean> {
  return !isTauriRuntime() || call("notices_allowed");
}

/** The page of the system settings where this is allowed. */
export function openSystemSettings(page: SystemSettings): Promise<void> {
  return tell("open_system_settings", { page });
}

/** Copies words that no clipboard history or other device may keep. */
export async function copySecret(text: string): Promise<void> {
  if (!isTauriRuntime()) return navigator.clipboard.writeText(text);
  await call<void>("copy_secret", { text });
}

export interface NoticeAction {
  id: string;
  title: string;
}

export interface Notice {
  /** Takes the place of an earlier one with the same id. */
  id: string;
  title: string;
  body: string;
  actions?: NoticeAction[];
  /** With the sound that the person chose for notifications. */
  sound?: boolean;
}

/** A click comes back as the event `hg-notice` with `{ id, action }`, where `action` is null for the notice itself. */
export function showNotice(notice: Notice): Promise<void> {
  return tell("show_notice", { notice: { actions: [], ...notice } });
}

export function removeNotice(id: string): Promise<void> {
  return tell("remove_notice", { id });
}

export function quitApp(): Promise<void> {
  return tell("quit_app");
}

/** What another window asks of the main one. */
export type GoTo =
  | { to: "start"; folder?: string }
  | { to: "session"; id: string; side?: string; approval?: string }
  | { to: "project"; path: string }
  | { to: "decisions" }
  | { to: "rules"; tab?: "rules" | "night" | "week" }
  | { to: "this-pc"; page?: string };

export const APP_EVENTS = {
  goTo: "hg-go-to",
  /** The open Settings window goes to the section in the payload. */
  settingsPage: "hg-settings-page",
  /** The open file window goes to the line in the payload. */
  fileLine: "hg-file-line",
  /** The open window of a session goes to the message in the payload. */
  message: "hg-session-message",
  /** The last window was closed and the app stays in the tray. */
  leftAlone: "hg-left-alone",
  /** Windows or the taskbar wants this window closed, and it has something to finish first. */
  closeAsked: "hg-close-asked",
  panelShown: "hg-panel-shown",
  emergencyStop: "hg-emergency-stop",
  /** The shortcut of Slingshot was pressed while its panel is open. */
  globalKey: "hg-global-key",
  notice: "hg-notice",
  /** Somebody opened a folder or a link with the app while it runs. `takeOpened` tells which. */
  opened: "hg-opened",
} as const;

export interface Opened {
  folder?: string;
  link?: string;
  /** The menu of the taskbar button asked for a new session. */
  new?: boolean;
}

/** What the app was opened with last. It is told once. */
export async function takeOpened(): Promise<Opened | null> {
  if (!isTauriRuntime()) return null;
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<Opened | null>("take_opened").catch(() => null);
}

/** Brings the main window to the front and shows this place in it. */
export async function goTo(place: GoTo): Promise<void> {
  if (!isTauriRuntime()) return;
  await openWindow("main");
  await sendEvent(APP_EVENTS.goTo, place);
}

export async function sendEvent(name: string, payload?: unknown): Promise<void> {
  if (!isTauriRuntime()) return;
  const { emit } = await import("@tauri-apps/api/event");
  await emit(name, payload);
}

/** Listens until the returned function is called, also when that happens before the shell answered. */
export function onEvent<T>(name: string, handler: (payload: T) => void): () => void {
  if (!isTauriRuntime()) return () => {};
  let stop: (() => void) | undefined;
  let isOver = false;
  void import("@tauri-apps/api/event").then(({ listen }) =>
    listen<T>(name, (event) => handler(event.payload)).then((unlisten) => {
      if (isOver) unlisten();
      else stop = unlisten;
    })
  );
  return () => {
    isOver = true;
    stop?.();
  };
}

/** A file that somebody dropped on the window or picked. `inside` is where it lies in the folder of the session. */
export interface GivenPath {
  path: string;
  name: string;
  size: number;
  isFolder: boolean;
  inside: string | null;
}

/** Tells about files that were let go over this window. The shell knows them, and no page can name others. */
export async function takeDropped(paths: string[], folder?: string | null, copyOf?: string | null): Promise<GivenPath[]> {
  return isTauriRuntime() ? call("take_dropped", { paths, folder: folder ?? null, copyOf: copyOf ?? null }) : [];
}

/** Asks for files. The same as dropping them. */
export async function pickFiles(folder?: string | null, copyOf?: string | null): Promise<GivenPath[]> {
  return isTauriRuntime() ? call("pick_files", { folder: folder ?? null, copyOf: copyOf ?? null }) : [];
}

export async function readGiven(path: string, from: number, most: number): Promise<ArrayBuffer> {
  return call("read_given", { path, from, most });
}

/** A page that somebody else wrote, kept for a frame that lets it near nothing. */
export interface SandboxPage {
  id: string;
  address: string;
}

export function putSandboxPage(html: string, rules: string | null): Promise<SandboxPage> {
  return call("sandbox_put", { html, rules });
}

export function dropSandboxPage(id: string): Promise<void> {
  return tell("sandbox_drop", { id });
}

/** Windows gives Preview a browser of its own. Elsewhere it is a frame in the page of the app. */
export const hasPreviewBrowser = (): boolean => isTauriRuntime() && /Windows/.test(navigator.userAgent);

/** What Preview may reach. The shell adds the ports that it never may. */
export interface PreviewRules {
  ports: number[];
  origins: string[];
  blocked: number[];
}

/** In the pixels of the screen, from the upper left of the window. */
export interface PreviewPlace {
  x: number;
  y: number;
  width: number;
  height: number;
  zoom: number;
  /** Otherwise it goes on out of sight. */
  isShown: boolean;
}

export interface PreviewKey {
  name: string;
  /** The number that Windows has for the key. */
  code: number;
  ctrl: boolean;
  alt: boolean;
  shift: boolean;
  win: boolean;
}

export interface PreviewState {
  url: string | null;
  isLoading: boolean;
  canGoBack: boolean;
  canGoForward: boolean;
  /** Another number for every page that begins to load. */
  page: number;
}

export interface PreviewPicture {
  dataUrl: string;
  width: number;
  height: number;
}

interface PreviewAnswers {
  rules: boolean;
  place: null;
  go: PreviewState;
  back: null;
  forward: null;
  reload: null;
  stop: null;
  point: null;
  hold: null;
  keys: null;
  focus: null;
  leave: null;
  find: boolean;
  run: unknown;
  picture: PreviewPicture;
  sites: Array<{ domain: string; secure: boolean }>;
  forget: boolean;
  browse: null;
  film: null;
  endFilm: string | null;
}

export type PreviewNews = { view: string } & (
  | { news: "state"; state: PreviewState; outcome: "finished" | "refused" | "unreachable" | "gone" | null }
  | { news: "entries"; console: Array<Record<string, unknown>>; network: Array<Record<string, unknown>> }
  | { news: "hot" }
  | { news: "pin"; pin: Record<string, unknown> }
  | { news: "key"; name: string }
  | { news: "leave"; back: boolean }
  | { news: "focus"; on: boolean }
  | { news: "film"; limit: "time" | "size" }
);

export function openPreview(view: string, project: string, rules: PreviewRules, accent: string): Promise<PreviewState> {
  return call("preview_open", { view, project, rules, accent });
}

export function askPreview<What extends keyof PreviewAnswers>(view: string, what: What, args: Record<string, unknown> = {}): Promise<PreviewAnswers[What]> {
  return call("preview_ask", { view, ask: { what, ...args } });
}

export function closePreview(view: string): Promise<void> {
  return tell("preview_close", { view });
}

export const onPreviewNews = (handler: (news: PreviewNews) => void): (() => void) => onEvent("hg-preview", handler);

/** What comes of waiting for a click on a window of another app. `picture` is a PNG in base64. */
export type CaptureEvent =
  | { kind: "capturing" }
  | { kind: "cancelled" }
  | { kind: "captured"; title: string; source: string; text: string; picture: string }
  | { kind: "refused"; reason: "blockedApp" | "secureField" | "unverified" | "failed" };

/** Waits for Ctrl+Shift-click or Esc, anywhere on the screen. Only one window of the app waits at a time. */
export async function armCapture(onEvent: (event: CaptureEvent) => void): Promise<void> {
  const { Channel } = await import("@tauri-apps/api/core");
  const channel = new Channel<CaptureEvent>();
  channel.onmessage = onEvent;
  return call("capture_arm", { onEvent: channel });
}

export function disarmCapture(): Promise<void> {
  return tell("capture_disarm");
}
