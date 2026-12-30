const AFTER_AN_AGENT = 500;
/** The person may go on typing. */
const AFTER_A_SAVE = 10_000;
/** A development server sees a change on the disk before anybody says that a step is over. */
const AHEAD = 1500;

/** Loads the page again after a change, once, and not when the development server did it itself. */
export class PreviewReloads {
  private isOn = true;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private due: { changedAt: number; at: number } | null = null;
  private hotAt = -Infinity;
  private readonly reload: () => void;

  constructor(reload: () => void) {
    this.reload = reload;
  }

  turn(isOn: boolean): void {
    this.isOn = isOn;
    if (!isOn) this.cancel();
  }

  /** A development server put the change into the page. */
  noteHot(): void {
    this.hotAt = Date.now();
  }

  noteChange(by: "agent" | "person"): void {
    if (!this.isOn) return;
    const now = Date.now();
    const at = now + (by === "agent" ? AFTER_AN_AGENT : AFTER_A_SAVE);
    if (this.due && by === "person" && this.due.at < at) return;
    this.cancel();
    this.due = { changedAt: now, at };
    this.timer = setTimeout(() => {
      const changedAt = this.due!.changedAt;
      this.due = null;
      if (this.hotAt < changedAt - AHEAD) this.reload();
    }, at - now);
  }

  cancel(): void {
    clearTimeout(this.timer);
    this.due = null;
  }
}
