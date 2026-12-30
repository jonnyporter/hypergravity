import { ApiError, api } from "../../api/client";
import { wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import type { SureCall } from "../SureModal";
import { readActions, readRun, safePreview, type Action, type Actions } from "./model";
import { explained, isMissingRoute, stopProgram } from "./work";

export interface Draft {
  name: string;
  command: string;
  previewUrl: string;
  runsOnCopy: boolean;
  isAsync: boolean;
  stopsOnMerge: boolean;
  runsOnMerge: boolean;
}

export const EMPTY_DRAFT: Draft = { name: "", command: "", previewUrl: "", runsOnCopy: false, isAsync: false, stopsOnMerge: false, runsOnMerge: false };

export interface ActionsState {
  isKnown: boolean;
  hasLoaded: boolean;
  answer: Actions | null;
  problem: string | null;
  starting: ReadonlySet<string>;
  stopping: ReadonlySet<string>;
  /** By the running program, so that one that was started again begins anew. */
  needsForce: ReadonlySet<string>;
  /** By the running program, or by the action once that has ended. */
  notices: Record<string, string>;
  isSaving: boolean;
  draftProblem: string | null;
}

/** The commands of a project that can be run from its page, from `ProjectExtrasWork`. */
export class ActionsWork {
  private store = new Store<ActionsState>({
    isKnown: true,
    hasLoaded: false,
    answer: null,
    problem: null,
    starting: new Set(),
    stopping: new Set(),
    needsForce: new Set(),
    notices: {},
    isSaving: false,
    draftProblem: null,
  });
  readonly get = this.store.get;
  readonly use = this.store.use;
  private set = this.store.set;
  private readings = 0;

  constructor(
    readonly path: string,
    /** A program was started or has ended. */
    private onPrograms: () => void
  ) {}

  load = async (keepsProblem = false): Promise<void> => {
    const reading = ++this.readings;
    try {
      const answer = readActions((await api.listProjectActions(this.path)) as unknown as Record<string, unknown>);
      if (reading !== this.readings) return;
      const live = new Set(answer.actions.map((one) => one.running?.id ?? one.id));
      this.set((now) => ({
        answer,
        hasLoaded: true,
        problem: keepsProblem ? now.problem : null,
        needsForce: new Set([...now.needsForce].filter((id) => live.has(id))),
        notices: Object.fromEntries(Object.entries(now.notices).filter(([id]) => live.has(id))),
      }));
    } catch (error) {
      if (reading !== this.readings) return;
      this.fail(error);
      this.set({ hasLoaded: true });
    }
  };

  private fail(error: unknown): void {
    if (isMissingRoute(error)) this.set({ isKnown: false, answer: null, problem: null });
    else this.set({ problem: wordsOf(error) });
  }

  private mark(part: "starting" | "stopping" | "needsForce", id: string, isOn: boolean): void {
    this.set((now) => ({ [part]: new Set(isOn ? [...now[part], id] : [...now[part]].filter((one) => one !== id)) }));
  }

  private say(id: string, line: string): void {
    if (line) this.set(({ notices }) => ({ notices: { ...notices, [id]: line } }));
  }

  /** `hash` is of the command that the person has read and allowed. */
  run = async (action: Action, hash?: string): Promise<void> => {
    if (this.get().starting.has(action.id)) return;
    this.mark("starting", action.id, true);
    this.set({ problem: null });
    try {
      const body = { path: this.path, ...(hash ? { trust_hash: hash } : {}) };
      const check: SureCall = { method: "POST", path: `/api/project/actions/${encodeURIComponent(action.id)}/run`, body };
      const send = (code?: string) => api.runProjectAction(action.id, body, code);
      const raw = hash ? await explained("Allow commands", check, send) : await send();
      if (!raw) return;
      const { running, line } = readRun(raw);
      if (running) this.mark("needsForce", running, false);
      this.say(running ?? action.id, line);
      await this.load();
      if (running) this.onPrograms();
    } catch (error) {
      this.fail(error);
      if (error instanceof ApiError && error.status === 403) await this.load(true);
    } finally {
      this.mark("starting", action.id, false);
    }
  };

  refuseRun = (): void => this.set({ problem: "Needs approval" });

  stop = async (action: Action, force: boolean): Promise<void> => {
    const { running } = action;
    if (!running || this.get().stopping.has(action.id)) return;
    this.mark("stopping", action.id, true);
    this.set({ problem: null });
    try {
      const answer = await stopProgram(running.pid, running.startedAt, force);
      if (!answer) return;
      this.say(answer.hasEnded ? action.id : running.id, answer.line);
      this.mark("needsForce", running.id, !answer.hasEnded);
      if (answer.hasEnded) {
        await this.load();
        this.onPrograms();
      }
    } catch (error) {
      this.set({ problem: wordsOf(error) });
    } finally {
      this.mark("stopping", action.id, false);
    }
  };

  sayDraftProblem = (draftProblem: string | null): void => this.set({ draftProblem });

  /** Whether it was added. */
  add = async (draft: Draft): Promise<boolean> => {
    if (this.get().isSaving) return false;
    const [name, command, address] = [draft.name.trim(), draft.command.trim(), draft.previewUrl.trim()];
    const previewUrl = safePreview(address);
    const problem = !name
      ? "Enter a name for this action."
      : !command
        ? "Enter a command to run."
        : address && !previewUrl
          ? "Preview URL must start with http:// or https://."
          : null;
    this.set({ draftProblem: problem });
    if (problem) return false;
    this.set({ isSaving: true });
    const body = {
      path: this.path,
      name,
      command,
      ...(previewUrl ? { preview_url: previewUrl } : {}),
      run_on_create: draft.runsOnCopy,
      async: draft.isAsync,
      stop_on_settle: draft.stopsOnMerge,
      run_on_settle: draft.runsOnMerge,
    };
    try {
      const send = (code?: string) => api.addProjectAction(body, code);
      const runsByItself = draft.runsOnCopy || draft.runsOnMerge;
      const answer = runsByItself ? await explained("Allow commands", { method: "POST", path: "/api/project/actions", body }, send) : await send();
      if (!answer) return false;
      await this.load();
      return true;
    } catch (error) {
      if (isMissingRoute(error)) this.fail(error);
      else {
        const isBroken = error instanceof ApiError && error.status === 409 && !error.detail.trim();
        this.set({ draftProblem: isBroken ? "Couldn’t read t3.json. Fix it before adding an action." : wordsOf(error) });
      }
      return false;
    } finally {
      this.set({ isSaving: false });
    }
  };
}
