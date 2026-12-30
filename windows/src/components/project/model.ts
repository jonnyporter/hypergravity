import { nameOf, number, samePath } from "../../model/words";
import type { SessionSummary } from "../../types/hypergravity";

/** What the helper says about a project, as `ProjectModels.swift` reads it: an older helper leaves things out. */
type Raw = Record<string, unknown>;

const text = (value: unknown): string => (typeof value === "string" ? value : "");
const textOrNull = (value: unknown): string | null => text(value) || null;
const amount = (value: unknown): number => (typeof value === "number" && Number.isFinite(value) ? value : 0);
const texts = (value: unknown): string[] => (Array.isArray(value) ? value.filter((one): one is string => typeof one === "string") : []);
const objects = (value: unknown): Raw[] => (Array.isArray(value) ? value.filter((one): one is Raw => typeof one === "object" && one !== null) : []);
const object = (value: unknown): Raw | null => (typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Raw) : null);

type Stage = "lost" | "committed" | "working" | "unclear" | "landed";
const STAGES: Stage[] = ["lost", "committed", "working", "unclear", "landed"];

export interface Piece {
  id: string;
  kind: string;
  title: string;
  note: string;
  stage: Stage;
  liesAround: boolean;
  session: string | null;
  branch: string | null;
  folder: string | null;
  clash: { title: string; files: string[] } | null;
  mainClash: string[];
  landedAt: string | null;
  autoTrashAt: string | null;
  tip: string | null;
  openFiles: number;
  lostLines: number;
  isComplete: boolean;
}

export interface Commit {
  id: string;
  title: string;
  author: string;
  at: string;
  added: number;
  removed: number;
}

export interface Program {
  /** The same number can come back for another program, the time with it can't. */
  id: string;
  pid: number;
  startedAt: string;
  seconds: number;
  name: string;
  command: string;
  repo: string | null;
  ports: number[];
  isLeftOver: boolean;
  runsAway: boolean;
  note: string | null;
}

export interface Check {
  id: string;
  name: string;
  command: string;
  folder: string | null;
  isChosen: boolean;
  result: { state: string; passed: number; failed: number; seconds: number | null; isOld: boolean } | null;
}

export interface Picture {
  path: string;
  name: string;
  hasGit: boolean;
  target: string | null;
  headline: string;
  detail: string | null;
  pieces: Piece[];
  moreLanded: number;
  lastMerge: Commit | null;
  isLooking: boolean;
  programs: Program[];
  runningProblem: string | null;
  checks: Check[];
  checksByItself: boolean;
  landsBy: "merge" | "pull_request";
  hasQueue: boolean;
  takesRequests: boolean;
  alwaysAllowed: string[];
  allowedSince: Record<string, number>;
  copyFolders: string[] | null;
  checkpointIgnored: string[] | null;
  webPages: string[];
}

function readPiece(raw: Raw): Piece {
  const clash = object(raw.clash);
  return {
    id: text(raw.id),
    kind: text(raw.kind) || "branch",
    title: text(raw.title) || text(raw.id),
    note: text(raw.note),
    stage: STAGES.find((one) => one === raw.stage) ?? "unclear",
    liesAround: raw.lies_around === true,
    session: textOrNull(raw.session),
    branch: textOrNull(raw.branch),
    folder: textOrNull(raw.folder),
    clash: clash && { title: text(clash.title), files: texts(clash.files) },
    mainClash: texts(raw.main_clash),
    landedAt: textOrNull(raw.landed_at),
    autoTrashAt: textOrNull(raw.auto_trash_at),
    tip: textOrNull(raw.tip),
    openFiles: amount(raw.open_files),
    lostLines: amount(raw.lost_lines),
    isComplete: raw.is_complete !== false,
  };
}

function readCommit(raw: Raw): Commit {
  return {
    id: text(raw.commit),
    title: text(raw.title),
    author: text(raw.author),
    at: text(raw.at),
    added: amount(raw.added),
    removed: amount(raw.removed),
  };
}

function readProgram(raw: Raw): Program {
  const pid = amount(raw.pid);
  const startedAt = text(raw.started_at);
  return {
    id: `${pid}:${startedAt}`,
    pid,
    startedAt,
    seconds: amount(raw.seconds),
    name: text(raw.name) || String(pid),
    command: text(raw.command),
    repo: textOrNull(raw.repo_id),
    ports: Array.isArray(raw.ports) ? raw.ports.filter((one): one is number => typeof one === "number") : [],
    isLeftOver: raw.is_left_over === true,
    runsAway: raw.runs_away === true,
    note: textOrNull(raw.note),
  };
}

