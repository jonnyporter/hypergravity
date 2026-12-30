import { useState, type ReactNode } from "react";
import { copySecret } from "../../api/native";
import type { MarkKind } from "../Icons";
import { HGIconButton, StatusMark } from "../Icons";
import { Chevron } from "../mac";
import { canRunNow, heldSteps, mayDoLine, runTime, stopLine, whenLine, whereLine, WORDS, type RuleDetail, type RuleRun, type StepRun } from "./model";
import { BackButton, BigPill, BigSwitch, Line, Link, MonoBlock, NoteBox, SectionLabel, Waiting } from "./parts";
import type { OpenRule } from "./useRuleDetail";
import { useWorkerName } from "./WorkerField";

export function RuleDetailHead({ open, onBack }: { open: OpenRule; onBack: () => void }) {
  const { rule } = open;
  return (
    <>
      <BackButton onClick={onBack} />
      {rule && (
        <>
          <h1 className="rl-title is-two" data-tauri-drag-region>
            {rule.spec?.sentence || rule.spec?.name || rule.id}
          </h1>
          <span style={{ marginInlineStart: "auto", flex: "none" }}>
            <BigSwitch label={rule.spec?.name || rule.id} isOn={rule.enabled && !rule.pausedReason} disabled={open.isBusy || !open.isReachable} onChange={(isOn) => void open.setEnabled(isOn)} />
          </span>
        </>
      )}
    </>
  );
}

export interface RuleDetailPageProps {
  open: OpenRule;
  onEdit: (rule: RuleDetail) => void;
  onOpenFile: (rule: RuleDetail) => void;
  onOpenProject: (path: string) => void;
  onDeleted: () => void;
}

export function RuleDetailPage({ open, onEdit, onOpenFile, onOpenProject, onDeleted }: RuleDetailPageProps) {
  const { rule, problem } = open;
  const [isDeleting, setIsDeleting] = useState(false);
  return (
    <div className="rl-scroll">
      <div className="rl-column rl-stack" style={{ gap: 18 }}>
        {!rule && open.isLoading && (
          <div style={{ padding: "24px 0" }}>
            <Waiting>Loading rules</Waiting>
          </div>
        )}
        {!rule && !open.isLoading && problem && (
          <>
            <p className="rl-small is-bad" role="alert">
              {problem}
            </p>
            <BigPill look="filled" style={{ alignSelf: "flex-start" }} onClick={() => void open.load()}>
              Try again
            </BigPill>
          </>
        )}
        {rule && (
          <>
            <Notices open={open} rule={rule} onOpenFile={() => onOpenFile(rule)} onOpenProject={onOpenProject} />
            <Hook open={open} rule={rule} />
            <Held open={open} steps={heldSteps(rule)} />
            {problem && (
              <div className="rl-stack" style={{ gap: 8, alignItems: "flex-start" }} role="alert">
                <p className="rl-small is-bad">{problem}</p>
                {open.isFileMissing && (
                  <Link tone="ink" strong onClick={() => void open.load()}>
                    Try again
                  </Link>
                )}
              </div>
            )}
            <div className="rl-stack" style={{ gap: 8 }}>
              <div className="rl-buttons" style={{ gap: 12 }}>
                <BigPill disabled={open.isBusy || !open.isReachable || !canRunNow(rule)} onClick={() => void open.runNow()}>
                  Run now
                </BigPill>
                <Link onClick={() => onOpenFile(rule)}>Open file</Link>
              </div>
              <div className="rl-buttons" style={{ gap: 12 }}>
                <Link icon="edit" disabled={!open.isReachable} onClick={() => onEdit(rule)}>
                  Edit
                </Link>
                {(rule.hookURL || rule.spec?.when.kind === "webhook") && (
                  <Link disabled={open.isBusy || !open.isReachable} onClick={() => void open.rotateSecret()}>
                    Rotate secret
                  </Link>
                )}
                <Link tone="bad" disabled={open.isBusy || !open.isReachable} onClick={() => setIsDeleting(true)}>
                  Delete rule
                </Link>
              </div>
            </div>
            <Line />
            {rule.spec && (
              <>
                <Parts rule={rule} />
                <Line />
              </>
            )}
            {isDeleting && (
              <>
                <Deleting
                  name={rule.spec?.name || rule.id}
                  isBusy={open.isBusy}
                  onCancel={() => setIsDeleting(false)}
                  onDelete={async (removesFile) => {
                    if (await open.remove(removesFile)) onDeleted();
                  }}
                />
                <Line />
              </>
            )}
            <History open={open} />
          </>
        )}
      </div>
    </div>
  );
}

