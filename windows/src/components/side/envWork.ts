import { api } from "../../api/client";
import { copySecret } from "../../api/native";
import { wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import type { PlaceTarget } from "../../types/hypergravity";
import { isMissingRoute } from "./openFiles";
import { Docs, Env as Words } from "./words";

export interface EnvName {
  name: string;
  /** Only where it is no secret. */
  value?: string | null;
  note?: string | null;
  is_empty?: boolean;
  is_risky?: boolean;
  is_public?: boolean;
  has_unseen?: boolean;
  is_twice?: boolean;
  differs_in?: string[];
}

export interface EnvFile {
  path: string;
  names?: EnvName[];
  is_ignored?: boolean;
  is_in_git?: boolean;
  can_write?: boolean;
  problem?: string | null;
  odd_lines?: number[];
  project?: string | null;
}

export interface MissingName {
  name: string;
  into?: string;
  why?: "example" | "code" | "copy";
  is_risky?: boolean;
  path?: string | null;
  line?: number | null;
  from?: string | null;
  project?: string | null;
}

export interface EnvPlace {
  files?: EnvFile[];
  missing?: MissingName[];
  example?: string | null;
  can_make?: boolean;
  is_searching?: boolean;
}

export interface KeptEnv {
  id: string;
  at?: string | null;
  who?: string | null;
  names?: string[];
  is_gone?: boolean;
}

interface Answer {
  saved?: string[];
  odd_lines?: number[];
  would_change?: string[];
  also_in?: string[];
  env?: EnvPlace | null;
}

export interface EnvRow {
  id: string;
  file: string;
  name: EnvName;
}

interface Change {
  file: string;
  name: string;
  value: string;
  problem?: string;
}

interface Replacement {
  file: string;
  names: string[];
  /** New names that change how programs start. */
  risky: string[];
  source: { lines: string } | { value: string };
}

interface State {
  env: EnvPlace | null;
  problem: string | null;
  note: string | null;
  kept: KeptEnv[];
  /** Values that the person asked to see. */
  seen: Record<string, string>;
  changes: Record<string, Change>;
  replacement: Replacement | null;
  before: { file: string; name: string; value: string } | null;
  alsoIn: number;
  isEdited: boolean;
  copied: string | null;
}

export const rowId = (file: string, name: string, time = 1) => `${file}\n${name}${time > 1 ? `\n${time}` : ""}`;

export function rowsOf(file: EnvFile): EnvRow[] {
  const times = new Map<string, number>();
  return (file.names ?? []).map((name) => {
    const time = (times.get(name.name) ?? 0) + 1;
    times.set(name.name, time);
    return { id: rowId(file.path, name.name, time), file: file.path, name };
  });
}

/** Where a missing name belongs. */
export const placeOf = (missing: MissingName) => missing.into ?? ".env";

/** The files of the place itself, or the one that is asked for, also where it does not exist yet. */
export function ownFiles({ files = [], missing = [], can_make }: EnvPlace, only?: string): EnvFile[] {
  const found = files.filter((file) => (only ? file.path === only : !file.project));
  for (const name of missing) {
    if ((only ? placeOf(name) === only : !name.project) && !found.some((file) => file.path === placeOf(name))) found.push({ path: placeOf(name) });
  }
  return found.length || can_make ? found : [{ path: only ?? ".env" }];
}

const LINE = /^[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_.-]*)[ \t]*=(.*)$/m;
export const isName = (text: string) => /^[A-Za-z_][A-Za-z0-9_.-]*$/.test(text);
export const countLines = (text: string) => text.match(new RegExp(LINE, "gm"))?.length ?? 0;

