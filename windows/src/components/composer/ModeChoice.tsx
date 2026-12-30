import { useRef, useState, type ReactNode } from "react";
import { useApp } from "../../state/app";
import type { AgentInfo, ComposerMode, SandboxPolicy } from "../../types/hypergravity";
import { Chevron, ChoiceRow, MacLabel, Popover, SwitchRow } from "../mac";
import { ReachPicker } from "../settings/ReachPicker";
import "../../styles/settings.css";
import "../../styles/composer.css";

const MODES: Record<ComposerMode, string> = { ask: "Ask", plan: "Plan", confirm: "Confirm", auto: "Auto", bypass: "Bypass" };
const EXPLAINED: Record<ComposerMode, string> = {
  ask: "Reads and answers. Makes no changes.",
  plan: "Reads and proposes a plan first. Makes no changes.",
  confirm: "Works on your project. Asks before editing files or running commands.",
  auto: "Works on its own with automatic review.",
  bypass: "Works without asking and can read anything you can. In other apps it asks which one, and before it sends or deletes.",
};
const SANDBOXES: Array<{ policy: SandboxPolicy; title: string; note: string }> = [
  { policy: "workspace", title: "This folder only", note: "Plus standard build caches" },
  { policy: "read_only", title: "Nowhere", note: "Commands can read, not write" },
  { policy: "unrestricted", title: "Anywhere on your computer", note: "Needed for Visual Studio, Docker, and winget" },
];

export const explainMode = (mode: ComposerMode, asksForFiles: boolean): string =>
  mode === "confirm" && !asksForFiles ? "Edits files without asking. Asks before running commands." : EXPLAINED[mode];

/** A quiet word in the message box that opens a panel with choices. */
export function ChoiceButton({ title, label, width = 320, isBad = false, disabled = false, children }: {
  title: string;
  label: string;
  width?: number;
  isBad?: boolean;
  disabled?: boolean;
  children: (close: () => void) => ReactNode;
}) {
  const button = useRef<HTMLButtonElement>(null);
  const [isOpen, setIsOpen] = useState(false);
  const close = () => setIsOpen(false);
  return (
    <>
      <button
        ref={button}
        type="button"
        className={`pick-button${isBad ? " is-bad" : ""}`}
        aria-label={`${label}, ${title}`}
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        disabled={disabled}
        onClick={() => setIsOpen(!isOpen)}
      >
        <span className="pick-button-cut">{title}</span>
        <Chevron to="down" width={7} />
      </button>
      <Popover anchor={button.current} open={isOpen} onClose={close} width={width} bare label={label}>
        <div className="pick-choices">{children(close)}</div>
      </Popover>
    </>
  );
}

const isLocalAgent = (agent: AgentInfo | undefined) => !agent || agent.id === "local" || agent.kind === "api";

/** How freely it works: how far it may go alone, whether it asks before it changes a file, and where its commands may write. */
export function ModeChoice({ mode, agent, approvesFiles, sandbox, disabled, apps, onMode, onApprovesFiles, onSandbox }: {
  mode: ComposerMode;
  agent?: AgentInfo;
  approvesFiles: boolean;
  sandbox: SandboxPolicy;
  disabled?: boolean;
  /** Work in other apps, for a session that is there already. */
  apps?: (close: () => void) => ReactNode;
  onMode: (mode: ComposerMode) => void;
  onApprovesFiles: (approves: boolean) => void;
  onSandbox: (sandbox: SandboxPolicy) => void;
}) {
  const hasBypass = useApp((state) => state.status?.bypass_modes) ?? false;
  const showsSandbox = mode === "confirm" || (mode === "auto" && isLocalAgent(agent));
  const review = agent?.id === "pi" || agent?.parent_id === "pi"
    ? "Pi has no permission checks."
    : mode === "auto" && agent && !showsSandbox ? `${agent.name} reviews each step. Hypergravity takes over if needed.` : null;
  return (
    <ChoiceButton title={MODES[mode]} label="Mode" width={380} isBad={mode === "bypass"} disabled={disabled}>
      {(close) => (
        <>
          <section>
            <MacLabel>Mode</MacLabel>
            <ReachPicker
              label="Mode"
              mode={mode}
              hasBypass={hasBypass}
              onChoose={(next) => {
                if (next === "bypass") close();
                onMode(next);
              }}
            />
            <SwitchRow
              title="Ask before editing files"
              note={mode === "confirm" ? undefined : "Only applies in Confirm mode."}
              rule={false}
              isOn={!approvesFiles}
              disabled={mode !== "confirm"}
              onChange={(asks) => onApprovesFiles(!asks)}
            />
          </section>
          {apps?.(close)}
          {review && <p className="pick-choices-note">{review}</p>}
          {showsSandbox && (
            <section className="is-close">
              <MacLabel>Where commands can write</MacLabel>
              <div role="radiogroup" aria-label="Where commands can write">
                {SANDBOXES.map((one, index) => (
                  <ChoiceRow key={one.policy} title={one.title} note={one.note} isOn={sandbox === one.policy} rule={index > 0} onChoose={() => onSandbox(one.policy)} />
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </ChoiceButton>
  );
}
