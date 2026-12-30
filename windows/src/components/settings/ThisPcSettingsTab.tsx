import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { revealPath } from "../../api/native";
import { count, number } from "../../model/words";
import { useApp, wordsOf } from "../../state/app";
import { MacLabel, Pill, Rule, Sheet } from "../mac";
import { confirmed, type SureCall } from "../SureModal";
import { isRouteMissing } from "./helper";
import { HelperNotice, lastStartsHere, Said, Waits } from "./parts";
import { SupportReportButton } from "./SupportReport";

/** What a check of this PC says, from `/api/doctor`. */
interface Finding {
  part: string;
  result: string;
  text: string;
  action?: "kept" | "processes" | null;
  folder?: string | null;
}

interface Space {
  copy_count?: number;
  total_bytes?: number;
  clearable_bytes?: number;
  folders?: Array<{ copy: string; path: string; bytes: number; safe?: boolean }>;
}
interface StoredProject {
  path: string;
  copies: Space;
  checkpoints?: number | null;
}
interface Storage {
  conversations: number;
  kept: number;
  projects: StoredProject[];
}

const OLDER = "Update Hypergravity on your computer to change these settings, or change them in a terminal.";
const problemOf = (error: unknown) => (isRouteMissing(error) ? OLDER : wordsOf(error));
const needsAttention = (line: Finding) => !["fine", "unused", "off"].includes(line.result);
const storageCall = (kind: string, path: string | null = null): SureCall => ({ method: "POST", path: "/api/storage", body: { kind, path, confirm: true } });
const clearStates = () =>
  confirmed({ title: "Clear model memory kept for speed?", confirmLabel: "Clear", destructive: true, check: storageCall("kept") }, (code) =>
    api.compactStorage("kept", { confirm: true, sureCode: code })
  );

/** In units of 1,000, as File Explorer's own dialogs name disks. */
function sizeOf(bytes: number): string {
  if (bytes <= 0) return "0 GB";
  const gigabytes = bytes / 1e9;
  const shown = (value: number) => value.toLocaleString("en-US", { maximumFractionDigits: value < 99.95 ? 1 : 0 });
  if (gigabytes >= 0.1) return `${shown(gigabytes)} GB`;
  return bytes >= 1e6 ? `${shown(bytes / 1e6)} MB` : "< 1 MB";
}

function Doctor({ onChanged }: { onChanged: () => void }) {
  const [lines, setLines] = useState<Finding[]>([]);
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const run = async (action?: "safe" | "processes" | "kept") => {
    if (isBusy) return;
    setIsBusy(true);
    setProblem(null);
    try {
      let found: unknown;
      if (action === "processes") {
        const check: SureCall = { method: "POST", path: "/api/doctor", body: { action, confirm: true } };
        found = await confirmed({ title: "Stop leftover commands?", confirmLabel: "Stop leftover commands", destructive: true, check }, (code) => api.repairDoctor("processes", true, code));
        if (!found) return;
      } else {
        if (action === "kept") {
          if (!(await clearStates())) return;
          onChanged();
        }
        found = action === "safe" ? await api.repairDoctor("safe") : await api.getDoctor();
      }
      setLines(found as Finding[]);
    } catch (error) {
      setLines([]);
      setProblem(problemOf(error));
    } finally {
      setIsBusy(false);
    }
  };

  return (
    <fieldset className="set-doctor" disabled={isBusy}>
      <header>
        <MacLabel>Health check</MacLabel>
        {isBusy && <Waits />}
        <button type="button" className="set-gray" onClick={() => void run()}>Check this computer</button>
        {lines.some(needsAttention) && <button type="button" className="set-gray" onClick={() => void run("safe")}>Try safe repairs</button>}
      </header>
      {lines.map((line, index) => (
        <div key={index} className={needsAttention(line) ? "" : "is-fine"}>
          <span>{line.text}</span>
          {line.folder && <button type="button" className="set-gray" onClick={() => void revealPath(line.folder!)}>Show in File Explorer</button>}
          {line.action === "kept" && <button type="button" className="set-gray" onClick={() => void run("kept")}>Clear</button>}
          {line.action === "processes" && <button type="button" className="set-gray" onClick={() => void run("processes")}>Stop leftover commands</button>}
        </div>
      ))}
      {problem && <div>{problem}</div>}
      <SupportReportButton />
    </fieldset>
  );
}

