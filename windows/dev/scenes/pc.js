// This PC with its agents and models, from ParityBookTests.swift. `?pc=` names what is different:
// loading, disk, usage, downloads, looking, empty, old, trouble.
import { answers } from "virtual:book";
import * as samples from "../samples.js";
import { given as ofSettings } from "./settings.js";

const fail = (status, detail, body) => {
  throw JSON.stringify({ __hg_api_error__: true, status, detail, body });
};
const missing = () => fail(404, "Not Found");
const only = (query) => query.get("pc");
const day = (back, tokens, dollars) => ({
  day: new Date(Date.now() - back * 86_400_000).toISOString().slice(0, 10), tokens_in: tokens, tokens_cached: tokens * 0.8, tokens_out: tokens / 40, estimated_usd: dollars,
});
const cost = (tokens, dollars) => ({
  tokens_in: tokens, tokens_cached: tokens * 0.82, tokens_out: tokens / 40, estimated_usd: dollars, is_estimate: true,
  by_day: [
    { ...day(0, tokens / 2, dollars && dollars / 2), by_model: [{ model_id: "opus-5.6", tokens_in: tokens / 2, tokens_cached: tokens * 0.4, tokens_out: tokens / 80, estimated_usd: dollars && dollars / 2 }] },
    day(1, tokens / 3, dollars && dollars / 3),
    day(3, tokens / 6, dollars && dollars / 6),
  ],
});

const status = (query, base) => {
  const what = only(query);
  if (what === "loading") return { ...base, loaded_models: [], model: { model_id: "pc-m2", display_name: "Gemma 4 Vision 27B", engine: "llama_cpp", state: "loading", progress: 0.42 } };
  if (what === "disk") return { ...base, model_memory_gb: 13.8, model_moved_out_gb: 9.1, swap_used_gb: 11 };
  if (what === "empty" || what === "looking") return { ...base, loaded_models: [], model: null, last_model: null, model_memory_gb: 0 };
  return base;
};

const downloading = {
  id: "d1", repo: "Qwen/Qwen3.5-Coder-14B-GGUF", display_name: "Qwen3.5 Coder 14B", state: "running", line: "Downloading", progress: 0.37,
  done_bytes: 3.18e9, total_bytes: 8.6e9, bytes_per_second: 48_200_000, left_line: "About 2 minutes left",
};
const places = [{ path: "C:\\Models", name: "Models", kind: "own", state: "there", models: 3 }, { path: "D:\\Weights", name: "NVMe Weights", kind: "added", state: "there", models: 1, left_out: 2 }];
const engines = { llama_cpp: { there: true } };

const models = (query) => {
  const what = only(query);
  const all = samples.pcModels.map((model) => (what === "loading" && model.id === "pc-m1" ? { ...model, loaded: false, state: "ready" } : what === "loading" && model.id === "pc-m2" ? { ...model, state: "loading", progress: 0.42 } : model));
  if (what === "empty") return { models: [], places: [places[0]], engines, looking: false };
  if (what === "looking") return { models: [], places: [], engines, looking: true };
  if (what === "trouble") return { models: all.slice(1), places: [places[0], { ...places[1], state: "drive_missing" }], engines, looking: false };
  if (what === "downloads") {
    return {
      models: [
        ...all,
        { id: "download:d1", display_name: "Qwen3.5 Coder 14B", architecture: "qwen3", params_label: "14B", quant_format: "GGUF Q4_K_M", size_bytes: 8.6e9, loaded: false, fits_in_memory: true, state: "downloading", progress: 0.37, download_id: "d1", repo: downloading.repo },
        { id: "half", display_name: "Mistral Small 4 24B", architecture: "mistral", params_label: "24B", quant_format: "GGUF Q5_K_M", size_bytes: 16.9e9, loaded: false, fits_in_memory: true, state: "incomplete", repo: "mistralai/Mistral-Small-4-GGUF" },
        { id: "helped", display_name: "Qwen3 Next 30B", architecture: "qwen3", params_label: "30B", quant_format: "GGUF Q4_K_M", size_bytes: 18.2e9, loaded: false, fits_in_memory: true, state: "ready", fit: "tight", helper: { state: "missing", used: false, size_bytes: 1.8e9, line: "Qwen3 Draft 1.5B speeds up replies" }, folder: "C:\\Models\\Qwen3-Next-30B-Q4_K_M.gguf", context_max: 262144, context_auto: 32768, context_possible: 98304, context_memory: [{ tokens: 32768, bytes: 19e9 }, { tokens: 98304, bytes: 24e9 }, { tokens: 262144, bytes: 37e9 }] },
      ],
      places, engines, looking: false,
    };
  }
  return { models: all, places, engines, looking: false };
};

