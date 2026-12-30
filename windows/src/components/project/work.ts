import { ApiError, api } from "../../api/client";
import { samePath } from "../../model/words";
import { app, wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import { askSure } from "../../state/window";
import type { SessionSummary } from "../../types/hypergravity";
import type { SureCall, SureRequest } from "../SureModal";
import {
  readCheckpoint,
  readCheckpoints,
  readDetail,
  readPicture,
  readPreview,
  readRestored,
  readySessions,
  type Checkpoint,
  type CheckpointPreview,
  type Picture,
  type PieceDetail,
  type Program,
  type Restored,
} from "./model";

/** What the restore of a checkpoint is doing, as `ProjectWork.CheckpointPhase`. */
export type RestorePhase =
  | { step: "previewing" }
  | { step: "ready"; chosen: ReadonlySet<string> }
  | { step: "restoring" }
  | { step: "restored"; result: Restored }
  | { step: "undone" }
  | { step: "failed"; problem: string; again: "preview" | "restore" | "undo" };

export interface ProjectState {
  picture: Picture | null;
  /** False once the helper turned out to be older than these. */
  knowsProjects: boolean;
  knowsStartGit: boolean;
  knowsCheckpoints: boolean;
  isLoading: boolean;
  isFolderMissing: boolean;
  /** The helper could not be reached. What is shown is the last that was known. */
  isOffline: boolean;
  readAt: Date | null;
  problem: string | null;

  isStartingGit: boolean;
  isSavingChecks: boolean;
  isSavingByItself: boolean;
  isSavingFolders: boolean;
  isSavingLandsBy: boolean;
  removingCopies: ReadonlySet<string>;
  removingAllowed: ReadonlySet<string>;
  stopping: ReadonlySet<string>;
  needsForce: ReadonlySet<string>;
  notices: Record<string, string>;

  /** Sessions that are being merged from this page. */
  landing: ReadonlySet<string>;
  landingFailures: Array<{ session: string; title: string; line: string }>;

  piece: string | null;
  detail: PieceDetail | null;
  isLoadingPiece: boolean;
  pieceProblem: string | null;

  checkpoints: Checkpoint[];
  isSavingCheckpoint: boolean;
  checkpointProblem: string | null;
  opened: Checkpoint | null;
  /** What the opened checkpoint would change. It stays while its files are restored. */
  preview: CheckpointPreview | null;
  phase: RestorePhase;
  /** The last restore, for as long as it can be undone. */
  restored: Restored | null;
  /** What was chosen before a restore failed. */
  kept: ReadonlySet<string> | null;
}

const nobody: ReadonlySet<string> = new Set();
const adding = (set: ReadonlySet<string>, one: string) => new Set(set).add(one);
const without = (set: ReadonlySet<string>, one: string) => new Set([...set].filter((other) => other !== one));

/** An older helper answers a route that it does not have with a bare "Not Found". */
export function isMissingRoute(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404 && ["", "not found"].includes(error.detail.trim().toLowerCase());
}

const isOfflineError = (error: unknown) => !(error instanceof ApiError) || error.status === undefined || error.status === 401;

/**
 * A change that the helper explains before it is made. Undefined means that the person said no.
 * Facts that have changed meanwhile stay in the question. Any other problem belongs to the page.
 */
export function explained<T>(action: string, check: SureCall, run: (code?: string) => Promise<T>, destructive = false, more: Partial<SureRequest> = {}): Promise<T | undefined> {
  return new Promise((resolve, reject) => {
    askSure({
      title: `${action}?`,
      body: "",
      confirmLabel: action,
      destructive,
      check,
      ...more,
      onConfirm: async (code) => {
        try {
          resolve(await run(code));
        } catch (error) {
          if (error instanceof ApiError && error.sure) throw error;
          reject(error);
        }
      },
      onCancel: () => resolve(undefined),
    });
  });
}

/** Why a step was turned down: the state of the session says more than the refusal. */
function refusal(error: unknown): string {
  const work = error instanceof ApiError ? (error.body?.work as { line?: string } | undefined) : undefined;
  return work?.line || wordsOf(error);
}

export const projectRoute = (path: string, rest = "") => `/api/project${rest}?path=${encodeURIComponent(path)}`;

export function undoPaths(restored: Restored | null): string[] {
  return restored?.before ? [...new Set([...restored.files, ...restored.movedAside])] : [];
}

/** View-independent state and actions of one project page and the panel beside it. */
export class ProjectWork {
  private store: Store<ProjectState>;
  readonly get;
  readonly use;
  private set;

  private loads = 0;
  private pieceLoads = 0;
  private openings = 0;
  private hasFailed = false;
  /** Set here, and not yet known to the helper. */
  private pending: Partial<Pick<Picture, "checksByItself" | "landsBy">> = {};
  private awaitingSend = new Set<string>();
  private landingTitles = new Map<string, string>();

  constructor(readonly path: string) {
    this.store = new Store<ProjectState>({
      picture: null,
      knowsProjects: true,
      knowsStartGit: true,
      knowsCheckpoints: true,
      isLoading: false,
      isFolderMissing: false,
      isOffline: false,
      readAt: null,
      problem: null,
      isStartingGit: false,
      isSavingChecks: false,
      isSavingByItself: false,
      isSavingFolders: false,
      isSavingLandsBy: false,
      removingCopies: nobody,
      removingAllowed: nobody,
      stopping: nobody,
      needsForce: nobody,
      notices: {},
      landing: nobody,
      landingFailures: [],
      piece: null,
      detail: null,
      isLoadingPiece: false,
      pieceProblem: null,
      checkpoints: [],
      isSavingCheckpoint: false,
      checkpointProblem: null,
      opened: null,
      preview: null,
      phase: { step: "previewing" },
      restored: null,
      kept: null,
    });
    this.get = this.store.get;
    this.set = this.store.set;
    this.use = this.store.use;
  }

  // Reading

  private put(raw: Record<string, unknown>): Picture {
    const picture = { ...readPicture(raw), ...this.pending };
    this.set({ picture, problem: null, readAt: new Date() });
    return picture;
  }

  /** What a change answered with, which is newer than any reading under way. */
  private putChanged(raw: Record<string, unknown>): Picture {
    this.loads += 1;
    this.hasFailed = false;
    this.set({ isLoading: false });
    return this.put(raw);
  }

  private patch(change: Partial<Picture>): void {
    this.set(({ picture }) => ({ picture: picture && { ...picture, ...change } }));
  }

  load = (): Promise<void> => this.refresh(true);

  refresh = async (withCheckpoints = false): Promise<void> => {
    const load = ++this.loads;
    if (!this.get().picture) this.set({ isLoading: true });
    try {
      const raw = await api.getProject(this.path);
      if (load !== this.loads) return;
      this.hasFailed = false;
      const picture = this.put(raw);
      this.set({ knowsProjects: true, isFolderMissing: false, isOffline: false });
      if (!picture.hasGit) this.set({ checkpoints: [] });
      else if (withCheckpoints && this.get().knowsCheckpoints) await this.loadCheckpoints();
    } catch (error) {
      if (load !== this.loads) return;
      this.hasFailed = true;
      if (isMissingRoute(error)) this.set({ knowsProjects: false, isFolderMissing: false, isOffline: false, problem: null });
      else {
        const isFolderMissing = error instanceof ApiError && error.status === 404;
        this.set({ isFolderMissing, isOffline: !isFolderMissing && isOfflineError(error), problem: wordsOf(error) });
      }
    } finally {
      if (load === this.loads) this.set({ isLoading: false });
    }
  };

  /** Reads again while the helper still looks through the project. */
  poll = async (): Promise<void> => {
    const { picture, knowsProjects, isFolderMissing, isOffline } = this.get();
    if (picture?.isLooking && knowsProjects && !isFolderMissing && !isOffline && !this.hasFailed) await this.refresh();
  };

  // Merging

  mergeReady = (): Promise<void> => this.enqueue(readySessions(app.get().sessions, this.get().picture?.path ?? this.path));
  mergeSession = (session: SessionSummary): Promise<void> => this.enqueue(readySessions([session], session.copy_of ?? session.workspace_path));

  private async enqueue(targets: SessionSummary[]): Promise<void> {
    if (this.get().landing.size > 0 || targets.length === 0) return;
    // All are marked before the first request, so that an early update can't clear those not yet sent.
    for (const { id, title } of targets) {
      this.awaitingSend.add(id);
      this.landingTitles.set(id, title);
    }
    this.set({ landingFailures: [], landing: new Set(targets.map((one) => one.id)) });
    let hasEnded = false;
    for (const { id, title, work } of targets) {
      const body = { do: "land", why: work?.why };
      try {
        const answer = await explained("Merge", { method: "POST", path: `/api/sessions/${encodeURIComponent(id)}/do`, body }, (code) => api.sessionDo(id, body, code));
        this.awaitingSend.delete(id);
        if (!answer) {
          for (const { id: rest } of targets) if (rest === id || this.awaitingSend.delete(rest)) this.stopLanding(rest);
          break;
        }
        if (answer.landing) continue;
        this.stopLanding(id);
        if (answer.state === "needs_you") this.failLanding(id, title, answer.line);
      } catch (error) {
        this.awaitingSend.delete(id);
        this.stopLanding(id);
        this.failLanding(id, title, refusal(error));
      }
      hasEnded = true;
    }
    if (hasEnded) await this.refresh();
  }

  private stopLanding(id: string): void {
    this.landingTitles.delete(id);
    this.set(({ landing }) => ({ landing: without(landing, id) }));
  }

  private failLanding(session: string, title: string, line: string): void {
    this.set(({ landingFailures }) => ({ landingFailures: [...landingFailures.filter((one) => one.session !== session), { session, title, line }] }));
  }

  /** Follows the sessions that are being merged until each of them is through. */
  followSessions = (sessions: SessionSummary[], canRead: boolean): void => {
    let hasEnded = false;
    for (const id of this.get().landing) {
      if (this.awaitingSend.has(id)) continue;
      const session = sessions.find((one) => one.id === id);
      if (session?.work?.landing) continue;
      const title = this.landingTitles.get(id) ?? session?.title ?? id;
      this.stopLanding(id);
      if (session?.work?.state === "needs_you") this.failLanding(id, title, session.work.line);
      hasEnded = true;
    }
    if (hasEnded && canRead) void this.refresh();
  };

  // Changes

  startGit = async (): Promise<void> => {
    if (this.get().isStartingGit) return;
    this.set({ isStartingGit: true });
    try {
      if (this.putChanged(await api.initProject(this.path)).hasGit) await this.loadCheckpoints();
    } catch (error) {
      if (isMissingRoute(error)) this.set({ knowsStartGit: false, problem: null });
      else this.set({ problem: wordsOf(error) });
    } finally {
      this.set({ isStartingGit: false });
    }
  };

  removeCopy = async (session: string): Promise<void> => {
    if (this.get().removingCopies.has(session)) return;
    this.set(({ removingCopies }) => ({ removingCopies: adding(removingCopies, session) }));
    try {
      const check: SureCall = { method: "POST", path: `/api/sessions/${encodeURIComponent(session)}/clean-up` };
      if ((await explained("Remove copy", check, (code) => api.cleanUpSession(session, code))) !== undefined) await this.refresh();
    } catch (error) {
      this.set({ problem: wordsOf(error) });
    } finally {
      this.set(({ removingCopies }) => ({ removingCopies: without(removingCopies, session) }));
    }
  };

  stop = async (program: Program, force: boolean): Promise<void> => {
    if (this.get().stopping.has(program.id)) return;
    this.set(({ stopping }) => ({ stopping: adding(stopping, program.id) }));
    try {
      const answer = await stopProgram(program.pid, program.startedAt, force);
      if (!answer) return;
      this.set(({ notices, needsForce }) => ({
        notices: { ...notices, [program.id]: answer.line },
        needsForce: answer.hasEnded ? without(needsForce, program.id) : adding(needsForce, program.id),
        problem: null,
      }));
      if (answer.hasEnded) await this.refresh();
    } catch (error) {
      this.set({ problem: wordsOf(error) });
    } finally {
      this.set(({ stopping }) => ({ stopping: without(stopping, program.id) }));
    }
  };

  /** Changes the settings of the project. The answer is null if the person said no. */
  private async change(patch: Record<string, unknown>, action?: string): Promise<Picture | null> {
    const answer = action
      ? await explained(action, { method: "PATCH", path: projectRoute(this.path), body: patch }, (code) => api.updateProject(this.path, patch, code))
      : await api.updateProject(this.path, patch);
    return answer ? this.putChanged(answer) : null;
  }

  /** Shows a choice at once and takes it back if it could not be kept. */
  private async choose(choice: ProjectWork["pending"], patch: Record<string, unknown>, action?: string): Promise<void> {
    const before = this.get().picture;
    if (!before) return;
    Object.assign(this.pending, choice);
    this.patch(choice);
    const settle = () => {
      for (const key of Object.keys(choice)) delete this.pending[key as keyof typeof choice];
    };
    const back = () => this.patch(Object.fromEntries(Object.keys(choice).map((key) => [key, before[key as keyof Picture]])));
    try {
      const picture = await this.change(patch, action);
      settle();
      if (!picture) back();
    } catch (error) {
      settle();
      back();
      this.set({ problem: wordsOf(error) });
    }
  }

  setChecksByItself = async (isOn: boolean): Promise<void> => {
    if (this.get().isSavingByItself) return;
    this.set({ isSavingByItself: true });
    await this.choose({ checksByItself: isOn }, { checks_by_itself: isOn }, isOn ? "Allow commands" : undefined);
    this.set({ isSavingByItself: false });
  };

  setLandsBy = async (landsBy: Picture["landsBy"]): Promise<void> => {
    if (this.get().isSavingLandsBy) return;
    this.set({ isSavingLandsBy: true });
    await this.choose({ landsBy }, { lands_by: landsBy });
    this.set({ isSavingLandsBy: false });
  };

  /** Whether they were kept. */
  chooseChecks = async (checks: Array<string | { command: string }>): Promise<boolean> => {
    if (this.get().isSavingChecks) return false;
    this.set({ isSavingChecks: true });
    try {
      return (await this.change({ checks }, "Allow commands")) !== null;
    } catch (error) {
      this.set({ problem: wordsOf(error) });
      return false;
    } finally {
      this.set({ isSavingChecks: false });
    }
  };

  chooseFolders = async (names: string[]): Promise<boolean> => {
    if (this.get().isSavingFolders) return false;
    this.set({ isSavingFolders: true });
    try {
      const picture = await this.change({ copy_folders: names });
      return picture?.copyFolders?.join("\n") === names.join("\n");
    } catch (error) {
      this.set({ problem: wordsOf(error) });
      return false;
    } finally {
      this.set({ isSavingFolders: false });
    }
  };

  removeAllowed = async (command: string): Promise<void> => {
    if (this.get().removingAllowed.has(command)) return;
    this.set(({ removingAllowed }) => ({ removingAllowed: adding(removingAllowed, command) }));
    try {
      await this.change({ no_longer_allowed: [command] }, "Remove permission");
    } catch (error) {
      this.set({ problem: wordsOf(error) });
    } finally {
      this.set(({ removingAllowed }) => ({ removingAllowed: without(removingAllowed, command) }));
    }
  };

  // One piece of work

  loadPiece = async (id: string): Promise<void> => {
    const load = ++this.pieceLoads;
    this.set({ piece: id, detail: null, pieceProblem: null, isLoadingPiece: true });
    try {
      const raw = await api.getProjectPiece(this.path, id);
      if (load === this.pieceLoads) this.set({ detail: readDetail(raw), isLoadingPiece: false });
    } catch (error) {
      if (load === this.pieceLoads) this.set({ pieceProblem: wordsOf(error), isLoadingPiece: false });
    }
  };

  closePiece = (): void => {
    this.pieceLoads += 1;
    this.set({ piece: null, detail: null, pieceProblem: null, isLoadingPiece: false });
  };

  // Checkpoints

  /** True for a helper without them, which then leaves the page. */
  private forgetCheckpoints(error: unknown): boolean {
    if (!isMissingRoute(error)) return false;
    this.set({ knowsCheckpoints: false, checkpoints: [], checkpointProblem: null });
    return true;
  }

  private addCheckpoint(one: Checkpoint): void {
    this.set(({ checkpoints }) => ({ checkpoints: [one, ...checkpoints.filter((other) => other.id !== one.id)] }));
  }

  private async loadCheckpoints(): Promise<void> {
    try {
      this.set({ checkpoints: readCheckpoints(await api.listProjectCheckpoints(this.path)), checkpointProblem: null });
    } catch (error) {
      if (!this.forgetCheckpoints(error)) this.set({ checkpointProblem: wordsOf(error) });
    }
  }

  saveCheckpoint = async (label: string, ignored?: string[]): Promise<boolean> => {
    if (this.get().isSavingCheckpoint) return false;
    this.set({ isSavingCheckpoint: true });
    try {
      const name = label.trim();
      const raw = await api.saveProjectCheckpoint(this.path, { ...(name && { label: name }), ...(ignored && { ignored }) });
      if (ignored) this.patch({ checkpointIgnored: ignored });
      this.addCheckpoint(readCheckpoint(raw));
      this.set({ checkpointProblem: null });
      return true;
    } catch (error) {
      if (!this.forgetCheckpoints(error)) this.set({ checkpointProblem: wordsOf(error) });
      return false;
    } finally {
      this.set({ isSavingCheckpoint: false });
    }
  };

  /** Asks what a restore would change. `kept` is chosen again where it still is among it. */
  openCheckpoint = async (checkpoint: Checkpoint, kept: ReadonlySet<string> | null = null): Promise<void> => {
    if (!this.get().knowsCheckpoints || this.get().phase.step === "restoring") return;
    const opening = ++this.openings;
    this.set({ opened: checkpoint, preview: null, phase: { step: "previewing" }, restored: null, checkpointProblem: null, kept });
    try {
      const preview = readPreview(await api.previewProjectCheckpoint(checkpoint.id, this.path));
      if (opening !== this.openings) return;
      const paths = preview.changes.map((one) => one.path);
      this.set({ preview, phase: { step: "ready", chosen: new Set(kept ? paths.filter((one) => kept.has(one)) : paths) }, kept: null });
    } catch (error) {
      if (opening !== this.openings) return;
      if (this.forgetCheckpoints(error)) this.closeCheckpoint();
      else this.set({ phase: { step: "failed", problem: wordsOf(error), again: kept ? "restore" : "preview" } });
    }
  };

  chooseFiles = (files: Iterable<string>): void => {
    if (this.get().phase.step === "ready") this.set({ phase: { step: "ready", chosen: new Set(files) } });
  };

  restore = async (): Promise<void> => {
    const { opened, preview, phase } = this.get();
    if (!opened || !preview || phase.step !== "ready" || phase.chosen.size === 0) return;
    const all = preview.changes.map((one) => one.path);
    const files = all.filter((one) => phase.chosen.has(one));
    await this.putBack(opened, files.length === all.length ? {} : { files }, phase);
  };

  undoRestore = async (): Promise<void> => {
    const { restored, phase } = this.get();
    const files = undoPaths(restored);
    if (!restored?.before || files.length === 0) return;
    await this.putBack(restored.before, { files, is_undo: true }, phase);
  };

  retryRestore = (): Promise<void> => {
    const { opened, phase, kept } = this.get();
    if (!opened || phase.step !== "failed") return Promise.resolve();
    return phase.again === "undo" ? this.undoRestore() : this.openCheckpoint(opened, phase.again === "restore" ? kept : null);
  };

  /** Restores files. If the person says no, the panel stays at `before`. */
  private async putBack(checkpoint: Checkpoint, payload: { files?: string[]; is_undo?: boolean }, before: RestorePhase): Promise<void> {
    const opening = this.openings;
    const isHere = () => opening === this.openings;
    this.set({ phase: { step: "restoring" }, checkpointProblem: null });
    try {
      const path = projectRoute(this.path, `/checkpoints/${encodeURIComponent(checkpoint.id)}/restore`);
      const raw = await explained("Restore files", { method: "POST", path, body: payload }, (code) => api.restoreProjectCheckpoint(checkpoint.id, this.path, payload, code));
      if (!raw) {
        if (isHere()) this.set({ phase: before });
        return;
      }
      const result = readRestored(raw);
      if (result.before) this.addCheckpoint(result.before);
      if (isHere()) this.set(payload.is_undo ? { restored: null, phase: { step: "undone" } } : { restored: result, phase: { step: "restored", result } });
      await this.refresh();
    } catch (error) {
      const isForgotten = this.forgetCheckpoints(error);
      if (!isHere()) return;
      if (isForgotten) this.closeCheckpoint();
      else {
        this.set({
          phase: { step: "failed", problem: wordsOf(error), again: payload.is_undo ? "undo" : "restore" },
          kept: before.step === "ready" ? before.chosen : null,
        });
      }
    }
  }

  closeCheckpoint = (): void => {
    this.openings += 1;
    this.set({ opened: null, preview: null, phase: { step: "previewing" }, restored: null, kept: null, checkpointProblem: null });
  };
}

/** Ends a program. Undefined means that the person said no. */
export async function stopProgram(pid: number, startedAt: string, force: boolean): Promise<{ hasEnded: boolean; line: string } | undefined> {
  const body = { pid, started_at: startedAt, force };
  const answer = await explained("Stop program", { method: "POST", path: "/api/running/stop", body }, (code) => api.stopRunningProgram(body, code));
  return answer && { hasEnded: answer.has_ended === true, line: typeof answer.line === "string" ? answer.line : "" };
}

const projects = new Map<string, ProjectWork>();

/** The page and the panel beside it share one of these, and it stays when another page is shown. */
export function projectWork(path: string): ProjectWork {
  const key = samePath(path);
  const known = projects.get(key) ?? new ProjectWork(path);
  projects.set(key, known);
  return known;
}

/** The one filled button of the page, as `ProjectWork.mainButton`. */
export type MainButton = { does: "start-git" } | { does: "show-lost"; piece: string } | { does: "merge"; count: number; branch: string };

export function mainButton(state: ProjectState, path: string, sessions: SessionSummary[]): MainButton | null {
  const { picture } = state;
  if (!picture) return null;
  if (!picture.hasGit) return state.knowsStartGit ? { does: "start-git" } : null;
  const lost = picture.pieces.find((one) => one.stage === "lost");
  if (lost) return { does: "show-lost", piece: lost.id };
  if (picture.hasQueue) return null;
  const count = readySessions(sessions, picture.path || path).length;
  return count > 0 ? { does: "merge", count, branch: picture.target ?? "main" } : null;
}
