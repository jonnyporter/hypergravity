export type AgentMode = "ask" | "plan" | "agent" | "auto";
export type ComposerMode = "ask" | "plan" | "confirm" | "auto" | "bypass";
export type ReasoningEffort = "none" | "minimal" | "low" | "medium" | "high" | "xhigh";
export type PlanStepStatus = "pending" | "in_progress" | "done" | "failed" | "skipped";
export type WorkState = "needs_you" | "working" | "ready" | "done";
export type ToolCallStatus =
  | "pending_approval"
  | "waiting_answer"
  | "running"
  | "completed"
  | "rejected"
  | "error";
export type ApprovalDecision =
  | "approve"
  | "reject"
  | "approve_session"
  | "approve_always"
  | "approve_hook"
  | "allow_site";
export type MessageRole = "user" | "assistant" | "tool" | "steer";
export type ActiveState =
  | "idle"
  | "loading_model"
  | "thinking"
  | "streaming"
  | "waiting_approval"
  | "waiting_answer"
  | "running_tool";

export interface PublicServerStatus {
  online: boolean;
  managedByApp: boolean;
  lastError: string | null;
}

export interface HealthResponse {
  status: string;
  app: string;
  server_id: string;
  hostname: string;
  version: string;
}

export interface ServerStatus {
  /** `POST /api/slingshot` starts a session and gives it this PC in one step. */
  starts_live?: boolean;
  /** An agent can get ready while the first message is still being written. */
  starts_agents_early?: boolean;
  /** Work and questions can do without a project. */
  work_without_project?: boolean;
  bypass_modes?: boolean;
  hostname: string;
  server_id: string;
  lan_url: string | null;
  tailscale_url: string | null;
  wormhole_url?: string | null;
  wormhole_connected?: boolean;
  lm_studio_online: boolean;
  loaded_models: string[];
  default_workspace: string;
  memory_total_gb: number;
  memory_used_gb: number;
  memory_available_gb: number;
  swap_used_gb: number;
  model_memory_gb?: number | null;
  model_moved_out_gb?: number | null;
  night_keep_awake?: boolean;
  model?: Record<string, unknown> | null;
}

export interface ModelInfo {
  id: string;
  display_name: string;
  architecture: string;
  params_label: string;
  quant_format: string;
  size_bytes: number;
  loaded: boolean;
  is_abliterated: boolean;
  is_vision: boolean;
  accepts_audio?: boolean;
  fits_in_memory: boolean;
  state?: string;
  line?: string | null;
  notes?: string[];
  progress?: number | null;
  engine?: string | null;
  uses_tools?: boolean;
  thinks?: boolean;
  efforts?: string[];
  context_max?: number | null;
  context_auto?: number | null;
  /** What this PC has room for. */
  context_possible?: number | null;
  context_length?: number | null;
  context_memory?: Array<{ tokens: number; bytes: number }>;
  memory_bytes?: number | null;
  fit?: "yes" | "tight" | "no";
  publisher?: string | null;
  download_id?: string | null;
}

export interface EngineInfo {
  id?: string;
  name?: string;
  kind?: string;
  there?: boolean;
  line?: string | null;
  ready?: boolean;
  status?: string;
  detail?: string;
  gpu?: string;
  vram_gb?: number;
  backend?: string;
  [key: string]: unknown;
}

export interface ModelsResponse {
  models: ModelInfo[];
  engines?: EngineInfo[] | Record<string, unknown>;
  looking?: boolean;
}

export interface AgentInfo {
  id: string;
  name: string;
  kind?: string;
  available?: boolean;
  signed_in?: boolean;
  status?: string;
  line?: string | null;
  default_model?: string | null;
  models?: AgentModelInfo[];
  /** What the helper says about it. `available`, `signed_in` and `status` are not from there. */
  state?: "checking" | "ready" | "missing" | "signed_out" | "too_old" | "problem" | (string & {});
  detail?: string | null;
  command?: string | null;
  sign_in_on?: string[];
  plan?: string | null;
  label?: string | null;
  parent_id?: string | null;
  usage?: Array<{ name: string; used: number; resets_at?: number | null }>;
  usage_at?: number | null;
  notes?: string[];
}