function readCheck(raw: Raw): Check {
  const result = object(raw.result);
  return {
    id: text(raw.id),
    name: text(raw.name) || text(raw.command),
    command: text(raw.command),
    folder: textOrNull(raw.folder),
    isChosen: raw.is_chosen === true,
    result: result && {
      state: text(result.state),
      passed: amount(result.passed),
      failed: amount(result.failed),
      seconds: typeof result.seconds === "number" ? result.seconds : null,
      isOld: result.is_old === true,
    },
  };
}

export function readPicture(raw: Raw): Picture {
  const last = object(raw.last_merge);
  return {
    path: text(raw.path),
    name: text(raw.name) || nameOf(text(raw.path)),
    hasGit: raw.has_git === true,
    target: textOrNull(raw.target),
    headline: text(raw.headline),
    detail: textOrNull(raw.detail),
    pieces: objects(raw.pieces).map(readPiece),
    moreLanded: amount(raw.more_landed),
    lastMerge: last && readCommit(last),
    isLooking: raw.is_looking === true,
    programs: objects(raw.programs).map(readProgram),
    runningProblem: textOrNull(raw.running_problem),
    checks: objects(raw.checks).map(readCheck),
    checksByItself: raw.checks_by_itself !== false,
    landsBy: raw.lands_by === "pull_request" ? "pull_request" : "merge",
    hasQueue: object(raw.merge_queue) !== null,
    takesRequests: raw.takes_requests === true,
    alwaysAllowed: texts(raw.always_allowed),
    allowedSince: (object(raw.allowed_since) as Record<string, number> | null) ?? {},
    copyFolders: Array.isArray(raw.copy_folders) ? texts(raw.copy_folders) : null,
    checkpointIgnored: Array.isArray(raw.checkpoint_ignored) ? texts(raw.checkpoint_ignored) : null,
    webPages: texts(raw.web_pages),
  };
}

type PieceState = "nothing" | "open" | "arrived" | "lost" | "unclear";

export interface LostLines {
  path: string;
  line: number | null;
  lines: string[];
  moreLines: number;
  isBack: boolean;
  lostIn: Commit | null;
}

export interface PieceDetail {
  state: PieceState;
  branch: string | null;
  folder: string | null;
  commits: Commit[];
  lost: LostLines[];
  landedBy: Commit | null;
  clash: string[] | null;
  added: number;
  removed: number;
  openFiles: number | null;
  behind: number;
  isComplete: boolean;
}

export function readDetail(raw: Raw): PieceDetail {
  const landed = object(raw.landed_by);
  return {
    state: (["nothing", "open", "arrived", "lost", "unclear"] as const).find((one) => one === raw.state) ?? "unclear",
    branch: textOrNull(raw.branch),
    folder: textOrNull(raw.folder),
    commits: objects(raw.commits).map(readCommit),
    lost: objects(raw.lost).map((one) => {
      const lostIn = object(one.lost_in);
      return {
        path: text(one.path),
        line: typeof one.line === "number" ? one.line : null,
        lines: texts(one.lines),
        moreLines: amount(one.more_lines),
        isBack: one.is_back === true,
        lostIn: lostIn && readCommit(lostIn),
      };
    }),
    landedBy: landed && readCommit(landed),
    clash: Array.isArray(raw.clash) ? texts(raw.clash) : null,
    added: amount(raw.added),
    removed: amount(raw.removed),
    openFiles: typeof raw.open_files === "number" ? raw.open_files : null,
    behind: amount(raw.behind),
    isComplete: raw.is_complete !== false,
  };
}

export interface Checkpoint {
  id: string;
  title: string;
  kind: "by_hand" | "by_itself" | "before";
  at: string;
  branch: string;
  files: number;
}

export function readCheckpoint(raw: Raw): Checkpoint {
  return {
    id: text(raw.id),
    title: text(raw.title),
    kind: raw.kind === "by_itself" || raw.kind === "before" ? raw.kind : "by_hand",
    at: text(raw.at),
    branch: text(raw.branch),
    files: amount(raw.files),
  };
}

export const readCheckpoints = (raw: Raw): Checkpoint[] => objects(raw.checkpoints).map(readCheckpoint);

