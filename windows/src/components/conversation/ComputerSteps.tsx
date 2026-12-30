import { Fragment, useState } from "react";
import { useActiveApps } from "../../state/activeApps";
import type { ComputerStep } from "../../types/hypergravity";
import { ComputerPicture } from "../ComputerCard";
import { HGIconButton } from "../Icons";
import { MacLabel } from "../mac";
import type { LiveState } from "./live";

/** What was done in other apps during a step, each with the picture of the window if there is one. */
export function ComputerStepLines({ steps, sessionId }: { steps: ComputerStep[]; sessionId: string }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <div className="talk-computer">
      {steps.map((step, index) => {
        const picture = bestOf(step);
        const line = step.line || step.do;
        return (
          <Fragment key={step.n}>
            {step.app?.name && steps[index - 1]?.app?.id !== step.app.id && <MacLabel>{step.app.name}</MacLabel>}
            {picture ? <button type="button" aria-expanded={open === step.n} title="Image of the window" onClick={() => setOpen(open === step.n ? null : step.n)}>{line}</button> : <p>{line}</p>}
            {picture && open === step.n && <ComputerPicture sessionId={sessionId} name={picture} />}
          </Fragment>
        );
      })}
    </div>
  );
}

const bestOf = ({ pictures }: ComputerStep): string | undefined => pictures?.after ?? pictures?.before ?? pictures?.asked;

/** While an agent works in an app, or waits for something there: which one, and Stop. */
export function ComputerStrip({ live, sessionId, onStop }: { live: LiveState; sessionId: string; onStop: () => void }) {
  const isCovered = useActiveApps().some((one) => one.session === sessionId);
  const state = live.computer;
  const app = state?.app;
  if (!state || isCovered || state.waits_for === "permission" || (!(state.is_working && app) && !state.waits_for)) return null;
  return (
    <div className="talk-computer-strip">
      <span>{state.now || app?.name}</span>
      <HGIconButton icon="stop" label="Stop" onClick={onStop} />
    </div>
  );
}