/** The first name with its value in some text. */
export function splitLine(text: string): { name: string; value: string } | null {
  const found = LINE.exec(text);
  if (!found) return null;
  const value = found[2].trim();
  const isQuoted = value.length > 1 && /["']/.test(value[0]) && value.endsWith(value[0]);
  return { name: found[1], value: isQuoted ? value.slice(1, -1) : value };
}

/** The names and values of a place. What is changed is saved right away, one change after the other. */
export class EnvWork extends Store<State> {
  private last: Promise<void> = Promise.resolve();
  private isSearching = false;
  private turn = 0;

  constructor(readonly place: PlaceTarget) {
    super({ env: null, problem: null, note: null, kept: [], seen: {}, changes: {}, replacement: null, before: null, alsoIn: 0, isEdited: false, copied: null });
  }

  private then(work: () => Promise<void>): void {
    this.last = this.last.then(work);
  }

  private attempt(work: () => Promise<void>): void {
    this.set({ note: null });
    this.then(() => work().catch((error) => this.set({ note: wordsOf(error) })));
  }

  private drop(kind: "seen" | "changes", id: string): void {
    this.set((now) => {
      const { [id]: _, ...rest } = now[kind];
      return { [kind]: rest } as Partial<State>;
    });
  }

  // Looking

  load = (): void => this.then(() => this.loadNow());

  private async loadNow(): Promise<void> {
    try {
      const env = (await api.getEnv(this.place)) as EnvPlace;
      this.set({ env, problem: null });
      if (env.is_searching) void this.searchOn();
      await this.seeAgain();
    } catch (error) {
      if (!this.get().env) this.set({ problem: isMissingRoute(error) ? Docs.updateMacForEnv : wordsOf(error) });
    }
    const kept = (await api.listKeptEnv(this.place).catch(() => null)) as KeptEnv[] | null;
    if (kept) this.set({ kept });
  }

  /** The helper still looks for names in the code. */
  private async searchOn(): Promise<void> {
    if (this.isSearching) return;
    this.isSearching = true;
    for (let time = 0; time < 60; time += 1) {
      const before = this.turn;
      const env = (await api.getEnv(this.place).catch(() => null)) as EnvPlace | null;
      if (!env) break;
      if (before === this.turn && !Object.keys(this.get().changes).length) this.set({ env });
      if (before === this.turn && !env.is_searching) break;
      await new Promise((resolve) => setTimeout(resolve, 60));
    }
    this.isSearching = false;
  }

  /** A value that is shown may be another one by now. */
  private async seeAgain(): Promise<void> {
    const rows = new Map((this.get().env?.files ?? []).flatMap(rowsOf).map((row) => [row.id, row]));
    for (const id of Object.keys(this.get().seen)) {
      const row = rows.get(id);
      if (!row || row.name.value != null || row.name.is_empty) this.drop("seen", id);
      else {
        const value = await this.valueOf(row.name.name, row.file).catch(() => null);
        if (value !== null && id in this.get().seen) this.set(({ seen }) => ({ seen: { ...seen, [id]: value } }));
      }
    }
  }

  private valueOf = async (name: string, file: string): Promise<string> => (await api.showEnvValue(this.place, file, name)).value;

  /** The value as it stands in the field, or null where it is hidden. */
  visible({ id, name }: EnvRow): string | null {
    const { changes, seen } = this.get();
    return changes[id]?.value ?? name.value ?? seen[id] ?? (name.is_empty ? "" : null);
  }

  look = (row: EnvRow): void => {
    if (row.id in this.get().seen) return this.drop("seen", row.id);
    this.attempt(async () => {
      const value = this.visible(row) ?? (await this.valueOf(row.name.name, row.file));
      this.set(({ seen }) => ({ seen: { ...seen, [row.id]: value } }));
    });
  };

  copy = (row: EnvRow): void =>
    this.attempt(async () => {
      await copySecret(this.visible(row) ?? (await this.valueOf(row.name.name, row.file)));
      this.set({ copied: row.id });
      setTimeout(() => this.set(({ copied }) => (copied === row.id ? { copied: null } : {})), 1600);
    });

  hide = (): void => this.set({ seen: {}, before: null });

  // Changing

  save = (row: EnvRow, value: string): void => this.put(row.name.name, value, row.file, row.id, { row });
  fill = (missing: MissingName, value: string): void => this.put(missing.name, value, placeOf(missing), rowId(placeOf(missing), missing.name));
  add = (name: string, value: string, file: string): void => this.put(name, value, file, rowId(file, name), { isNew: true });

  private put(name: string, value: string, file: string, id: string, { isNew = false, row }: { isNew?: boolean; row?: EnvRow } = {}): void {
    const known = row ? this.visible(row) : null;
    const change: Change = { file, name, value };
    this.set(({ changes }) => ({ changes: { ...changes, [id]: change }, note: null }));
    this.then(async () => {
      try {
        const old = row ? await this.oldValue(name, file, known) : null;
        const answer = (await api.saveEnv(this.place, { path: file, set: { [name]: value }, only_new: isNew })) as Answer;
        this.set({ before: old === null ? null : { file, name, value: old } });
        // Typed over meanwhile: that one has its own turn.
        if (this.get().changes[id] !== change) return;
        this.drop("changes", id);
        if (id in this.get().seen) this.set(({ seen }) => ({ seen: { ...seen, [id]: value } }));
        if (answer.would_change?.includes(name)) this.ask(file, [name], { value });
        this.take(answer);
      } catch (error) {
        if (this.get().changes[id] === change) this.set(({ changes }) => ({ changes: { ...changes, [id]: { ...change, problem: wordsOf(error) } } }));
      }
    });
  }

  private async oldValue(name: string, file: string, known: string | null): Promise<string | null> {
    return known === null ? this.valueOf(name, file).catch(() => null) : known || null;
  }

  private ask(file: string, all: string[], source: Replacement["source"]): void {
    const there = new Set(this.get().env?.files?.find((one) => one.path === file)?.names?.map((one) => one.name));
    this.set({ replacement: { file, names: all, risky: all.filter((name) => !there.has(name)), source } });
  }

  private take(answer: Answer): void {
    this.turn += 1;
    this.set({ alsoIn: answer.also_in?.length ?? 0, ...(answer.odd_lines?.length ? { note: Words.oddLine(answer.odd_lines[0]) } : {}) });
    if (answer.env) this.set({ env: answer.env });
    else this.load();
  }

  takeFrom = (name: string, from: string, file: string): void =>
    this.attempt(async () => this.take((await api.saveEnv(this.place, { path: file, take: { [name]: from } })) as Answer));

  useEverywhere = (name: string, file: string): void => this.attempt(async () => this.take((await api.saveEnv(this.place, { path: file, everywhere: [name] })) as Answer));

  retry = (): void => {
    for (const [id, change] of Object.entries(this.get().changes)) if (change.problem) this.put(change.name, change.value, change.file, id);
    if (!this.get().env) this.load();
  };

  remove = (row: EnvRow): void =>
    this.attempt(async () => {
      const old = await this.oldValue(row.name.name, row.file, this.visible(row));
      this.take((await api.saveEnv(this.place, { path: row.file, remove: [row.name.name] })) as Answer);
      this.drop("seen", row.id);
      this.set({ before: old === null ? null : { file: row.file, name: row.name.name, value: old } });
    });

  undo = (): void => {
    const { before } = this.get();
    if (!before) return;
    this.set({ before: null });
    this.put(before.name, before.value, before.file, rowId(before.file, before.name));
  };

  paste = (text: string, file: string): void =>
    this.attempt(async () => {
      const answer = (await api.pasteEnv(this.place, file, text)) as Answer;
      this.take(answer);
      if (answer.would_change?.length) this.ask(file, answer.would_change, { lines: text });
      else if (!answer.saved?.length && !answer.odd_lines?.length) this.set({ note: Words.nothingToPaste });
    });

  replace = (isWanted: boolean): void => {
    const { replacement } = this.get();
    this.set({ replacement: null });
    if (!replacement || !isWanted) return;
    const { file, names, source } = replacement;
    if ("lines" in source) this.attempt(async () => this.take((await api.pasteEnv(this.place, file, source.lines, names)) as Answer));
    else for (const name of names) this.put(name, source.value, file, rowId(file, name));
  };

  make = (): void =>
    this.attempt(async () => {
      await api.makeEnvFromExample(this.place);
      await this.loadNow();
    });

  putBack = (old: KeptEnv): void =>
    this.attempt(async () => {
      await api.restoreKeptEnv(old.id, this.place);
      this.set(({ kept }) => ({ kept: kept.filter((one) => one.id !== old.id) }));
      await this.loadNow();
    });
}

const works = new Map<string, EnvWork>();

export function envOf(place: PlaceTarget): EnvWork {
  const key = place.session ?? place.project!;
  if (!works.has(key)) works.set(key, new EnvWork(place));
  return works.get(key)!;
}