function Notices({ open, rule, onOpenFile, onOpenProject }: { open: OpenRule; rule: RuleDetail; onOpenFile: () => void; onOpenProject: (path: string) => void }) {
  return (
    <>
      {!open.isReachable && <NoteBox>{WORDS.notReachable}</NoteBox>}
      {rule.pausedReason === "file_changed" && (
        <>
          <NoteBox>{WORDS.fileChanged}</NoteBox>
          {rule.diff && <MonoBlock>{rule.diff}</MonoBlock>}
          <BigPill style={{ alignSelf: "flex-start" }} onClick={onOpenFile}>
            Open file
          </BigPill>
        </>
      )}
      {rule.pausedReason === "disk_low" && (
        <>
          <NoteBox>{WORDS.diskLow}</NoteBox>
          {rule.projectPath && (
            <BigPill style={{ alignSelf: "flex-start" }} onClick={() => onOpenProject(rule.projectPath)}>
              Open project
            </BigPill>
          )}
        </>
      )}
      {rule.pausedReason === "failed_three_times" && <p className="rl-small is-strong is-bad">{WORDS.failedThree}</p>}
      {rule.relaySupportsHooks === false && <NoteBox>Update the relay to receive web messages.</NoteBox>}
      {rule.spec && rule.spec.who.agent !== "local" && <NoteBox>This agent reports usage after each turn, not mid-turn.</NoteBox>}
    </>
  );
}

function Hook({ open, rule }: { open: OpenRule; rule: RuleDetail }) {
  const { secret } = open;
  if (!secret && !rule.hookURL) return null;
  return (
    <>
      <div className="rl-stack" style={{ gap: 8 }}>
        {secret && <NoteBox>Shown once. Save it now.</NoteBox>}
        {(secret?.hookURL ?? rule.hookURL) && <CopyRow label="Web message address" value={(secret?.hookURL ?? rule.hookURL)!} />}
        {secret && <CopyRow label="Signing secret" value={secret.secret} />}
        {secret && <Link onClick={open.forgetSecret}>Dismiss</Link>}
      </div>
      <Line />
    </>
  );
}

function CopyRow({ label, value }: { label: string; value: string }) {
  const [isCopied, setIsCopied] = useState(false);
  const copy = async () => {
    await copySecret(value);
    setIsCopied(true);
    window.setTimeout(() => setIsCopied(false), 1500);
  };
  return (
    <div className="rl-hook">
      <div>
        <span className="rl-label">{label}</span>
        <HGIconButton icon={isCopied ? "check" : "copy"} label={isCopied ? "Copied" : "Copy"} size={16} onClick={() => void copy()} />
      </div>
      <MonoBlock>{value}</MonoBlock>
    </div>
  );
}

function Held({ open, steps }: { open: OpenRule; steps: StepRun[] }) {
  if (!steps.length) return null;
  return (
    <div className="rl-stack" style={{ gap: 14 }}>
      <SectionLabel>Needs you</SectionLabel>
      {steps.map((step, index) => {
        const isUncertain = step.state === "uncertain";
        const note = isUncertain ? WORDS.uncertain : step.error;
        return (
          <div key={step.id} className="rl-stack" style={{ gap: 14 }}>
            <div className="rl-stack" style={{ gap: 10, padding: "8px 0" }}>
              <div className="rl-item-head">
                <StatusMark kind={isUncertain ? "unfinished" : "waiting"} size={12} />
                <div className="rl-stack" style={{ gap: 1, flex: 1, minWidth: 0 }}>
                  <p className="rl-row">{step.title}</p>
                  {note && <p className="rl-label is-muted">{note}</p>}
                </div>
              </div>
              {step.preview && <MonoBlock>{step.preview}</MonoBlock>}
              {step.payloadHash && (
                <p className="rl-mono is-dim" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={step.payloadHash}>
                  Approval hash: {step.payloadHash}
                </p>
              )}
              <div className="rl-pair">
                <BigPill look={index === 0 ? "filled" : "outlined"} fills disabled={open.isBusy || (!isUncertain && !step.payloadHash)} onClick={() => void open.decide(step, isUncertain ? "mark_done" : "allow")}>
                  {isUncertain ? "Mark done" : "Allow"}
                </BigPill>
                <BigPill fills disabled={open.isBusy} onClick={() => void open.decide(step, isUncertain ? "cancel" : "deny")}>
                  {isUncertain ? "Cancel run" : "Deny"}
                </BigPill>
              </div>
              {!isUncertain && (
                <Link tone="bad" disabled={open.isBusy} onClick={() => void open.decide(step, "cancel")}>
                  Cancel run
                </Link>
              )}
            </div>
            <Line />
          </div>
        );
      })}
    </div>
  );
}

