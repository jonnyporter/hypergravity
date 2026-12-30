import { wordsOf } from "../../state/app";
import type { HostInfo } from "../../types/hypergravity";
import { readAddress } from "./agentForms";
import type { SignIn } from "./wire";

/** What `TrackerWork.swift` knows about the places where tasks come from. */

export interface TaskTool extends Omit<HostInfo, "sign_in"> {
  sign_in?: SignIn | null;
  account?: string | null;
  url?: string | null;
  detail?: string | null;
  issues_enabled?: boolean | null;
}

export interface Binding {
  host_kind?: string | null;
  host_account?: string | null;
  host_url?: string | null;
  tracker_kind?: string | null;
  tracker_project?: string | null;
  tracker_url?: string | null;
  tracker_account?: string | null;
}

export interface Issue {
  key?: string;
  number?: number | string;
  title: string;
  tainted?: boolean;
  linked_pr_url?: string | null;
}

export interface IssuePage {
  tracker?: string | null;
  issues_enabled?: boolean;
  issues: Issue[];
  page: number;
  has_more: boolean;
}

export const ORIGIN_CHANGE = "Changing this address removes the saved key and sign-in.";
export const BITBUCKET_WITHOUT = "Issues aren’t enabled on this Bitbucket repository.";
const ISSUES_ONLY = "Issues only, pull requests use your Git host";
const NAMES: Record<string, string> = {
  github: "GitHub", gitlab: "GitLab", forgejo: "Forgejo", linear: "Linear", jira: "Jira", bitbucket: "Bitbucket", azure_devops: "Azure DevOps", "azure-devops": "Azure DevOps",
};

/** The helper names the store of a Mac in one of its sentences. */
export const saidBy = (error: unknown) => wordsOf(error).replace("your Mac’s Keychain", "Windows Credential Manager");
export const keyOf = (issue: Issue) => issue.key || String(issue.number ?? "");
export const isConnected = (tool: TaskTool) => (tool.auth_state ? tool.auth_state === "signed_in" : tool.signed_in);
export const isPureTracker = (tool: TaskTool) => tool.supports_issues && !tool.supports_pull_requests;
export const nameOfTool = (tools: TaskTool[], id: string | null | undefined) => (id ? tools.find((one) => one.id === id)?.name || NAMES[id.toLowerCase()] || id : "");
export const isWaiting = (tool: TaskTool) => tool.auth_state === "waiting" || tool.sign_in?.state === "waiting" || tool.sign_in?.state === "starting";

export function abilitiesOf(tool: TaskTool): string {
  if (tool.id === "bitbucket" && tool.issues_enabled === false) return BITBUCKET_WITHOUT;
  if (tool.supports_issues) return tool.supports_pull_requests ? "Issues and pull requests" : ISSUES_ONLY;
  return tool.supports_pull_requests ? "Pull requests only" : "";
}

export function stateOf(tool: TaskTool): string {
  if (tool.auth_state === "error") return tool.detail || "Sign-in failed";
  if (tool.auth_state === "waiting") return "Waiting for sign-in";
  if (tool.auth_state === "unavailable") return tool.detail || "Unavailable";
  if (!isConnected(tool)) return "Not signed in";
  if (tool.account) return `Signed in as ${tool.account}`;
  return tool.has_token && tool.auth_kind === "token" ? "Key saved in Windows Credential Manager" : "Signed in";
}

/** By how common they are, then by name. */
export const inOrder = (tools: TaskTool[]) => [...tools].sort((one, other) => one.priority - other.priority || one.name.localeCompare(other.name));

/** An address without a password, a query or a slash at its end. `null` if it is none. */
export function plainAddress(raw: string | null | undefined): string | null {
  try {
    const url = new URL(raw?.trim() ?? "");
    return /^https?:$/.test(url.protocol) ? `${url.origin}${url.pathname}`.replace(/\/+$/, "") : null;
  } catch {
    return null;
  }
}

/** The address of a server as it is saved, or `null` where it can't be used. */
export const serverAddress = (raw: string) => (/^\s*https:\/\//i.test(raw) && readAddress(raw) ? plainAddress(raw) : null);

/** A saved key belongs to one server only. */
export function changesOrigin(before: string | null | undefined, after: string): boolean {
  const old = plainAddress(before);
  if (!old) return false;
  if (!after.trim()) return true;
  const next = serverAddress(after);
  return next !== null && new URL(next).origin !== new URL(old).origin;
}

/** Without a password in front of the host. */
export const pullRequestAddress = (raw: string) => (/^\s*https:\/\/[^/@]+(\/|$)/i.test(raw) ? plainAddress(raw) : null);

export interface BindingDraft {
  tracker_kind: string | null;
  tracker_project: string;
  tracker_account: string;
  tracker_url: string;
}

export const draftOf = (binding: Binding): BindingDraft => ({
  tracker_kind: binding.tracker_kind || null,
  tracker_project: binding.tracker_project ?? "",
  tracker_account: binding.tracker_account ?? "",
  tracker_url: plainAddress(binding.tracker_url) ?? "",
});

/** Only what changed, `null` for what was cleared, or the sentence that says what is wrong. */
export function changesOf(draft: BindingDraft, binding: Binding): Partial<Record<keyof BindingDraft, string | null>> | string {
  const url = draft.tracker_url.trim() ? serverAddress(draft.tracker_url) : null;
  if (draft.tracker_url.trim() && !url) return "Enter an HTTPS address without a key or query.";
  const next = { tracker_kind: draft.tracker_kind, tracker_project: draft.tracker_project.trim() || null, tracker_account: draft.tracker_account.trim() || null, tracker_url: url };
  const before = { ...binding, tracker_url: plainAddress(binding.tracker_url) };
  return Object.fromEntries(Object.entries(next).filter(([name, value]) => value !== (before[name as keyof BindingDraft] || null)));
}