function ClearCachesSheet({ project, onClose, onConfirm }: { project: StoredProject; onClose: () => void; onConfirm: () => void }) {
  const { copies } = project;
  const folders = (copies.folders ?? []).filter((one) => one.safe).sort((a, b) => b.bytes - a.bytes);
  const title = `Clear ${sizeOf(copies.clearable_bytes ?? 0)} from ${count(copies.copy_count ?? 0, "copy", "copies")}?`;
  return (
    <Sheet open onClose={onClose} width={460} padding={26} label={title}>
      <h2 className="mac-title">{title}</h2>
      <p className="set-sheet-body">Removes only reinstallable package and build folders. Uncommitted changes stay untouched. Packages must be reinstalled when a copy is reopened.</p>
      {folders.length > 0 && (
        <ul className="set-folders">
          {folders.slice(0, 10).map((one) => (
            <li key={`${one.copy}/${one.path}`}>
              <span className="set-path" title={`${one.copy}/${one.path}`}>{`${one.copy}/${one.path}`}</span>
              {sizeOf(one.bytes)}
            </li>
          ))}
          {folders.length > 10 && <li className="is-more">and {number(folders.length - 10)} more</li>}
        </ul>
      )}
      <div className="mac-ask-answers" ref={lastStartsHere}>
        <Pill onClick={onClose}>Cancel</Pill>
        <Pill removes onClick={onConfirm}>Clear caches</Pill>
      </div>
    </Sheet>
  );
}

/** Looks whether everything works, and says what Hypergravity keeps on the disk. */
export function ThisPcSettingsTab() {
  const isConnected = useApp((state) => state.isConnected);
  const lastError = useApp((state) => state.connection?.lastError);
  const [storage, setStorage] = useState<Storage | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [toClear, setToClear] = useState<StoredProject | null>(null);
  const isRunning = useRef(false);

  const run = useCallback(async (work?: () => Promise<string | void>) => {
    if (isRunning.current) return;
    isRunning.current = true;
    setIsBusy(true);
    setNotice(null);
    try {
      setNotice((await work?.()) || null);
      setStorage((await api.getStorage()) as unknown as Storage);
    } catch (error) {
      setNotice(problemOf(error));
    } finally {
      isRunning.current = false;
      setIsBusy(false);
    }
  }, []);
  useEffect(() => {
    setStorage(null);
    if (isConnected) void run();
  }, [isConnected, run]);

  if (!isConnected) return lastError ? <HelperNotice text={lastError} /> : <Said>Starting</Said>;

  const pack = (kind: "conversations" | "checkpoints", title: string, path?: string) =>
    run(async () => {
      await confirmed({ title, confirmLabel: "Make smaller", check: storageCall(kind, path) }, (code) => api.compactStorage(kind, { path, confirm: true, sureCode: code }));
    });
  const clear = ({ path, copies }: StoredProject) =>
    run(async () => {
      const folders = (copies.folders ?? []).filter((one) => one.safe).map((one) => `${one.copy}/${one.path}`);
      if (!folders.length) return;
      const body = { path, folders, confirm: true };
      const question = { title: "Clear build files?", confirmLabel: "Delete folders", destructive: true, check: { method: "POST", path: "/api/project/space/clear", body } } as const;
      const answer = await confirmed(question, (code) => api.clearProjectSpace(body, code));
      return typeof answer?.line === "string" ? answer.line : undefined;
    });
  const row = (title: string, bytes: number, button?: ReactNode) => (
    <>
      <Rule />
      <div className="set-stored">
        <span>{title}</span>
        <small>{sizeOf(bytes)}</small>
        {button}
      </div>
    </>
  );
  const sum = (sizes: number[]) => sizes.reduce((all, one) => all + one, 0);
  const projectRow = (project: StoredProject, title: string, onAct: () => void) => (
    <div key={project.path} className="set-stored-project">
      <span className="set-path" title={project.path}>{project.path}</span>
      <button type="button" className="set-gray" onClick={onAct}>{title}</button>
    </div>
  );

  return (
    <>
      <Doctor onChanged={() => void run()} />
      <fieldset className="set-storage" disabled={isBusy}>
        <header>
          <MacLabel>Disk space on this computer</MacLabel>
          {isBusy && <Waits />}
          <button type="button" className="set-gray" onClick={() => void run()}>Check again</button>
        </header>
        {storage && (
          <>
            {row("Conversations and history", storage.conversations, <button type="button" className="set-gray" onClick={() => void pack("conversations", "Make conversations smaller?")}>Make smaller</button>)}
            {row("Copies of projects", sum(storage.projects.map((one) => one.copies.total_bytes ?? 0)))}
            {storage.projects.filter((one) => (one.copies.clearable_bytes ?? 0) > 0).map((one) => projectRow(one, "Clear build files", () => setToClear(one)))}
            {row("Saved checkpoints", sum(storage.projects.map((one) => one.checkpoints ?? 0)))}
            {storage.projects.filter((one) => (one.checkpoints ?? 0) > 0).map((one) => projectRow(one, "Make smaller", () => void pack("checkpoints", "Make saved checkpoints smaller?", one.path)))}
            {row(
              "Model memory kept for speed",
              storage.kept,
              <button
                type="button"
                className="set-gray"
                disabled={storage.kept === 0}
                onClick={() => void run(async () => void (await clearStates()))}
              >
                Clear
              </button>
            )}
          </>
        )}
        {notice && <p>{notice}</p>}
      </fieldset>
      {toClear && (
        <ClearCachesSheet
          project={toClear}
          onClose={() => setToClear(null)}
          onConfirm={() => {
            setToClear(null);
            void clear(toClear);
          }}
        />
      )}
    </>
  );
}