export interface CheckpointPreview {
  changes: Array<{ path: string; kind: "changed" | "created" | "removed" }>;
  cannotRestore: string[];
  branchMoved: boolean;
}

export function readPreview(raw: Raw): CheckpointPreview {
  return {
    changes: objects(raw.changes).map((one) => ({
      path: text(one.path),
      kind: one.kind === "created" || one.kind === "removed" ? one.kind : "changed",
    })),
    cannotRestore: texts(raw.cannot_restore),
    branchMoved: raw.branch_moved === true,
  };
}

export interface Restored {
  files: string[];
  movedAside: string[];
  movedTo: string | null;
  before: Checkpoint | null;
}

export function readRestored(raw: Raw): Restored {
  const before = object(raw.before);
  return {
    files: texts(raw.files),
    movedAside: texts(raw.moved_aside),
    movedTo: textOrNull(raw.moved_to),
    before: before && readCheckpoint(before),
  };
}

// Merging, pull requests, issues and rules

export const HOSTS: Record<string, { name: string; cli: string }> = {
  github: { name: "GitHub", cli: "gh" },
  gitlab: { name: "GitLab", cli: "glab" },
  forgejo: { name: "Forgejo", cli: "tea" },
  bitbucket: { name: "Bitbucket", cli: "" },
};

export interface Host {
  kind: string | null;
  cli: string | null;
  signedIn: boolean;
  account: string | null;
  accounts: string[];
}

export interface Eligible {
  session: string;
  title: string;
  tip: string;
  tree: string;
  parentBranch: string | null;
}

export interface QueueItem {
  session: string;
  title: string;
  place: number;
  step: string;
  line: string;
  parentBranch: string | null;
  resolveRound: number;
}

export interface MergeQueue {
  batch: string | null;
  autoResolve: boolean;
  eligible: Eligible[];
  items: QueueItem[];
}

export interface SavedView {
  scope: string;
  query: string;
}

export interface MergePicture {
  path: string;
  target: string;
  queue: MergeQueue | null;
  /** Undefined where the helper doesn't know it. Null keeps copies for good. */
  autoTrashHours: number | null | undefined;
  stripAgentNames: boolean | null;
  fetchBeforeMerge: boolean | null;
  host: Host | null;
  savedViews: SavedView[] | null;
}

const readEligible = (raw: Raw): Eligible => ({
  session: text(raw.session_id),
  title: text(raw.title) || text(raw.session_id),
  tip: text(raw.tip),
  tree: text(raw.tree),
  parentBranch: textOrNull(raw.parent_branch),
});

export function readMerging(raw: Raw): MergePicture {
  const queue = object(raw.merge_queue);
  const host = object(raw.host);
  const hours = raw.auto_trash_hours;
  return {
    path: text(raw.path),
    target: text(raw.target) || "main",
    queue: queue && {
      batch: textOrNull(queue.batch_id),
      autoResolve: queue.auto_resolve !== false,
      eligible: objects(queue.eligible).map(readEligible),
      items: objects(queue.items).map((one) => ({
        session: text(one.session_id),
        title: text(one.title) || text(one.session_id),
        place: typeof one.place === "number" ? one.place : 1,
        step: text(one.step),
        line: text(one.line),
        parentBranch: textOrNull(one.parent_branch),
        resolveRound: Math.max(0, amount(one.resolve_round)),
      })),
    },
    autoTrashHours: hours === null ? null : typeof hours === "number" && hours >= 1 ? hours : undefined,
    stripAgentNames: typeof raw.strip_agent_names === "boolean" ? raw.strip_agent_names : null,
    fetchBeforeMerge: typeof raw.fetch_before_merge === "boolean" ? raw.fetch_before_merge : null,
    host: host && {
      kind: textOrNull(host.kind),
      cli: textOrNull(host.cli),
      signedIn: host.signed_in === true,
      account: textOrNull(host.account),
      accounts: texts(host.accounts),
    },
    savedViews: Array.isArray(raw.saved_views)
      ? objects(raw.saved_views).map((one) => ({ scope: text(one.scope), query: text(one.query) }))
      : null,
  };
}

/** Why "Merge all" was turned down. The reasons belong to single sessions. */
interface Refusal {
  detail: string;
  eligible: Eligible[];
  reasons: Record<string, string>;
}

