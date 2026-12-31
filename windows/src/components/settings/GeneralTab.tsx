import { DesktopUpdates } from "../DesktopUpdates";
import { useCallback, useEffect, useState } from "react";
import { api, pickFolder } from "../../api/client";
import {
  changeTerminalTool,
  getOpenAtLogin,
  getTerminalTool,
  noticesAllowed,
  openSystemSettings,
  openWindow,
  setOpenAtLogin,
  type LoginState,
  type TerminalTool,
} from "../../api/native";
import { shortTime } from "../../model/words";
import { app, useApp, wordsOf } from "../../state/app";
import { preferences, setPreferences, usePreferences } from "../../state/preferences";
import { askSure } from "../../state/window";
import type { CheckFinishedWorkMode, ComposerMode } from "../../types/hypergravity";
import { Pill, ProblemLine, Quiet, Row, Segments, SwitchRow } from "../mac";
import { confirmed } from "../SureModal";
import { changeSettings, forgetSettingsProblem, useSettings } from "./helper";
import { Heading, KeyRecorder, Note } from "./parts";
import { copyToClipboard } from "./shared";
import { ReachPicker } from "./ReachPicker";
import type { Agent } from "./wire";

const FINISHED: ReadonlyArray<{ value: CheckFinishedWorkMode; title: string }> = [
  { value: "off", title: "Off" },
  { value: "free", title: "When it’s free" },
  { value: "always", title: "Always" },
];

const NOTICES = [
  { value: "needs_you", title: "Needs you", note: "Alerts only when a session is waiting for your decision or hits a problem." },
  { value: "all", title: "Also finished", note: "Alerts when a session needs you or is ready for review." },
  { value: "off", title: "Off", note: "No alerts or badges on this device." },
] as const;

/** Said while the system itself keeps them back. Whoever comes back from its settings sees the change at once. */
function NoticesOff() {
  const [isOff, setIsOff] = useState(false);
  useEffect(() => {
    const look = () => void noticesAllowed().then((isAllowed) => setIsOff(!isAllowed), () => {});
    look();
    window.addEventListener("focus", look);
    return () => window.removeEventListener("focus", look);
  }, []);
  if (!isOff) return null;
  return (
    <div className="set-notices-off">
      <Note>Notifications are off in Settings.</Note>
      <Quiet tone="accent" onClick={() => void openSystemSettings("notifications")}>
        Open Settings
      </Quiet>
    </div>
  );
}

const SLINGSHOT_KEYS = "Alt+Shift+Space";
const QUESTION_KEYS = "Ctrl+Alt+Space";

/** Bypass is asked about once, with what the helper says it means. */
async function chooseStart(mode: ComposerMode): Promise<void> {
  if (mode === preferences().defaultMode) return;
  const take = () => setPreferences({ defaultMode: mode });
  if (mode !== "bypass") return take();
  try {
    const sure = await api.checkSure("POST", "/api/sessions", {
      workspace_path: preferences().lastFolder ?? app.get().status?.default_workspace,
      agent_id: (app.get().agents as Agent[]).find((one) => one.state === "ready")?.id ?? "local",
      agent_mode: "auto",
      bypass: true,
      auto_approve: false,
    });
    askSure({
      title: "Start new sessions in Bypass?",
      body: "Applies to every agent and folder on this device. New sessions will start in Bypass without asking again.",
      warning: typeof sure.warning === "string" ? sure.warning : undefined,
      undoNote: "You can change this setting back. Work already done will remain.",
      confirmLabel: typeof sure.action === "string" ? sure.action : "Allow",
      destructive: true,
      onConfirm: take,
    });
  } catch (error) {
    app.set({ problem: wordsOf(error) });
  }
}

/** Opens Hypergravity at login. Windows keeps this, so it is read again whenever the window comes back. */
export function useLogin() {
  const [login, setLogin] = useState<LoginState>({ isOn: false, isBlocked: false });
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    const read = () => void getOpenAtLogin().then(setLogin, (error) => setProblem(wordsOf(error)));
    read();
    window.addEventListener("focus", read);
    return () => window.removeEventListener("focus", read);
  }, []);
  const change = useCallback(async (isOn: boolean) => {
    setProblem(null);
    try {
      setLogin(await setOpenAtLogin(isOn));
    } catch (error) {
      setProblem(wordsOf(error));
    }
  }, []);
  return { ...login, problem, change };
}

export function LoginRow({ rule = true }: { rule?: boolean }) {
  const login = useLogin();
  const trouble = login.isBlocked ? "Turned off in Task Manager. Turn it on there, under Startup apps." : login.problem;
  return (
    <>
      <SwitchRow
        rule={rule}
        title="Open at login"
        note="Ready for your phone once you log in."
        isOn={login.isOn && !login.isBlocked}
        onChange={(isOn) => (login.isBlocked ? void openSystemSettings("startup") : void login.change(isOn))}
      />
      {trouble && (
        <div className="set-trouble">
          <Note tone="bad">{trouble}</Note>
          <Pill small onClick={() => void openSystemSettings("startup")}>Open Startup apps</Pill>
        </div>
      )}
    </>
  );
}

