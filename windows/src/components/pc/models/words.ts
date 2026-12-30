import { count, number, parseTime } from "../../../model/words";
import { gigabytes, lengthLabel, sizeText } from "../../composer/lengths";
import type { Catalog, Download, HelperModel, LastModel, Loading, Model, ModelNow, ModelPlace, ModelState } from "./wire";
import { isFinished } from "./wire";

/** What stands beside a model, as `ModelRowWords` and `ModelPageModel` say it on the Mac. */

const share = (value: number | null | undefined): number => (Number.isFinite(value) ? Math.min(Math.max(value ?? 0, 0), 1) : 0);
export const percent = (value: number | null | undefined): number => Math.round(share(value) * 100);
const isThere = (text: string | null | undefined): text is string => !!text && text.trim() !== "";
const joined = (...parts: Array<string | null | undefined>) => parts.filter(isThere).join(", ");

function stateOfModel(model: Model): ModelState {
  if (model.state) return model.state as ModelState;
  return model.loaded ? "loaded" : model.fits_in_memory ? "ready" : "too_large";
}

export function nowLine(now: ModelNow | null | undefined, last: LastModel | null | undefined, at: Date): { name: string; detail: string } | null {
  if (now) return { name: now.display_name, detail: detailOf(now, at) };
  return isThere(last?.line) ? { name: last.display_name, detail: last.line } : null;
}

function detailOf(now: ModelNow, at: Date): string {
  const done = now.progress == null ? "" : `, ${percent(now.progress)}%`;
  if (now.state === "loading") return now.line || `Loading${done}`;
  if (now.doing === "reading") return `Reading${done}`;
  if (now.doing === "writing") {
    const speed = now.write_per_second ?? 0;
    return speed >= 0.5 ? `Writing, ${count(Math.round(speed), "word")} a second` : "Writing";
  }
  if (now.doing === "preparing") return "Preparing";
  const ends = parseTime(now.unloads_at);
  if (!ends) return now.line || "Loaded";
  const left = (ends.getTime() - at.getTime()) / 1000;
  return left < 45 ? "Unloads in under a minute if unused" : `Unloads in ${count(Math.max(1, Math.round(left / 60)), "minute")} if unused`;
}

function speedText(bytes: number | null | undefined): string | null {
  if (!bytes || bytes <= 0) return null;
  if (bytes >= 999_500_000) return `${gigabytes(bytes / 1e9)} a second`;
  if (bytes >= 999_500) {
    const amount = bytes / 1e6;
    return `${amount.toLocaleString("en-US", { maximumFractionDigits: amount < 9.95 ? 1 : 0 })} MB a second`;
  }
  return bytes >= 1000 ? `${number(Math.max(1, Math.round(bytes / 1000)))} KB a second` : `${number(bytes)} B a second`;
}

/** Its speed and what is left, unless the helper's words have them already. */
function downloadLine(base: string, download?: Download): string {
  const speed = download?.state === "running" ? speedText(download.bytes_per_second) : null;
  const left = download?.left_line;
  return joined(base, speed && !base.includes(speed) ? speed : null, left && !base.includes(left) ? left : null);
}

function fitText(model: Model): string {
  if (model.size_bytes <= 0) return model.is_vision ? "Size unknown, supports images" : "Size unknown";
  if (!model.fits_in_memory) return "Too large for your computer";
  return model.is_vision ? "Fits, supports images" : "Fits";
}

const STATES: Partial<Record<ModelState, string>> = {
  loaded: "Loaded",
  downloading: "Downloading",
  incomplete: "Download stopped, missing files",
  drive_missing: "Drive disconnected",
  no_access: "Windows doesn’t allow access to its folder",
  unsupported: "Not supported in this version",
};

export function stateLine(model: Model, download?: Download): string {
  const state = stateOfModel(model);
  const base = model.line || (state === "loading" ? (model.progress == null ? "Loading" : `Loading, ${percent(model.progress)}%`) : (STATES[state] ?? fitText(model)));
  return state === "downloading" ? downloadLine(base, download) : base;
}

export const subtitleOf = (model: Model, download?: Download): string => joined(stateLine(model, download), ...(model.notes ?? []));