export interface AgentModelInfo {
  id: string;
  name?: string;
  display_name?: string;
  efforts?: string[];
  default_effort?: string | null;
  is_older?: boolean;
  stands_for?: string | null;
  accepts_audio?: boolean;
  fast_description?: string | null;
  /** What its maker says it is good for. */
  description?: string | null;
}

export interface PlanStep {
  title: string;
  status: PlanStepStatus;
}

export interface WorkStep {
  do: string;
  title: string;
  note?: string | null;
  quiet?: boolean;
  agent?: string | null;
}

export interface WorkChanges {
  files: number;
  added?: number | null;
  removed?: number | null;
  open_files?: number;
  commits?: number;
  /** New files in the thousands, or very large ones, which are only counted. */
  left_out?: { files: number; places?: string[] | null } | null;
}

export interface WorkChecks {
  state: "none" | "looking" | "waiting" | "running" | "passed" | "failed" | "old" | "stopped";
  name?: string | null;
  passed: number;
  failed: number;
  seconds?: number | null;
  at?: string | null;
  first_failure?: string | null;
  /** `copy` for a clean copy of the files, `folder` for the folder itself. */
  where?: string | null;
  guard_blocked?: number;
  guard_warned?: number;
  fix_round?: number;
  fix_rounds?: number;
  has_proof?: boolean;
  proof_stale?: boolean;
}

export interface WorkMain {
  state: "open" | "in_main" | "lost" | "unclear" | "looking";
  branch?: string | null;
  ahead?: number;
  behind?: number;
  lines?: number;
  missing?: number;
  /** How many of its lines someone has changed there since then, on purpose. */
  changed?: number;
  at?: string | null;
  /** What to ask the project for to see it in full. */
  piece?: string | null;
  solutions?: string[];
}

export type ClashState = "none" | "lines" | "same_file" | "looking";
export interface WorkClash {
  state: ClashState;
  with?: Array<{ id?: string | null; title: string; files?: string[]; kind?: ClashState; is_main?: boolean }>;
}

/** A part of a plan that several sessions work on. */
export interface WorkGroup {
  id: string;
  title: string;
  part?: number;
  of?: number;
  waits_for?: string | null;
}

export interface WorkRepo {
  name?: string;
  path?: string;
  changes?: WorkChanges | null;
  checks?: WorkChecks | null;
  clash?: WorkClash | null;
  main?: WorkMain | null;
  [key: string]: unknown;
}

export interface Work {
  state: WorkState;
  why: string;
  line: string;
  next?: WorkStep | null;
  also?: WorkStep[];
  order?: number;
  seen?: boolean;
  asks?: { kind: string; id: string; at_stake?: boolean; fits_banner?: boolean; same_count?: number } | null;
  changes?: WorkChanges | null;
  checks?: WorkChecks | null;
  clash?: WorkClash | null;
  main?: WorkMain | null;
  request?: { number: number; url: string; state?: string; failed?: number; waits_for?: string | null } | null;
  limit?: { agent: string; name: string; until?: string | null; goes_on?: boolean } | null;
  landing?: { step?: string; at?: string | null; [key: string]: unknown } | null;
  guard?: { line?: string; [key: string]: unknown } | null;
  race?: { id: string; [key: string]: unknown } | null;
  group?: WorkGroup | null;
  repos?: WorkRepo[] | null;
  landing_id?: string | null;
  /** One agent went on where another one stopped. */
  handover?: { from_agent: string; to_agent: string; step?: string | null; kept_attempts?: number; clean?: boolean; auto?: boolean; at: string } | null;
  undo_tips?: Record<string, string> | null;
  /** Files changed by hand since the last message. The next message takes them along. */
  by_hand?: string[];
  event_id?: string | null;
  /** Hosts outside that were read in this session. */
  outside_read?: string[];
  proof?: { has_proof?: boolean; [key: string]: unknown } | null;
}

