import { ApiError, api } from "../../api/client";
import { count } from "../../model/words";
import { wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import { act } from "./sure";
import { Git, GitResult, Screen } from "./words";

/** Commits, pushes and pull requests of one session, as `GitWork.swift` does them. */
export interface GitFacts {
  is_repo: boolean;
  branch: string | null;
  main_branch: string | null;
  remote: string | null;
  unpushed: number;
  ahead_of_main: number;
  last_commit: string | null;
  is_own_copy: boolean;
  original_branch: string | null;
  ahead_of_original: number | null;
  can_open_pull_request: boolean;
  pull_request: { url: string; number: number; state: string; title: string } | null;
}

type GitStep = "commit" | "push" | "branch" | "pullRequest" | "bringBack";
export type GitForm = "commit" | "branch" | "pullRequest";
interface State {
  facts: GitFacts | null;
  step: GitStep | null;
  /** What was done last, in words. */
  news: string | null;
  problem: string | null;
  /** The line for the next commit. */
  message: string;
  form: GitForm;
}

const all = new Map<string, GitWork>();

export function gitOf(sessionId: string): GitWork {
  let work = all.get(sessionId);
  if (!work) all.set(sessionId, (work = new GitWork(sessionId)));
  return work;
}

export class GitWork extends Store<State> {
  constructor(readonly id: string) {
    super({ facts: null, step: null, news: null, problem: null, message: "", form: "commit" });
  }

  look = async (): Promise<void> => {
    try {
      // Without the pull request first. GitHub may take a moment.
      const quick = (await api.getSessionGit(this.id)) as unknown as GitFacts;
      const { facts } = this.get();
      if (!facts?.pull_request || facts.branch !== quick.branch) this.set({ facts: quick });
      if (!quick.can_open_pull_request) return this.set({ facts: quick });
      const whole = await api.getSessionGit(this.id, true).catch(() => quick);
      this.set({ facts: whole as unknown as GitFacts });
    } catch {
      // What was known stays.
    }
  };

  /** Answers whether it is committed, whether or not it could be pushed as well. */
  commit = async (push: boolean): Promise<boolean> => {
    const { message, facts } = this.get();
    const isDone = await this.run("commit", { title: Screen.labelCommit, confirmLabel: push ? Screen.labelCommitAndPush : Screen.labelCommit }, async (code) => {
      const answer = (await api.gitCommit(this.id, { message, push }, code)) as { pushed?: string | null };
      return answer.pushed ? GitResult.committedAndPushed : GitResult.committed;
    });
    const isCommitted = isDone || (this.get().problem !== null && this.get().facts?.last_commit !== facts?.last_commit);
    if (isCommitted) this.set({ message: "" });
    return isCommitted;
  };

  push = () =>
    this.run("push", { title: Screen.labelPush, confirmLabel: Screen.labelPush }, async (code) => {
      await api.gitPush(this.id, code);
      return Screen.labelPushed;
    });

  bringBack = (into: string) =>
    this.run("bringBack", { title: Screen.labelMergeInto(into), confirmLabel: Screen.labelMergeInto(into) }, async (code) => GitResult.mergedInto((await api.gitBringBack(this.id, code)).into));

  makeBranch = (name: string) =>
    this.run("branch", { title: Screen.labelCreateBranch, confirmLabel: Screen.labelCreateBranch }, async (code) => GitResult.switchedTo((await api.gitCreateBranch(this.id, name, code)).branch));

  openRequest = (title: string, body: string, isDraft: boolean) =>
    this.run("pullRequest", { title: Screen.labelOpenPullRequest, confirmLabel: Screen.labelOpenPullRequest }, async (code) => {
      await api.gitCreatePr(this.id, title, body, isDraft, code);
      return null;
    });

  private async run(step: GitStep, question: { title: string; confirmLabel: string }, work: (code?: string) => Promise<string | null>): Promise<boolean> {
    if (this.get().step) return false;
    this.set({ step, problem: null, news: null });
    let isDone = false;
    try {
      const news = await act(question, work);
      isDone = news !== undefined;
      this.set({ news: news ?? null });
    } catch (error) {
      this.set({ problem: wordsOf(error) });
    }
    await this.look();
    this.set({ step: null });
    return isDone;
  }

  /** Words for a commit, a branch or a pull request, or null where the helper cannot write them. */
  draft = async (kind: "commit" | "branch" | "pull_request"): Promise<{ title: string; body: string } | null> => {
    try {
      const { title, body } = (await api.gitDraft(this.id, kind)) as { title?: string; body?: string };
      return { title: title?.trim() ?? "", body: body?.trim() ?? "" };
    } catch (error) {
      if (error instanceof ApiError && (error.status === 404 || error.status === 405)) return null;
      throw error;
    }
  };
}

/** The branch that could take what was done in the copy. */
export const bringsBackInto = (facts: GitFacts) => ((facts.ahead_of_original ?? 0) > 0 ? facts.original_branch : null);

/** "2 commits are only on your computer." */
export const unpushedWords = (facts: GitFacts) => (facts.remote && facts.unpushed > 0 ? Screen.labelOnlyOnYourMac(facts.unpushed, count(facts.unpushed, "commit")) : null);

/** Where a commit lands. */
export const placeWords = ({ branch, is_own_copy: isCopy }: GitFacts) =>
  branch ? (isCopy ? GitResult.onInASeparateCopy(branch) : GitResult.on(branch)) : Screen.labelNoBranch;

/** The first thing that is missing before a pull request can be opened. */
export function missingForRequest(facts: GitFacts, hasChanges: boolean): { what: "gitHub" | "commit" | "commits" | "branch"; words: string } | null {
  if (facts.pull_request) return null;
  if (!facts.remote?.startsWith("github.com/")) return { what: "gitHub", words: Git.noGitHub };
  // Before the commit, so that the main branch gets none.
  if (facts.branch && facts.branch === facts.main_branch) return { what: "branch", words: Git.branchFirst(facts.branch) };
  if (!facts.can_open_pull_request) return { what: "gitHub", words: Git.noGitHub };
  if (hasChanges) return { what: "commit", words: Git.commitFirst };
  return facts.ahead_of_main === 0 ? { what: "commits", words: Git.nothingToAsk } : null;
}

/** Sentences that each end with a mark. */
export const sentences = (...parts: Array<string | null | undefined>) => parts.filter(Boolean).map((part) => (/[.?!…:]$/.test(part!) ? part : `${part}.`)).join(" ");
