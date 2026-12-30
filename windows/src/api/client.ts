import { isTauriRuntime } from "./connection";
import type {
  AgentInfo,
  AgentMode,
  AppIconChoice,
  ApprovalDecision,
  BinaryPayload,
  ComputerAbout,
  ComputerState,
  DecisionsResponse,
  DeviceRights,
  DoctorLine,
  EnvPage,
  ExternalMcpStatus,
  FolderListResponse,
  GitIncomingResponse,
  GitStateResponse,
  GroupSummary,
  HealthResponse,
  HostInfo,
  ImportsListResponse,
  ModelDownload,
  ModelSettings,
  ModelsResponse,
  NightPlanResponse,
  NightStatusResponse,
  OpenFileResponse,
  PairedDevice,
  PairingCodeResponse,
  PairingKind,
  PairingPlaces,
  PermissionsReport,
  PlaceInfo,
  PlaceTarget,
  PreviewInfo,
  ProjectActionsResponse,
  PendingWork,
  ProjectSummary,
  ProofSummary,
  RaceComparison,
  ReasoningEffort,
  RuleSuggestion,
  RulesListResponse,
  SandboxPolicy,
  SearchSessionsResponse,
  ServerSettings,
  ServerStatus,
  SessionChangesResponse,
  SessionDelivery,
  SessionDeliveryState,
  SessionDetail,
  SessionFileResponse,
  SessionSetupStatus,
  SessionSummary,
  StorageReport,
  SuggestedWorkspacesResponse,
  SureFacts,
  TerminalRecord,
  ToolsSnapshot,
  TurnWorker,
  UpdateActivity,
  UpdateSettingsPatch,
  VoicesStatus,
  Work,
  WorkerRunsResponse,
  WorkersResponse,
  WorkspaceStartersResponse,
  WorkspacesResponse,
} from "../types/hypergravity";

export const UNREACHABLE = "Couldn’t reach your computer.";

export class ApiError extends Error {
  detail: string;
  status?: number;
  sure?: SureFacts;
  body?: Record<string, unknown>;
  /** The person was asked and said no. There is nothing to show then. */
  cancelled: boolean;
  /** The helper gave no answer. */
  isUnreachable: boolean;

  constructor(
    detail: string,
    opts?: { status?: number; sure?: SureFacts; body?: Record<string, unknown>; cancelled?: boolean; isUnreachable?: boolean }
  ) {
    super(detail || (opts?.cancelled ? "" : UNREACHABLE));
    this.cancelled = opts?.cancelled ?? false;
    this.isUnreachable = opts?.isUnreachable ?? false;
    this.detail = detail;
    this.status = opts?.status;
    this.sure = opts?.sure;
    this.body = opts?.body;
  }
}

export function parseIpcError(err: unknown): ApiError {
  const raw =
    typeof err === "string" ? err : err instanceof Error ? err.message : "";
  if (raw.startsWith("{") && raw.includes('"__hg_api_error__"')) {
    try {
      const parsed = JSON.parse(raw) as {
        __hg_api_error__?: boolean;
        status?: number;
        detail?: string;
        unreachable?: boolean;
        body?: Record<string, unknown>;
      };
      if (parsed.__hg_api_error__) {
        const body = parsed.body;
        const sure =
          body && typeof body.sure === "object" && body.sure !== null
            ? (body.sure as SureFacts)
            : undefined;
        return new ApiError(parsed.detail || (parsed.status ? `Your computer couldn’t do that (${parsed.status}).` : ""), {
          status: parsed.status,
          isUnreachable: parsed.unreachable,
          sure,
          body,
        });
      }
    } catch {
      // Fall through to plain ApiError.
    }
  }
  return new ApiError(raw);
}

/** Shows what a change does and makes it with the code for those facts, or fails as `cancelled`. */
export interface SessionContext {
  supported: boolean;
  used: number;
  limit: number;
  estimated: boolean;
  busy: boolean;
  compacted: boolean;
  can_compact: boolean;
  compact_estimate?: number | null;
  revision: string;
}

type Ask = (facts: SureFacts, run: (code: string) => Promise<unknown>) => Promise<unknown>;
let ask: Ask | null = null;

/** The window that can ask says so, and takes it back when it no longer can. */
export function askBeforeChanges(next: Ask): () => void {
  ask = next;
  return () => {
    if (ask === next) ask = null;
  };
}

/** Without a code the person is asked here when the helper wants that. With one, also an empty one, the caller asks. */
async function callIpc<T>(
  request: Record<string, unknown>,
  sureCode?: string | null
): Promise<T> {
  if (!isTauriRuntime()) {
    throw new ApiError("Hypergravity local API is only available inside the desktop shell.");
  }
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    const args: Record<string, unknown> = { request };
    if (sureCode) {
      args.sureCode = sureCode;
    }
    return await invoke<T>("api_call", args);
  } catch (err) {
    const problem = parseIpcError(err);
    if (problem.sure && sureCode === undefined && ask) {
      return (await ask(problem.sure, (code) => callIpc(request, code))) as T;
    }
    throw problem;
  }
}

// --- Native Windows Desktop Shell Commands ---

export async function setAppIcon(choice: AppIconChoice): Promise<void> {
  if (!isTauriRuntime()) return;
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("set_app_icon", { choice });
  } catch (err) {
    throw parseIpcError(err);
  }
}

export async function pickFolder(): Promise<string | null> {
  if (!isTauriRuntime()) return null;
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    return await invoke<string | null>("pick_folder");
  } catch (err) {
    throw parseIpcError(err);
  }
}

export async function openExternalUrl(url: string): Promise<void> {
  if (!isTauriRuntime()) return;
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("open_external_url", { url });
  } catch (err) {
    throw parseIpcError(err);
  }
}