export interface SessionSummary {
  id: string;
  title: string;
  workspace_path: string;
  agent_id?: string;
  model_id: string;
  reasoning_effort: ReasoningEffort;
  agent_mode: AgentMode;
  bypass?: boolean;
  context_length: number;
  auto_approve: boolean;
  plan_steps: PlanStep[];
  current_focus: string | null;
  created_at: string;
  updated_at: string;
  message_count: number;
  has_pending_approval: boolean;
  has_pending_question: boolean;
  is_active?: boolean;
  active_state?: ActiveState;
  work?: Work | null;
  pinned?: boolean;
  archived_at?: string | null;
  project_path?: string | null;
  branch?: string | null;
  /** The folder this one is a copy of. */
  copy_of?: string | null;
  /** `needs_you` or the time until which it is put aside. */
  later_until?: string | null;
  active_started_at?: string | null;
  /** Talks without a folder. */
  without_project?: boolean;
  fast?: boolean;
  /** The session whose agent asked for this one's help. */
  helper_of?: string | null;
  sandbox_policy?: string;
  last_run?: LastRun | null;
  origin_label?: string | null;
  move?: { held_by: string; move_state: string; [key: string]: unknown } | null;
}

export interface LastRun {
  outcome: "completed" | "empty" | "cut_off" | "stopped" | "error" | "turn_limit" | "interrupted";
  detail?: string | null;
  started_at?: string | null;
  ended_at?: string | null;
}

/** Who answers one message, where it is not the one of the session. */
export interface TurnWorker {
  agent_id: string;
  model_id: string;
  name: string;
  model_name: string;
  blocked?: string | null;
  effort?: string | null;
  efforts?: string[];
}

/** A message that was written while the helper was away. Without content it only asks what became of it. */
export interface SessionDelivery {
  id: string;
  server_id: string;
  stamp: string;
  last_id: string | null;
  after_id: string | null;
  written_at: number;
  content?: string;
  picture_message?: { caption: string; images: string[] };
  worker_message?: { worker: Pick<TurnWorker, "agent_id" | "model_id" | "effort">; content: string; images: string[] };
  /** Its documents have arrived before it. */
  file_message?: { content: string; images: string[]; worker: Pick<TurnWorker, "agent_id" | "model_id" | "effort"> | null; files: Array<{ id: string; title: string }> };
}

export type SessionDeliveryState = "ready" | "busy" | "sent" | "old" | "changed" | "gone" | "blocked" | "wrong";

export interface MessageAttachment {
  kind: "window" | "file";
  title: string;
  source: string;
  text?: string;
  size?: number;
  id?: string;
}

/** What a button asked the agent for. Nobody has typed that message. */
export interface AskedFor {
  do: "fix_checks" | "fix_clash" | "go_on" | "hand_over" | "help";
  by?: string | null;
  branch?: string | null;
  round?: number | null;
  of_rounds?: number | null;
  auto?: boolean;
  clean?: boolean;
}

export interface MessageComment {
  id: string;
  path: string;
  line?: number | null;
  side: "new" | "old" | "context";
  excerpt?: string;
  body: string;
  created_at: string;
}

export interface MessagePin {
  id: string;
  kind: "dom" | "simulator";
  label: string;
  source_file?: string | null;
  source_line?: number | null;
  selector?: string | null;
  role?: string | null;
  text?: string | null;
  rect?: number[] | null;
  image_data_url?: string | null;
}

export interface ToolCallItem {
  id: string;
  name: string;
  arguments_json: string;
  status: ToolCallStatus;
  diff_preview?: string | null;
  output?: string | null;
  timed_out?: boolean | null;
  approval_id?: string | null;
  question_id?: string | null;
  stop_reason?: string | null;
  /** The call of the helper that this one belongs to. */
  parent_call_id?: string | null;
  helper_name?: string | null;
  /** A file this step emptied, whose text from before can be put back. */
  kept?: string | null;
  kept_path?: string | null;
  kept_after?: string | null;
}

export interface ChatMessage {
  id: string;
  session_id: string;
  role: MessageRole;
  content: string;
  reasoning_content?: string | null;
  thinking_seconds?: number | null;
  image_data_urls?: string[];
  tool_calls?: ToolCallItem[];
  agent_mode?: AgentMode | null;
  created_at: string;
  worker?: TurnWorker | null;
  asked?: AskedFor | null;
  audio_clips?: Array<{ id: string; mime?: string; duration_seconds: number; size_bytes?: number }>;
  instructions?: { files: string[] } | null;
  catalog?: { sha256?: string; tool_count: number; skill_count: number } | null;
  by_hand?: string[];
  comments?: MessageComment[];
  pins?: MessagePin[];
  attachments?: MessageAttachment[];
}

