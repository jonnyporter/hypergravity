import { useContext } from "react";
import { shortDuration } from "../../model/words";
import type { ToolCallItem } from "../../types/hypergravity";
import { Quiet } from "../mac";
import { DiffBox } from "../side/DiffBox";
import { AroundContext } from "./around";
import { OutputBox } from "./CodeBlock";
import { argumentsOf, askedSession, askedTask, changeOf, describeTool, readableOutput, type StepText } from "./stepWords";
import type { Step } from "./timeline";

/** What it did, in one line, with the file or the command as code. */
export function StepSentence({ text }: { text: StepText }) {
  return <span className="talk-step-words">{text.words}{text.code && <> <code>{text.code}</code></>}{text.rest}</span>;
}

/** A command in full, wrapped, so nothing of it can hide past the edge. */
export function CommandBox({ command }: { command: string }) {
  return <pre className="talk-command" aria-label="Command">{command}</pre>;
}

export function ToolDetails({ tool, showsTitle = false }: { tool: ToolCallItem; showsTitle?: boolean }) {
  const { isInReach, putBack, openAsked, openAgents } = useContext(AroundContext);
  const values = argumentsOf(tool);
  const [asked, task, output] = [askedSession(tool), askedTask(tool), readableOutput(tool)];
  const change = changeOf(tool.diff_preview);
  return (
    <div className="talk-tool">
      {showsTitle && <StepSentence text={describeTool(tool)} />}
      {asked && openAsked ? (
        <>
          <Quiet tone="accent" disabled={!isInReach} onClick={() => openAsked(asked)}>Open session</Quiet>
          {!isInReach && <small>Not connected</small>}
        </>
      ) : (
        tool.name === "helper" && openAgents && <Quiet tone="accent" onClick={() => openAgents(tool.id)}>Open in panel</Quiet>
      )}
      {task && <p>{task}</p>}
      {tool.name === "run_command" && typeof values.command === "string" && <CommandBox command={values.command} />}
      {change && <DiffBox path={typeof values.path === "string" ? values.path : "Changes"} diff={change} />}
      {output && (!change || tool.kept) && (
        <OutputBox text={output} isRunning={!change && tool.status === "running"} isBad={!change && tool.status === "error" && tool.name !== "run_command"} wraps={!change && (tool.name === "helper" || Boolean(asked))} />
      )}
      {tool.kept && putBack && <Quiet tone="ink" disabled={!isInReach} onClick={() => putBack(tool.id)}>Undo</Quiet>}
    </div>
  );
}

/** What is behind a step: what it thought, the command, the output, the changed lines. */
export function StepDetails({ step }: { step: Step }) {
  return (
    <div className="talk-details">
      {step.thoughts.map((thought) => (
        <div key={thought.id} className="talk-thought">
          {step.tools.length > 0 && <small>{thought.seconds ? `Thought for ${shortDuration(thought.seconds)}` : "Thought"}</small>}
          <p>{thought.text}</p>
        </div>
      ))}
      {step.remarks.map((remark, index) => <p key={index} className="is-ink">{remark}</p>)}
      {step.tools.map((tool) => <ToolDetails key={tool.id} tool={tool} showsTitle={step.tools.length > 1} />)}
    </div>
  );
}