export function helperLine(helper: HelperModel, download?: Download): string {
  const base = helper.line || download?.line || "";
  return helper.state === "downloading" ? downloadLine(base, download) : base;
}

const familyOf = (model: Model): string => (model.architecture?.trim().toLowerCase() === "unknown" ? "" : (model.architecture ?? "").trim());
export const identityOf = (model: Model): string => joined(familyOf(model), model.params_label, model.quant_format);

/** 0...1 while it loads or downloads. */
export function progressOf(model: Model, download?: Download): number | null {
  const state = stateOfModel(model);
  if (state === "loading") return share(model.progress);
  return state === "downloading" ? share(download?.progress ?? model.progress) : null;
}

export interface Fact {
  title: string;
  value: string;
  isMono?: boolean;
  note?: string | null;
  canReveal?: boolean;
}

export function listed(items: string[]): string {
  if (items.length < 3) return items.join(" and ");
  return `${items.slice(0, -1).join(", ")}, and ${items[items.length - 1]}`;
}

const known = (value: number | null | undefined) => (value && value > 0 ? value : null);

function longest(model: Model): { value: string; isMono: boolean } | null {
  const [most, possible] = [known(model.context_max), known(model.context_possible)];
  if (most) return possible && possible < most ? { value: `${lengthLabel(most)}, ${lengthLabel(possible)} fits`, isMono: false } : { value: lengthLabel(most), isMono: true };
  return possible ? { value: `${lengthLabel(possible)} fits`, isMono: false } : null;
}

/** The helper's note tells where the Mac's Activity Monitor counts it. */
export const memoryNote = (now: ModelNow | null | undefined): string | null => (now?.memory_note && !now.memory_note.includes("Activity Monitor") ? now.memory_note : null);

export function factsOf(model: Model, now: ModelNow | null, runsHere: boolean): Fact[] {
  const state = stateOfModel(model);
  const facts: Fact[] = [];
  const size = sizeText(model.size_bytes);
  if (size) facts.push({ title: "Size on disk", value: size, isMono: true });
  if (!["downloading", "incomplete", "unsupported"].includes(state)) {
    const isLive = state === "loaded" && now?.model_id === model.id;
    const memory = sizeText((isLive ? now?.memory_bytes : null) ?? model.memory_bytes ?? 0);
    if (memory) facts.push({ title: "Memory when loaded", value: memory, isMono: true, note: isLive ? memoryNote(now) : null });
  }
  if (state !== "downloading") {
    const length = longest(model);
    if (length) facts.push({ title: "Longest conversation", ...length });
    if (!(state === "incomplete" && !familyOf(model) && model.engine == null)) {
      const can = (title: string, does: boolean | undefined) => facts.push({ title, value: does ? "Yes" : "No" });
      if (runsHere) {
        can("Can use tools", model.uses_tools ?? true);
        can("Thinks first", model.thinks);
      }
      can("Can read images", model.is_vision);
    }
  }
  if (model.folder) facts.push({ title: "Location", value: model.folder, isMono: true, canReveal: state !== "drive_missing" && state !== "downloading" });
  const owners = (model.owners ?? []).filter(isThere);
  if (owners.length) facts.push({ title: "Also used by", value: listed(owners) });
  return facts;
}

const PLACES: Record<string, string> = {
  drive_missing: "Drive disconnected",
  drive_silent: "Drive not responding",
  no_access: "Windows doesn’t allow access to its folder",
};

export function placeProblem(place: ModelPlace): string | null {
  if (place.state === "there") return null;
  if (isThere(place.line)) return place.line.trim();
  return joined(PLACES[place.state] ?? "Folder isn’t available", place.name);
}

/** Where models were looked for, and how many files there are none. */
export function placesSummary(places: ModelPlace[]): string {
  const found = [...new Set(places.map((place) => place.name.trim()).filter(Boolean))];
  const left = places.reduce((sum, place) => sum + Math.max(0, place.left_out ?? 0), 0);
  return [
    found.length ? `Checked ${found.length > 3 ? `${found[0]}, ${found[1]}, and ${found.length - 2} more` : listed(found)}.` : "",
    left === 1 ? "Skipped 1 file that isn’t a conversation model." : left > 1 ? `Skipped ${count(left, "file")} that aren’t conversation models.` : "",
  ]
    .filter(Boolean)
    .join(" ");
}

