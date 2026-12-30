import { ApiError, api } from "../../api/client";
import { ManagedSocket } from "../../api/ws";
import { windowPlace } from "../../api/native";
import { app, wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import type { PlaceTarget } from "../../types/hypergravity";
import { FileText, type FileTarget, type LineMark } from "./fileText";
import { applying, Merge, type LineChange, type MergePlace } from "./lines";
import { Docs } from "./words";

/** Files that are open and save by themselves, with what others write in them, as `FileWork.swift` does it. */
export type FileKind = "text" | "env" | "secret" | "picture" | "binary" | "large" | "pdf" | "table" | "document" | "audio" | "video" | "archive";

export interface OpenedFile {
  path: string;
  kind: FileKind;
  text?: string | null;
  version: string;
  can_write?: boolean;
  why_not?: "large" | "binary" | "encoding" | "alone" | "read_only" | null;
  size?: number;
  is_in_copy?: boolean;
  branch?: string | null;
  marks?: LineMark[];
  doc_meta?: Record<string, unknown> | null;
}

export interface DroppedLines {
  id: string;
  path?: string | null;
  lines: string[];
  who?: string | null;
}

export type ClashChoice = "mine" | "theirs" | "both";

export interface FileClash {
  merge: Merge;
  theirs: string;
  version: string;
  who: string | null;
  /** The clash came from putting these lines back. */
  dropped?: DroppedLines;
}

type Question = { is: "clash"; clash: FileClash } | { is: "branch"; branch: string } | { is: "replaced"; kind: FileKind } | { is: "gone" };

interface State {
  path: string;
  phase: { is: "opening" } | { is: "open" } | { is: "failed"; why: string };
  saving: { is: "saved" } | { is: "underWay" } | { is: "stopped"; why: string };
  question: Question | null;
  dropped: DroppedLines[];
  /** Dropped lines that belong to another branch. */
  elsewhere: Record<string, string>;
  file: OpenedFile | null;
  text: FileText | null;
  target: FileTarget | null;
  asksForLine: boolean;
}

interface News {
  type: string;
  session?: string;
  project?: string;
  path?: string;
  from?: string;
  version?: string;
  who?: string;
  to?: string;
  branch?: string;
  id?: string;
  changes?: LineChange[];
  marks?: LineMark[];
  lines?: string[];
}

const PAUSE = 1500;
const MOST_KEPT = 20;
const SAVED: State["saving"] = { is: "saved" };

export const isMissingRoute = (error: unknown) => error instanceof ApiError && (error.status === 405 || (error.status === 404 && /^not found$/i.test(error.detail)));
const isGone = (error: unknown) => error instanceof ApiError && error.status === 404;
const nameOfPlace = ({ session, project }: PlaceTarget) => session ?? `project:${project}`;

// What was typed and did not reach the disk outlives a crash here.
const draftKey = (place: PlaceTarget, path: string) => `hg.draft:${nameOfPlace(place)}:${path}`;
interface Draft {
  place: PlaceTarget;
  path: string;
  text: string;
  base: string;
  version: string;
}

function readDraft(key: string): Draft | null {
  try {
    return JSON.parse(localStorage.getItem(key) ?? "null") as Draft | null;
  } catch {
    return null;
  }
}

export class FileWork extends Store<State> {
  /** Where one was reading, for the next time that the file is shown. */
  reading: { from: number; to: number; top: number; left: number } | null = null;
  shown = 0;
  version = "";
  private base = "";
  private baseIsOurs = false;
  private unanswered: Array<{ text: string; edits: number }> = [];
  private edits = 0;
  private savedEdits = 0;
  private queue: Promise<void> = Promise.resolve();
  private timer = 0;
  private isSaveQueued = false;
  private failures = 0;
  private isBehind = false;
  private lastKept = performance.now();

  constructor(readonly place: PlaceTarget, path: string, readonly isAsText: boolean, private readonly keepsDrafts: boolean) {
    super({ path, phase: { is: "opening" }, saving: SAVED, question: null, dropped: [], elsewhere: {}, file: null, text: null, target: null, asksForLine: false });
  }

  get hasUnsaved(): boolean {
    return this.edits !== this.savedEdits;
  }

  /** A file without Git saves only when one asks for it. */
  private get savesByItself(): boolean {
    return this.get().file?.why_not !== "alone";
  }

  /** One after the other. */
  private then(work: () => Promise<void>): Promise<void> {
    return (this.queue = this.queue.then(work));
  }

  settled = () => this.queue;

  // Opening

  open = () => this.then(() => this.openNow());

  private async openNow(): Promise<void> {
    const { path } = this.get();
    try {
      const { text, ...file } = await this.read();
      if (typeof text !== "string") return this.showReplacement(file);
      if (this.get().question?.is === "replaced") this.set({ question: null });
      this.failures = 0;
      if (!this.get().text) return this.start(file, text);
      this.set({ file, phase: { is: "open" } });
      if (this.get().question?.is === "gone") this.set({ question: null });
      await this.bring(text, file.version, file.marks ?? []);
    } catch (error) {
      if (!this.get().text) {
        const found = isGone(error) ? await this.whatFits() : null;
        if (found) {
          this.set({ path: found });
          return this.openNow();
        }
        this.set({ phase: { is: "failed", why: isMissingRoute(error) ? Docs.updateMacForFiles : wordsOf(error) } });
      } else if (isGone(error)) {
        this.set({ question: { is: "gone" } });
        this.keep();
      } else {
        // What is shown may be an old one, so ask again.
        this.failures += 1;
        setTimeout(() => this.get().path === path && void this.open(), this.wait());
      }
    }
  }

  private async read(): Promise<OpenedFile> {
    const answer = (await api.openFile(this.place, this.get().path, this.isAsText)) as unknown as OpenedFile;
    return { ...answer, version: answer.version ?? "" };
  }

  private showReplacement(file: OpenedFile): void {
    if (this.hasUnsaved) {
      this.set({ question: { is: "replaced", kind: file.kind } });
      return this.keep();
    }
    this.version = file.version;
    this.set({ file, phase: { is: "open" }, text: null, question: null });
    tellWatched();
  }

  /** Agents write names without their folder. Where only one file fits, it is that one. */
  private async whatFits(): Promise<string | null> {
    const { path } = this.get();
    const name = path.split("/").pop()!;
    try {
      const { files } = (await api.searchFileNames(this.place, name, 50)) as { files: Array<{ path: string }> };
      const found = files.map((one) => one.path);
      const ends = found.filter((one) => one !== path && one.endsWith(`/${path}`));
      if (ends.length === 1) return ends[0];
      return found.filter((one) => path.endsWith(`/${one}`)).sort((a, b) => b.length - a.length)[0] ?? null;
    } catch {
      return null;
    }
  }

  private wait = () => PAUSE * Math.min(1 << Math.min(this.failures, 5), 20);

  private start(file: OpenedFile, disk: string): void {
    const text = new FileText(disk, file.path);
    text.setMarks(file.marks ?? []);
    text.onEdit = this.typed;
    this.base = disk;
    this.version = file.version;
    this.set({ file, text, phase: { is: "open" } });
    tellWatched();
    const draft = this.keepsDrafts ? readDraft(draftKey(this.place, this.get().path)) : null;
    if (!draft || draft.text === disk) return;
    const merge = new Merge(draft.base.split("\n"), draft.text.split("\n"), disk.split("\n"));
    if (merge.isClean) text.replaceAll(applying(merge.changes(), merge.mine));
    else {
      text.replaceAll(merge.mine);
      Object.assign(this, { base: draft.base, version: draft.version, baseIsOurs: true });
    }
    if (text.text !== this.base) this.typed();
  }

  // Saving

  private typed = (): void => {
    this.edits += 1;
    if (this.get().saving.is === "saved") this.set({ saving: { is: "underWay" } });
    // Somebody who types on and on is not interrupted, but a crash must not take much.
    if (performance.now() - this.lastKept > 10_000) this.keep();
    if (this.savesByItself && !this.get().question) this.saveIn(PAUSE);
  };

  private saveIn(time: number): void {
    clearTimeout(this.timer);
    this.timer = window.setTimeout(() => this.save(), time);
  }

  save = (isAsked = false): void => {
    clearTimeout(this.timer);
    if (!this.hasUnsaved || this.get().question || !(this.savesByItself || isAsked) || this.isSaveQueued) return;
    this.isSaveQueued = true;
    void this.then(async () => {
      this.isSaveQueued = false;
      await this.saveNow();
    });
  };

  private markSaved(): void {
    this.savedEdits = this.edits;
    this.set({ saving: SAVED });
    this.forgetDraft();
  }

  private async saveNow(): Promise<void> {
    const { text, path } = this.get();
    await text?.written();
    if (!text || !this.hasUnsaved || this.get().question) return;
    const [sent, at] = [text.text, this.edits];
    if (sent === this.base) return this.markSaved();
    try {
      const send = (base: string | null) => api.saveFile(this.place, { path, text: sent, based_on: this.version, base }) as Promise<Record<string, any>>;
      let answer = await send(this.baseIsOurs ? this.base : null);
      if (answer.state === "base_needed") answer = await send(this.base);
      this.failures = 0;
      await this.took(answer, sent, at);
    } catch (error) {
      // The helper says so when it has written nothing. Only silence can mean both.
      if (!(error instanceof ApiError) || error.status === undefined) this.unanswered = [...this.unanswered.slice(-3), { text: sent, edits: at }];
      this.stop(error);
    }
  }

  private async took(answer: Record<string, any>, sent: string, at: number): Promise<void> {
    if (answer.state === "saved" || answer.state === "merged") saves.set((now) => ({ [nameOfPlace(this.place)]: (now[nameOfPlace(this.place)] ?? 0) + 1 }));
    if (answer.state === "saved") {
      Object.assign(this, { base: sent, version: answer.version, savedEdits: at, baseIsOurs: false });
      this.finish(answer.marks ?? []);
    } else if (answer.state === "merged") {
      const disk = applying(answer.changes, sent.split("\n")).join("\n");
      // From here on both have had what was sent. The version stays the old one until their
      // changes are in the text too, or saving would throw them out.
      Object.assign(this, { base: sent, savedEdits: at, baseIsOurs: true });
      await this.bring(disk, answer.version, answer.marks ?? []);
    } else if (answer.state === "clash") {
      await this.get().text?.written();
      this.ask(answer.theirs, answer.version, answer.who ?? null);
    } else if (answer.state === "other_branch") {
      this.set({ question: { is: "branch", branch: answer.branch ?? "" } });
      this.keep();
    } else this.stop(new Error(Docs.updateMacForFiles));
  }

  /** What stands on the disk came from here, although no answer said so. */
  private isOwn(disk: string, version: string): boolean {
    const own = this.unanswered.findLast((one) => one.text === disk);
    if (own) Object.assign(this, { base: disk, version, baseIsOurs: false, savedEdits: Math.max(this.savedEdits, own.edits) });
    return own !== undefined;
  }

  private finish(marks: LineMark[]): void {
    this.unanswered = [];
    tellWatched();
    if (this.hasUnsaved) {
      // More was typed since. The marks are for lines that have moved, the next ones fit.
      if (this.get().saving.is !== "stopped" || !this.failures) this.set({ saving: { is: "underWay" } });
      if (this.savesByItself) this.saveIn(PAUSE);
    } else {
      this.set({ saving: SAVED });
      this.get().text?.setMarks(marks);
      this.forgetDraft();
    }
  }

  private stop(error: unknown): void {
    this.keep();
    if (isGone(error)) return this.set({ question: { is: "gone" } });
    this.set({ saving: { is: "stopped", why: wordsOf(error) } });
    if (!this.savesByItself) return;
    this.failures += 1;
    this.saveIn(this.wait());
  }

  keep = (): void => {
    this.lastKept = performance.now();
    const { text, file, path } = this.get();
    if (!this.keepsDrafts || !text || !this.hasUnsaved || file?.kind !== "text") return;
    const draft: Draft = { place: this.place, path, text: text.text, base: this.base, version: this.version };
    try {
      localStorage.setItem(draftKey(this.place, path), JSON.stringify(draft));
    } catch {
      // It is larger than there is room. It is still in the page and saves as before.
    }
  };

  private forgetDraft(): void {
    if (this.keepsDrafts) localStorage.removeItem(draftKey(this.place, this.get().path));
  }

  retry = (): void => {
    this.failures = 0;
    if (this.get().phase.is === "failed") {
      this.set({ phase: { is: "opening" } });
      void this.open();
    } else this.save(true);
  };

  // What others write

  private async bring(disk: string, version: string, marks: LineMark[], asksNow = false): Promise<void> {
    const { text } = this.get();
    await text?.written();
    if (!text) return;
    if ((version === this.version && disk === this.base) || this.isOwn(disk, version)) return this.finish(marks);
    const merge = new Merge(this.base.split("\n"), text.text.split("\n"), disk.split("\n"));
    // The person is typing in the very lines. When it is saved, the helper says so too, and then
    // there is time to ask.
    if (!merge.isClean) return asksNow ? this.ask(disk, version, null) : this.save();
    text.take(merge.changes());
    Object.assign(this, { base: disk, version, baseIsOurs: false });
    if (!this.hasUnsaved || text.text === disk) this.savedEdits = this.edits;
    this.finish(marks);
  }

  hear(news: News): void {
    void this.then(async () => {
      const { question, text } = this.get();
      if (news.type === "changed" && news.version) {
        if (news.version === this.version && question?.is !== "gone") return;
        if (question && question.is !== "gone") return void (this.isBehind = true);
        if (text && !question && news.changes && news.from === this.version && !this.baseIsOurs) {
          await this.bring(applying(news.changes, this.base.split("\n")).join("\n"), news.version, news.marks ?? []);
        } else await this.openNow();
      } else if (news.type === "gone") {
        if (news.to) {
          this.set({ path: news.to });
          tellWatched();
        } else {
          this.set({ question: { is: "gone" } });
          this.keep();
        }
      } else if (news.type === "branch") {
        if (!this.hasUnsaved) return this.openNow();
        this.set({ question: { is: "branch", branch: news.branch ?? "" } });
        this.keep();
      } else if (news.type === "dropped" && news.id) this.hearDropped({ id: news.id, path: news.path, lines: news.lines ?? [], who: news.who });
    });
  }

  hearDropped(lines: DroppedLines): void {
    this.set(({ dropped }) => {
      const others = dropped.filter((one) => one.id !== lines.id);
      if (!lines.lines.length) return others.length === dropped.length ? {} : { dropped: others };
      return others.length < dropped.length ? {} : { dropped: [...dropped, lines] };
    });
  }

  // Asking

  private ask(theirs: string, version: string, who: string | null): void {
    const { text } = this.get();
    if (!text) return;
    if (this.isOwn(theirs, version)) return this.finish([]);
    const merge = new Merge(this.base.split("\n"), text.text.split("\n"), theirs.split("\n"));
    if (merge.isClean) {
      // What was typed since has settled it.
      text.take(merge.changes());
      Object.assign(this, { base: theirs, version, baseIsOurs: false });
      return this.finish([]);
    }
    this.set({ question: { is: "clash", clash: { merge, theirs, version, who } } });
    this.keep();
  }

  decide = (choices: Record<number, ClashChoice>): void => {
    const { question, text } = this.get();
    if (question?.is !== "clash" || !text) return;
    const { merge, theirs, version, dropped } = question.clash;
    text.take(merge.changes());
    text.replaceAll(decided(merge, choices));
    Object.assign(this, { base: theirs, version, baseIsOurs: false });
    this.set({ question: null });
    if (dropped && Object.values(choices).every((choice) => choice === "theirs")) this.letGo(dropped);
    this.edits += 1;
    if (text.text === this.base) {
      this.markSaved();
      tellWatched();
    } else {
      this.set({ saving: { is: "underWay" } });
      this.save(true);
    }
    if (this.isBehind) {
      this.isBehind = false;
      void this.open();
    }
  };

  /** Saves what was typed into the branch that is there now. */
  keepOnBranch = (): void => {
    if (this.get().question?.is !== "branch") return;
    this.set({ question: null });
    this.isBehind = false;
    void this.then(async () => {
      try {
        const { text, ...file } = await this.read();
        if (typeof text !== "string") return this.showReplacement(file);
        this.set({ file });
        await this.bring(text, file.version, file.marks ?? [], true);
        if (!this.get().question) await this.saveNow();
      } catch (error) {
        this.stop(error);
      }
    });
  };

  discardEdits = (): void => {
    const pending = this.get().question;
    if (pending?.is !== "branch" && pending?.is !== "replaced") return;
    void this.then(async () => {
      if (this.get().question !== pending) return;
      try {
        const { text, ...file } = await this.read();
        this.isBehind = false;
        this.set({ question: null });
        this.markSaved();
        if (typeof text !== "string") return this.showReplacement(file);
        this.set({ file });
        this.get().text?.replaceAll(text.split("\n"));
        Object.assign(this, { base: text, version: file.version, savedEdits: this.edits });
        this.finish(file.marks ?? []);
      } catch (error) {
        this.set({ saving: { is: "stopped", why: wordsOf(error) } });
        this.keep();
      }
    });
  };

  makeAgain = (): void => {
    const { question, text, path } = this.get();
    if (question?.is !== "gone" || !text) return;
    void this.then(async () => {
      try {
        await api.createFile(this.place, path, text.text);
        this.set({ question: null });
        this.savedEdits = this.edits;
        await this.openNow();
      } catch (error) {
        this.stop(error);
      }
    });
  };

  // Lines that somebody dropped

  putBack = (lines: DroppedLines): void => {
    void this.then(async () => {
      // First what was typed since, so that the disk has the same text as the page.
      await this.saveNow();
      const { question, text } = this.get();
      if (this.hasUnsaved || question || !text) return;
      try {
        const answer = (await api.restoreDroppedLines(lines.id, this.place)) as Record<string, any>;
        if (answer.state === "clash") {
          const theirs = (answer.theirs as string).split("\n");
          const places = ((answer.places ?? []) as Array<{ theirs: number[] }>).filter((place) => place.theirs.length === 2);
          const base = applying(places.map((place) => ({ line: place.theirs[0], count: place.theirs[1], lines: [] })).sort((a, b) => a.line - b.line), theirs);
          const mine = (answer.mine as string).split("\n");
          text.replaceAll(mine);
          this.edits += 1;
          this.set({ question: { is: "clash", clash: { merge: new Merge(base, mine, theirs), theirs: answer.theirs, version: answer.version, who: answer.who ?? null, dropped: lines } } });
        } else if (answer.state === "other_branch") this.set(({ elsewhere }) => ({ elsewhere: { ...elsewhere, [lines.id]: answer.branch ?? "" } }));
        else {
          this.set(({ dropped }) => ({ dropped: dropped.filter((one) => one.id !== lines.id) }));
          lookForDropped(this.place);
          await this.openNow();
        }
      } catch (error) {
        this.stop(error);
      }
    });
  };

  letGo = (lines: DroppedLines): void => {
    this.set(({ dropped }) => ({ dropped: dropped.filter((one) => one.id !== lines.id) }));
    void api.dismissDroppedLines(lines.id, this.place).catch(() => {}).then(() => lookForDropped(this.place));
  };
}

/** The lines of both sides as somebody chose. */
function decided(merge: Merge, choices: Record<number, ClashChoice>): string[] {
  const lines = [...merge.mine];
  const isTheirs = (place: MergePlace) => (choices[place.id] ?? "mine") !== "mine";
  for (const change of merge.changes(isTheirs).reverse()) {
    const start = change.line - 1;
    const place = merge.places.find((one) => one.mine.from === start && one.mine.to === start + change.count && one.theirs.to - one.theirs.from === change.lines.length);
    const mine = place && choices[place.id] === "both" ? merge.mine.slice(place.mine.from, place.mine.to) : [];
    lines.splice(start, change.count, ...mine, ...change.lines);
  }
  return lines;
}

// All that are open

const works: FileWork[] = [];
let socket: ManagedSocket | null = null;
let beat = 0;
let wasConnected = false;

export function fileOf(place: PlaceTarget, path: string, isAsText = false, isTable = false): FileWork {
  const index = works.findIndex((work) => nameOfPlace(work.place) === nameOfPlace(place) && work.get().path === path && work.isAsText === isAsText);
  if (index >= 0) return works[works.push(...works.splice(index, 1)) - 1];
  // Keys are never written to a second place, also not to be safe.
  const work = new FileWork(place, path, isAsText, !isAsText || isTable);
  works.push(work);
  return work;
}

export function showFile(work: FileWork): () => void {
  work.shown += 1;
  if (work.shown === 1) {
    // Coming back to a table from its text: what was typed is written before it is read.
    const typed = work.isAsText ? undefined : works.findLast((one) => one.isAsText && one.place === work.place && one.get().path === work.get().path);
    if (typed?.hasUnsaved) {
      typed.save();
      void typed.settled().then(work.open);
    } else void work.open();
    tellWatched();
    lookForDropped(work.place);
  }
  return () => {
    work.save();
    work.shown -= 1;
    if (work.shown > 0) return;
    tellWatched();
    const closed = works.filter((one) => !one.shown && !one.hasUnsaved && !one.get().question);
    for (const extra of closed.slice(0, Math.max(0, closed.length - MOST_KEPT))) works.splice(works.indexOf(extra), 1);
  };
}

function tellWatched(): void {
  const open = works.filter((work) => work.shown > 0);
  if (!open.length) {
    socket?.close();
    clearInterval(beat);
    [socket, wasConnected] = [null, false];
    return;
  }
  const say = () => {
    const files = new Map(works.filter((work) => work.shown > 0).map((work) => [`${nameOfPlace(work.place)}\n${work.get().path}`, { ...work.place, path: work.get().path, version: work.version }]));
    socket?.sendJson({ watch: [...files.values()].slice(0, 100) });
  };
  if (socket) return say();
  socket = new ManagedSocket({ kind: "files" }, {
    onOpen: () => {
      say();
      if (wasConnected) connected();
      wasConnected = true;
    },
    onMessage: (raw) => {
      const news = JSON.parse(raw) as News;
      const place = news.session ? { session: news.session } : news.project ? { project: news.project } : null;
      if (!place || !news.path) return;
      for (const work of works) if (nameOfPlace(work.place) === nameOfPlace(place) && work.get().path === news.path) work.hear(news);
      if (news.type === "dropped") lookForDropped(place);
    },
  });
  beat = window.setInterval(say, 20_000);
}

function connected(): void {
  for (const work of works) {
    if (work.shown > 0) {
      void work.open();
      lookForDropped(work.place);
    }
    if (work.hasUnsaved) work.retry();
  }
}

/** How often files were saved, by place. */
const saves = new Store<Record<string, number>>({});
export const useSaves = (place: PlaceTarget) => saves.use((state) => state[nameOfPlace(place)] ?? 0);

/** Lines that an agent took out although a person had written them, by place. */
const droppedLines = new Store<Record<string, DroppedLines[]>>({});
const NONE: DroppedLines[] = [];
export const useDropped = (place: PlaceTarget) => droppedLines.use((state) => state[nameOfPlace(place)] ?? NONE);

export function lookForDropped(place: PlaceTarget): void {
  void api.listDroppedLines(place).then(
    (answer) => {
      const { dropped } = answer as unknown as { dropped: DroppedLines[] };
      const before = droppedLines.get()[nameOfPlace(place)] ?? NONE;
      if (JSON.stringify(before) !== JSON.stringify(dropped)) droppedLines.set({ [nameOfPlace(place)]: dropped });
      for (const lines of dropped) for (const work of works) if (nameOfPlace(work.place) === nameOfPlace(place) && work.get().path === lines.path) work.hearDropped(lines);
    },
    () => {}
  );
}

// What was typed goes to the disk before the window is gone, and stays here where that takes too long.
const saveAll = () => {
  for (const work of works) {
    work.save();
    work.keep();
  }
};
window.addEventListener("blur", saveAll);
window.addEventListener("beforeunload", saveAll);

/** Brings files to the disk that were typed in when the app ended. */
function finishDrafts(): void {
  for (const key of Object.keys(localStorage).filter((one) => one.startsWith("hg.draft:"))) {
    const draft = readDraft(key);
    if (draft && !works.some((work) => nameOfPlace(work.place) === nameOfPlace(draft.place) && work.get().path === draft.path)) void fileOf(draft.place, draft.path).open();
  }
}

if (windowPlace().kind === "main") {
  const stop = app.subscribe(() => {
    if (!app.get().isConnected) return;
    stop();
    finishDrafts();
  });
}