export const api = {
  // --- Native Shell Helpers ---
  setAppIcon,
  pickFolder,
  openExternalUrl,

  // --- Core, Health, Doctor, Storage, Diagnostics, Updates, Glance, Widgets, Keys, Sure ---

  health(): Promise<HealthResponse> {
    return callIpc<HealthResponse>({ operation: "health" });
  },

  getStatus(): Promise<ServerStatus> {
    return callIpc<ServerStatus>({ operation: "status" });
  },

  getDoctor(): Promise<DoctorLine[]> {
    return callIpc<DoctorLine[]>({ operation: "get_doctor" });
  },

  repairDoctor(
    action: "safe" | "processes",
    confirm = false,
    sureCode?: string
  ): Promise<DoctorLine[]> {
    return callIpc<DoctorLine[]>(
      { operation: "repair_doctor", action, confirm },
      sureCode
    );
  },

  getStorage(): Promise<StorageReport> {
    return callIpc<StorageReport>({ operation: "get_storage" });
  },

  compactStorage(
    kind: "conversations" | "checkpoints" | "kept",
    opts?: { path?: string | null; confirm?: boolean; sureCode?: string }
  ): Promise<{ done: boolean }> {
    return callIpc<{ done: boolean }>(
      {
        operation: "compact_storage",
        kind,
        path: opts?.path ?? null,
        confirm: opts?.confirm ?? false,
      },
      opts?.sureCode
    );
  },

  getDiagnostics(): Promise<Record<string, unknown>> {
    return callIpc<Record<string, unknown>>({ operation: "get_diagnostics" });
  },

  getUpdateActivity(): Promise<UpdateActivity> {
    return callIpc<UpdateActivity>({ operation: "get_update_activity" });
  },

  getPending(): Promise<PendingWork> {
    return callIpc<PendingWork>({ operation: "get_pending" });
  },

  getGlance(): Promise<Record<string, unknown>> {
    return callIpc<Record<string, unknown>>({ operation: "get_glance" });
  },

  listWidgets(): Promise<{ widgets: Array<Record<string, unknown>> }> {
    return callIpc<{ widgets: Array<Record<string, unknown>> }>({ operation: "list_widgets" });
  },

  putWidget(slot: string, payload: Record<string, unknown>): Promise<Record<string, unknown>> {
    return callIpc({ operation: "put_widget", slot, payload });
  },

  deleteWidget(slot: string, sureCode?: string): Promise<{ deleted: boolean; slot: string }> {
    return callIpc({ operation: "delete_widget", slot }, sureCode);
  },

  getKeys(): Promise<Record<string, unknown>> {
    return callIpc<Record<string, unknown>>({ operation: "get_keys" });
  },

  updateKeys(payload: Record<string, unknown>): Promise<Record<string, unknown>> {
    return callIpc<Record<string, unknown>>({ operation: "update_keys", payload });
  },

  listSnippets(): Promise<Record<string, string>> {
    return callIpc<Record<string, string>>({ operation: "list_snippets" });
  },

  saveSnippet(payload: { name: string; text: string; remove?: boolean }): Promise<Record<string, string>> {
    return callIpc<Record<string, string>>({ operation: "save_snippet", payload });
  },

  checkSure(
    method: "POST" | "PUT" | "PATCH" | "DELETE",
    path: string,
    body?: Record<string, unknown> | null
  ): Promise<SureFacts> {
    return callIpc<SureFacts>({
      operation: "check_sure",
      method,
      path,
      body: body ?? null,
    });
  },

  getWorkspaces(path?: string): Promise<WorkspacesResponse> {
    return callIpc<WorkspacesResponse>({ operation: "workspaces", path: path ?? null });
  },

  getSuggestedWorkspaces(): Promise<SuggestedWorkspacesResponse> {
    return callIpc<SuggestedWorkspacesResponse>({ operation: "workspaces_suggested" });
  },

  getWorkspaceStarters(path: string): Promise<WorkspaceStartersResponse> {
    return callIpc<WorkspaceStartersResponse>({ operation: "workspaces_starters", path });
  },

  // --- Settings, Permissions, Pairing, Devices, Computer Use, Screen ---

  getSettings(): Promise<ServerSettings> {
    return callIpc<ServerSettings>({ operation: "get_settings" });
  },

  updateSettings(patch: UpdateSettingsPatch): Promise<ServerSettings> {
    return callIpc<ServerSettings>({ operation: "update_settings", patch });
  },

  getPairingPlaces(): Promise<PairingPlaces> {
    return callIpc<PairingPlaces>({ operation: "pairing_places" });
  },

  createPairingCode(opts?: {
    kind?: PairingKind;
    rights?: DeviceRights;
  }, sureCode?: string): Promise<PairingCodeResponse> {
    return callIpc<PairingCodeResponse>({
      operation: "create_pairing",
      kind: opts?.kind ?? null,
      rights: opts?.rights ?? null,
    }, sureCode);
  },

  cancelPairing(): Promise<{ status?: string }> {
    return callIpc({ operation: "cancel_pairing" });
  },

  rotatePairing(sureCode?: string): Promise<{ status: string }> {
    return callIpc({ operation: "rotate_pairing" }, sureCode);
  },

  async getDevices(): Promise<PairedDevice[]> {
    const data = await callIpc<{ devices?: PairedDevice[] }>({ operation: "devices" });
    return data.devices ?? [];
  },

  getDevicesInfo(): Promise<{
    devices: PairedDevice[];
    paired_before?: boolean;
    old_phone_here?: boolean;
  }> {
    return callIpc({ operation: "devices" });
  },

  getDeviceMe(): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_device_me" });
  },

  updateDevice(
    deviceId: string,
    patch: { rights?: DeviceRights; allow_terminal?: boolean },
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_device", id: deviceId, patch }, sureCode);
  },

  revokeDevice(deviceId: string, sureCode?: string): Promise<{ deleted?: boolean }> {
    return callIpc({ operation: "revoke_device", id: deviceId }, sureCode);
  },

  startLmStudio(): Promise<Record<string, unknown>> {
    return callIpc({ operation: "start_lm_studio" });
  },

  getPermissions(): Promise<PermissionsReport> {
    return callIpc<PermissionsReport>({ operation: "get_permissions" });
  },

  updatePermissions(states: Record<string, boolean>): Promise<PermissionsReport> {
    return callIpc<PermissionsReport>({ operation: "update_permissions", states });
  },

  getPermissionFolders(): Promise<string[]> {
    return callIpc<string[]>({ operation: "get_permission_folders" });
  },

  checkPermissionFolder(key: string): Promise<{ given: boolean }> {
    return callIpc<{ given: boolean }>({ operation: "check_permission_folder", key });
  },

  /** `need` checks that permission anew. */
  getComputer(need?: "accessibility" | "screen"): Promise<ComputerAbout> {
    return callIpc({ operation: "get_computer", need });
  },

  updateComputer(
    patch: { is_on?: boolean; asks?: "each" | "serious" | "never" },
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_computer", patch }, sureCode);
  },

  requestComputerPermission(ask: "accessibility" | "screen"): Promise<ComputerAbout> {
    return callIpc({ operation: "request_computer_permission", ask });
  },

  listComputerApps(search?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "list_computer_apps", search: search ?? null });
  },

  getComputerActive(wait = false): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_computer_active", wait });
  },

  stopComputer(): Promise<Record<string, unknown>> {
    return callIpc({ operation: "stop_computer" });
  },

  listComputerGrants(): Promise<Record<string, unknown>> {
    return callIpc({ operation: "list_computer_grants" });
  },

  revokeComputerGrant(payload: {
    owner: string;
    until: string;
    what: string;
  }, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "revoke_computer_grant", payload }, sureCode);
  },

  listComputerLearned(): Promise<Record<string, unknown>> {
    return callIpc({ operation: "list_computer_learned" });
  },

  deleteComputerLearned(id: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "delete_computer_learned", id });
  },

  getSessionComputer(sessionId: string, last?: number): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_session_computer", id: sessionId, last: last ?? null });
  },

  updateSessionComputer(
    sessionId: string,
    change: boolean | { strict: boolean },
    sureCode?: string
  ): Promise<ComputerState> {
    const patch = typeof change === "boolean" ? { is_on: change } : change;
    return callIpc({ operation: "update_session_computer", id: sessionId, ...patch }, sureCode);
  },

  frontSessionComputer(
    sessionId: string,
    app?: string | null,
    live = false,
    strict?: boolean
  ): Promise<ComputerState> {
    return callIpc({ operation: "front_session_computer", id: sessionId, app: app ?? null, live, strict });
  },

  allowSessionComputer(
    sessionId: string,
    what: string,
    until: "session" | "project"
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "allow_session_computer", id: sessionId, what, until });
  },

  forbidSessionComputer(sessionId: string, what: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "forbid_session_computer", id: sessionId, what });
  },

  /** One that was kept, or without a name the window as it is now. */
  getSessionComputerPicture(sessionId: string, name?: string): Promise<BinaryPayload> {
    return callIpc<BinaryPayload>({ operation: "get_session_computer_picture", id: sessionId, name });
  },

  /** Somebody is at this PC, so the phone stays quiet. */
  reportPresence(presence: { active: boolean; session_id?: string; idle_seconds: number }): Promise<{ ok: boolean }> {
    return callIpc({ operation: "report_presence", ...presence });
  },

  getScreenCheck(): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_screen_check" });
  },

  getScreenStatus(device: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_screen_status", device });
  },

  updateScreenGrant(
    device: string,
    mode: "off" | "see" | "control",
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_screen_grant", device, mode }, sureCode);
  },

  // --- Night Shift, Weekly Report, Workers (Usage & Plan Limits) ---

  getNightStatus(): Promise<NightStatusResponse> {
    return callIpc<NightStatusResponse>({ operation: "get_night" });
  },

  getNightPlan(): Promise<NightPlanResponse> {
    return callIpc<NightPlanResponse>({ operation: "get_night_plan" });
  },

  addNightTask(payload: {
    project: string;
    prompt: string;
    source?: "composer" | "issue" | "open_point";
    source_ref?: string | null;
    title?: string | null;
    preferred_agent?: string | null;
    preferred_model?: string | null;
    agent_mode?: AgentMode;
    sandbox_policy?: SandboxPolicy;
    auto_approve?: boolean;
  }): Promise<Record<string, unknown>> {
    return callIpc({ operation: "add_night_task", payload });
  },

  deleteNightTask(taskId: string, sureCode?: string): Promise<{ deleted: boolean; id: string }> {
    return callIpc({ operation: "delete_night_task", id: taskId }, sureCode);
  },

  reorderNightPlan(ids: string[]): Promise<NightPlanResponse> {
    return callIpc<NightPlanResponse>({ operation: "reorder_night_plan", ids });
  },

  updateNightSettings(patch: {
    morning_hour?: number;
    disk_floor_gb?: number;
    only_when_idle?: boolean;
  }): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_night_settings", patch });
  },

  startNight(planHash: string, sureCode?: string): Promise<{ status: string; shift_id: string; plan_hash: string }> {
    return callIpc({ operation: "start_night", plan_hash: planHash }, sureCode);
  },

  pauseNight(): Promise<Record<string, unknown>> {
    return callIpc({ operation: "pause_night" });
  },

  stopNight(sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "stop_night" }, sureCode);
  },

  getNightReport(shiftId?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_night_report", shift_id: shiftId ?? null });
  },

  markNightReportSeen(shiftId?: string): Promise<{ seen: boolean; shift_id: string | null }> {
    return callIpc({ operation: "mark_night_report_seen", shift_id: shiftId ?? null });
  },

  getWeekReport(opts?: {
    days?: number;
    path?: string;
    project?: string;
  }): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "get_week",
      days: opts?.days ?? null,
      path: opts?.path ?? null,
      project: opts?.project ?? null,
    });
  },

  getWeekItems(
    metric: string,
    opts?: {
      days?: number;
      path?: string;
      project?: string;
      limit?: number;
      offset?: number;
    }
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "get_week_items",
      metric,
      days: opts?.days ?? null,
      path: opts?.path ?? null,
      project: opts?.project ?? null,
      limit: opts?.limit ?? null,
      offset: opts?.offset ?? null,
    });
  },

  getWorkers(opts?: { path?: string; days?: number }): Promise<WorkersResponse> {
    return callIpc<WorkersResponse>({
      operation: "get_workers",
      path: opts?.path ?? null,
      days: opts?.days ?? null,
    });
  },

  getWorkerRuns(opts?: {
    agent?: string;
    path?: string;
    days?: number;
    limit?: number;
    offset?: number;
  }): Promise<WorkerRunsResponse> {
    return callIpc<WorkerRunsResponse>({
      operation: "get_worker_runs",
      agent: opts?.agent ?? null,
      path: opts?.path ?? null,
      days: opts?.days ?? null,
      limit: opts?.limit ?? null,
      offset: opts?.offset ?? null,
    });
  },

  updateWorkerSettings(patch: {
    hand_over_auto?: boolean;
    suggest_local_when_low?: boolean;
    fallback_order?: string[];
    guards?: {
      same_error_limit?: number;
      emptied_min_lines?: number;
      emptied_min_bytes?: number;
      min_free_disk_gb?: number;
    };
  }): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_worker_settings", patch });
  },

  // --- Models (Complete Local Model Store) ---

  getModels(refresh = false): Promise<ModelsResponse> {
    return callIpc<ModelsResponse>({ operation: "models", refresh });
  },

  loadModel(
    modelId: string,
    contextLength = 0
  ): Promise<{ status: string; model_id: string; context_length?: number }> {
    return callIpc({
      operation: "load_model",
      model_id: modelId,
      context_length: contextLength,
    });
  },

  unloadModels(): Promise<{ status: string }> {
    return callIpc({ operation: "unload_models" });
  },

  getModelsLoading(): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_models_loading" });
  },

  cancelModelLoad(): Promise<Record<string, unknown>> {
    return callIpc({ operation: "cancel_model_load" });
  },

  readyModel(payload: Record<string, unknown>): Promise<Record<string, unknown>> {
    return callIpc({ operation: "ready_model", payload });
  },

  getModelSettings(): Promise<ModelSettings> {
    return callIpc<ModelSettings>({ operation: "get_model_settings" });
  },

  updateModelSettings(patch: ModelSettings): Promise<ModelSettings> {
    return callIpc<ModelSettings>({ operation: "update_model_settings", patch });
  },

  addModelPlace(path: string): Promise<{ looking: boolean }> {
    return callIpc({ operation: "add_model_place", path });
  },

  removeModelPlace(path: string, sureCode?: string): Promise<{ looking: boolean }> {
    return callIpc({ operation: "remove_model_place", path }, sureCode);
  },

  getSuggestedModels(): Promise<Record<string, unknown>> {
    return callIpc({ operation: "suggested_models" });
  },

  searchModels(q: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "search_models", q });
  },

  async listModelDownloads(): Promise<ModelDownload[]> {
    const data = await callIpc<{ downloads?: ModelDownload[] }>({
      operation: "list_model_downloads",
    });
    return data.downloads ?? [];
  },

  startModelDownload(repo: string, variant?: string | null): Promise<ModelDownload> {
    return callIpc<ModelDownload>({
      operation: "start_model_download",
      repo,
      variant: variant ?? null,
    });
  },

  getHelperModel(modelId: string): Promise<ModelDownload> {
    return callIpc<ModelDownload>({ operation: "get_helper_model", model_id: modelId });
  },

  controlModelDownload(
    downloadId: string,
    action: "pause" | "resume" | "cancel"
  ): Promise<ModelDownload> {
    return callIpc<ModelDownload>({
      operation: "control_model_download",
      id: downloadId,
      action,
    });
  },

  trashModel(modelId: string, confirmed = false, sureCode?: string): Promise<{ status: string }> {
    return callIpc({ operation: "trash_model", model_id: modelId, confirmed }, sureCode);
  },

  revealModel(modelId: string): Promise<{ status: string }> {
    return callIpc({ operation: "reveal_model", model_id: modelId });
  },

  // --- Agents, Accounts, ACP, Custom Endpoints, External MCP, Agent Updates ---

  async getAgents(opts?: {
    again?: boolean;
    in_view?: boolean;
    installable?: boolean;
    for_message?: string;
  }): Promise<AgentInfo[]> {
    const data = await callIpc<{ agents?: AgentInfo[] } | AgentInfo[]>({
      operation: "agents",
      again: opts?.again ?? false,
      in_view: opts?.in_view ?? false,
      installable: opts?.installable ?? false,
      for_message: opts?.for_message ?? null,
    });
    return Array.isArray(data) ? data : data.agents ?? [];
  },

  /** Who can answer one message of a session instead of the agent that works there. */
  async turnWorkers(sessionId: string): Promise<TurnWorker[]> {
    const data = await callIpc<{ turn_workers?: TurnWorker[] }>({ operation: "agents", again: false, in_view: false, installable: false, for_message: sessionId });
    return data.turn_workers ?? [];
  },

  addAgentAccount(kind: string, label: string): Promise<AgentInfo> {
    return callIpc<AgentInfo>({ operation: "add_agent_account", kind, label });
  },

  deleteAgentAccount(id: string, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "delete_agent_account", id }, sureCode);
  },

  addAcpAgent(name: string, command: string, args: string[] = []): Promise<AgentInfo> {
    return callIpc<AgentInfo>({ operation: "add_acp_agent", name, command, args });
  },

  deleteAcpAgent(id: string, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "delete_acp_agent", id }, sureCode);
  },

  createEndpoint(payload: {
    name: string;
    protocol: string;
    base_url: string;
    default_model: string;
    extra_models?: string[];
    api_key: string;
  }): Promise<AgentInfo> {
    return callIpc<AgentInfo>({ operation: "create_endpoint", payload });
  },

  updateEndpoint(
    id: string,
    patch: Partial<{
      name: string;
      protocol: string;
      base_url: string;
      default_model: string;
      extra_models: string[];
      api_key: string;
      clear_key: boolean;
    }>,
    sureCode?: string
  ): Promise<AgentInfo> {
    return callIpc<AgentInfo>({ operation: "update_endpoint", id, patch }, sureCode);
  },

  deleteEndpoint(id: string, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "delete_endpoint", id }, sureCode);
  },

  testEndpoint(id: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "test_endpoint", id });
  },

  signInAgent(id: string, on: "mac" | "phone" = "mac"): Promise<AgentInfo> {
    return callIpc<AgentInfo>({ operation: "sign_in_agent", id, on });
  },

  signOutAgent(id: string): Promise<AgentInfo> {
    return callIpc<AgentInfo>({ operation: "sign_out_agent", id });
  },

  signInAgentTerminal(id: string): Promise<TerminalRecord> {
    return callIpc<TerminalRecord>({ operation: "sign_in_agent_terminal", id });
  },

  getAgentUpdate(id: string): Promise<{
    latest: string | null;
    manager?: string;
    copy?: string | null;
  }> {
    return callIpc({ operation: "get_agent_update", id });
  },

  updateAgent(id: string, sureCode?: string): Promise<TerminalRecord> {
    return callIpc<TerminalRecord>({ operation: "update_agent", id }, sureCode);
  },

  installAgent(id: string, sureCode?: string): Promise<TerminalRecord> {
    return callIpc<TerminalRecord>({ operation: "install_agent", id }, sureCode);
  },

  getExternalMcp(): Promise<ExternalMcpStatus> {
    return callIpc<ExternalMcpStatus>({ operation: "get_external_mcp" });
  },

  updateExternalMcp(enabled: boolean, sureCode?: string): Promise<ExternalMcpStatus> {
    return callIpc<ExternalMcpStatus>({ operation: "update_external_mcp", enabled }, sureCode);
  },

  rotateExternalMcp(sureCode?: string): Promise<{ rotated: boolean }> {
    return callIpc({ operation: "rotate_external_mcp" }, sureCode);
  },

  resolveMcpRequest(
    id: string,
    opts: { decision?: "approve" | "reject"; answer?: string; sureCode?: string }
  ): Promise<Record<string, unknown>> {
    return callIpc(
      {
        operation: "resolve_mcp_request",
        id,
        decision: opts.decision ?? null,
        answer: opts.answer ?? null,
      },
      opts.sureCode
    );
  },

  // --- Tools, MCP Servers, Skills, Web Search, MCP Apps ---

  listTools(project?: string): Promise<ToolsSnapshot> {
    return callIpc<ToolsSnapshot>({ operation: "list_tools", project: project ?? null });
  },

  updateWebTool(patch: {
    enabled?: boolean;
    provider?: string;
    custom_url?: string | null;
    allowed_domains?: string[];
    blocked_domains?: string[];
  }, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_web_tool", patch }, sureCode);
  },

  setWebToolSecret(payload: { key?: string | null; clear?: boolean }, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "set_web_tool_secret", payload }, sureCode);
  },

  getToolServer(id: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_tool_server", id });
  },

  createToolServer(payload: Record<string, unknown>, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "create_tool_server", payload }, sureCode);
  },

  updateToolServer(id: string, patch: Record<string, unknown>, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_tool_server", id, patch }, sureCode);
  },

  deleteToolServer(id: string, sureCode?: string): Promise<{ deleted: boolean }> {
    return callIpc({ operation: "delete_tool_server", id }, sureCode);
  },

  stopToolServer(id: string, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "stop_tool_server", id }, sureCode);
  },

  retryToolServer(id: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "retry_tool_server", id });
  },

  setToolServerSecret(
    id: string,
    payload: { header?: string; value?: string; env?: Record<string, string> }
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "set_tool_server_secret", id, payload });
  },

  startToolServerSignIn(id: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "start_tool_server_sign_in", id });
  },

  cancelToolServerSignIn(id: string, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "cancel_tool_server_sign_in", id }, sureCode);
  },

  getSkill(id: string, project?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_skill", id, project: project ?? null });
  },

  updateSkill(
    id: string,
    patch: { enabled?: boolean; is_hidden?: boolean; scope?: string; projects?: string[] },
    project?: string,
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_skill", id, patch, project: project ?? null }, sureCode);
  },

  addSkillFolder(path: string): Promise<Record<string, boolean>> {
    return callIpc({ operation: "add_skill_folder", path });
  },

  removeSkillFolder(path: string, sureCode?: string): Promise<Record<string, boolean>> {
    return callIpc({ operation: "remove_skill_folder", path }, sureCode);
  },

  revealSkill(id: string): Promise<{ status: string }> {
    return callIpc({ operation: "reveal_skill", id });
  },

  getMcpApp(server: string, uri: string, session?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_mcp_app", server, uri, session: session ?? null });
  },

  callMcpApp(payload: {
    session: string;
    server: string;
    uri: string;
    tool: string;
    arguments: string;
  }): Promise<{ status: string; output: string }> {
    return callIpc({ operation: "call_mcp_app", payload });
  },

  // --- Environment Variables & Secrets ---

  getEnv(target: PlaceTarget): Promise<EnvPage> {
    return callIpc<EnvPage>({
      operation: "get_env",
      session: target.session ?? null,
      project: target.project ?? null,
    });
  },

  showEnvValue(target: PlaceTarget, path: string, name: string): Promise<{ value: string }> {
    return callIpc({
      operation: "show_env_value",
      session: target.session ?? null,
      project: target.project ?? null,
      path,
      name,
    });
  },

  saveEnv(
    target: PlaceTarget,
    payload: {
      path: string;
      set?: Record<string, string>;
      remove?: string[];
      take?: Record<string, string>;
      everywhere?: string[];
      only_new?: boolean;
    }
  ): Promise<EnvPage> {
    return callIpc<EnvPage>({
      operation: "save_env",
      session: target.session ?? null,
      project: target.project ?? null,
      payload,
    });
  },

  pasteEnv(
    target: PlaceTarget,
    path: string,
    text: string,
    replaces: string[] = []
  ): Promise<EnvPage> {
    return callIpc<EnvPage>({
      operation: "paste_env",
      session: target.session ?? null,
      project: target.project ?? null,
      path,
      text,
      replaces,
    });
  },

  makeEnvFromExample(target: PlaceTarget, path?: string | null): Promise<EnvPage> {
    return callIpc<EnvPage>({
      operation: "make_env_from_example",
      session: target.session ?? null,
      project: target.project ?? null,
      path: path ?? null,
    });
  },

  listKeptEnv(target: PlaceTarget): Promise<Array<Record<string, unknown>>> {
    return callIpc({
      operation: "list_kept_env",
      session: target.session ?? null,
      project: target.project ?? null,
    });
  },

  restoreKeptEnv(
    id: string,
    target: PlaceTarget,
    names?: string[] | null,
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc(
      {
        operation: "restore_kept_env",
        id,
        session: target.session ?? null,
        project: target.project ?? null,
        names: names ?? null,
      },
      sureCode
    );
  },

  answerSecret(
    id: string,
    opts: { value?: string | null; refused?: boolean }
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "answer_secret",
      id,
      value: opts.value ?? null,
      refused: opts.refused ?? false,
    });
  },

  // --- Places, SSH, Tunnels, Session Moves, Cloud, Imports, Hosts/Trackers, Voices ---

  async listPlaces(): Promise<PlaceInfo[]> {
    const data = await callIpc<{ places?: PlaceInfo[] }>({ operation: "list_places" });
    return (data.places ?? []).filter(
      (p) => p.id !== "this_mac" && p.kind !== "this_mac"
    );
  },

  getPlace(placeId: string): Promise<PlaceInfo> {
    return callIpc<PlaceInfo>({ operation: "get_place", id: placeId });
  },

  addMacPlace(uri: string, sureCode?: string): Promise<PlaceInfo> {
    return callIpc<PlaceInfo>({ operation: "add_mac_place", uri }, sureCode);
  },

  addSshPlace(host: string, name?: string | null): Promise<PlaceInfo> {
    return callIpc<PlaceInfo>({ operation: "add_ssh_place", host, name: name ?? null });
  },

  installPlaceHelper(
    placeId: string,
    payload: {
      confirmed?: boolean;
      bundle_path?: string;
      sha256?: string;
      version?: string;
      os?: string;
      arch?: string;
    } = {},
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "install_place_helper", id: placeId, payload }, sureCode);
  },

  removePlaceHelper(placeId: string, confirmed = false, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "remove_place_helper", id: placeId, confirmed }, sureCode);
  },

  removePlace(placeId: string, sureCode?: string): Promise<{ deleted: boolean; id: string }> {
    return callIpc({ operation: "remove_place", id: placeId }, sureCode);
  },

  addPlacePort(
    placeId: string,
    port: number,
    sessionId?: string | null
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "add_place_port",
      id: placeId,
      port,
      session_id: sessionId ?? null,
    });
  },

  removePlacePort(placeId: string, tunnelId: string): Promise<{ closed: boolean; id: string }> {
    return callIpc({ operation: "remove_place_port", id: placeId, tunnel_id: tunnelId });
  },

  moveSession(
    sessionId: string,
    payload: { place_id: string; target_path?: string; confirm?: boolean }
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "move_session", id: sessionId, payload });
  },

  reclaimSession(
    sessionId: string,
    payload?: { fork?: boolean; title?: string } | null
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "reclaim_session",
      id: sessionId,
      payload: payload ?? null,
    });
  },

  listCloudFolders(): Promise<string[]> {
    return callIpc<string[]>({ operation: "list_cloud_folders" });
  },

  listCloudSessions(folder: string, inspect = false): Promise<Record<string, unknown>> {
    return callIpc({ operation: "list_cloud_sessions", folder, inspect });
  },

  pushCloud(payload: Record<string, unknown>, sureCode?: string): Promise<{ pushed: string }> {
    return callIpc({ operation: "push_cloud", payload }, sureCode);
  },

  startCloud(payload: Record<string, unknown>): Promise<Record<string, unknown>> {
    return callIpc({ operation: "start_cloud", payload });
  },

  sendCloud(id: string, text: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "send_cloud", id, text });
  },

  bringCloud(id: string, branch: string, commit?: string | null): Promise<SessionSummary> {
    return callIpc<SessionSummary>({
      operation: "bring_cloud",
      id,
      branch,
      commit: commit ?? null,
    });
  },

  listImports(opts?: {
    q?: string;
    source?: string;
    offset?: number;
    limit?: number;
  }): Promise<ImportsListResponse> {
    return callIpc<ImportsListResponse>({
      operation: "list_imports",
      q: opts?.q ?? null,
      source: opts?.source ?? null,
      offset: opts?.offset ?? null,
      limit: opts?.limit ?? null,
    });
  },

  scanImports(): Promise<Record<string, unknown>> {
    return callIpc({ operation: "scan_imports" });
  },

  continueImport(
    id: string,
    payload?: {
      agent_id?: string;
      workspace_path?: string;
      own_copy?: boolean;
      use_summary?: boolean;
    } | null
  ): Promise<{
    session: SessionSummary;
    already_existed: boolean;
    resume_kind: string;
    imported_from: string;
  }> {
    return callIpc({ operation: "continue_import", id, payload: payload ?? null });
  },

  clearImportIndex(sureCode?: string): Promise<{ cleared: boolean; removed: number }> {
    return callIpc({ operation: "clear_import_index" }, sureCode);
  },

  async listHosts(): Promise<HostInfo[]> {
    const data = await callIpc<{ hosts?: HostInfo[] }>({ operation: "list_hosts" });
    return data.hosts ?? [];
  },

  signInHost(kind: string): Promise<HostInfo> {
    return callIpc<HostInfo>({ operation: "sign_in_host", kind });
  },

  cancelHostSignIn(kind: string, sureCode?: string): Promise<HostInfo> {
    return callIpc<HostInfo>({ operation: "cancel_host_sign_in", kind }, sureCode);
  },

  saveHostToken(
    kind: string,
    payload: { token?: string; account?: string; url?: string; clear?: boolean },
    sureCode?: string
  ): Promise<{ id: string; has_token: boolean }> {
    return callIpc({ operation: "save_host_token", kind, payload }, sureCode);
  },

  listVoices(): Promise<VoicesStatus> {
    return callIpc<VoicesStatus>({ operation: "list_voices" });
  },

  setVoiceChoice(voice: string, speed = 1.0): Promise<VoicesStatus> {
    return callIpc<VoicesStatus>({ operation: "set_voice_choice", voice, speed });
  },

  downloadVoices(): Promise<VoicesStatus> {
    return callIpc<VoicesStatus>({ operation: "download_voices" });
  },

  stopVoiceDownload(): Promise<VoicesStatus> {
    return callIpc<VoicesStatus>({ operation: "stop_voice_download" });
  },

  deleteVoices(): Promise<VoicesStatus> {
    return callIpc<VoicesStatus>({ operation: "delete_voices" });
  },

  getVoiceSample(voice: string): Promise<BinaryPayload> {
    return callIpc<BinaryPayload>({ operation: "get_voice_sample", voice });
  },

  speakText(
    text: string,
    opts?: { voice?: string; speed?: number; small?: boolean }
  ): Promise<BinaryPayload> {
    return callIpc<BinaryPayload>({
      operation: "speak_text",
      text,
      voice: opts?.voice ?? null,
      speed: opts?.speed ?? null,
      small: opts?.small ?? false,
    });
  },

  // --- Sessions, Workflow Steps, Review, Checks, Races, Groups, Guests, Slingshot ---

  async listSessions(includeArchived = false): Promise<SessionSummary[]> {
    const data = await callIpc<{ sessions: SessionSummary[] }>({
      operation: "list_sessions",
      include_archived: includeArchived,
    });
    return data.sessions ?? [];
  },

  listSessionsPage(opts?: {
    include_archived?: boolean;
    archived_only?: boolean;
    limit?: number;
    offset?: number;
  }): Promise<{ sessions: SessionSummary[]; archived_count: number; has_more?: boolean }> {
    return callIpc({
      operation: "list_sessions",
      include_archived: opts?.include_archived ?? false,
      archived_only: opts?.archived_only ?? false,
      limit: opts?.limit ?? null,
      offset: opts?.offset ?? null,
    });
  },

  /** A document that will go along with a message. Its parts follow, and then the message names it. */
  beginGivenFile(name: string, size: number): Promise<{ id: string; size: number; has: number; hides_values?: boolean }> {
    return callIpc({ operation: "begin_given", name, size });
  },

  addGivenPart(id: string, at: number, part: Uint8Array): Promise<{ id: string; size: number; has: number; hides_values?: boolean }> {
    let text = "";
    for (let from = 0; from < part.length; from += 0x8000) text += String.fromCharCode(...part.subarray(from, from + 0x8000));
    return callIpc({ operation: "add_given", id, at, data_base64: btoa(text) });
  },

  dropGivenFile(id: string): Promise<{ deleted: boolean }> {
    return callIpc({ operation: "drop_given", id });
  },

  createSession(
    payload: {
      title?: string;
      workspace_path?: string;
      agent_id?: string;
      model_id?: string;
      reasoning_effort?: ReasoningEffort;
      fast?: boolean;
      agent_mode?: AgentMode;
      bypass?: boolean;
      sandbox_policy?: SandboxPolicy;
      context_length?: number;
      auto_approve?: boolean;
      own_copy?: boolean;
      repos?: string[];
      issue_number?: number | string;
      tracker?: string;
      ready_id?: string;
      first_words?: string;
    },
    sureCode?: string
  ): Promise<SessionSummary> {
    return callIpc<SessionSummary>({ operation: "create_session", payload }, sureCode);
  },

  sessionContext(id: string): Promise<SessionContext> {
    return callIpc<SessionContext>({ operation: "get_session_context", id });
  },

  changeContext(id: string, action: "compact" | "restore", revision: string): Promise<SessionContext> {
    return callIpc<SessionContext>({ operation: "change_session_context", id, action, revision });
  },

  getSession(sessionId: string): Promise<SessionDetail> {
    return callIpc<SessionDetail>({ operation: "get_session", id: sessionId });
  },

  updateSession(
    sessionId: string,
    patch: Partial<{
      title: string;
      agent_id: string;
      model_id: string;
      reasoning_effort: ReasoningEffort;
      fast: boolean;
      agent_mode: AgentMode;
      bypass: boolean;
      sandbox_policy: SandboxPolicy;
      context_length: number;
      auto_approve: boolean;
      workspace_path: string;
      pinned: boolean;
      later: string;
      archived: boolean;
    }>,
    sureCode?: string
  ): Promise<SessionSummary> {
    return callIpc<SessionSummary>(
      { operation: "update_session", id: sessionId, patch },
      sureCode
    );
  },

  deleteSession(
    sessionId: string,
    undo?: boolean,
    sureCode?: string
  ): Promise<{ deleted: boolean; undo_until?: string; kept?: string; note?: string }> {
    return callIpc(
      { operation: "delete_session", id: sessionId, undo: undo ?? null },
      sureCode
    );
  },

  undoDeleteSession(sessionId: string): Promise<SessionSummary> {
    return callIpc<SessionSummary>({ operation: "undo_delete_session", id: sessionId });
  },

  deliverMessage(sessionId: string, request: SessionDelivery): Promise<{ state: SessionDeliveryState }> {
    return callIpc({ operation: "deliver_message", id: sessionId, request });
  },

  sendSessionMessage(
    sessionId: string,
    payload: {
      content?: string;
      images?: string[];
      worker_message?: Record<string, unknown>;
    }
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "send_session_message", id: sessionId, payload });
  },

  forkSession(sessionId: string, messageId: string): Promise<{ fork_id: string }> {
    return callIpc<{ fork_id: string }>({
      operation: "fork_session",
      id: sessionId,
      message_id: messageId,
    });
  },

  rewindSession(
    sessionId: string,
    messageId: string,
    lastId: string,
    files = false,
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc(
      {
        operation: "rewind_session",
        id: sessionId,
        message_id: messageId,
        last_id: lastId,
        files,
      },
      sureCode
    );
  },

  updateSessionSteer(
    sessionId: string,
    steerId: string,
    payload: Record<string, unknown>
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "update_session_steer",
      id: sessionId,
      steer_id: steerId,
      payload,
    });
  },

  putBackStep(
    sessionId: string,
    callId: string,
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "put_back_step", id: sessionId, call_id: callId }, sureCode);
  },

  makeSessionProject(sessionId: string): Promise<SessionSummary> {
    return callIpc<SessionSummary>({ operation: "make_session_project", id: sessionId });
  },

  getSessionChanges(
    sessionId: string,
    opts?: { ignore_space?: boolean; scope?: string }
  ): Promise<SessionChangesResponse> {
    return callIpc<SessionChangesResponse>({
      operation: "session_changes",
      id: sessionId,
      ignore_space: opts?.ignore_space ?? false,
      scope: opts?.scope ?? null,
    });
  },

  getSessionPage(sessionId: string): Promise<string> {
    return callIpc<string>({ operation: "get_session_page", id: sessionId });
  },

  getSessionFile(sessionId: string, relPath: string): Promise<SessionFileResponse> {
    return callIpc<SessionFileResponse>({
      operation: "session_file",
      id: sessionId,
      path: relPath,
    });
  },

  decideApproval(
    approvalId: string,
    decision: ApprovalDecision,
    opts?: { hook_sha256?: string; sureCode?: string }
  ): Promise<unknown> {
    return callIpc(
      {
        operation: "decide_approval",
        id: approvalId,
        decision,
        hook_sha256: opts?.hook_sha256 ?? null,
      },
      opts?.sureCode
    );
  },

  answerQuestion(questionId: string, answer: string): Promise<unknown> {
    return callIpc({ operation: "answer_question", id: questionId, answer });
  },

  markSessionSeen(sessionId: string, tests?: string[]): Promise<SessionSummary> {
    return callIpc<SessionSummary>({
      operation: "mark_session_seen",
      id: sessionId,
      tests: tests ?? null,
    });
  },

  sessionDo(
    sessionId: string,
    payload: {
      do: string;
      why?: string;
      asks?: string;
      also_asks?: string[];
      message?: string;
      agent?: string;
      model?: string;
      clean?: boolean;
      hook_sha256?: string;
    },
    sureCode?: string
  ): Promise<Work> {
    return callIpc<Work>({ operation: "session_do", id: sessionId, payload }, sureCode);
  },

  triggerNextStep(
    sessionId: string,
    action: string,
    payload?: Record<string, unknown> | null,
    sureCode?: string
  ): Promise<unknown> {
    return callIpc(
      { operation: "trigger_next_step", id: sessionId, action, payload: payload ?? null },
      sureCode
    );
  },

  getSessionAgreed(sessionId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_session_agreed", id: sessionId });
  },

  patchSessionAgreed(
    sessionId: string,
    patch: Record<string, unknown>
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "patch_session_agreed", id: sessionId, patch });
  },

  createSessionComment(
    sessionId: string,
    payload: { path: string; line?: number | null; side?: string; excerpt?: string; body: string }
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "create_session_comment", id: sessionId, payload });
  },

  updateSessionComment(
    sessionId: string,
    cid: string,
    body: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_session_comment", id: sessionId, cid, body });
  },

  deleteSessionComment(sessionId: string, cid: string): Promise<{ deleted: boolean }> {
    return callIpc({ operation: "delete_session_comment", id: sessionId, cid });
  },

  undoSessionPart(
    sessionId: string,
    payload: { path: string; part_id: string; expected_hash?: string | null },
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "undo_session_part", id: sessionId, payload }, sureCode);
  },

  includeSessionPart(
    sessionId: string,
    payload: { path: string; part_id: string; included: boolean }
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "include_session_part", id: sessionId, payload });
  },

  markSessionFine(
    sessionId: string,
    payload: { scope?: string; path: string; content_hash: string; fine: boolean }
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "mark_session_fine", id: sessionId, payload });
  },

  startSessionReview(sessionId: string, agentId?: string | null): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "start_session_review",
      id: sessionId,
      agent_id: agentId ?? null,
    });
  },

  cancelSessionReview(sessionId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "cancel_session_review", id: sessionId });
  },

  getSessionAsked(sessionId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_session_asked", id: sessionId });
  },

  checkSessionAsked(sessionId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "check_session_asked", id: sessionId });
  },

  stopSessionAsked(sessionId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "stop_session_asked", id: sessionId });
  },

  setSessionAskedFine(
    sessionId: string,
    pointId: string,
    fine = true
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "set_session_asked_fine",
      id: sessionId,
      point_id: pointId,
      fine,
    });
  },

  getSessionChecks(sessionId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_session_checks", id: sessionId });
  },

  runSessionChecks(
    sessionId: string,
    payload?: { repo?: string; check?: string; trust?: Array<string | Record<string, unknown>> }
  ): Promise<unknown> {
    return callIpc({
      operation: "run_session_checks",
      id: sessionId,
      payload: payload ?? null,
    });
  },

  stopSessionChecks(sessionId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "stop_session_checks", id: sessionId });
  },

  getSessionClash(
    sessionId: string,
    opts?: { with_session?: string; repo?: string }
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "get_session_clash",
      id: sessionId,
      with_session: opts?.with_session ?? null,
      repo: opts?.repo ?? null,
    });
  },

  fixSession(sessionId: string, what: "checks" | "clash"): Promise<Work> {
    return callIpc<Work>({ operation: "fix_session", id: sessionId, what });
  },

  landSession(
    sessionId: string,
    payload?: {
      why?: string;
      message?: string;
      repo_messages?: Record<string, string>;
      expected_tips?: Record<string, unknown>;
    },
    sureCode?: string
  ): Promise<Work> {
    return callIpc<Work>(
      { operation: "land_session", id: sessionId, payload: payload ?? null },
      sureCode
    );
  },

  cancelLandSession(sessionId: string): Promise<Work | null> {
    return callIpc<Work | null>({ operation: "cancel_land_session", id: sessionId });
  },

  cleanUpSession(sessionId: string, sureCode?: string): Promise<Work> {
    return callIpc<Work>({ operation: "clean_up_session", id: sessionId }, sureCode);
  },

  resetSessionCare(sessionId: string, sureCode?: string): Promise<Work> {
    return callIpc<Work>({ operation: "reset_session_care", id: sessionId }, sureCode);
  },

  askSideQuestion(
    sessionId: string,
    question: string,
    retitle = false
  ): Promise<{ answer: string }> {
    return callIpc({ operation: "side_question", id: sessionId, question, retitle });
  },

  getSessionDictionary(sessionId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_session_dictionary", id: sessionId });
  },

  getSessionSetup(sessionId: string): Promise<SessionSetupStatus> {
    return callIpc<SessionSetupStatus>({ operation: "get_session_setup", id: sessionId });
  },

  retrySessionSetup(sessionId: string, trustHashes: string[] = []): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "retry_session_setup",
      id: sessionId,
      trust_hashes: trustHashes,
    });
  },

  searchSessions(
    q: string,
    opts?: { project?: string; include_archived?: boolean; limit?: number }
  ): Promise<SearchSessionsResponse> {
    return callIpc<SearchSessionsResponse>({
      operation: "search_sessions",
      q,
      project: opts?.project ?? null,
      include_archived: opts?.include_archived ?? true,
      limit: opts?.limit ?? null,
    });
  },

  startRace(payload: {
    project: string;
    prompt: string;
    agents: Array<{ agent_id: string; model_id?: string }>;
    agent_mode?: AgentMode;
    sandbox_policy?: SandboxPolicy;
    reasoning_effort?: ReasoningEffort;
  }): Promise<RaceComparison> {
    return callIpc<RaceComparison>({ operation: "start_race", payload });
  },

  getRace(raceId: string): Promise<RaceComparison> {
    return callIpc<RaceComparison>({ operation: "get_race", id: raceId });
  },

  pickRaceWinner(raceId: string, sessionId: string): Promise<RaceComparison> {
    return callIpc<RaceComparison>({
      operation: "pick_race_winner",
      id: raceId,
      session_id: sessionId,
    });
  },

  removeRaceLoser(
    raceId: string,
    opts?: { confirm?: boolean; session_id?: string | null; sureCode?: string }
  ): Promise<RaceComparison> {
    return callIpc<RaceComparison>(
      {
        operation: "remove_race_loser",
        id: raceId,
        confirm: opts?.confirm ?? true,
        session_id: opts?.session_id ?? null,
      },
      opts?.sureCode
    );
  },

  proposeGroup(payload: Record<string, unknown>): Promise<GroupSummary> {
    return callIpc<GroupSummary>({ operation: "propose_group", payload });
  },

  createGroup(payload: Record<string, unknown>): Promise<GroupSummary> {
    return callIpc<GroupSummary>({ operation: "create_group", payload });
  },

  async listGroups(project?: string): Promise<GroupSummary[]> {
    const data = await callIpc<{ groups?: GroupSummary[] }>({
      operation: "list_groups",
      project: project ?? null,
    });
    return data.groups ?? [];
  },

  getGroup(groupId: string): Promise<GroupSummary> {
    return callIpc<GroupSummary>({ operation: "get_group", id: groupId });
  },

  updateGroup(groupId: string, patch: Record<string, unknown>): Promise<GroupSummary> {
    return callIpc<GroupSummary>({ operation: "update_group", id: groupId, patch });
  },

  startGroup(groupId: string): Promise<GroupSummary> {
    return callIpc<GroupSummary>({ operation: "start_group", id: groupId });
  },

  landGroup(groupId: string, sureCode?: string): Promise<GroupSummary> {
    return callIpc<GroupSummary>({ operation: "land_group", id: groupId }, sureCode);
  },

  listGuests(): Promise<Record<string, unknown>> {
    return callIpc({ operation: "list_guests" });
  },

  createGuest(
    sessionId: string,
    ttl: "day" | "week" = "day",
    label = ""
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "create_guest", session_id: sessionId, ttl, label });
  },

  revokeGuest(guestId: string, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "revoke_guest", id: guestId }, sureCode);
  },

  reviewGuestSuggestion(
    sessionId: string,
    suggestionId: string,
    action: "accept" | "dismiss"
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "review_guest_suggestion",
      session_id: sessionId,
      sid: suggestionId,
      action,
    });
  },

  slingshotStart(payload: {
    ticket: string;
    session: Record<string, unknown>;
    content: string;
    live_times?: Record<string, unknown> | null;
    strict?: boolean;
  }): Promise<SessionSummary> {
    return callIpc<SessionSummary>({ operation: "slingshot_start", payload });
  },

  slingshotStop(ticket: string): Promise<{ stopped: boolean }> {
    return callIpc({ operation: "slingshot_stop", ticket });
  },

  // --- Git, Multi-Repo, Pull Requests, Issues, Checkpoints, Projects, Actions, Running ---

  getSessionGit(sessionId: string, pullRequest = false): Promise<GitStateResponse> {
    return callIpc<GitStateResponse>({
      operation: "get_session_git",
      id: sessionId,
      pull_request: pullRequest,
    });
  },

  getGitIncoming(sessionId: string): Promise<GitIncomingResponse> {
    return callIpc<GitIncomingResponse>({ operation: "get_git_incoming", id: sessionId });
  },

  pullGitIncoming(
    sessionId: string,
    payload: GitIncomingResponse,
    sureCode?: string
  ): Promise<{ work: Work }> {
    return callIpc({ operation: "pull_git_incoming", id: sessionId, payload }, sureCode);
  },

  gitCommit(
    sessionId: string,
    payload: {
      message?: string;
      push?: boolean;
      repo_commits?: Array<{
        repo_id: string;
        message: string;
        expected_tip?: string;
        expected_tree?: string;
      }>;
    },
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "git_commit", id: sessionId, payload }, sureCode);
  },

  gitPush(sessionId: string, sureCode?: string): Promise<{ pushed: string }> {
    return callIpc({ operation: "git_push", id: sessionId }, sureCode);
  },

  gitBringBack(sessionId: string, sureCode?: string): Promise<{ into: string }> {
    return callIpc({ operation: "git_bring_back", id: sessionId }, sureCode);
  },

  gitCreateBranch(
    sessionId: string,
    name: string,
    sureCode?: string
  ): Promise<{ branch: string }> {
    return callIpc({ operation: "git_create_branch", id: sessionId, name }, sureCode);
  },

  gitCreatePr(
    sessionId: string,
    title: string,
    body = "",
    draft = false,
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc(
      { operation: "git_create_pr", id: sessionId, title, body, draft },
      sureCode
    );
  },

  gitDraft(sessionId: string, kind: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "git_draft", id: sessionId, kind });
  },

  getSessionRestore(sessionId: string, messageId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_session_restore", id: sessionId, message_id: messageId });
  },

  restoreSession(
    sessionId: string,
    messageId: string,
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc(
      { operation: "restore_session", id: sessionId, message_id: messageId },
      sureCode
    );
  },

  getSessionRequest(sessionId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_session_request", id: sessionId });
  },

  actOnSessionRequest(
    sessionId: string,
    action: string,
    payload: Record<string, unknown> = {},
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc(
      { operation: "act_on_session_request", id: sessionId, action, payload },
      sureCode
    );
  },

  gitPushAll(
    sessionId: string,
    payload: Record<string, unknown> = {},
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "git_push_all", id: sessionId, payload }, sureCode);
  },

  gitOpenAllPrs(
    sessionId: string,
    payload: Record<string, unknown> = {},
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "git_open_all_prs", id: sessionId, payload }, sureCode);
  },

  gitUndoMerge(
    sessionId: string,
    payload: { landing_id: string; expected_tips: Record<string, string>; only_safe?: boolean },
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "git_undo_merge", id: sessionId, payload }, sureCode);
  },

  async getProjects(): Promise<ProjectSummary[]> {
    const data = await callIpc<{ projects?: ProjectSummary[] } | ProjectSummary[]>({
      operation: "projects",
    });
    return Array.isArray(data) ? data : data.projects ?? [];
  },

  getProject(path: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_project", path });
  },

  updateProject(path: string, patch: Record<string, unknown>, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_project", path, patch }, sureCode);
  },

  initProject(path: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "init_project", path });
  },

  cloneProject(payload: Record<string, unknown>): Promise<Record<string, unknown> | null> {
    return callIpc({ operation: "clone_project", payload });
  },

  publishProject(payload: {
    path: string;
    name: string;
    visibility: "private" | "public";
    host_account?: string | null;
  }, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "publish_project", payload }, sureCode);
  },

  getProjectIcon(path: string): Promise<{ image: string }> {
    return callIpc({ operation: "get_project_icon", path });
  },

  setProjectIcon(path: string, image: string): Promise<{ image: string }> {
    return callIpc({ operation: "set_project_icon", path, image });
  },

  getProjectMergeQueue(path: string, target?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_project_merge_queue", path, target: target ?? null });
  },

  mergeAllProject(
    payload: Record<string, unknown>,
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "merge_all_project", payload }, sureCode);
  },

  cancelProjectMergeBatch(path: string, batchId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "cancel_project_merge_batch", path, batch_id: batchId });
  },

  getProjectPiece(path: string, id: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_project_piece", path, id });
  },

  listProjectCheckpoints(path: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "list_project_checkpoints", path });
  },

  saveProjectCheckpoint(
    path: string,
    payload: { label?: string; ignored?: string[] }
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "save_project_checkpoint", path, payload });
  },

  previewProjectCheckpoint(
    id: string,
    path: string,
    payload: { files?: string[] } = {}
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "preview_project_checkpoint", id, path, payload });
  },

  restoreProjectCheckpoint(
    id: string,
    path: string,
    payload: { files?: string[]; is_undo?: boolean } = {},
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc(
      { operation: "restore_project_checkpoint", id, path, payload },
      sureCode
    );
  },

  getProjectDictionary(path: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_project_dictionary", path });
  },

  getProjectWhyLine(
    path: string,
    file: string,
    line: number,
    sessionId?: string | null
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "get_project_why_line",
      path,
      file,
      line,
      session_id: sessionId ?? null,
    });
  },

  listProjectRequests(
    path: string,
    opts?: { view?: string; page?: number }
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "list_project_requests",
      path,
      view: opts?.view ?? null,
      page: opts?.page ?? null,
    });
  },

  openProjectRequest(
    path: string,
    number: number,
    ownCopy = true
  ): Promise<{ session: SessionSummary }> {
    return callIpc({ operation: "open_project_request", path, number, own_copy: ownCopy });
  },

  listProjectIssues(
    path: string,
    opts?: { tracker?: string; q?: string; state?: string; page?: number }
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "list_project_issues",
      path,
      tracker: opts?.tracker ?? null,
      q: opts?.q ?? null,
      state: opts?.state ?? null,
      page: opts?.page ?? null,
    });
  },

  createProjectIssue(payload: {
    path: string;
    title: string;
    body?: string;
    labels?: string[];
    tracker?: string | null;
  }): Promise<Record<string, unknown>> {
    return callIpc({ operation: "create_project_issue", payload });
  },

  updateProjectIssue(
    number: string,
    payload: {
      path: string;
      state?: "open" | "closed";
      labels?: string[];
      tracker?: string | null;
    }
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_project_issue", number, payload });
  },

  linkIssuePr(
    number: string,
    payload: { path: string; pr_url: string; tracker?: string | null },
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "link_issue_pr", number, payload }, sureCode);
  },

  listProjectActions(path: string): Promise<ProjectActionsResponse> {
    return callIpc<ProjectActionsResponse>({ operation: "list_project_actions", path });
  },

  addProjectAction(payload: {
    path: string;
    name: string;
    command: string;
    preview_url?: string | null;
    run_on_create?: boolean;
    async?: boolean;
    stop_on_settle?: boolean;
    run_on_settle?: boolean;
    auto_open_preview?: boolean;
  }, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "add_project_action", payload }, sureCode);
  },

  runProjectAction(
    actionId: string,
    payload: { path: string; session_id?: string | null; trust_hash?: string | null },
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "run_project_action", action_id: actionId, payload }, sureCode);
  },

  getProjectSpace(path: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_project_space", path });
  },

  clearProjectSpace(payload: {
    path: string;
    folders: string[];
    confirm: boolean;
  }, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "clear_project_space", payload }, sureCode);
  },

  async listRunningPrograms(): Promise<Array<Record<string, unknown>>> {
    const data = await callIpc<{ programs?: Array<Record<string, unknown>> }>({
      operation: "list_running_programs",
    });
    return data.programs ?? [];
  },

  stopRunningProgram(payload: Record<string, unknown>, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "stop_running_program", payload }, sureCode);
  },

  // --- Files, Editor, Docs, Preview, Proof, Simulators, Decisions, Rules, Terminals ---

  listFiles(target: PlaceTarget, path = ""): Promise<FolderListResponse> {
    return callIpc<FolderListResponse>({
      operation: "list_files",
      session: target.session ?? null,
      project: target.project ?? null,
      path,
    });
  },

  openFile(target: PlaceTarget, path: string, asText = false): Promise<OpenFileResponse> {
    return callIpc<OpenFileResponse>({
      operation: "open_file",
      session: target.session ?? null,
      project: target.project ?? null,
      path,
      as_text: asText,
    });
  },

  saveFile(
    target: PlaceTarget,
    payload: { path: string; text: string; based_on?: string | null; base?: string | null }
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "save_file",
      session: target.session ?? null,
      project: target.project ?? null,
      payload,
    });
  },

  createFile(
    target: PlaceTarget,
    path: string,
    text = "",
    isFolder = false
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "create_file",
      session: target.session ?? null,
      project: target.project ?? null,
      path,
      text,
      is_folder: isFolder,
    });
  },

  renameFile(target: PlaceTarget, path: string, to: string): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "rename_file",
      session: target.session ?? null,
      project: target.project ?? null,
      path,
      to,
    });
  },

  deleteFile(
    target: PlaceTarget,
    path: string,
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc(
      {
        operation: "delete_file",
        session: target.session ?? null,
        project: target.project ?? null,
        path,
      },
      sureCode
    );
  },

  undoFileDelete(undo: string, target?: PlaceTarget): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "undo_file_delete",
      undo,
      session: target?.session ?? null,
      project: target?.project ?? null,
    });
  },

  listDroppedLines(target: PlaceTarget): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "list_dropped_lines",
      session: target.session ?? null,
      project: target.project ?? null,
    });
  },

  restoreDroppedLines(
    id: string,
    target: PlaceTarget,
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc(
      {
        operation: "restore_dropped_lines",
        id,
        session: target.session ?? null,
        project: target.project ?? null,
      },
      sureCode
    );
  },

  dismissDroppedLines(
    id: string,
    target: PlaceTarget,
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc(
      {
        operation: "dismiss_dropped_lines",
        id,
        session: target.session ?? null,
        project: target.project ?? null,
      },
      sureCode
    );
  },

  searchFileNames(
    target: PlaceTarget,
    query: string,
    limit?: number
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "search_file_names",
      session: target.session ?? null,
      project: target.project ?? null,
      query,
      limit: limit ?? null,
    });
  },

  searchFileWords(
    target: PlaceTarget,
    query: string,
    opts?: { case?: boolean; regex?: boolean; whole?: boolean; limit?: number }
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "search_file_words",
      session: target.session ?? null,
      project: target.project ?? null,
      query,
      case: opts?.case ?? false,
      regex: opts?.regex ?? false,
      whole: opts?.whole ?? false,
      limit: opts?.limit ?? null,
    });
  },

  getRawFile(target: PlaceTarget, path: string): Promise<BinaryPayload> {
    return callIpc<BinaryPayload>({
      operation: "get_raw_file",
      session: target.session ?? null,
      project: target.project ?? null,
      path,
    });
  },

  getFileTable(
    target: PlaceTarget,
    path: string,
    opts?: { sheet?: string; offset?: number; limit?: number }
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "get_file_table",
      session: target.session ?? null,
      project: target.project ?? null,
      path,
      sheet: opts?.sheet ?? null,
      offset: opts?.offset ?? null,
      limit: opts?.limit ?? null,
    });
  },

  getFileArchive(
    target: PlaceTarget,
    path: string,
    opts?: { offset?: number; limit?: number }
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "get_file_archive",
      session: target.session ?? null,
      project: target.project ?? null,
      path,
      offset: opts?.offset ?? null,
      limit: opts?.limit ?? null,
    });
  },

  getFileArchiveEntry(
    target: PlaceTarget,
    path: string,
    member: string
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "get_file_archive_entry",
      session: target.session ?? null,
      project: target.project ?? null,
      path,
      member,
    });
  },

  getPreview(sessionId: string): Promise<PreviewInfo> {
    return callIpc<PreviewInfo>({ operation: "get_preview", id: sessionId });
  },

  postBrowserResult(
    sessionId: string,
    payload: { request_id: string; ok: boolean; payload?: unknown }
  ): Promise<{ ok: boolean }> {
    return callIpc({ operation: "post_browser_result", id: sessionId, payload });
  },

  listSimulators(): Promise<{ simulators: Array<Record<string, unknown>> }> {
    return callIpc({ operation: "list_simulators" });
  },

  bootSimulator(udid: string, confirmSecond = false): Promise<Record<string, unknown>> {
    return callIpc({ operation: "boot_simulator", udid, confirm_second: confirmSecond });
  },

  tapSimulator(
    udid: string,
    x: number,
    y: number,
    text?: string | null
  ): Promise<{ ok: boolean }> {
    return callIpc({ operation: "tap_simulator", udid, x, y, text: text ?? null });
  },

  updatePreviewSignIn(payload: {
    project: string;
    origin: string;
    active: boolean;
    session_id?: string | null;
  }): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_preview_sign_in", payload });
  },

  getProof(sessionId: string): Promise<ProofSummary> {
    return callIpc<ProofSummary>({ operation: "get_proof", id: sessionId });
  },

  postProof(
    sessionId: string,
    payload: {
      kind: "before" | "after" | "recording";
      tree?: string | null;
      data_url?: string | null;
      bytes?: string | null;
      source?: string | null;
      size?: string | null;
      had_sign_in?: boolean;
    }
  ): Promise<ProofSummary> {
    return callIpc<ProofSummary>({ operation: "post_proof", id: sessionId, payload });
  },

  getProofArtifact(sessionId: string, artifactId: string): Promise<BinaryPayload> {
    return callIpc<BinaryPayload>({
      operation: "get_proof_artifact",
      id: sessionId,
      artifact_id: artifactId,
    });
  },

  listDecisions(): Promise<DecisionsResponse> {
    return callIpc<DecisionsResponse>({ operation: "list_decisions" });
  },

  async getRules(): Promise<RulesListResponse> {
    const data = await callIpc<RulesListResponse | { items?: RulesListResponse["rules"] }>({
      operation: "rules",
    });
    if ("rules" in data) return data;
    return { rules: data.items ?? [] };
  },

  getRule(ruleId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "get_rule", id: ruleId });
  },

  createRule(
    payload: {
      project_path: string;
      spec: Record<string, unknown>;
      confirm: boolean;
      enabled?: boolean;
    },
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "create_rule", payload }, sureCode);
  },

  updateRule(
    ruleId: string,
    payload: { spec: Record<string, unknown>; expected_hash: string; confirm: boolean },
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "update_rule", id: ruleId, payload }, sureCode);
  },

  deleteRule(
    ruleId: string,
    opts?: { confirm?: boolean; remove_file?: boolean; sureCode?: string }
  ): Promise<{ deleted: boolean; id: string; removed_file: boolean }> {
    return callIpc(
      {
        operation: "delete_rule",
        id: ruleId,
        confirm: opts?.confirm ?? true,
        remove_file: opts?.remove_file ?? false,
      },
      opts?.sureCode
    );
  },

  pauseAllRules(paused: boolean, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "pause_all_rules", paused }, sureCode);
  },

  previewRule(sentence: string, projectPath?: string, zone?: string): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "preview_rule",
      sentence,
      project_path: projectPath || null,
      zone: zone || Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
    });
  },

  enableRule(ruleId: string, enabled: boolean, expectedHash?: string | null, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc(
      {
        operation: "enable_rule",
        id: ruleId,
        enabled,
        expected_hash: expectedHash ?? null,
      },
      sureCode
    );
  },

  runRule(ruleId: string, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "run_rule", id: ruleId }, sureCode);
  },

  getRuleRuns(
    ruleId: string,
    opts?: { limit?: number; offset?: number }
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "get_rule_runs",
      id: ruleId,
      limit: opts?.limit ?? null,
      offset: opts?.offset ?? null,
    });
  },

  decideRuleStep(
    ruleId: string,
    stepRunId: string,
    payload: {
      decision: "allow" | "deny" | "mark_done" | "cancel";
      payload_sha256: string;
      answer?: string | null;
    }
  ): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "decide_rule_step",
      id: ruleId,
      step_run_id: stepRunId,
      payload,
    });
  },

  rotateRuleHook(ruleId: string, sureCode?: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "rotate_rule_hook", id: ruleId }, sureCode);
  },

  async getRuleSuggestions(projectPath?: string): Promise<RuleSuggestion[]> {
    const data = await callIpc<{ suggestions?: RuleSuggestion[] }>({
      operation: "rule_suggestions",
      path: projectPath ?? null,
    });
    return data.suggestions ?? [];
  },

  createRuleSuggestion(payload: {
    source: "correction" | "agent";
    project_path: string;
    target: "agents_md" | "claude_md" | "rule";
    sentence: string;
    draft_content?: string;
    fingerprint?: string | null;
    evidence?: Record<string, unknown> | unknown[];
  }): Promise<Record<string, unknown>> {
    return callIpc({ operation: "create_rule_suggestion", payload });
  },

  acceptRuleSuggestion(
    suggestionId: string,
    payload: {
      confirm: boolean;
      expected_hash?: string | null;
      sentence?: string | null;
      enable?: boolean;
      spec?: Record<string, unknown> | null;
    },
    sureCode?: string
  ): Promise<Record<string, unknown>> {
    return callIpc({ operation: "accept_rule_suggestion", id: suggestionId, payload }, sureCode);
  },

  snoozeRuleSuggestion(suggestionId: string, days?: number): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "snooze_rule_suggestion",
      id: suggestionId,
      days: days ?? null,
    });
  },

  neverRuleSuggestion(suggestionId: string, reason?: string): Promise<Record<string, unknown>> {
    return callIpc({
      operation: "never_rule_suggestion",
      id: suggestionId,
      reason: reason ?? null,
    });
  },

  deleteRuleSuggestion(suggestionId: string): Promise<Record<string, unknown>> {
    return callIpc({ operation: "delete_rule_suggestion", id: suggestionId });
  },

  async listTerminals(sessionId?: string): Promise<TerminalRecord[]> {
    const data = await callIpc<{ terminals?: TerminalRecord[] } | TerminalRecord[]>({
      operation: "list_terminals",
      session_id: sessionId ?? null,
    });
    return Array.isArray(data) ? data : data.terminals ?? [];
  },

  createTerminal(
    sessionId: string,
    cols = 100,
    rows = 28,
    title?: string | null
  ): Promise<TerminalRecord> {
    return callIpc<TerminalRecord>({
      operation: "create_terminal",
      session_id: sessionId,
      title: title ?? null,
      cols,
      rows,
    });
  },

  getTerminalLog(
    terminalId: string,
    opts?: { tail_bytes?: number; as_text?: boolean }
  ): Promise<{ text: string } | BinaryPayload> {
    return callIpc({
      operation: "get_terminal_log",
      id: terminalId,
      tail_bytes: opts?.tail_bytes ?? null,
      as_text: opts?.as_text ?? true,
    });
  },

  getTerminalExcerpt(
    terminalId: string,
    opts?: { text?: string; lines?: number }
  ): Promise<{ text: string }> {
    return callIpc({
      operation: "get_terminal_excerpt",
      id: terminalId,
      text: opts?.text ?? null,
      lines: opts?.lines ?? null,
    });
  },

  closeTerminal(
    terminalId: string,
    keepLog = false
  ): Promise<{ deleted: boolean; id: string; keep_log: boolean }> {
    return callIpc({
      operation: "close_terminal",
      id: terminalId,
      keep_log: keepLog,
    });
  },
};
