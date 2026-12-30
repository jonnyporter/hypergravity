import { takeStep } from "../conversation/carryOut";
import { liveOf, type LiveState } from "../conversation/live";
import type { SessionSummary, Work, WorkStep } from "../../types/hypergravity";
import { Store } from "../../state/store";
import { openSide } from "../../state/window";
import { gitOf } from "./git";

/** What every tab of the panel gets. */
export interface PanelProps {
  session: SessionSummary;
  live: LiveState;
  work: Work | null;
  /** The panel stands over the conversation, so nobody sees the row above the message box. */
  covers: boolean;
  width: number;
  /** How wide the panel can get here. */
  widest: number;
  /** The one filled button of the window stands somewhere else. */
  isQuiet: boolean;
  /** What the row above the message box offers already. */
  elsewhere: ReadonlySet<string>;
}

const OWN = {
  changes: ["push_all"],
  checks: ["fix_checks"],
  clash: ["fix_clash"],
  // What stands in the way belongs here as well, so that nobody has to look for the next step.
  main: ["land", "stop", "pull_request", "open_request", "push", "push_all", "undo_merge", "clean_up", "fix_clash", "show_clash", "fix_checks", "show_checks"],
};

/** What a page offers. `others` stand on the screen already, in the row above the message box. */
export function stepsOn(place: keyof typeof OWN, work: Work | null, others: ReadonlySet<string>): WorkStep[] {
  const steps = work ? [work.next, ...(work.also ?? [])] : [];
  return steps.filter((step): step is WorkStep => Boolean(step) && OWN[place].includes(step!.do) && !others.has(step!.do));
}

/** The step that is being carried out. */
const running = new Store<{ step: string | null }>({ step: null });

export const useRunning = () => running.use((state) => state.step);

/** Does what a button of the work offers, or goes where that is done. */
export function take(session: SessionSummary, step: WorkStep): void {
  const live = liveOf(session.id);
  running.set({ step: step.do });
  void takeStep(session, live, step, { work: live.get().work ?? session.work ?? null, goBack: () => {} }).finally(() => running.set({ step: null }));
}

/** Opens the changes with the form for a pull request below them. */
export function askForRequest(sessionId: string): void {
  gitOf(sessionId).set({ form: "pullRequest" });
  openSide("changes");
}