export interface ApprovalRequest {
  id: string;
  session_id: string;
  tool_call_id: string;
  tool_name: string;
  summary: string;
  arguments_json: string;
  diff_preview?: string | null;
  command?: string | null;
  sandboxed?: boolean | null;
  serious?: boolean;
  hook_name?: string | null;
  hook_summary?: string | null;
  hook_sha256?: string | null;
  created_at: string;
}

/** Everything that waits for an answer, over all sessions. */
export interface PendingWork {
  approvals: ApprovalRequest[];
  questions: UserQuestion[];
  /** Other sessions of the project that ask for the exact same command, by approval. */
  same_in_project?: Record<string, Array<{ id: string; session_id: string; title: string }>>;
}

export interface UserQuestion {
  id: string;
  session_id: string;
  tool_call_id: string;
  question: string;
  options: string[];
  allow_custom: boolean;
  purpose?: string | null;
  created_at: string;
}

export interface QueuedSteer {
  id: string;
  content: string;
  mode: "queue" | "interrupt";
  created_at: string;
  queue_group?: string | null;
  worker?: TurnWorker | null;
  can_change?: boolean;
  /** A Stop came before it was sent. Only a person sends it now. */
  paused?: boolean;
  image_data_urls?: string[];
  audio_clips?: Array<{ id: string; duration_seconds: number }>;
  attachments?: MessageAttachment[];
}

export interface SessionDetail {
  session: SessionSummary;
  /** Which conversation this is, for a message that is delivered later. */
  delivery?: { server_id: string; stamp: string };
  messages: ChatMessage[];
  pending_approvals: ApprovalRequest[];
  pending_questions: UserQuestion[];
  queued_steers: QueuedSteer[];
  is_active: boolean;
  active_state: ActiveState;
  active_detail?: string | null;
  active_started_at?: string | null;
}

export interface ChangedFile {
  path: string;
  status: string;
  diff: string;
  added?: number;
  removed?: number;
}

export interface SessionChangesResponse {
  is_git_repo: boolean;
  branch: string | null;
  files: ChangedFile[];
  error?: string | null;
}

export interface SessionFileResponse {
  path: string;
  content: string;
  line_count: number;
}

export interface WorkspaceEntry {
  name: string;
  path: string;
  is_dir: boolean;
}

export interface WorkspacesResponse {
  current_path: string;
  parent_path: string | null;
  quick_paths: Array<{ name: string; path: string }>;
  entries: WorkspaceEntry[];
}

export interface ProjectSummary {
  path: string;
  name: string;
  branch?: string | null;
  session_count?: number;
  checks?: Array<{ name: string; command: string }>;
  pinned?: boolean;
  archived?: boolean;
  /** Its folder is not there any more. */
  missing?: boolean;
  [key: string]: unknown;
}

export interface PairingPlaces {
  hostname?: string;
  lan_url?: string | null;
  tailscale_url?: string | null;
  wormhole_url?: string | null;
}

export interface PairingCodeResponse {
  pairing_uri: string;
  seconds: number;
  code?: string;
  expires_at?: string;
}

export interface PairedDevice {
  id: string;
  name: string;
  kind?: string;
  connected?: boolean;
  route?: string | null;
  last_seen?: string | null;
  rights?: string;
}

export interface RuleSummary {
  id: string;
  name?: string;
  title?: string;
  slug?: string;
  summary?: string;
  sentence?: string;
  project_path?: string;
  enabled?: boolean;
  enabled_hash?: string | null;
  current_hash?: string | null;
  file_changed?: boolean;
  paused?: boolean;
  paused_reason?: string | null;
  schedule?: string | null;
  next_run_at?: string | null;
  next_due_at?: string | null;
  last_state?: string | null;
  spec?: Record<string, unknown>;
}

export interface RuleSuggestion {
  id: string;
  sentence: string;
  target: string;
  project_path?: string;
  source?: string;
}

export interface RulesListResponse {
  rules: RuleSummary[];
  paused_all?: boolean;
  night_keep_awake?: boolean;
}

export interface TerminalRecord {
  id: string;
  session_id: string;
  title?: string | null;
  status?: string;
  cwd?: string;
  exit_code?: number | null;
  port?: number | null;
  is_history?: boolean;
  cols?: number;
  rows?: number;
}

export type AppIconChoice = "original" | "lens" | "waves";
export type SandboxPolicy = "workspace" | "read_only" | "unrestricted";
export type PairingKind = "phone" | "mac";
export type DeviceRights = "look" | "answer" | "all";
export type CheckFinishedWorkMode = "off" | "free" | "always";

