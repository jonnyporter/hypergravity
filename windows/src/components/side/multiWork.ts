import { api, ApiError } from "../../api/client";
import { loadSession, wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import type { Work } from "../../types/hypergravity";
import type { MarkKind } from "../Icons";
import { changesOf } from "./changesWork";
import type { ChangedFile } from "./diff";
import { byWeakest, hasRemote, isWritable, namesOf, participating, reposOf, undoOf, type Repo } from "./multi";
import { Checks, Fact, Multi } from "./words";

/** A repository with its changes, as the changes of a session bring it. */
export interface RepoChanges extends Repo {
  branch?: string | null;
  target?: string | null;
  is_git_repo?: boolean;
  files: ChangedFile[];
  default_message?: string | null;
  tip?: string | null;
  tree?: string | null;
  target_tip?: string | null;
}

/** So many that nothing happened in are listed before one asks for them. */
const QUIET = 5;

export const isPlain = (repo: RepoChanges): boolean => repo.kind === "plain" || !repo.is_git_repo;
export const needsMessage = (repo: RepoChanges): boolean => !repo.read_only && !isPlain(repo) && repo.files.length > 0;
const isBehind = (repo: Repo) => repo.checks?.state === "failed" || (repo.checks?.guard_blocked ?? 0) > 0 || repo.clash?.state === "lines";

/** What nobody has to look at, behind one line if there is much of it. */
export function foldChanges(repos: RepoChanges[], showsAll: boolean) {
  const isQuiet = (repo: RepoChanges) =>
    !repo.files.length && !isBehind(repo) && repo.checks?.state !== "stopped" && !["lost", "unclear", "looking"].includes(repo.main?.state ?? "") && !(repo.main?.ahead ?? 0);
  return foldQuiet(repos, isQuiet, showsAll);
}

export function foldQuiet<T>(all: T[], isQuiet: (one: T) => boolean, showsAll: boolean) {
  const quiet = all.filter(isQuiet);
  const isLong = quiet.length > QUIET;
  return { open: all.filter((one) => !isQuiet(one)), quiet: isLong && !showsAll ? [] : quiet, hidden: isLong && !showsAll ? quiet.length : 0, isLong };
}

export function foldRepos(repos: Repo[], showsAll: boolean) {
  const sorted = byWeakest(repos);
  const isQuiet = (repo: Repo) => !hasChanged(repo) && repo.push_state !== "refused" && !isBehind(repo) && !["lost", "unclear", "looking"].includes(repo.main?.state ?? "");
  const { open, hidden } = foldQuiet(sorted, isQuiet, showsAll);
  return { shown: hidden ? open : sorted, hidden };
}

const hasOpen = (repo: Repo) => (repo.changes?.open_files ?? 0) > 0;
const isAhead = (repo: Repo) => (repo.main?.ahead ?? 0) > 0;
const hasChanged = (repo: Repo) => (repo.changes?.commits ?? 0) > 0 || (repo.changes?.files ?? 0) > 0;
const hasWork = (repo: Repo) => isAhead(repo) || hasOpen(repo) || hasChanged(repo);

export function needsMerge(repo: RepoChanges, known?: Repo): boolean {
  if (!isWritable(repo) || isPlain(repo)) return false;
  const main = known?.main ?? repo.main;
  return repo.files.length > 0 || (main?.ahead ?? 0) > 0 || (main?.state !== "in_main" && known !== undefined && hasOpen(known));
}

/** The ones inside others come first. */
function inOrder<T extends Repo>(repos: T[]): T[] {
  const ids = new Set(repos.map((one) => one.id));
  const done = new Set<string>();
  const order: T[] = [];
  const visit = (repo: T) => {
    if (done.has(repo.id)) return;
    done.add(repo.id);
    repos.filter((one) => one.parent_repo_id === repo.id).forEach(visit);
    order.push(repo);
  };
  repos.filter((one) => !one.parent_repo_id || !ids.has(one.parent_repo_id)).forEach(visit);
  repos.forEach(visit);
  return order;
}

export const pushable = (repos: Repo[]): Repo[] =>
  inOrder(repos.filter((one) => isWritable(one) && hasRemote(one) && (one.push_state === "pushed" ? hasOpen(one) || isAhead(one) : hasWork(one))));

const requestable = (repos: Repo[]): Repo[] =>
  inOrder(repos.filter((one) => isWritable(one) && hasRemote(one) && !one.request && (one.main?.state === "in_main" ? isAhead(one) || hasOpen(one) : hasWork(one))));

interface MainRow {
  mark: MarkKind;
  title: string;
  state: string;
  notes: string[];
  isPlain: boolean;
  request?: { number: number; url: string };
}

/** What stands in the way of one repository, in a few words. */
export function troubleOf(repo: Repo): string[] {
  const blocked = repo.checks?.guard_blocked ?? 0;
  return [blocked > 0 ? Checks.blocked(blocked) : repo.checks?.state === "failed" && Fact.checksFailed, repo.clash?.state === "lines" && Fact.someClash].filter((one): one is string => Boolean(one));
}

export function rowOf(repo: Repo, title: string): MainRow {
  const nothing = { mark: "done" as const, title, notes: [] };
  if (repo.read_only) return { ...nothing, state: Multi.readOnlyNote, isPlain: false };
  if (repo.kind === "plain") return { ...nothing, state: Multi.plainRow(title, repo.changes?.files ?? 0), isPlain: true };
  const { state, branch = "main", missing = 0 } = repo.main ?? {};
  const [mark, words]: [MarkKind, string] =
    state === "in_main" ? ["arrived", Multi.stateInMain(branch!)]
    : state === "lost" ? ["failed", Multi.stateMissing(missing ?? 0, branch!)]
    : state === "unclear" ? ["unfinished", Multi.stateUnclear(branch!)]
    : state === "looking" ? ["working", Multi.stateVerifying(branch!)]
    : [hasChanged(repo) ? "ready" : "done", Multi.stateNotMerged(branch!)];
  const push = repo.push_state === "pushed" ? Multi.pushed : repo.push_state === "refused" && Multi.pushRefused(repo.push_error);
  const { number, url } = repo.request ?? {};
  return {
    mark, title, state: words, isPlain: false,
    notes: [!hasRemote(repo) && Multi.noRemote, push, ...troubleOf(repo)].filter((one): one is string => Boolean(one)),
    request: number && url?.startsWith("https://") ? { number, url } : undefined,
  };
}

/** What worked before one of them failed. */
function stopped(done: string, nothing: string, names: string[], at: string, detail: string, unsaid: string): string {
  const reason = detail.trim();
  return `${names.length ? `${done} ${names.join(", ")}` : nothing}. Stopped at ${at}: ${!reason ? unsaid : /[.…]$/.test(reason) ? reason : `${reason}.`}`;
}

interface Draft {
  title: string;
  body: string;
  isDraft: boolean;
}

const EMPTY: Draft = { title: "", body: "", isDraft: false };

interface State {
  messages: Record<string, string>;
  drafts: Record<string, Draft>;
  /** Opened here, before the work of the session says so. */
  opened: Record<string, NonNullable<Repo["request"]>>;
  isBusy: boolean;
  problem: string | null;
  /** What came out of the last merge, push and so on. */
  news: { text: string; isProblem: boolean } | null;
}

const all = new Map<string, MultiWork>();

export function multiOf(sessionId: string): MultiWork {
  let work = all.get(sessionId);
  if (!work) all.set(sessionId, (work = new MultiWork(sessionId)));
  return work;
}

const isBlank = (text?: string) => !text?.trim();

/** What a session does with several repositories at once. */
export class MultiWork extends Store<State> {
  constructor(readonly id: string) {
    super({ messages: {}, drafts: {}, opened: {}, isBusy: false, problem: null, news: null });
  }

  get path(): string {
    return `/api/sessions/${encodeURIComponent(this.id)}`;
  }

  /** What the work says, or the changes as long as it says nothing. */
  reposFrom(work: Work | null, changes: RepoChanges[]): Repo[] {
    const known = reposOf(work);
    const repos = known.length ? known : changes.map((one) => ({ ...one, changes: { files: one.files.length, open_files: one.files.length } }) as unknown as Repo);
    return repos.map((one) => (one.request ? one : { ...one, request: this.get().opened[one.id] }));
  }

  requestable = (repos: Repo[]): Repo[] => requestable(repos);

  /** Never over what somebody typed. */
  suggest(repos: RepoChanges[], title: string): void {
    const words = title.replace(/^[.… ]+|[.… ]+$/g, "");
    const missing = repos.filter((one) => needsMessage(one) && isBlank(this.get().messages[one.id]));
    if (missing.length) this.set(({ messages }) => ({ messages: { ...messages, ...Object.fromEntries(missing.map((one) => [one.id, one.default_message?.trim() || words])) } }));
  }

  suggestRequests(repos: Repo[], title: string): void {
    const words = title.replace(/^[.… ]+|[.… ]+$/g, "");
    const names = namesOf(repos);
    const missing = repos.filter((one) => isBlank(this.get().drafts[one.id]?.title));
    if (missing.length) this.set(({ drafts }) => ({ drafts: { ...drafts, ...Object.fromEntries(missing.map((one) => [one.id, { ...EMPTY, ...drafts[one.id], title: words || names.get(one.id)! }])) } }));
  }

  write = (id: string, message: string): void => this.set(({ messages }) => ({ messages: { ...messages, [id]: message } }));
  draft = (id: string, patch: Partial<Draft>): void => this.set(({ drafts }) => ({ drafts: { ...drafts, [id]: { ...EMPTY, ...drafts[id], ...patch } } }));

  withoutMessage = (repos: RepoChanges[]): RepoChanges[] => repos.filter((one) => needsMessage(one) && isBlank(this.get().messages[one.id]));

  private async step<T>(run: () => Promise<T>): Promise<T | null> {
    if (this.get().isBusy) return null;
    this.set({ isBusy: true, problem: null, news: null });
    try {
      const answer = await run();
      await Promise.all([changesOf(this.id).load(), loadSession(this.id)]);
      return answer;
    } catch (error) {
      if (error instanceof ApiError && error.sure) throw error;
      this.set({ problem: wordsOf(error) || null });
      void loadSession(this.id);
      return null;
    } finally {
      this.set({ isBusy: false });
    }
  }

  private report(failed: Record<string, string>, done: string[], repos: Repo[], words: [done: string, nothing: string, unsaid: string]): void {
    const names = namesOf(repos);
    const name = (id: string) => names.get(id) ?? id;
    const inOrder = (ids: string[]) => [...repos.map((one) => one.id).filter((id) => ids.includes(id)), ...ids.filter((id) => !names.has(id)).sort()];
    const [first] = inOrder(Object.keys(failed));
    if (first === undefined) return;
    const worked = inOrder(done.filter((id) => !(id in failed))).map((id) => {
      const number = this.get().opened[id]?.number;
      return words[0] === "Opened for" && number ? `${name(id)} #${number}` : name(id);
    });
    this.set({ news: { text: stopped(words[0], words[1], worked, name(first), failed[first], words[2]), isProblem: true } });
  }

  commit = async (chosen: RepoChanges[], repos: RepoChanges[]): Promise<void> => {
    const { messages } = this.get();
    const items = inOrder(chosen).filter((one) => needsMessage(one) && !isBlank(messages[one.id])).map((one) => ({ repo_id: one.id, message: messages[one.id].trim() }));
    if (!items.length) return;
    const answer = (await this.step(() => api.gitCommit(this.id, { repo_commits: items }))) as { commits?: Record<string, string>; failed?: Record<string, string> } | null;
    if (!answer) return;
    const [commits, failed] = [Object.keys(answer.commits ?? {}), answer.failed ?? {}];
    this.set(({ messages: now }) => ({ messages: Object.fromEntries(Object.entries(now).filter(([id]) => !commits.includes(id) || id in failed)) }));
    this.report(failed, commits, repos, ["Committed", "Nothing committed", "commit failed."]);
  };

  pushRequest = (repos: Repo[]) => ({
    repos: pushable(repos).map((one) => ({ repo_id: one.id, expected_tip: ((one.landing_state === "merged" ? one.target_tip : one.tip) as string | undefined) ?? "" })),
  });

  push = async (repos: Repo[], code?: string): Promise<boolean> => {
    const answer = (await this.step(() => api.gitPushAll(this.id, this.pushRequest(repos), code))) as { pushed?: Record<string, unknown>; refused?: Record<string, string> } | null;
    if (!answer) return false;
    const [pushed, refused] = [Object.keys(answer.pushed ?? {}), answer.refused ?? {}];
    if (!Object.keys(refused).length && pushed.length) this.set({ news: { text: Multi.pushedAll(pushed.length), isProblem: false } });
    this.report(refused, pushed, repos, ["Pushed", "Nothing pushed", "push refused."]);
    return true;
  };

  openRequest = (repos: Repo[]) => ({
    items: requestable(repos).map((one) => {
      const { title, body, isDraft } = this.get().drafts[one.id] ?? EMPTY;
      return { repo_id: one.id, title: title.trim(), body: body.trim(), draft: isDraft, expected_tip: (one.tip as string | undefined) ?? "" };
    }),
  });

  /** Answers whether all of them are open. */
  open = async (repos: Repo[], code?: string): Promise<boolean> => {
    const answer = (await this.step(() => api.gitOpenAllPrs(this.id, this.openRequest(repos), code))) as { opened?: State["opened"]; failed?: Record<string, string> } | null;
    if (!answer) return false;
    const failed = answer.failed ?? {};
    const opened = Object.fromEntries(Object.entries(answer.opened ?? {}).filter(([id]) => !(id in failed)));
    this.set((now) => ({ opened: { ...now.opened, ...opened }, drafts: Object.fromEntries(Object.entries(now.drafts).filter(([id]) => !(id in opened))) }));
    this.report(failed, Object.keys(opened), repos, ["Opened for", "No pull requests opened", "couldn’t open pull request."]);
    return Object.keys(failed).length === 0;
  };

  landRequest = (repos: RepoChanges[], why?: string) => {
    const { messages } = this.get();
    const said = Object.fromEntries(repos.filter((one) => needsMessage(one) && !isBlank(messages[one.id])).map((one) => [one.id, messages[one.id].trim()]));
    const tips = Object.fromEntries(repos.filter((one) => isWritable(one) && !isPlain(one) && one.tip && one.tree).map((one) => [one.id, { tip: one.tip, tree: one.tree, target_tip: one.target_tip ?? undefined }]));
    return { why, ...(Object.keys(said).length ? { repo_messages: said } : {}), ...(Object.keys(tips).length ? { expected_tips: tips } : {}) };
  };

  land = async (repos: RepoChanges[], why?: string, code?: string): Promise<boolean> =>
    (await this.step(() => api.landSession(this.id, this.landRequest(repos, why), code))) !== null;

  undoRequest = (work: Work) => {
    const plan = undoPlan(work);
    return { landing_id: work.landing_id ?? "", expected_tips: Object.fromEntries(plan.repos.map((one) => [one.id, String(one.target_tip ?? "")])), only_safe: plan.onlySafe };
  };

  undo = async (work: Work, code?: string): Promise<boolean> => {
    const { repos } = undoPlan(work);
    const answer = (await this.step(() => api.gitUndoMerge(this.id, this.undoRequest(work), code))) as { reverted?: string[]; skipped?: Record<string, string> } | null;
    if (!answer) return false;
    if (Object.keys(answer.skipped ?? {}).length) this.report(answer.skipped!, answer.reverted ?? [], repos, ["Reverted", "Nothing reverted", "couldn’t revert."]);
    else this.set({ news: { text: Multi.undoDone, isProblem: false } });
    return true;
  };
}

/** What taking the merge back would touch, or why it can't be done. */
export function undoPlan(work: Work): { repos: Repo[]; onlySafe: boolean; reason?: string } {
  const can = undoOf(work);
  const repos = participating(reposOf(work)).filter((one) => (one.landing_state ? one.landing_state === "merged" : ["in_main", "unclear", "lost"].includes(one.main!.state)));
  if ("reason" in can) return { repos, onlySafe: false, reason: can.reason };
  return { repos, onlySafe: can.onlySafe, reason: work.landing_id?.trim() ? undefined : Multi.undoMissingLandingID };
}
