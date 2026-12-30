import { ApiError, api } from "../../api/client";
import { wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import type { SessionSummary } from "../../types/hypergravity";
import { act } from "./sure";
import { CommentDrafts } from "./comments";
import { diffOf, wholeAnswer, type ChangeReview, type ChangedFile, type ChangesAnswer, type CommentAnchor, type FilePart, type LineComment } from "./diff";
import { Changes } from "./words";

/** The changes of one session and what is done with them, as `Conversation.swift` keeps them. */
interface State {
  changes: ChangesAnswer | null;
  isLoading: boolean;
  problem: string | null;
  hidesSpaces: boolean;
  isReviewUnsupported: boolean;
  isReviewBusy: boolean;
  reviewProblem: string | null;
  busyParts: Record<string, boolean>;
  busyFiles: Record<string, boolean>;
  partProblem: string | null;
  /** What was discarded last, and the state of the files before it. */
  undo: { path: string; ref: string } | null;
  removedComment: LineComment | null;
  isUndoing: boolean;
}

const all = new Map<string, ChangesWork>();

export function changesOf(sessionId: string): ChangesWork {
  let work = all.get(sessionId);
  if (!work) all.set(sessionId, (work = new ChangesWork(sessionId)));
  return work;
}

export class ChangesWork extends Store<State> {
  readonly drafts = new CommentDrafts();
  private wantsNoSpaces = false;
  private loads = 0;
  /** Goes up with everything that is changed here, so that an answer from before does not take it back. */
  private edits = 0;
  /** Goes up with everything the helper tells of a review. */
  private reviewNews = 0;

  readonly id: string;

  constructor(id: string) {
    super({
      changes: null, isLoading: false, problem: null, hidesSpaces: false, isReviewUnsupported: false, isReviewBusy: false, reviewProblem: null,
      busyParts: {}, busyFiles: {}, partProblem: null, undo: null, removedComment: null, isUndoing: false,
    });
    this.id = id;
  }

  load = async (): Promise<void> => {
    const [mine, edits, hidesSpaces] = [(this.loads += 1), this.edits, this.wantsNoSpaces];
    this.set({ isLoading: true });
    try {
      const answer = await api.getSessionChanges(this.id, { ignore_space: hidesSpaces });
      if (mine !== this.loads) return;
      if (edits !== this.edits) return void (await this.load());
      const changes = wholeAnswer(answer as Partial<ChangesAnswer>);
      const before = this.get().changes;
      const isSame = before !== null && JSON.stringify(before) === JSON.stringify(changes);
      this.set({ changes: isSame ? before : changes, problem: null, hidesSpaces, isLoading: false });
    } catch (error) {
      if (mine !== this.loads) return;
      this.wantsNoSpaces = this.get().hidesSpaces;
      this.set({ problem: wordsOf(error), isLoading: false });
    }
  };

  toggleSpaces = (): Promise<void> => {
    this.wantsNoSpaces = !this.wantsNoSpaces;
    return this.load();
  };

  private patch(change: (now: ChangesAnswer) => Partial<ChangesAnswer>): void {
    this.edits += 1;
    this.set(({ changes }) => (changes ? { changes: { ...changes, ...change(changes) } } : {}));
  }

  // The review by another agent

  review = async (agentId: string | null): Promise<void> => {
    await this.reviewStep(async () => {
      const review = (await api.startSessionReview(this.id, agentId)) as unknown as ChangeReview;
      this.set({ isReviewUnsupported: false });
      return review;
    });
  };

  /** The helper tells when a review ends, and that can be before the answer to its start arrives. */
  hearReview = (review: ChangeReview): void => {
    this.reviewNews += 1;
    this.putReview(review);
  };

  private putReview(review: ChangeReview): void {
    this.patch(() => ({ review: { ...review, notes: review.notes ?? [] } }));
  }

  stopReview = (): Promise<void> => this.reviewStep(async () => (await api.cancelSessionReview(this.id)) as unknown as ChangeReview);

  private async reviewStep(step: () => Promise<ChangeReview>): Promise<void> {
    if (this.get().isReviewBusy) return;
    this.set({ isReviewBusy: true, reviewProblem: null });
    const news = this.reviewNews;
    try {
      const review = await step();
      if (news === this.reviewNews) this.putReview(review);
    } catch (error) {
      if (error instanceof ApiError && (error.status === 404 || error.status === 405)) this.set({ isReviewUnsupported: true });
      else this.set({ reviewProblem: wordsOf(error) });
    } finally {
      this.set({ isReviewBusy: false });
    }
  }

  // Comments

  private put(comment: LineComment): void {
    this.patch(({ comments }) => ({ comments: comments.some((one) => one.id === comment.id) ? comments.map((one) => (one.id === comment.id ? comment : one)) : [...comments, comment] }));
  }

  private async tell(work: () => Promise<void>): Promise<string | null> {
    try {
      await work();
      return null;
    } catch (error) {
      return wordsOf(error);
    }
  }

  createComment = ({ path, line, side, excerpt }: Omit<CommentAnchor, "partId">, body: string) =>
    this.tell(async () => this.put((await api.createSessionComment(this.id, { path, line, side, excerpt, body })) as unknown as LineComment));

  updateComment = (comment: LineComment, body: string) =>
    this.tell(async () => this.put((await api.updateSessionComment(this.id, comment.id, body)) as unknown as LineComment));

  deleteComment = (comment: LineComment) =>
    this.tell(async () => {
      await api.deleteSessionComment(this.id, comment.id);
      this.patch(({ comments }) => ({ comments: comments.filter((one) => one.id !== comment.id) }));
      this.set({ removedComment: comment });
    });

  putCommentBack = async (): Promise<void> => {
    const { removedComment: comment, isUndoing } = this.get();
    if (!comment || isUndoing) return;
    this.set({ isUndoing: true });
    const problem = await this.createComment({ ...comment, line: comment.line ?? undefined }, comment.body);
    this.set({ isUndoing: false, partProblem: problem, ...(problem ? {} : { removedComment: null }) });
  };

  // Parts and files

  private async partStep(part: FilePart, step: () => Promise<void>): Promise<void> {
    if (this.get().busyParts[part.id]) return;
    this.set(({ busyParts }) => ({ busyParts: { ...busyParts, [part.id]: true }, partProblem: null }));
    try {
      await step();
    } catch (error) {
      const isOld = error instanceof ApiError && error.status === 409;
      this.set({ partProblem: isOld ? error.detail || Changes.partChanged : wordsOf(error) });
      if (isOld) void this.load();
    } finally {
      this.set(({ busyParts }) => ({ busyParts: { ...busyParts, [part.id]: false } }));
    }
  }

  discard = (file: ChangedFile, part: FilePart): Promise<void> =>
    this.partStep(part, async () => {
      const answer = await act({ title: Changes.takeBackAsk(file.path), confirmLabel: Changes.takeBack, destructive: true }, (code) =>
        api.undoSessionPart(this.id, { path: file.path, part_id: part.id, expected_hash: file.content_hash }, code)
      );
      if (!answer) return;
      if (typeof answer.undo_ref === "string" && answer.undo_ref) this.set({ undo: { path: file.path, ref: answer.undo_ref } });
      await this.load();
    });

  undoDiscard = async (): Promise<void> => {
    const { undo, isUndoing } = this.get();
    if (!undo || isUndoing) return;
    this.set({ isUndoing: true, partProblem: null });
    try {
      const answer = await act({ title: Changes.undoPart, confirmLabel: Changes.undoPart }, (code) => api.restoreSession(this.id, undo.ref, code));
      if (answer) this.set({ undo: null });
      await this.load();
    } catch (error) {
      this.set({ partProblem: wordsOf(error) });
    } finally {
      this.set({ isUndoing: false });
    }
  };

  include = (file: ChangedFile, part: FilePart, included: boolean): Promise<void> =>
    this.partStep(part, async () => {
      const answer = await api.includeSessionPart(this.id, { path: file.path, part_id: part.id, included });
      const excluded = (answer.excluded_parts ?? {}) as Record<string, string[]>;
      this.patch(({ files }) => ({
        files: files.map((one) => ({ ...one, parts: one.parts?.map((each) => ({ ...each, excluded: excluded[one.path]?.includes(each.id) ?? false })) })),
      }));
    });

  /** Answers whether it was marked. */
  markFine = async (file: ChangedFile, fine: boolean): Promise<boolean> => {
    if (!file.content_hash || this.get().busyFiles[file.path]) return false;
    this.set(({ busyFiles }) => ({ busyFiles: { ...busyFiles, [file.path]: true }, partProblem: null }));
    try {
      const answer = await api.markSessionFine(this.id, { path: file.path, content_hash: file.content_hash, fine });
      this.patch(({ files }) => ({
        files: files.map((one) => (one.path === file.path ? { ...one, is_fine: answer.is_fine === true, content_hash: (answer.content_hash as string) || one.content_hash } : one)),
      }));
      return true;
    } catch (error) {
      this.set({ partProblem: wordsOf(error) });
      if (error instanceof ApiError && error.status === 409) void this.load();
      return false;
    } finally {
      this.set(({ busyFiles }) => ({ busyFiles: { ...busyFiles, [file.path]: false } }));
    }
  };
}

export function totalsOf(files: ChangedFile[]): { added: number; removed: number } {
  return files.reduce(
    (sum, file) => {
      const { added, removed } = diffOf(file.diff);
      return { added: sum.added + added, removed: sum.removed + removed };
    },
    { added: 0, removed: 0 }
  );
}

/** An older helper only knows files and their lines. */
export function knowsParts(changes: ChangesAnswer): boolean {
  return Boolean(
    changes.tree || changes.read_first || changes.review || changes.guard_findings.length || changes.comments.length ||
      changes.files.some((file) => file.parts?.length || typeof file.is_fine === "boolean" || file.content_hash)
  );
}

/** Which helper reads the changes: another agent than the one that made them, then the models here. */
export function reviewerFor(
  session: SessionSummary,
  agents: { id: string; name: string; state: string }[],
  models: { loaded?: boolean; fits_in_memory?: boolean }[]
): { id: string | null; name: string | null } | null {
  if (!session.agent_id || session.agent_id === "local") return { id: null, name: null };
  const ready = agents.filter((one) => one.state === "ready");
  const other = ready.find((one) => one.id !== session.agent_id);
  if (other) return other;
  if (models.some((one) => one.loaded || one.fits_in_memory)) return { id: "local", name: null };
  return ready[0] ?? null;
}