interface AgentWidget {
  slot: string;
  form: "metric" | "progress" | "list" | "status";
  value?: string | null;
  progress?: number | null;
  note?: string | null;
  status?: string | null;
  items?: Array<{ label: string; value: string }>;
  by?: string | null;
  updated_at?: string | null;
}

function lineOf({ form, value, progress, note, status, items }: AgentWidget): string {
  const first = items?.[0];
  if (form === "progress") return value || (typeof progress === "number" ? `${Math.round(progress * 100)}%` : note ?? "");
  if (form === "list" && first) return first.value ? `${first.label}: ${first.value}` : first.label;
  const state = status && status[0].toUpperCase() + status.slice(1);
  return [form === "status" ? state : value, note].filter(Boolean).join(", ");
}

/** What agents put on the Home Screen of a paired phone. This PC has no widgets of its own. */
function AgentWidgets() {
  const isConnected = useApp((state) => state.isConnected);
  const [widgets, setWidgets] = useState<AgentWidget[]>([]);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    if (!isConnected) return;
    void api.listWidgets().then(
      (answer) => setWidgets(answer.widgets as unknown as AgentWidget[]),
      () => setWidgets([])
    );
  }, [isConnected]);
  if (!widgets.length) return null;
  const remove = async (slot: string) => {
    setProblem(null);
    try {
      const answer = await confirmed(
        { title: "Remove widget?", confirmLabel: "Remove widget", destructive: true, check: { method: "DELETE", path: `/api/widgets/${encodeURIComponent(slot)}` } },
        (code) => api.deleteWidget(slot, code)
      );
      if (answer) setWidgets((all) => all.filter((one) => one.slot !== slot));
    } catch {
      setProblem("Couldn’t remove the widget.");
    }
  };
  return (
    <>
      <Heading>Agent widgets</Heading>
      {widgets.map((one) => (
        <Row
          key={one.slot}
          title={lineOf(one)}
          note={[one.slot, one.by, shortTime(one.updated_at)].filter(Boolean).join(", ")}
        >
          <Quiet tone="bad" aria-label={`Remove ${one.slot}`} onClick={() => void remove(one.slot)}>Remove</Quiet>
        </Row>
      ))}
      {problem && <Note tone="bad">{problem}</Note>}
    </>
  );
}

