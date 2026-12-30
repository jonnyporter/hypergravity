import { api } from "../../api/client";
import { wordsOf } from "../../state/app";
import { Store } from "../../state/store";
import { readSpace, type Space } from "./model";
import { explained, isMissingRoute } from "./work";

export interface SpaceState {
  isKnown: boolean;
  hasLoaded: boolean;
  isMeasuring: boolean;
  isClearing: boolean;
  space: Space | null;
  problem: string | null;
  notice: string | null;
}

/** What the copies of a project take up on this PC, from `ProjectExtrasWork`. */
export class SpaceWork {
  private store = new Store<SpaceState>({ isKnown: true, hasLoaded: false, isMeasuring: false, isClearing: false, space: null, problem: null, notice: null });
  readonly get = this.store.get;
  readonly use = this.store.use;
  private set = this.store.set;
  private readings = 0;

  constructor(readonly path: string) {}

  load = async (): Promise<void> => {
    const reading = ++this.readings;
    this.set({ isMeasuring: true });
    try {
      const space = readSpace(await api.getProjectSpace(this.path));
      if (reading === this.readings) this.set({ space, problem: null, hasLoaded: true });
    } catch (error) {
      if (reading === this.readings) this.fail(error);
    } finally {
      if (reading === this.readings) this.set({ isMeasuring: false });
    }
  };

  private fail(error: unknown): void {
    if (isMissingRoute(error)) this.set({ isKnown: false, space: null, problem: null });
    else this.set({ problem: wordsOf(error), hasLoaded: true });
  }

  clear = async (folders: string[]): Promise<void> => {
    if (this.get().isClearing || folders.length === 0) return;
    this.set({ isClearing: true, problem: null, notice: null });
    const body = { path: this.path, folders, confirm: true };
    try {
      const answer = await explained("Delete folders", { method: "POST", path: "/api/project/space/clear", body }, (code) => api.clearProjectSpace(body, code), true);
      if (!answer) return;
      this.set({ notice: typeof answer.line === "string" && answer.line ? answer.line : null });
      await this.load();
    } catch (error) {
      this.fail(error);
    } finally {
      this.set({ isClearing: false });
    }
  };

  dismissNotice = (): void => this.set({ notice: null });
}