function Parts({ rule }: { rule: RuleDetail }) {
  const spec = rule.spec!;
  const worker = useWorkerName(spec.who);
  const part = (title: string, value: ReactNode) => (
    <div className="rl-part">
      <SectionLabel>{title}</SectionLabel>
      <p className="rl-small is-three">{value}</p>
    </div>
  );
  return (
    <div className="rl-stack" style={{ gap: 10 }}>
      {part("When", whenLine(spec.when))}
      {part("Project", whereLine(spec.where))}
      {part("Agent", worker)}
      {part("Permissions", mayDoLine(spec.may_do))}
      {part("Stop when", stopLine(spec.stop))}
    </div>
  );
}

function Deleting({ name, isBusy, onCancel, onDelete }: { name: string; isBusy: boolean; onCancel: () => void; onDelete: (removesFile: boolean) => void }) {
  const [removesFile, setRemovesFile] = useState(false);
  return (
    <div className="rl-stack" style={{ gap: 10 }}>
      <p className="rl-row is-strong">Delete “{name}”?</p>
      <p className="rl-small is-muted">Keeps the rule file unless you choose to remove it.</p>
      <BigSwitch isOn={removesFile} onChange={setRemovesFile}>
        <span className="rl-small">Also remove rule file</span>
      </BigSwitch>
      <div className="rl-pair">
        <BigPill fills autoFocus onClick={onCancel}>
          Cancel
        </BigPill>
        <BigPill look="removing" fills disabled={isBusy} onClick={() => onDelete(removesFile)}>
          Delete
        </BigPill>
      </div>
    </div>
  );
}

const RUN_MARKS: Record<string, MarkKind> = { pending: "working", running: "working", waiting: "waiting", succeeded: "arrived", failed: "failed" };
const STEP_MARKS: Record<string, MarkKind> = {
  pending: "working", running: "working", waiting_approval: "waiting", waiting_question: "waiting", succeeded: "arrived", failed: "failed", denied: "failed",
};

function History({ open }: { open: OpenRule }) {
  return (
    <section>
      <div style={{ paddingBottom: 8 }}>
        <SectionLabel>History</SectionLabel>
      </div>
      {open.runs.length === 0 ? (
        !open.isLoadingRuns && (
          <p className="rl-small is-muted" style={{ margin: "8px 0" }}>
            No runs yet
          </p>
        )
      ) : (
        <>
          {open.runs.map((run) => (
            <Run key={run.id} run={run} />
          ))}
          {open.hasMore && (
            <div style={{ padding: "6px 0" }}>
              <Link tone="accent" strong disabled={open.isLoadingRuns} onClick={() => void open.loadMore()}>
                Load more
              </Link>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function Run({ run }: { run: RuleRun }) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <>
      <div className="rl-stack" style={{ gap: 6 }}>
        <button type="button" className="rl-run" aria-expanded={isOpen} onClick={() => setIsOpen(!isOpen)}>
          <StatusMark kind={run.isQuiet ? "done" : (RUN_MARKS[run.state] ?? "unfinished")} size={12} />
          <span className={`rl-small is-two ${run.state === "failed" ? "is-bad" : ""}`}>
            {runTime(run.startedAt)}, {run.isQuiet ? WORDS.nothing : (run.summary ?? run.state)}
          </span>
          <Chevron to={isOpen ? "up" : "down"} width={8} />
        </button>
        {isOpen && run.steps.length === 0 && (
          <p className="rl-label" style={{ margin: "0 0 8px 22px" }}>
            No step details recorded
          </p>
        )}
        {isOpen &&
          run.steps.map((step) => (
            <div key={step.id} className="rl-step">
              <div>
                <StatusMark kind={STEP_MARKS[step.state] ?? "unfinished"} size={10} />
                <p className="rl-mono is-muted">
                  {step.stepID}, {step.kind}, {step.state}
                </p>
              </div>
              {step.error && <p className="rl-label is-bad">{step.error}</p>}
              {step.result && <MonoBlock>{step.result}</MonoBlock>}
            </div>
          ))}
      </div>
      <Line />
    </>
  );
}