export interface ComputerApp {
  id: string;
  name: string;
  is_running?: boolean;
}

export interface ComputerPermission {
  name: "accessibility" | "screen" | (string & {});
  is_given: boolean;
  is_needed: boolean;
  title: string;
  text: string;
}

/** Whether agents can work in other apps on this PC, and what is still missing for it. */
export interface ComputerAbout {
  is_there: boolean;
  is_on?: boolean;
  asks?: "each" | "serious" | "never";
  text: string;
  permissions: ComputerPermission[];
}

export interface ComputerStep {
  n: number;
  at: string;
  call: string;
  app?: ComputerApp | null;
  do: string;
  line: string;
  status: string;
  why?: string | null;
  stakes?: string[];
  answer?: string | null;
  pictures?: { before?: string; after?: string; asked?: string };
}

export interface ComputerWorkList {
  items: Array<{ text: string; state: string; note?: string | null }>;
  words: string;
}

/** The work of a session in other apps, as `computer_changed` and the routes bring it. */
export interface ComputerState {
  is_there: boolean;
  is_on: boolean;
  live?: boolean;
  strict?: boolean;
  is_working: boolean;
  app?: ComputerApp | null;
  now: string;
  waits_for?: "yes" | "person" | "hand_over" | "password" | "permission" | "unlock" | (string & {}) | null;
  work_list?: ComputerWorkList | null;
  allowed?: Array<{ what: string; kind: string; name: string; line: string; until: string }>;
  steps?: ComputerStep[];
}

export interface BinaryPayload {
  mime_type: string;
  data_base64: string;
  size_bytes: number;
}

