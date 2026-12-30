import { api, ApiError } from "../../api/client";
import { wordsOf } from "../../state/app";
import { isWithoutProject } from "../../state/start";
import { Store } from "../../state/store";
import { askSure } from "../../state/window";
import { cloud, type CloudReceipt } from "../side/cloud";
import { canPush, canSendToCloud, CloudWords, type CloudProject, type CloudStartState } from "./cloudProject";
import { readDraft } from "./draft";

const NOTHING: CloudStartState = { project: null, isChosen: false, isBusy: false, isChecking: false, isOffline: false, isAsking: false, problem: null, opened: null };

/** Whether the next message starts here or in Claude’s cloud, and what that needs. */
export class CloudStart extends Store<CloudStartState> {
  folder = "";
  /** What was asked before something changed says nothing about after. */
  private turn = 0;

  constructor() {
    super(NOTHING);
  }

  /** Looks now and once a minute, for as long as the page is there. */
  watch(folder: string): () => void {
    if (folder !== this.folder) {
      this.turn += 1;
      this.folder = folder;
      this.set(NOTHING);
    }
    if (!folder || isWithoutProject(folder)) return () => {};
    const look = () => {
      const { isBusy, isAsking } = this.get();
      if (!document.hidden && !isBusy && !isAsking) void this.look();
    };
    look();
    const timer = window.setInterval(look, 60_000);
    document.addEventListener("visibilitychange", look);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", look);
    };
  }

  choose(): void {
    const isChosen = !this.get().isChosen;
    this.set({ isChosen, isChecking: isChosen, problem: null });
    void this.look();
  }

  async look(): Promise<void> {
    const turn = ++this.turn;
    const { isChosen, project: before } = this.get();
    try {
      const project = (await api.listCloudSessions(this.folder, isChosen)) as CloudProject;
      if (turn !== this.turn || this.get().isAsking) return;
      this.set({ project, isOffline: false, isChosen: isChosen && before?.repository === project.repository });
    } catch {
      if (turn === this.turn) this.set({ isOffline: true });
    } finally {
      if (turn === this.turn) this.set({ isChecking: false });
    }
  }

  async push(): Promise<void> {
    const { project } = this.get();
    if (!project || !canPush(this.get())) return;
    const turn = ++this.turn;
    this.set({ isBusy: true, problem: null });
    try {
      await api.pushCloud({ folder: this.folder, repository: project.repository, branch: project.branch });
    } catch (error) {
      if (turn === this.turn) this.set({ problem: wordsOf(error) || null });
    }
    if (turn !== this.turn) return;
    this.set({ isBusy: false, isChecking: true });
    await this.look();
  }

  /** `clear` takes the words out of the box once they are on their way. `isStill` says whether they are the same after the question. */
  send(text: string, { hasExtras, isStill, clear }: { hasExtras: boolean; isStill: () => boolean; clear: () => void }): void {
    const { project } = this.get();
    const { given, files } = readDraft(text);
    if (hasExtras || given.length || files.length) return this.set({ problem: CloudWords.textOnly });
    if (!project || !canSendToCloud(this.get(), text)) return;
    if (project.agreed) return void this.begin(project, text, false, clear);
    this.set({ isAsking: true });
    askSure({
      title: CloudWords.title,
      body: "",
      confirmLabel: CloudWords.start,
      facts: {
        facts: [project.repository!, project.branch!, CloudWords.stay, CloudWords.privacy],
        warning: project.warning ? CloudWords.history : null,
        undo: CloudWords.undo,
      },
      onConfirm: () => {
        this.set({ isAsking: false });
        if (isStill()) void this.begin(project, text, true, clear);
      },
      onCancel: () => this.set({ isAsking: false }),
    });
  }

  private async begin(project: CloudProject, text: string, agree: boolean, clear: () => void): Promise<void> {
    const turn = ++this.turn;
    const { folder } = this;
    this.set({ isBusy: true, problem: CloudWords.starting });
    try {
      const opened = (await api.startCloud({ folder, repository: project.repository, branch: project.branch, text, agree })) as unknown as CloudReceipt;
      cloud.set(({ rows }) => ({ rows: { ...rows, [folder]: [opened, ...(rows[folder] ?? [])] } }));
      if (turn !== this.turn) return;
      clear();
      this.set({ opened, problem: null });
    } catch (error) {
      if (turn !== this.turn) return;
      this.set({ problem: error instanceof ApiError && error.status === 409 ? wordsOf(error) : CloudWords.uncertain });
    }
    this.set({ isBusy: false });
    await this.look();
  }
}

export const cloudStart = new CloudStart();
