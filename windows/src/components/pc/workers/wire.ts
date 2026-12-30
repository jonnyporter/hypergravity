import type { WorkersResponse } from "../../../types/hypergravity";
import type { Usage } from "../../settings/wire";

/** What the helper answers about agents and their limits, as `shared/Models/Workers.swift` reads it. */

export interface Outlook {
  left: number;
  to_come: number;
  resets_at?: number | null;
  used_up_until?: number | null;
  runs_out_at?: number | null;
  seen_at?: number;
}

export interface TrackRecord {
  sessions: number;
  landed: number;
  median_minutes?: number | null;
  median_rounds?: number | null;
}

export interface Amounts {
  tokens_in?: number;
  tokens_cached?: number;
  tokens_out?: number;
  estimated_usd?: number | null;
}

export interface UsageDay extends Amounts {
  day: string;
  by_model?: Array<Amounts & { model_id: string }>;
}

export interface Cost extends Amounts {
  by_day?: UsageDay[];
}

export interface Entry {
  id: string;
  name: string;
  usage: Usage[];
  outlook?: Outlook | null;
  record?: TrackRecord | null;
  cost?: Cost | null;
}

export interface Run {
  session_id?: string | null;
  title?: string | null;
  agent_id: string;
  project?: string | null;
  outcome?: string | null;
  minutes?: number | null;
  rounds?: number | null;
  estimated_usd?: number | null;
  deleted?: boolean;
  at?: string | null;
}

export type WorkerSettings = WorkersResponse["settings"];
export type Guards = WorkerSettings["guards"];
export type Workers = Omit<WorkersResponse, "agents"> & { agents: Entry[] };

/** The helper's name for a model on this PC, in the place of an agent. */
export const LOCAL = "local";
