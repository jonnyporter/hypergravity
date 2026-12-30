import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { useApp, wordsOf } from "../../state/app";
import type { SessionSummary } from "../../types/hypergravity";
import { TrustSheet } from "../project/Actions";
import { readActions, type Action } from "../project/model";
import { act } from "../side/sure";
import { openOutput, terminalNotices } from "../side/terminalWork";
import { actionWords, type ActionWord } from "./slash";
import "../../styles/composer.css";

/** The commands of a project as words with a slash, from `TerminalChoices` on the Mac. */
export function useProjectWords(session: SessionSummary, text: string, onDone: () => void) {
  const isConnected = useApp((now) => now.isConnected);
  const [all, setAll] = useState<ActionWord[]>([]);
  const [asked, setAsked] = useState<Action | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const { id } = session;
  const path = session.project_path || session.workspace_path;
  const isChoosing = text.startsWith("/") && !text.includes("\n");
  const say = (line: string) => terminalNotices.set({ [id]: line });

  useEffect(() => {
    setAll([]);
    if (!isChoosing || !isConnected) return;
    let isOver = false;
    api.listProjectActions(path).then(
      (answer) => !isOver && setAll(actionWords(readActions(answer as unknown as Record<string, unknown>).actions)),
      (error) => !isOver && say(wordsOf(error)),
    );
    return () => void (isOver = true);
  }, [id, path, isChoosing, isConnected]);

  const run = async (action: Action, trust_hash?: string) => {
    if (isBusy || !isConnected) return;
    setIsBusy(true);
    onDone();
    try {
      const body = { path, session_id: id, ...(trust_hash ? { trust_hash } : {}) };
      const answer = await act({ title: "Allow commands", confirmLabel: "Allow and run" }, (code) => api.runProjectAction(action.id, body, code));
      if (!answer) return;
      const running = answer.running as { pid: number; ports?: number[] } | null | undefined;
      if (typeof answer.terminal_id === "string") openOutput(id, answer.terminal_id);
      else if (running) say([action.name, `PID ${running.pid}`, ...(running.ports ?? []).map((port) => `:${port}`)].join(" "));
      else say(typeof answer.exit_code === "number" ? `${action.name} (exit ${answer.exit_code})\n${answer.line ?? ""}` : String(answer.line ?? ""));
    } catch (error) {
      say(wordsOf(error));
    } finally {
      setIsBusy(false);
    }
  };
  /** Runs what the person allowed before, and shows the command first otherwise. */
  const pick = (action: Action) => (action.isTrusted ? void run(action) : setAsked(action));

  const query = text.slice(1).toLocaleLowerCase();
  const shown = isChoosing ? all.filter(({ word, action }) => word.startsWith(text.toLowerCase()) || action.name.toLocaleLowerCase().includes(query)) : [];
  return {
    /** Whether the words were the name of a command, which then does not go to the agent. */
    take: (said: string): boolean => {
      const one = all.find(({ word }) => word === said);
      if (!one || isBusy || !one.action.trustHash) return false;
      pick(one.action);
      return true;
    },
    list: (
      <>
        {isBusy && <p className="talk-hint" role="status">Starting</p>}
        {!isBusy && shown.length > 0 && (
          <div className="refs" role="listbox" aria-label="Actions" style={{ maxHeight: 190 }}>
            {shown.map(({ word, action }) => (
              <button key={action.id} type="button" role="option" aria-selected={false} disabled={!action.trustHash} onClick={() => pick(action)}>
                <span>Action</span>
                <b>{word}</b>
                <small>{[!action.isTrusted && "Needs approval", action.previewUrl].filter(Boolean).join(" · ")}</small>
              </button>
            ))}
          </div>
        )}
        {asked && (
          <TrustSheet
            action={asked}
            path={session.workspace_path}
            onClose={() => setAsked(null)}
            onConfirm={() => {
              setAsked(null);
              void run(asked, asked.trustHash);
            }}
          />
        )}
      </>
    ),
  };
}
