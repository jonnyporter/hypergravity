/**
 * A draft is one text. Long pastes and documents stand at its end as blocks, so whatever keeps a draft keeps them too: a page
 * that closes, a message that waits, one that couldn't be sent. `PastedDraft` and `GivenFile` on the Mac read the same.
 */
export interface PastedFile {
  id: string;
  text: string;
  /** Where in the words it was pasted. */
  offset: number | null;
}

/** A document that goes along with a message. What it says is not in here. */
export interface GivenFile {
  id: string;
  name: string;
  size: number;
}

export interface Draft {
  prompt: string;
  files: PastedFile[];
  given: GivenFile[];
}

export const MOST_GIVEN = 20;
const ID = "[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}";
const GIVEN = new RegExp(`(^|\\n\\n)~~~File-(${ID})\\n(\\d+) ([^\\n]*)\\n~~~End-\\2`);
const PASTE_END = new RegExp(`\\n~~~End-(${ID})$`);

export const newId = (): string => crypto.randomUUID().toUpperCase();
export const pasteName = (file: PastedFile): string => `Paste-${file.id.slice(0, 6)}.txt`;

export function readDraft(message: string): Draft {
  let prompt = message;
  const given: GivenFile[] = [];
  for (let found = GIVEN.exec(prompt); found; found = GIVEN.exec(prompt)) {
    given.push({ id: found[2], size: Number(found[3]), name: found[4] });
    const before = prompt.slice(0, found.index);
    const after = prompt.slice(found.index + found[0].length);
    prompt = before + (before ? after : after.replace(/^\n+/, ""));
  }
  const files: PastedFile[] = [];
  for (let end = PASTE_END.exec(prompt); end; end = PASTE_END.exec(prompt)) {
    const start = prompt.lastIndexOf(`~~~Paste-${end[1]}.txt`);
    const head = start < 0 ? null : /^~~~Paste-[^\n]*?\.txt(?::(\d+))?\n/.exec(prompt.slice(start));
    if (!head || (start > 0 && !prompt.slice(0, start).endsWith("\n\n")) || start + head[0].length > end.index + 1) break;
    files.unshift({ id: end[1], offset: head[1] === undefined ? null : Number(head[1]), text: prompt.slice(start + head[0].length, Math.max(end.index, start + head[0].length)) });
    prompt = prompt.slice(0, Math.max(0, start - 2));
  }
  return { prompt, files, given };
}

const writeDraft = ({ prompt, files, given }: Draft): string =>
  [
    ...(prompt ? [prompt] : []),
    ...files.map((file) => `~~~Paste-${file.id}.txt${file.offset === null ? "" : `:${file.offset}`}\n${file.text}\n~~~End-${file.id}`),
    ...given.map((file) => `~~~File-${file.id}\n${file.size} ${file.name}\n~~~End-${file.id}`),
  ].join("\n\n");

export const editDraft = (message: string, change: (draft: Draft) => Partial<Draft>): string => {
  const draft = readDraft(message);
  return writeDraft({ ...draft, ...change(draft) });
};

/** Other words in the box. A paste of 200 lines or 20 KB becomes a file of its own. */
export function changedPrompt(message: string, next: string): string {
  return editDraft(message, ({ prompt, files }) => {
    if (next.length < 200) return { prompt: next };
    let front = 0;
    while (front < prompt.length && prompt[front] === next[front]) front += 1;
    let tail = 0;
    while (tail < prompt.length - front && prompt[prompt.length - 1 - tail] === next[next.length - 1 - tail]) tail += 1;
    const added = next.slice(front, next.length - tail);
    if (added.length <= 20 * 1024 && added.split("\n").length <= 200) return { prompt: next };
    return { prompt: next.slice(0, front) + next.slice(next.length - tail), files: [...files, { id: newId(), text: added, offset: files.length ? null : front }] };
  });
}

/** Puts a long paste back into the words. */
export function inlined(message: string, id: string): string {
  return editDraft(message, ({ prompt, files }) => {
    const file = files.find((one) => one.id === id);
    if (!file) return {};
    const rest = files.filter((one) => one !== file);
    if (!rest.length && file.offset !== null) return { files: rest, prompt: prompt.slice(0, file.offset) + file.text + prompt.slice(file.offset) };
    return { files: rest, prompt: prompt + (prompt ? "\n" : "") + file.text };
  });
}

/** What a message says without its documents. */
export const saidIn = (message: string): string => editDraft(message, () => ({ given: [] }));

// Earlier prompts

/** The prompts as they were when somebody began to look, so that a new message can't move the place. */
export class PromptHistory {
  private prompts: string[] = [];
  private index = 0;

  move(isOlder: boolean, isAtStart: boolean, draft: string, earlier: string[]): string | null {
    if (this.index === 0) {
      if (!isOlder || !isAtStart || !earlier.length) return null;
      this.prompts = [draft, ...[...earlier].reverse()];
    } else {
      this.prompts[this.index] = draft;
    }
    this.index = isOlder ? Math.min(this.index + 1, this.prompts.length - 1) : this.index - 1;
    const found = this.prompts[this.index];
    if (this.index === 0) this.prompts = [];
    return found;
  }

  /**
   * What stays in the box once `sent` has arrived: what was there before somebody looked for an earlier prompt, or what was
   * typed meanwhile. What was sent never comes back with it.
   */
  afterSend(draft: string, sent: string): string {
    if (draft === sent) return this.reset();
    const gone = readDraft(sent).given.map((file) => file.id);
    if (gone.length) {
      const left = this.afterSend(saidIn(draft), saidIn(sent));
      const { given } = readDraft(draft);
      return editDraft(left, () => ({ given: given.filter((file) => !gone.includes(file.id)) }));
    }
    // Only text added after it: "Run" must not eat the start of "Running".
    if (!sent || !draft.startsWith(sent) || !/^\s/.test(draft.slice(sent.length))) return draft;
    this.reset();
    return draft.slice(sent.length).trimStart();
  }

  private reset(): string {
    const before = this.prompts[0] ?? "";
    this.prompts = [];
    this.index = 0;
    return before;
  }
}