const workers = (query) => {
  const what = only(query);
  if (what === "old" || what === "empty") return missing();
  const plain = samples.workers;
  if (what !== "usage") return plain;
  return {
    ...plain,
    advice: { ...plain.advice, plan: "codex", line: "Codex runs low before its week is over. A model on this computer can take small tasks." },
    agents: [
      { ...plain.agents[0], cost: cost(4_820_000, 18.4) },
      ...plain.agents.slice(1, 2),
      { ...plain.agents[2], cost: cost(3_150_000, 12.1) },
      { id: "local", name: "Local", kind: "local", state: "ready", usage: [], cost: cost(680_000, null) },
    ],
  };
};

const runs = Array.from({ length: 58 }, (_, index) => ({
  session_id: String(index % 6), title: ["Delivery dates across time zones", "Track returned parcels", "Export customs manifest"][index % 3], agent_id: "claude", project: ["/example/Harbor", "/example/Windward"][index % 2],
  outcome: index % 4 ? "Reached main" : "Closed", minutes: 3 + (index % 9), rounds: 1 + (index % 3), estimated_usd: 0.4 + (index % 5) / 4, deleted: index % 7 === 3, at: "2026-12-28T18:00:00Z",
}));

const night = {
  stop_reason: "The plan ran out", ready: [{ title: "Track returned parcels", proof: "+84 -12, 32 checks passed" }], needs_you: [{ title: "Import station records", question: "Keep the old names?" }],
  not_done: [], cost: { duration_seconds: 7440, local_tasks: 1, estimated_usd: 3.2 },
};
const question = "Move Gemma 4 Vision 27B to the Recycle Bin? LM Studio uses it, too.";
const settings = { idle_minutes: 30, folder: "C:\\Models", folder_for_new: "C:\\Models", keep_read_gb: 20, run_with: "own", use_helper_models: false };

/** The other pages of the book keep their own samples. */
const here = (make, other) => (request, more) => (more.query.has("pc") ? make(more.query, request) : typeof other === "function" ? other(request, more) : other);

export const operations = {
  status: here((query) => status(query, answers.statusPC), answers.statusPC),
  models: here(models, { models: samples.pcModels, places: places.map(({ left_out: _, ...place }) => place), engines, looking: false }),
  agents: here((query) => (only(query) === "old" || only(query) === "empty" ? missing() : { supports_management: true, agents: query.get("agents") === "setup" ? ofSettings["GET /api/agents"](null, { query }).agents : samples.agents }), ofSettings["GET /api/agents"]),
  get_workers: here(workers, samples.workers),
  get_model_settings: here(() => settings, ofSettings["GET /api/models/settings"]),
  update_model_settings: here((_, { patch }) => ({ ...settings, ...patch }), ofSettings["PATCH /api/models/settings"]),
  list_places: here((query) => (query.has("places") ? ofSettings["GET /api/places"](null, { query }) : { places: ofSettings["GET /api/places"](null, { query: new URLSearchParams("alone=1") }).places }), ofSettings["GET /api/places"]),
};
export const given = {
  "GET /api/workers/runs": ({ limit, offset }) => ({ runs: runs.slice(offset ?? 0, (offset ?? 0) + (limit ?? 50)), total: runs.length, offset: offset ?? 0, limit: limit ?? 50, has_more: (offset ?? 0) + (limit ?? 50) < runs.length }),
  "PATCH /api/workers/settings": ({ patch }, { query }) => {
    if (only(query) === "trouble") fail(500, "The settings could not be saved. The disk is full.");
    return { ...samples.workers.settings, ...patch };
  },
  "GET /api/models/loading": (_, { query }) => ({ loading: only(query) === "loading" ? { model_id: "pc-m2", progress: 0.42 } : null }),
  "GET /api/models/downloads": (_, { query }) => ({ downloads: only(query) === "downloads" ? [downloading] : [] }),
  "GET /api/night/report": (_, { query }) => (query.has("night") ? night : missing()),
  "POST /api/models/trash": ({ confirmed }) => {
    if (!confirmed) fail(409, question, { detail: question, question, apps: ["LM Studio"] });
    return { done: true };
  },
};