export function readRefusal(body: Raw | undefined): Refusal {
  const outer = body ?? {};
  const inner = object(outer.detail) ?? {};
  const eligible = objects(inner.eligible).length ? inner.eligible : outer.eligible;
  const reasons = object(inner.reasons) ?? object(outer.reasons) ?? {};
  return {
    detail: text(outer.detail) || text(inner.message) || text(outer.message),
    eligible: objects(eligible).map(readEligible),
    reasons: Object.fromEntries(Object.entries(reasons).filter((one): one is [string, string] => typeof one[1] === "string")),
  };
}

export interface PullRequest {
  number: number;
  url: string;
  title: string;
  author: string;
  state: string;
  isDraft: boolean;
  failed: number;
  waitsFor: string | null;
  unresolved: number;
}

interface Page<Item> {
  items: Item[];
  page: number;
  hasMore: boolean;
}

export function readRequests(raw: Raw): Page<PullRequest> {
  return {
    items: objects(raw.requests).map((one) => ({
      number: amount(one.number),
      url: text(one.url),
      title: text(one.title),
      author: text(one.author),
      state: text(one.state) || "open",
      isDraft: one.is_draft === true,
      failed: amount(one.failed),
      waitsFor: textOrNull(one.waits_for),
      unresolved: amount(one.unresolved_comments),
    })),
    page: amount(raw.page) || 1,
    hasMore: raw.has_more === true,
  };
}

export interface Issue {
  number: string;
  title: string;
  labels: string[];
}

export function readIssues(raw: Raw): Page<Issue> {
  return {
    items: objects(raw.issues).map((one) => ({ number: String(one.number ?? ""), title: text(one.title), labels: texts(one.labels) })),
    page: amount(raw.page) || 1,
    hasMore: raw.has_more === true,
  };
}

// Actions and disk space

export interface Action {
  id: string;
  name: string;
  command: string;
  isTrusted: boolean;
  trustHash: string;
  runsOnCopy: boolean;
  previewUrl: string | null;
  running: { id: string; pid: number; startedAt: string; ports: number[]; seconds: number } | null;
}

export interface Actions {
  source: "t3.json" | "suggested";
  actions: Action[];
  warnings: string[];
}

export function readActions(raw: Raw): Actions {
  return {
    source: raw.source === "t3.json" ? "t3.json" : "suggested",
    actions: objects(raw.actions)
      .slice(0, 50)
      .map((one) => {
        const running = object(one.running);
        return {
          id: text(one.id),
          name: text(one.name) || text(one.id),
          command: text(one.command),
          isTrusted: one.trusted === true,
          trustHash: text(one.trust_hash),
          runsOnCopy: one.run_on_create === true,
          previewUrl: safePreview(text(one.preview_url)),
          running: running && {
            id: `${amount(running.pid)}:${text(running.started_at)}`,
            pid: amount(running.pid),
            startedAt: text(running.started_at),
            ports: Array.isArray(running.ports) ? running.ports.filter((port): port is number => typeof port === "number") : [],
            seconds: Math.max(0, amount(running.seconds)),
          },
        };
      }),
    warnings: texts(raw.warnings),
  };
}

/** The program that a run started, if it goes on, and what there is to say about it. */
export function readRun(raw: Raw): { running: string | null; line: string } {
  const running = object(raw.running);
  return { running: running && `${amount(running.pid)}:${text(running.started_at)}`, line: text(raw.line) };
}