export interface SureFacts {
  required?: boolean;
  code?: string;
  title?: string;
  summary?: string;
  warning?: string | null;
  warning_code?: string | null;
  lines?: string[];
  details?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface DoctorLine {
  part: string;
  result: string;
  label?: string;
  detail?: string | null;
  action?: string | null;
  [key: string]: unknown;
}

export interface ProjectSpaceEntry {
  path: string;
  copies?: Record<string, unknown>;
  checkpoints?: number | null;
  [key: string]: unknown;
}

export interface StorageReport {
  conversations: number;
  kept: number;
  projects: ProjectSpaceEntry[];
  [key: string]: unknown;
}

export interface ServerSettings {
  version: string;
  pid: number;
  started_by: string | null;
  port: number;
  default_workspace: string;
  default_model: string;
  lm_studio_url: string;
  relay_enabled: boolean;
  check_finished_work: CheckFinishedWorkMode;
  relay_connected: boolean;
  config_path: string;
  db_path: string;
}

export interface UpdateSettingsPatch {
  default_workspace?: string;
  default_model?: string;
  lm_studio_url?: string;
  relay_enabled?: boolean;
  check_finished_work?: CheckFinishedWorkMode;
}

export interface UpdateActivity {
  active?: boolean;
  reasons?: string[];
  [key: string]: unknown;
}

export interface PermissionsReport {
  states: Record<string, boolean>;
}

export interface SuggestedWorkspace {
  path: string;
  name: string;
  short_path: string;
  has_git: boolean;
  open_files: number | null;
  kind: string;
  updated_at?: string | null;
  source?: string;
}

export interface SuggestedWorkspacesResponse {
  folders: SuggestedWorkspace[];
  looking: boolean;
}

export interface WorkspaceStartersResponse {
  path: string;
  has_git: boolean;
  open_files: number;
  has_checks: boolean;
  kind: string;
  starters: Array<{ title?: string; prompt: string; [key: string]: unknown }>;
}

// --- Night Shift, Week Report, Workers (Usage & Plan Limits) ---

export interface NightSettings {
  morning_hour: number;
  disk_floor_gb: number;
  only_when_idle: boolean;
}

export interface NightTask {
  id: string;
  shift_id?: string | null;
  project: string;
  prompt: string;
  title?: string | null;
  state: string;
  source?: string;
  source_ref?: string | null;
  preferred_agent?: string | null;
  preferred_model?: string | null;
  assigned_agent?: string | null;
  session_id?: string | null;
  [key: string]: unknown;
}

export interface NightStatusResponse {
  shift: Record<string, unknown> | null;
  power: Record<string, unknown>;
  settings: NightSettings;
  disk_paused: boolean;
  queued_count: number;
  tasks: NightTask[];
  last_report: Record<string, unknown> | null;
  night_keep_awake: boolean;
}

export interface NightPlanResponse {
  plan_hash: string;
  items: Array<{
    id: string;
    fit: string;
    assigned_agent?: string | null;
    reason?: string | null;
    [key: string]: unknown;
  }>;
  [key: string]: unknown;
}

export interface WorkerAgentUsage {
  id: string;
  name: string;
  kind: string;
  parent_id?: string | null;
  label?: string | null;
  state: string;
  plan?: string | null;
  usage: Array<Record<string, unknown>>;
  outlook?: Record<string, unknown> | null;
  record?: Record<string, unknown> | null;
  cost?: Record<string, unknown> | null;
}

export interface WorkersResponse {
  agents: WorkerAgentUsage[];
  advice: {
    worker: string | null;
    others: string[];
    because: string;
    plan: string | null;
    until: number | null;
    line: string | null;
  };
  settings: {
    hand_over_auto: boolean;
    suggest_local_when_low: boolean;
    fallback_order: string[];
    guards: {
      same_error_limit: number;
      emptied_min_lines: number;
      emptied_min_bytes: number;
      min_free_disk_gb: number;
    };
  };
}

export interface WorkerRunsResponse {
  runs: Array<Record<string, unknown>>;
  total: number;
  offset: number;
  limit: number;
  has_more: boolean;
}

// --- Local Models Store ---

export interface ModelSettings {
  idle_minutes?: number | null;
  folder?: string | null;
  keep_read_gb?: number | null;
  run_with?: "own" | "lmstudio" | null;
  use_helper_models?: boolean | null;
  /** Zero chooses the length on load. Older helpers omit this setting. */
  default_context_length?: number | null;
  [key: string]: unknown;
}

export interface ModelDownload {
  id: string;
  repo: string;
  variant?: string | null;
  state: string;
  progress?: number | null;
  downloaded_bytes?: number;
  total_bytes?: number | null;
  error?: string | null;
  [key: string]: unknown;
}

// --- External MCP, Tools, Skills, Env ---

export interface ExternalMcpStatus {
  enabled: boolean;
  running?: boolean;
  url?: string | null;
  token_hint?: string | null;
  pending_requests?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface SkillFolderInfo {
  path: string;
  name?: string;
  kind?: "project" | "agent" | "own" | "added" | string;
  skill_count?: number;
}

export interface ToolsSnapshot {
  web?: Record<string, unknown>;
  servers?: Array<Record<string, unknown>>;
  skills?: Array<Record<string, unknown>>;
  skill_folders?: Array<string | SkillFolderInfo>;
  [key: string]: unknown;
}

export interface PlaceTarget {
  session?: string;
  project?: string;
}

export interface EnvPage {
  files?: Array<Record<string, unknown>>;
  keys?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

// --- Places, Cloud, Imports, Hosts (Trackers), Voices ---

export interface PlaceInfo {
  id: string;
  name: string;
  kind: string;
  host?: string | null;
  os?: string | null;
  arch?: string | null;
  online?: boolean;
  helper_installed?: boolean;
  models?: ModelInfo[];
  projects?: ProjectSummary[];
  ports?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface ImportItem {
  id: string;
  source: string;
  title: string;
  workspace_path?: string | null;
  updated_at?: string | null;
  message_count?: number;
  session_id?: string | null;
  [key: string]: unknown;
}

export interface ImportsListResponse {
  items: ImportItem[];
  total?: number;
  scanning?: boolean;
  [key: string]: unknown;
}

export interface HostInfo {
  id: string;
  name: string;
  priority: number;
  supports_issues: boolean;
  supports_pull_requests: boolean;
  auth_state: string;
  cli: string | null;
  auth_kind: string;
  signed_in: boolean;
  has_token: boolean;
  sign_in_command: string | null;
  sign_in?: Record<string, unknown> | null;
}

export interface VoicesStatus {
  choice?: { voice: string; speed: number };
  voices?: Array<{ id: string; name?: string; downloaded?: boolean; [key: string]: unknown }>;
  downloading?: boolean;
  progress?: number | null;
  ready?: boolean;
  [key: string]: unknown;
}

// --- Git, Decisions, Files, Preview, Races, Groups, Actions ---

export interface GitStateResponse {
  is_git_repo?: boolean;
  branch?: string | null;
  main_branch?: string | null;
  ahead?: number;
  behind?: number;
  dirty?: boolean;
  pull_request?: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface GitIncomingResponse {
  branch: string;
  before: string;
  tip: string;
  count: number;
}

export interface DecisionAction {
  do: string;
  title: string;
  irreversible: boolean;
  quiet: boolean;
}

export interface DecisionItem {
  session_id: string | null;
  title: string;
  project: string;
  why: string;
  line: string;
  asks?: { kind: string; id: string; at_stake: boolean; fits_banner: boolean } | null;
  question_id?: string | null;
  options: string[];
  allow_custom?: boolean | null;
  can_decide: boolean;
  must_read_reason?: string | null;
  proof: { kind: string; text?: string | null; note?: string | null; images: string[] };
  actions: DecisionAction[];
  rule_id?: string | null;
  step_run_id?: string | null;
  payload_sha256?: string | null;
  effect?: string | null;
  is_uncertain: boolean;
}

export interface DecisionsResponse {
  count: number;
  estimated_seconds: number;
  items: DecisionItem[];
}

export interface FolderEntry {
  name: string;
  path: string;
  is_dir: boolean;
  size?: number | null;
  is_given?: boolean;
  [key: string]: unknown;
}

export interface FolderListResponse {
  path: string;
  entries: FolderEntry[];
  [key: string]: unknown;
}

export interface OpenFileResponse {
  path: string;
  text: string | null;
  version?: string | null;
  read_only?: boolean;
  is_binary?: boolean;
  [key: string]: unknown;
}

export interface PreviewInfo {
  port: number | null;
  url: string | null;
  project_ports: number[];
  allowed_origins: string[];
  simulator_udid: string | null;
  has_mac_view: boolean;
}

export interface ProofSummary {
  before_url?: string | null;
  after_url?: string | null;
  recording_url?: string | null;
  before_tree?: string | null;
  after_tree?: string | null;
  is_stale?: boolean;
  captured_at?: string | null;
  had_sign_in?: boolean;
}

export interface ProjectActionItem {
  id: string;
  name: string;
  command: string;
  preview_url?: string | null;
  trusted?: boolean;
  trust_hash?: string;
  running?: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface ProjectActionsResponse {
  source: string | null;
  actions: ProjectActionItem[];
  warnings: string[];
}

export interface SessionSetupStatus {
  copy_path: string;
  session_id: string;
  state: string;
  step: string | null;
  line: string;
  missing: string[];
  terminal_id: string | null;
  updated_at: string;
  pending_commands?: Array<{ command: string; trust_hash: string; preview_url?: string | null }>;
}

export interface RaceComparison {
  id: string;
  project: string;
  prompt: string;
  base_commit?: string;
  kept_session_id?: string | null;
  recommended_session_id?: string | null;
  why_recommended?: string | null;
  entries: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface GroupSummary {
  id: string;
  project: string;
  title: string;
  state: string;
  line: string;
  parts: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface SearchSessionsResponse {
  results?: Array<Record<string, unknown>>;
  items?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface SessionWsServerEvent {
  type: string;
  started_at?: string | null;
  last_run?: LastRun | null;
  outcome?: string | null;
  status_code?: number;
  ids?: string[];
  secret?: SecretRequest;
  id?: string;
  tokens?: number;
  total?: number;
  seconds_left?: number | null;
  tool_name?: string;
  path?: string;
  field?: string;
  text?: string;
  computer?: Record<string, unknown>;
  step?: Record<string, unknown>;
  state?: ActiveState;
  detail?: string;
  model_id?: string;
  progress?: number;
  focus?: string;
  steps?: PlanStep[];
  steer?: QueuedSteer;
  steer_id?: string;
  message?: ChatMessage | string;
  message_id?: string;
  delta?: string;
  tool_call?: ToolCallItem;
  tool_call_id?: string;
  approval?: ApprovalRequest;
  approval_id?: string;
  question?: UserQuestion;
  question_id?: string;
  work?: Work;
}

/** A value that an agent waits for. */
export interface SecretRequest {
  id: string;
  name: string;
  why?: string | null;
  who?: string | null;
  path?: string | null;
  seen_in?: { path: string; line?: number | null } | null;
}
