import type { PlanStep } from "../../types/hypergravity";
import { names } from "../side/parts";

/** What the line above the conversation says about the plan, and "2 of 5" unless the words count already. */
export function planWords(steps: PlanStep[], focus: string | null, isWorking: boolean): { title: string; count?: string } | null {
  if (!steps.length) return focus?.trim() ? { title: focus.trim() } : null;
  const done = steps.filter((one) => one.status === "done").length;
  const now = steps.findIndex((one) => one.status === "in_progress");
  // A bare "3 of 3" beside a step that did not start reads as finished.
  if (now >= 0) return isWorking ? { title: steps[now].title, count: `${now + 1} of ${steps.length}` } : { title: `${done} of ${steps.length} done, not finished: ${steps[now].title}` };
  const next = steps.find((one) => one.status === "pending");
  if (next) return { title: `${done} of ${steps.length} done, next: ${next.title}` };
  const failed = steps.filter((one) => one.status === "failed").length;
  return failed ? { title: `${failed} of ${steps.length} ${steps.length === 1 ? "step" : "steps"} failed` } : { title: "Plan done", count: `${steps.length} of ${steps.length}` };
}

/** The plan on one line, with a segment for each step. It opens the plan beside the conversation. */
export function PlanLine({ steps, focus, isWorking, onOpen }: { steps: PlanStep[]; focus: string | null; isWorking: boolean; onOpen: () => void }) {
  const words = planWords(steps, focus, isWorking);
  if (!words) return null;
  return (
    <div className="talk-band">
      <button type="button" className="talk-plan" title="Opens the plan" onClick={onOpen}>
        {steps.length > 0 && (
          <span className="talk-plan-parts" style={{ gap: steps.length > 12 ? 2 : 4 }} aria-hidden="true">
            {steps.map((step, index) => <i key={index} className={names(`is-${step.status}`, isWorking && "is-working")} />)}
          </span>
        )}
        <span className="talk-plan-words"><span>{words.title}</span>{words.count && <small>{words.count}</small>}</span>
      </button>
    </div>
  );
}