/** Only an http address without a password in it. */
export function safePreview(raw: string): string | null {
  const cleaned = raw.trim();
  if (!/^https?:\/\/[^/?#\\]+/i.test(cleaned) || /[\s\u0000-\u001f\u007f]/.test(cleaned)) return null;
  try {
    const url = new URL(cleaned);
    return url.hostname && !url.username && !url.password ? url.href : null;
  } catch {
    return null;
  }
}

export interface SpaceFolder {
  /** Its copy and its path in it, which is also how the helper is told which one to clear. */
  id: string;
  bytes: number;
  isSafe: boolean;
}

export interface Space {
  copies: number;
  bytes: number;
  clearable: number;
  /** The largest first. */
  folders: SpaceFolder[];
}

const hasControls = (value: string) => /[\u0000-\u001f\u007f\\]/.test(value);

function isPathInCopy(path: string): boolean {
  const parts = path.split("/");
  return path.trim() !== "" && !path.trim().startsWith("/") && !hasControls(path) && parts.some(Boolean) && !parts.some((one) => one === "." || one === "..");
}

const isCopyName = (copy: string) => copy.trim() !== "" && copy.trim() !== "." && !copy.includes("..") && !copy.includes("/") && !hasControls(copy);

export function readSpace(raw: Raw): Space {
  return {
    copies: Math.max(0, amount(raw.copy_count)),
    bytes: Math.max(0, amount(raw.total_bytes)),
    clearable: Math.max(0, amount(raw.clearable_bytes)),
    folders: objects(raw.folders)
      .filter((one) => isPathInCopy(text(one.path)) && isCopyName(text(one.copy)))
      .map((one) => ({ id: `${text(one.copy)}/${text(one.path)}`, bytes: Math.max(0, amount(one.bytes)), isSafe: one.safe === true }))
      .sort((a, b) => b.bytes - a.bytes || (a.id < b.id ? -1 : 1)),
  };
}

/** Counted in thousands, as disks are sold. */
export function diskSize(bytes: number): string {
  if (bytes <= 0) return "0 GB";
  const short = (value: number) => value.toLocaleString("en-US", { maximumFractionDigits: value < 99.95 ? 1 : 0 });
  if (bytes >= 1e8) return `${short(bytes / 1e9)} GB`;
  return bytes >= 1e6 ? `${short(bytes / 1e6)} MB` : "< 1 MB";
}

// Repositories in the folder of the project

export interface Repo {
  id: string;
  name: string;
  /** Its name with as many folders before it as tell it from the others. */
  title: string;
  relPath: string;
  kind: string;
  hasRemote: boolean;
  parent: string | null;
  included: boolean;
  readOnly: boolean;
  target: string;
}

/** Null where the helper doesn't know several repositories. */
export function readRepos(raw: Raw): Repo[] | null {
  if (!("repos" in raw) && !("discovered_repos" in raw)) return null;
  const ids = new Set<string>();
  const paths = new Set<string>();
  const repos: Repo[] = [];
  for (const [list, included] of [
    [raw.repos, true],
    [raw.discovered_repos, false],
  ] as const) {
    for (const one of objects(list)) {
      const [id, relPath] = [text(one.id), text(one.rel_path)];
      if (ids.has(id) || paths.has(relPath)) continue;
      ids.add(id);
      paths.add(relPath);
      repos.push({
        id,
        name: text(one.name),
        title: text(one.name) || nameOf(relPath) || id,
        relPath,
        kind: text(one.kind) || "git",
        hasRemote: text(one.remote).trim() !== "",
        parent: textOrNull(one.parent_repo_id),
        included,
        readOnly: one.read_only === true,
        target: text(one.target),
      });
    }
  }
  nameApart(repos);
  return repos;
}

/** Puts one more folder before equal names until they differ or there are no more folders. */
function nameApart(repos: Repo[]): void {
  const parts = new Map(repos.map((one) => [one, one.relPath.split("/").filter((part) => part && part !== ".")]));
  for (let depth = 2; ; depth++) {
    const taken = new Map<string, Repo[]>();
    for (const one of repos) taken.set(one.title.toLowerCase(), [...(taken.get(one.title.toLowerCase()) ?? []), one]);
    const alike = [...taken.values()].filter((group) => group.length > 1).flat().filter((one) => parts.get(one)!.length >= depth);
    if (alike.length === 0) return;
    for (const one of alike) one.title = parts.get(one)!.slice(-depth).join("/");
  }
}

// Words

/** One name for each line, each only once. */
export function linesOf(value: string): string[] {
  return [...new Set(value.split(/\r?\n/).map((one) => one.trim()).filter(Boolean))];
}

/** A typed command without what a keyboard makes of quotes and dashes. */
export function asCommand(value: string): string {
  return value.trim().replace(/[“”]/g, '"').replace(/[‘’]/g, "'").replace(/[—–]/g, "--").replace(/…/g, "...");
}

export const checkCommand = (check: Check): string => (check.folder ? `${check.command}, in ${check.folder}` : check.command);

export function checkOutcome(check: Check): string | null {
  if (!check.result) return null;
  const { state, passed, failed } = check.result;
  if (state === "passed") return passed > 0 ? `${number(passed)} passed` : "passed";
  if (state === "failed") return failed > 0 ? `${number(failed)} failed` : "failed";
  return state === "stopped" ? "stopped" : null;
}

export const projectOf = (session: SessionSummary): string => session.copy_of ?? session.workspace_path;

export const readySessions = (sessions: SessionSummary[], path: string): SessionSummary[] =>
  sessions.filter((one) => samePath(projectOf(one)) === samePath(path) && one.work?.state === "ready" && one.work.next?.do === "land");
