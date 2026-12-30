import { useEffect } from "react";
import { api } from "../../api/client";
import { putSession, refresh as refreshSessions } from "../../state/app";
import { Store } from "../../state/store";
import { showSession } from "../../state/window";
import { Cloud } from "./words";

export interface CloudBranch {
  name: string;
  commit: string;
  timestamp?: number | null;
}

/** A session in Claude’s cloud, as far as the helper knows it. */
export interface CloudReceipt {
  id: string;
  remote?: string | null;
  messages: string[];
  /** The session here that its work was brought into. */
  local?: string | null;
  /** The branches that were pushed since. `null` while nobody could look. */
  candidates?: CloudBranch[] | null;
}

const relative = new Intl.RelativeTimeFormat("en-US", { numeric: "always" });
const STEPS = [["year", 31_536_000], ["month", 2_592_000], ["week", 604_800], ["day", 86_400], ["hour", 3600], ["minute", 60], ["second", 1]] as const;

export function labelOf({ name, timestamp }: CloudBranch): string {
  if (timestamp == null) return name;
  const seconds = timestamp - Date.now() / 1000;
  const [unit, size] = STEPS.find(([, step]) => Math.abs(seconds) >= step) ?? ["second", 1];
  return Cloud.commit(name, relative.format(Math.trunc(seconds / size), unit));
}

/** Never puts another branch or commit in the place of the chosen one after a new look. */
export function choiceOf({ candidates }: CloudReceipt, chosen: CloudBranch | null): CloudBranch | undefined {
  if (!chosen) return candidates?.length === 1 ? candidates[0] : undefined;
  return candidates?.find((one) => one.name === chosen.name && one.commit === chosen.commit);
}

export function statusOf({ local, remote, candidates }: CloudReceipt): string {
  if (local) return Cloud.home;
  if (!candidates) return remote ? Cloud.unknown : Cloud.uncertain;
  if (!candidates.length) return remote ? Cloud.active : Cloud.none;
  return candidates.length === 1 ? labelOf(candidates[0]) : Cloud.branches(candidates.length);
}

export const pageOf = ({ remote }: CloudReceipt): string | null =>
  remote && /^(session|cse)_[\w-]{6,120}$/.test(remote) ? `https://claude.ai/code/${remote}` : null;

const HIDDEN = "hypergravity.forgottenCloud.v1";
const hidden = (): string[] => JSON.parse(localStorage.getItem(HIDDEN) ?? "[]") as string[];

/** By folder. Only which ones were forgotten is kept on this PC. The helper owns the messages. */
export const cloud = new Store<{ rows: Record<string, CloudReceipt[]> }>({ rows: {} });

/** `undefined` when the helper does not say which sessions there are. */
export async function lookAt(folder: string): Promise<CloudReceipt[] | undefined> {
  return ((await api.listCloudSessions(folder, true)) as { sessions?: CloudReceipt[] }).sessions;
}

async function refresh(): Promise<void> {
  const folders = await api.listCloudFolders();
  cloud.set(({ rows }) => ({ rows: Object.fromEntries(Object.entries(rows).filter(([folder]) => folders.includes(folder))) }));
  for (const folder of folders) {
    const found = await lookAt(folder).catch(() => null);
    if (!found) continue;
    const left = found.filter((one) => !hidden().includes(one.id));
    cloud.set(({ rows: { [folder]: _, ...rows } }) => ({ rows: left.length ? { ...rows, [folder]: left } : rows }));
  }
}

export function forget(id: string): void {
  localStorage.setItem(HIDDEN, JSON.stringify([...hidden(), id]));
  cloud.set(({ rows }) => ({ rows: Object.fromEntries(Object.entries(rows).map(([folder, all]) => [folder, all.filter((one) => one.id !== id)]).filter(([, all]) => all.length)) }));
}

/** Its work as a session of this PC. */
export async function bringHome(id: string, branch: string, commit?: string): Promise<void> {
  const session = await api.bringCloud(id, branch, commit);
  putSession(session);
  void refreshSessions();
  void refresh().catch(() => {});
  showSession(session.id);
}

let watchers = 0;
let timer = 0;
const look = () => {
  if (!document.hidden) void refresh().catch(() => {});
};

/** While any list shows them, the helper is asked once a minute. */
export function useCloud(isConnected: boolean): Record<string, CloudReceipt[]> {
  useEffect(() => {
    if (!isConnected) return;
    if (!watchers++) {
      look();
      timer = window.setInterval(look, 60_000);
      document.addEventListener("visibilitychange", look);
    }
    return () => {
      if (--watchers) return;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", look);
    };
  }, [isConnected]);
  return cloud.use((now) => now.rows);
}