export function GeneralTab() {
  const chosen = usePreferences();
  const status = useApp((state) => state.status) as { bypass_modes?: boolean } | null;
  const problem = useApp((state) => state.problem);
  const helper = useSettings();
  const { settings } = helper;
  const notices = NOTICES.find((one) => one.value === chosen.notificationsMode) ?? NOTICES[0];
  const setSlingshotKeys = useCallback((slingshotShortcut: string) => setPreferences({ slingshotShortcut }), []);
  const setQuestionKeys = useCallback((quickQuestionShortcut: string) => setPreferences({ quickQuestionShortcut }), []);

  const chooseFolder = async () => {
    try {
      const folder = await pickFolder();
      if (folder) await changeSettings({ default_workspace: folder });
    } catch (error) {
      app.set({ problem: wordsOf(error) });
    }
  };
  const trouble = problem ?? helper.problem;

  return (
    <>
      {trouble && (
        <div className="set-problem">
          <ProblemLine text={trouble} onClose={() => (app.set({ problem: null }), forgetSettingsProblem())} />
        </div>
      )}
      <Heading isFirst>New sessions start in</Heading>
      <div style={{ paddingBottom: 14 }}>
        <ReachPicker label="New sessions start in" mode={chosen.defaultMode} hasBypass={status?.bypass_modes === true} onChoose={(mode) => void chooseStart(mode)} />
      </div>
      <LoginRow rule={false} />
      {settings?.check_finished_work && (
        <div style={{ paddingTop: 4 }}>
          <Heading isFirst>Check finished work</Heading>
          <Segments label="Check finished work" height={30} options={FINISHED} value={settings.check_finished_work} onChange={(value) => void changeSettings({ check_finished_work: value })} />
          <Note style={{ padding: "8px 0" }}>Compares what you asked for with what was done. “When it’s free” uses a model already loaded on this computer.</Note>
        </div>
      )}
      <SwitchRow
        title="Suggest the next message"
        note="Shows a suggestion above the message box. Nothing is sent automatically."
        isOn={chosen.suggestNextMessage}
        onChange={(suggestNextMessage) => setPreferences({ suggestNextMessage })}
      />
      <SwitchRow
        title="Stay in system tray"
        note="Keeps working in the system tray for your phone when the window closes."
        isOn={chosen.stayInTray}
        onChange={(stayInTray) => setPreferences({ stayInTray })}
      />
      <SwitchRow
        title="Keep computer awake while working"
        note="Your phone can reach this computer while work is running. The screen may go dark. When nothing is running, this computer sleeps as usual and can’t be reached."
        isOn={chosen.keepAwake}
        onChange={(keepAwake) => setPreferences({ keepAwake })}
      />

      <Heading>Slingshot</Heading>
      <SwitchRow
        title="Take over my computer"
        note="Speak or type from any app. Slingshot stays on until you stop it."
        isOn={chosen.slingshotEnabled}
        onChange={(slingshotEnabled) => setPreferences({ slingshotEnabled })}
      />
      {chosen.slingshotEnabled && (
        <>
          <SwitchRow
            title="Listen when Slingshot opens"
            note="A pause sends your words."
            isOn={chosen.slingshotListenOnOpen}
            onChange={(slingshotListenOnOpen) => setPreferences({ slingshotListenOnOpen })}
          />
          <SwitchRow
            title="Read Slingshot answers aloud"
            note="Hear questions and answers as they arrive."
            isOn={chosen.slingshotReadAloud}
            onChange={(slingshotReadAloud) => setPreferences({ slingshotReadAloud })}
          />
          <SwitchRow
            title="Strict permissions"
            note="Ask before sign-in, sending, deleting, or sensitive steps. Leave off for proactive mode."
            isOn={chosen.slingshotStrict}
            onChange={(slingshotStrict) => setPreferences({ slingshotStrict })}
          />
          <Row title="Shortcut">
            <Pill onClick={() => void openWindow("slingshot")}>Open</Pill>
            <KeyRecorder label="Slingshot" keys={chosen.slingshotShortcut} original={SLINGSHOT_KEYS} onChange={setSlingshotKeys} />
          </Row>
        </>
      )}

      <Heading>Notifications</Heading>
      <div className="set-notices">
        <Segments label="Notifications" height={30} options={NOTICES} value={notices.value} onChange={(notificationsMode) => setPreferences({ notificationsMode })} />
        <Note>{notices.note}</Note>
        <NoticesOff />
      </div>
      <AgentWidgets />

      <Heading>Quick question</Heading>
      <SwitchRow
        title="Ask from any app"
        note="Opens a small window for one question. Reads files and answers. Makes no changes."
        isOn={chosen.quickQuestionEnabled}
        onChange={(quickQuestionEnabled) => setPreferences({ quickQuestionEnabled })}
      />
      {chosen.quickQuestionEnabled && (
        <Row title="Shortcut">
          <KeyRecorder label="Quick question shortcut" keys={chosen.quickQuestionShortcut} original={QUESTION_KEYS} onChange={setQuestionKeys} />
        </Row>
      )}

      <DesktopUpdates />
      <TerminalRow />

      {settings && (
        <>
          <Heading>Your phone</Heading>
          <div className="set-line">
            <Row title="Default folder" note={<span className="set-path">{settings.default_workspace}</span>}>
              <Pill small onClick={() => void chooseFolder()}>Choose</Pill>
            </Row>
          </div>
        </>
      )}
    </>
  );
}

/** `hyg`, and where it is. */
function TerminalRow() {
  const [tool, setTool] = useState<TerminalTool | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => void getTerminalTool().then(setTool, () => {}), []);
  if (!tool) return null;
  const change = (install: boolean) => {
    setProblem(null);
    changeTerminalTool(install).then(setTool, (error) => setProblem(wordsOf(error)));
  };
  const hyg = <code>hyg</code>;
  const start = <>Run {hyg} from any folder to start sessions, follow progress, and get answers.</>;
  const note =
    tool.state === "installed" ? (
      <>Run {hyg} from any folder. Installed at {tool.place}.</>
    ) : tool.state === "taken" ? (
      <>Another program already uses {hyg} at {tool.place}.</>
    ) : tool.command ? (
      <>{start} Installing requires your password, so run the command yourself.</>
    ) : (
      start
    );
  return (
    <>
      <Heading>Terminal</Heading>
      <Row title="Hypergravity in Terminal" note={note}>
        {tool.state === "installed" ? (
          <Pill small onClick={() => change(false)}>Remove</Pill>
        ) : tool.state === "taken" ? null : tool.place ? (
          <Pill small onClick={() => change(true)}>Install hyg</Pill>
        ) : tool.command ? (
          <Pill small onClick={() => void copyToClipboard(tool.command!)}>Copy command</Pill>
        ) : null}
      </Row>
      {problem && <ProblemLine text={problem} />}
    </>
  );
}