// The list

const ORDER: Record<ModelState, number> = { loaded: 0, loading: 1, downloading: 2, ready: 3, drive_missing: 4, no_access: 4, incomplete: 4, too_large: 5, unsupported: 6 };

export function downloadIdOf(model: Model): string | null {
  return model.download_id || (model.id.startsWith("download:") ? model.id.slice("download:".length) : null) || null;
}

const withDownload = (model: Model, download: Download): Model => ({
  ...model,
  state: "downloading",
  download_id: download.id,
  line: download.line,
  progress: download.progress,
  size_bytes: download.total_bytes > 0 ? download.total_bytes : model.size_bytes,
});

const rowOf = (download: Download): Model => ({
  ...withDownload({ id: `download:${download.id}`, display_name: download.display_name } as Model, download),
  architecture: "",
  params_label: "",
  quant_format: "",
  size_bytes: download.total_bytes,
  loaded: false,
  is_abliterated: false,
  is_vision: false,
  fits_in_memory: true,
  repo: download.repo,
  folder: download.folder,
});

function withHelper(model: Model, download: Download | undefined, cancelled: ReadonlySet<string>): Model {
  const helper = model.helper;
  const isOver = download ? download.state === "cancelled" && helper?.download_id === download.id : !!helper?.download_id && cancelled.has(helper.download_id);
  if (isOver && helper) return { ...model, helper: { ...helper, state: "missing", used: false, download_id: null } };
  if (!download || isFinished(download)) return model;
  return {
    ...model,
    helper: { state: "downloading", used: false, size_bytes: download.total_bytes || helper?.size_bytes || 0, line: download.line, download_id: download.id },
  };
}

/** Everything in the order one looks for it: loaded, on its way, ready, not there now, not for this PC. */
export function rowsOf(catalog: Catalog | null, downloads: Download[], cancelled: ReadonlySet<string>, now: ModelNow | null, loading: Loading | null): Model[] {
  const models = catalog?.models ?? [];
  const ids = new Set(models.map((model) => model.id));
  const shown = new Set<string>();
  const rows: Model[] = [];
  for (const listedModel of models) {
    let model = withHelper(listedModel, downloads.find((one) => one.helper_of === listedModel.id), cancelled);
    const state = stateOfModel(model);
    if (state === "downloading") {
      const id = downloadIdOf(model);
      if (id && cancelled.has(id)) continue;
      const download = downloads.find((one) => one.id === id);
      if (download) {
        shown.add(download.id);
        if (download.state === "cancelled" || (download.state === "done" && download.model_id && ids.has(download.model_id))) continue;
        model = withDownload(model, download);
      }
    } else if (state === "incomplete") {
      const download = downloads.find(
        (one) => !one.helper_of && !isFinished(one) && !shown.has(one.id) && ((!!model.repo && one.repo === model.repo) || (!!model.folder && one.folder === model.folder))
      );
      if (download) {
        shown.add(download.id);
        model = withDownload(model, download);
      }
    }
    if (loading?.model_id === model.id) {
      model = { ...model, state: "loading", loaded: false, progress: loading.progress, line: `Loading, ${percent(loading.progress)}%` };
    } else if (loading && state === "loading") {
      model = { ...model, state: model.fits_in_memory ? "ready" : "too_large", loaded: false, progress: null, line: null };
    } else if (now?.model_id === model.id && now.state === "loaded" && state === "loaded") {
      model = { ...model, line: now.line ?? model.line, memory_bytes: now.memory_bytes ?? model.memory_bytes, context_length: now.context_length ?? model.context_length };
    }
    rows.push({ ...model, state: stateOfModel(model) });
  }
  for (const download of downloads) {
    if (download.helper_of || isFinished(download) || shown.has(download.id) || (download.model_id && ids.has(download.model_id))) continue;
    rows.push(rowOf(download));
  }
  const byName = new Intl.Collator("en-US", { sensitivity: "base", numeric: true });
  return rows.sort((a, b) => ORDER[a.state as ModelState] - ORDER[b.state as ModelState] || byName.compare(a.display_name, b.display_name) || a.id.localeCompare(b.id));
}
