import { Store } from "../../state/store";
import type { CommentAnchor } from "./diff";

/** What is typed into comments that are not saved yet. It stays when another file or layout is shown. */
interface Drafts {
  editing: CommentAnchor | null;
  texts: Record<string, string>;
  problems: Record<string, string>;
  saving: Record<string, boolean>;
}

const keyOf = ({ path, side, line, partId }: CommentAnchor) => JSON.stringify([path, side, line ?? null, partId ?? null]);
const without = <T,>(all: Record<string, T>, key: string): Record<string, T> => Object.fromEntries(Object.entries(all).filter(([one]) => one !== key));

export class CommentDrafts extends Store<Drafts> {
  constructor() {
    super({ editing: null, texts: {}, problems: {}, saving: {} });
  }

  of(anchor: CommentAnchor, { texts, problems, saving }: Drafts) {
    const key = keyOf(anchor);
    return { text: texts[key] ?? "", problem: problems[key], isSaving: saving[key] ?? false };
  }

  open(anchor: CommentAnchor): void {
    this.set({ editing: anchor });
  }

  type(anchor: CommentAnchor, text: string): void {
    this.set(({ texts }) => ({ texts: { ...texts, [keyOf(anchor)]: text } }));
  }

  cancel(anchor: CommentAnchor): void {
    const key = keyOf(anchor);
    if (!this.get().saving[key]) this.forget(key);
  }

  async save(anchor: CommentAnchor, create: (anchor: CommentAnchor, body: string) => Promise<string | null>): Promise<void> {
    const key = keyOf(anchor);
    const { texts, saving } = this.get();
    const body = texts[key]?.trim();
    if (!body || saving[key]) return;
    this.set((now) => ({ saving: { ...now.saving, [key]: true }, problems: without(now.problems, key) }));
    const problem = await create(anchor, body);
    this.set((now) => ({ saving: without(now.saving, key), problems: problem ? { ...now.problems, [key]: problem } : now.problems }));
    if (!problem) this.forget(key);
  }

  private forget(key: string): void {
    this.set(({ editing, texts, problems }) => ({
      editing: editing && keyOf(editing) === key ? null : editing,
      texts: without(texts, key),
      problems: without(problems, key),
    }));
  }
}
