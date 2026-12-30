import type { AgentInfo } from "../../types/hypergravity";

/**
 * What the pages of Settings read from the helper beyond the shared types, in the names that travel
 * (`shared/Models/Agents.swift`, `Places.swift`, `Workers.swift`).
 */

export interface Usage {
  name: string;
  /** 0 to 1 */
  used: number;
  resets_at?: number | null;
}

export interface SignIn {
  state: "starting" | "waiting" | "failed";
  on?: "mac" | "phone" | null;
  link?: string | null;
  code?: string | null;
  line?: string | null;
}

export interface Agent extends Omit<AgentInfo, "kind" | "state" | "sign_in_on"> {
  kind?: "builtin" | "account" | "acp" | "api";
  state?: "checking" | "ready" | "missing" | "problem" | "signed_out" | "too_old";
  detail?: string | null;
  version?: string | null;
  usage?: Usage[];
  usage_at?: number | null;
  plan?: string | null;
  notes?: string[];
  /** For a terminal: signs in, or updates it. */
  command?: string | null;
  install?: { page?: string | null; command?: string | null } | null;
  sign_in_on?: string[] | null;
  sign_in?: SignIn | null;
  /** Its program asks questions while it signs in. */
  sign_in_asks?: boolean;
  /** The app of its maker that it is a part of, such as "ChatGPT". */
  found_in?: string | null;
  parent_id?: string | null;
  label?: string | null;
  protocol?: "openai" | "anthropic" | null;
  base_url?: string | null;
  has_key?: boolean;
  can_check_update?: boolean | null;
  update_command?: string | null;
  place_id?: string | null;
  /** The helper reads the numbers of its plan right now. */
  reads_usage?: boolean;
}

/** "Claude Code, Harbor Logistics" */
export function agentName({ name, label }: Pick<Agent, "name" | "label">): string {
  return label && !name.endsWith(`, ${label}`) ? `${name}, ${label}` : name;
}

export interface Place {
  id: string;
  name: string;
  kind: string;
  state: string;
  route?: string | null;
  host?: string | null;
  os?: string | null;
  arch?: string | null;
  helper_version?: string | null;
  missing?: string[];
  detail?: string | null;
  free_disk_gb?: number | null;
  models?: Array<{ id: string; name: string; loaded?: boolean; state?: string | null }>;
  agents?: Array<{ id: string; name: string }>;
  projects?: Array<{ path: string }>;
  preflight?: { os?: string; arch?: string; python_version?: string | null; git_version?: string | null; free_disk_gb?: number | null; has_engine?: boolean } | null;
}

export interface PlaceDevice {
  id: string;
  name: string;
  kind?: string;
  connected?: boolean;
  route?: string | null;
  last_seen?: string | null;
  /** Phones from before there were rights have none, and may do everything. */
  rights?: string | null;
  allow_terminal?: boolean;
}

/** What a person may give to a device. */
export const RIGHTS = [
  { value: "look", title: "View only", note: "View sessions and changes." },
  { value: "answer", title: "Answer", note: "View, answer approvals, and stop runs." },
  { value: "all", title: "Everything", note: "Full control, including edits and keys." },
] as const;

export function rightsLabel(rights: string | null | undefined): string {
  const others: Record<string, string> = { mac_only: "This computer", guest: "Guest" };
  return RIGHTS.find((one) => one.value === (rights ?? "all"))?.title ?? others[rights!] ?? "Restricted";
}

export function routeLabel(route: string): string {
  return { relay: "Via relay", tailscale: "Via Tailscale", local: "Here", ssh: "SSH" }[route] ?? "Same network";
}
