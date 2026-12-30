import type { ModelInfo, ServerStatus } from "../../../types/hypergravity";

/** What the helper answers about models, as `shared/Models/Models.swift` reads it. */

export type ModelState =
  | "loaded"
  | "loading"
  | "ready"
  | "too_large"
  | "downloading"
  | "incomplete"
  | "drive_missing"
  | "no_access"
  | "unsupported";

export interface HelperModel {
  state: "there" | "built_in" | "missing" | "downloading";
  used: boolean;
  size_bytes: number;
  line: string;
  download_id?: string | null;
}

export interface Model extends ModelInfo {
  folder?: string | null;
  repo?: string | null;
  owners?: string[];
  helper?: HelperModel | null;
}

export interface ModelPlace {
  path: string;
  name: string;
  kind: "app" | "own" | "added" | (string & {});
  state: "there" | "drive_missing" | "drive_silent" | "no_access" | (string & {});
  line?: string | null;
  models: number;
  left_out?: number;
}

export interface Catalog {
  models: Model[];
  places?: ModelPlace[];
  engines?: Record<string, unknown>;
  looking?: boolean;
}

export interface Download {
  id: string;
  repo: string;
  variant?: string | null;
  display_name: string;
  state: "waiting" | "running" | "paused" | "offline" | "checking" | "done" | "failed" | "cancelled";
  line: string;
  progress: number;
  done_bytes: number;
  total_bytes: number;
  bytes_per_second?: number | null;
  left_line?: string | null;
  folder?: string | null;
  model_id?: string | null;
  helper_of?: string | null;
}

/** The model that is loaded or loading, from `GET /api/status`. */
export interface ModelNow {
  model_id: string;
  display_name: string;
  engine?: string | null;
  state: "loaded" | "loading";
  line?: string | null;
  progress?: number | null;
  doing?: "reading" | "writing" | "preparing" | null;
  memory_bytes?: number | null;
  memory_note?: string | null;
  context_length?: number | null;
  read_per_second?: number | null;
  write_per_second?: number | null;
  unloads_at?: string | null;
}

export interface LastModel {
  model_id: string;
  display_name: string;
  line: string;
}

export interface Hardware {
  os?: string | null;
  os_name?: string | null;
  cpu?: string | null;
  memory_unified?: boolean | null;
  gpu_name?: string | null;
  gpu_backend?: string | null;
  gpu_memory_total_gb?: number | null;
  gpu_memory_available_gb?: number | null;
}

export type Status = Omit<ServerStatus, "model"> & {
  model?: ModelNow | null;
  last_model?: LastModel | null;
  hardware?: Hardware | null;
};

export interface Loading {
  model_id: string;
  progress: number;
}

export type Fit = "yes" | "tight" | "no";

export interface OfferVariant {
  repo: string;
  variant?: string;
  quant_format?: string;
  size_bytes?: number;
  fit?: Fit;
}

export interface Offer extends OfferVariant {
  display_name?: string;
  publisher?: string;
  engine?: string | null;
  variants?: OfferVariant[];
  context_auto?: number | null;
  licence?: string | null;
  licence_line?: string | null;
  gated?: boolean;
  gated_line?: string | null;
  page?: string | null;
  have?: "no" | "yes" | "downloading";
  model_id?: string | null;
  download_id?: string | null;
  helper_bytes?: number | null;
  helper_line?: string | null;
  room_line?: string | null;
  note?: string | null;
}

export interface Offers {
  models?: Offer[];
  line?: string | null;
  retryable?: boolean | null;
}

export const isFinished = (download: Download): boolean => download.state === "done" || download.state === "cancelled";
