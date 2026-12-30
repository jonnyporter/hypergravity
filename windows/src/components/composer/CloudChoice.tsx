import { openUrl } from "../project/outside";
import { HGIcon, HGIconButton } from "../Icons";
import { Quiet } from "../mac";
import { canPush, cloudNotice, CloudWords, offersCloud } from "./cloudProject";
import { cloudStart } from "./cloudStart";
import "../../styles/start.css";

/** Where the next session runs. It is there only for a project that Claude’s cloud can reach. */
export function CloudChip() {
  const { project, isChosen, isBusy } = cloudStart.use((now) => now);
  if (!isChosen && !offersCloud(project)) return null;
  const [title, other] = isChosen ? [CloudWords.cloud, CloudWords.here] : [CloudWords.here, CloudWords.cloud];
  return (
    <button type="button" className="pick-button is-where" title={other} aria-label={title} aria-description={other} disabled={isBusy} onClick={() => cloudStart.choose()}>
      <HGIcon name={isChosen ? "cloud" : "pc"} size={16} />
      <span className="pick-button-cut">{title}</span>
    </button>
  );
}

/** What Claude’s cloud still needs, and what it would not see. */
export function CloudNotice() {
  const state = cloudStart.use((now) => now);
  const line = cloudNotice(state);
  if (!line) return null;
  return (
    <div className="start-cloud">
      <span role="status">{line}</span>
      {canPush(state) && <Quiet tone="accent" onClick={() => void cloudStart.push()}>Push</Quiet>}
      {state.problem === CloudWords.uncertain && <HGIconButton icon="outside" size={16} label="Open Claude" onClick={() => openUrl("https://claude.ai/code")} />}
    </div>
  );
}
