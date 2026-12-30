import type { ReactNode } from "react";
import { ApiError, api } from "../../api/client";
import { app, loadSession, putSession, refresh as refreshApp, wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import { showSession } from "../../state/window";
import type { SureCall } from "../SureModal";
import { readIssues, readMerging, readRefusal, readRequests, type Eligible, type Issue, type MergePicture, type PullRequest, type SavedView } from "./model";
import { explained, isMissingRoute } from "./work";

export type RequestView = "mine" | "review" | "open";

export interface MergeState {
  picture: MergePicture | null;
  isLoading: boolean;
  problem: string | null;
  /** Why single sessions were turned down, and what those were called. */
  reasons: Record<string, string>;
  submitted: Record<string, string>;
  isSubmitting: boolean;
  isCancelingBatch: boolean;
  canceling: ReadonlySet<string>;
  isSavingRules: boolean;
  isPublishing: boolean;
  published: { url: string | null; host: string | null } | null;

  knowsRequests: boolean;
  view: RequestView;
  requests: PullRequest[];
  requestsPage: number;
  hasMoreRequests: boolean;
  isLoadingRequests: boolean;
  isOpening: boolean;
  requestsProblem: string | null;
  failedView: RequestView | null;
  failedRequest: PullRequest | null;

  knowsIssues: boolean;
  issues: Issue[];
  issuesPage: number;
  hasMoreIssues: boolean;
  isLoadingIssues: boolean;
  issuesProblem: string | null;
  /** What the issues on the page were searched for, and what could not be searched for. */
  loadedQuery: string;
  failedQuery: string | null;
}

export type Rules = Partial<{
  auto_trash_hours: number | null;
  strip_agent_names: boolean;
  fetch_before_merge: boolean;
  host_account: string;
  save_view: SavedView;
  forget_view: SavedView;
  revoke_hooks: "all";
}>;

const CHANGED_MEANWHILE = "Session state changed, so nothing was done. Review the updated state.";
const NOT_OPENED = "Couldn’t open the pull request session. Try again.";

const hasNoRoute = (error: unknown) => isMissingRoute(error) || (error instanceof ApiError && error.status === 405);

/** Adds the next page without what the pages before it already had. */
function joined<Item extends { number: number | string }>(before: Item[], next: Item[]): Item[] {
  const known = new Set(before.map((one) => one.number));
  return [...before, ...next.filter((one) => !known.has(one.number) && known.add(one.number))];
}

/** The words of the question, and the switch in it. */
export interface MergeQuestion {
  title: string;
  confirmLabel: string;
  editor: (change: () => void) => ReactNode;
}

/** The merge queue, pull requests, issues and rules of one project, from `ProjectMergeModel`. */
export class MergeWork {
  private store = new Store<MergeState>({
    picture: null,
    isLoading: false,
    problem: null,
    reasons: {},
    submitted: {},
    isSubmitting: false,
    isCancelingBatch: false,
    canceling: new Set(),
    isSavingRules: false,
    isPublishing: false,
    published: null,
    knowsRequests: true,
    view: "open",
    requests: [],
    requestsPage: 1,
    hasMoreRequests: false,
    isLoadingRequests: false,
    isOpening: false,
    requestsProblem: null,
    failedView: null,
    failedRequest: null,
    knowsIssues: true,
    issues: [],
    issuesPage: 1,
    hasMoreIssues: false,
    isLoadingIssues: false,
    issuesProblem: null,
    loadedQuery: "",
    failedQuery: null,
  });
  readonly get = this.store.get;
  readonly use = this.store.use;
  private set = this.store.set;

  private readings = 0;
  private requestReadings = 0;
  private issueReadings = 0;

  constructor(readonly path: string) {}

  load = async (): Promise<void> => {
    await this.refresh();
    if (this.get().picture) await Promise.all([this.loadRequests(), this.loadIssues(this.get().loadedQuery)]);
  };

  refresh = async (keepsReasons = false): Promise<void> => {
    const reading = ++this.readings;
    if (!this.get().picture) this.set({ isLoading: true });
    try {
      const picture = readMerging(await api.getProject(this.path));
      if (reading !== this.readings) return;
      this.set({ picture, problem: null, ...(keepsReasons ? {} : { reasons: {}, submitted: {} }) });
    } catch (error) {
      if (reading !== this.readings) return;
      if (hasNoRoute(error)) this.set({ picture: null, problem: null });
      else this.set({ problem: wordsOf(error) });
    } finally {
      if (reading === this.readings) this.set({ isLoading: false });
    }
  };

  dismissProblem = (): void => this.set({ problem: null, reasons: {}, submitted: {} });

  // Merging

  mergeAll = async (target: string, sessions: Eligible[], more: (autoResolve: boolean, onChange: (isOn: boolean) => void) => MergeQuestion): Promise<void> => {
    if (this.get().isSubmitting) return;
    const submitted = Object.fromEntries(sessions.map((one) => [one.session, one.title]));
    this.set({ isSubmitting: true, reasons: {}, submitted, problem: null });
    const body = {
      path: this.path,
      target,
      sessions: sessions.map(({ session, tip, tree }) => ({ id: session, tip, tree })),
      auto_resolve: this.get().picture?.queue?.autoResolve ?? false,
    };
    const check = (): SureCall => ({ method: "POST", path: "/api/project/merge-all", body: { ...body } });
    try {
      const { editor, ...words } = more(body.auto_resolve, (isOn) => (body.auto_resolve = isOn));
      const asked = { ...words, editor: (change: (check: SureCall) => void) => editor(() => change(check())) };
      if (!(await explained("Merge all", check(), (code) => api.mergeAllProject(body, code), false, asked))) return;
      await this.refresh();
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 409) {
        this.set({ problem: wordsOf(error) });
        return;
      }
      const { detail, eligible, reasons } = readRefusal(error.body);
      if (eligible.length === 0) await this.refresh(true);
      else this.set(({ picture }) => ({ picture: picture && { ...picture, queue: picture.queue && { ...picture.queue, eligible } } }));
      this.set({ reasons, problem: detail || CHANGED_MEANWHILE });
    } finally {
      this.set({ isSubmitting: false });
    }
  };

  cancelBatch = async (): Promise<void> => {
    const batch = this.get().picture?.queue?.batch;
    if (!batch || this.get().isCancelingBatch) return;
    this.set({ isCancelingBatch: true });
    try {
      await api.cancelProjectMergeBatch(this.path, batch);
      await this.refresh();
    } catch (error) {
      this.set({ problem: wordsOf(error) });
    } finally {
      this.set({ isCancelingBatch: false });
    }
  };

  cancelItem = async (session: string): Promise<void> => {
    if (this.get().canceling.has(session)) return;
    this.set(({ canceling }) => ({ canceling: new Set(canceling).add(session) }));
    try {
      await api.cancelLandSession(session);
      await this.refresh();
    } catch (error) {
      this.set({ problem: wordsOf(error) });
    } finally {
      this.set(({ canceling }) => ({ canceling: new Set([...canceling].filter((one) => one !== session)) }));
    }
  };

  // Rules

  updateRules = async (rules: Rules): Promise<void> => {
    if (this.get().isSavingRules) return;
    this.set({ isSavingRules: true });
    try {
      const picture = readMerging(await api.updateProject(this.path, rules));
      this.readings += 1;
      this.set({ picture, problem: null, isLoading: false });
    } catch (error) {
      this.set({ problem: wordsOf(error) });
    } finally {
      this.set({ isSavingRules: false });
    }
  };

  /** Whether it is there now. */
  publish = async (name: string, visibility: "private" | "public", account: string | null): Promise<boolean> => {
    if (this.get().isPublishing) return false;
    this.set({ isPublishing: true, problem: null });
    const body = { path: this.path, name: name.trim(), visibility, host_account: account };
    try {
      const answer = await explained("Publish project", { method: "POST", path: "/api/project/publish", body }, (code) => api.publishProject(body, code));
      if (!answer) return false;
      this.set({ published: { url: safeUrl(answer.url), host: typeof answer.host === "string" ? answer.host : null } });
      await this.refresh();
      return true;
    } catch (error) {
      this.set({ problem: wordsOf(error) });
      return false;
    } finally {
      this.set({ isPublishing: false });
    }
  };

  // Pull requests

  loadRequests = async (view = this.get().view, page = 1): Promise<void> => {
    if (!this.get().knowsRequests) return;
    const reading = ++this.requestReadings;
    this.set({ isLoadingRequests: true });
    try {
      const answer = readRequests(await api.listProjectRequests(this.path, { view, page }));
      if (reading !== this.requestReadings) return;
      this.set((now) => ({
        view,
        requests: page > 1 && view === now.view ? joined(now.requests, answer.items) : answer.items,
        requestsPage: answer.page,
        hasMoreRequests: answer.hasMore,
        requestsProblem: null,
        failedView: null,
        failedRequest: null,
      }));
    } catch (error) {
      if (reading !== this.requestReadings) return;
      if (hasNoRoute(error)) this.set({ knowsRequests: false, requests: [], hasMoreRequests: false, requestsProblem: null });
      else this.set({ failedView: view, failedRequest: null, requestsProblem: wordsOf(error) });
    } finally {
      if (reading === this.requestReadings) this.set({ isLoadingRequests: false });
    }
  };

  dismissRequestsProblem = (): void => this.set({ requestsProblem: null, failedView: null, failedRequest: null });

  /** Makes a session with its own copy for a pull request, and goes there. */
  openRequest = async (request: PullRequest): Promise<void> => {
    if (this.get().isOpening) return;
    this.set({ isOpening: true });
    try {
      const { session } = await api.openProjectRequest(this.path, request.number, true);
      this.set({ requestsProblem: null, failedRequest: null });
      if (!session?.id) throw new ApiError(NOT_OPENED);
      putSession(session);
      await Promise.all([refreshApp(), loadSession(session.id)]);
      if (!app.get().sessions.some((one) => one.id === session.id)) putSession(session);
      showSession(session.id, { side: "request" });
    } catch (error) {
      this.set({ failedView: null, failedRequest: request, requestsProblem: wordsOf(error) });
    } finally {
      this.set({ isOpening: false });
    }
  };

  // Issues

  loadIssues = async (query: string, page = 1): Promise<void> => {
    if (!this.get().knowsIssues) return;
    const q = query.trim();
    const reading = ++this.issueReadings;
    this.set({ isLoadingIssues: true });
    try {
      const answer = readIssues(await api.listProjectIssues(this.path, { q, state: "open", page }));
      if (reading !== this.issueReadings) return;
      this.set((now) => ({
        issues: page > 1 && q === now.loadedQuery ? joined(now.issues, answer.items) : answer.items,
        issuesPage: answer.page,
        hasMoreIssues: answer.hasMore,
        issuesProblem: null,
        loadedQuery: q,
        failedQuery: null,
      }));
    } catch (error) {
      if (reading !== this.issueReadings) return;
      if (hasNoRoute(error)) this.set({ knowsIssues: false, issues: [], hasMoreIssues: false, issuesProblem: null });
      else this.set({ failedQuery: q, issuesProblem: wordsOf(error) });
    } finally {
      if (reading === this.issueReadings) this.set({ isLoadingIssues: false });
    }
  };

  dismissIssuesProblem = (): void => this.set({ issuesProblem: null, failedQuery: null });
}

/** Only an https address is opened from here. */
export function safeUrl(raw: unknown): string | null {
  return typeof raw === "string" && /^https:\/\/[^/]/i.test(raw) ? raw : null;
}
