import type { ReactNode } from "react";
import { sizeText } from "../../composer/lengths";
import type { IconName } from "../../Icons";
import { HGIconButton } from "../../Icons";
import { Quiet } from "../../mac";
import { canRun, forgetProblem, run, store, type Act } from "./store";
import { progressOf, subtitleOf } from "./words";
import type { Download, Model } from "./wire";

const TITLES: Record<Act["do"], string> = {
  load: "Load",
  unload: "Unload",
  cancelLoad: "Cancel",
  cancel: "Cancel",
  pause: "Pause",
  resume: "Resume",
  downloadRest: "Finish download",
  getHelper: "Download",
};
/** Only what everybody knows from a player or a browser has an icon. */
const ICONS: Partial<Record<Act["do"], IconName>> = { pause: "pause", resume: "play", downloadRest: "download", getHelper: "download" };

export function titleOf(act: Act, helperBytes = 0): string {
  const size = act.do === "getHelper" ? sizeText(helperBytes) : null;
  return size ? `Download, ${size}` : TITLES[act.do];
}

export function ActButton({ act, name, helperBytes }: { act: Act; name?: string; helperBytes?: number }) {
  const title = titleOf(act, helperBytes);
  return (
    <Quiet row tone="accent" icon={ICONS[act.do]} aria-label={name && `${title} ${name}`} disabled={!canRun(act)} onClick={() => void run(act)}>
      {title}
    </Quiet>
  );
}

export function ProgressLine({ value, className }: { value: number; className?: string }) {
  return (
    <div className={`pc-progress ${className ?? ""}`} role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(value * 100)}>
      <i style={{ width: `${value * 100}%` }} />
    </div>
  );
}

export interface RowFrameProps {
  name: string;
  subtitle: string;
  bytes: number;
  isStrong?: boolean;
  actions?: ReactNode;
  problem?: string;
  onDismiss?: () => void;
  onOpen?: () => void;
  isExpanded?: boolean;
  children?: ReactNode;
}

/** A model in a list: its name, what it is up to, its size and what can be done. */
export function RowFrame({ name, subtitle, bytes, isStrong = false, actions, problem, onDismiss, onOpen, isExpanded, children }: RowFrameProps) {
  return (
    <div className="pc-model">
      <div className="pc-model-line">
        <button type="button" className="pc-model-open" aria-expanded={isExpanded} disabled={!onOpen} onClick={onOpen}>
          <span>
            <span className={isStrong ? "is-strong" : undefined}>{name}</span>
            {subtitle && <small>{subtitle}</small>}
          </span>
          <span className="pc-model-size">{sizeText(bytes)}</span>
        </button>
        {actions && <span className="pc-model-acts">{actions}</span>}
      </div>
      {problem && (
        <div className="pc-model-problem" role="alert">
          <span>{problem}</span>
          <HGIconButton icon="close" label="Dismiss" size={16} onClick={onDismiss} />
        </div>
      )}
      {children}
    </div>
  );
}

export function ModelRow({ model, download, acts, subtitle, onOpen }: { model: Model; download?: Download; acts: Act[]; subtitle?: string; onOpen?: () => void }) {
  store.use((state) => state.busy);
  const problem = store.use((state) => state.problems[model.id]);
  const progress = progressOf(model, download);
  return (
    <RowFrame
      name={model.display_name}
      subtitle={subtitle ?? subtitleOf(model, download)}
      bytes={model.size_bytes}
      isStrong={model.state === "loaded"}
      actions={acts.length > 0 && acts.map((act) => <ActButton key={act.do} act={act} name={model.display_name} />)}
      problem={problem}
      onDismiss={() => forgetProblem(model.id)}
      onOpen={onOpen}
    >
      {progress !== null && <ProgressLine value={progress} />}
    </RowFrame>
  );
}
