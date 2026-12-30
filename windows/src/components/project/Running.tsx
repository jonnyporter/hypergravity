import { shortDuration } from "../../model/words";
import { HGIcon, type IconName } from "../Icons";
import { Rule } from "../mac";
import type { Picture, Program } from "./model";
import { openFile, openUrl, pagePath, portUrl } from "./outside";
import { Problem, SectionLabel, WorkLine } from "./parts";
import type { ProjectState, ProjectWork } from "./work";

/** Quiet words with a sign before them. */
function SignButton({ icon, title, tone, disabled, onClick }: { icon: IconName; title: string; tone?: "bad"; disabled?: boolean; onClick: () => void }) {
  return (
    <button type="button" className={`project-quiet ${tone ? `is-${tone}` : ""}`} disabled={disabled} onClick={onClick}>
      <HGIcon name={icon} size={16} />
      {title}
    </button>
  );
}

const portsOf = (program: Program) => [...new Set(program.ports)].flatMap((port) => ({ port, url: portUrl(port) })).filter((one): one is { port: number; url: string } => one.url !== null);

function ProgramRow({ program, state, work, isReadOnly }: { program: Program; state: ProjectState; work: ProjectWork; isReadOnly: boolean }) {
  const isStopping = state.stopping.has(program.id);
  const needsForce = state.needsForce.has(program.id);
  const notice = state.notices[program.id];
  const links = portsOf(program);
  const isStacked = links.length > 1;
  const { ports } = program;
  const meta = [
    program.repo,
    ports.length === 1 ? `port ${ports[0]}` : ports.length > 1 ? `ports ${ports.join(", ")}` : null,
    `PID ${program.pid}`,
    program.seconds > 0 ? shortDuration(program.seconds) : null,
  ];
  const buttons = (
    <div className="project-program-buttons">
      {links.map(({ port, url }) => (
        <SignButton key={port} icon="outside" title={isStacked ? `Open ${port}` : "Open"} onClick={() => openUrl(url)} />
      ))}
      <SignButton
        icon="stop"
        title={isStopping ? "Stopping" : needsForce ? "Force stop" : "Stop"}
        tone={needsForce ? "bad" : undefined}
        disabled={isStopping || isReadOnly}
        onClick={() => void work.stop(program, needsForce)}
      />
    </div>
  );
  return (
    <div className="project-program">
      <WorkLine title={program.name} note={meta.filter(Boolean).join(", ")} isStrong>
        {!isStacked && buttons}
      </WorkLine>
      {program.command && <code>{program.command}</code>}
      {isStacked && buttons}
      {program.note && <p className={program.runsAway || program.isLeftOver ? "is-bad" : ""}>{program.note}</p>}
      {notice && <p role="status">{notice}</p>}
    </div>
  );
}

/** The programs that work on this project now, and the pages that lie at its top. */
export function Running({ picture, state, work, isReadOnly }: { picture: Picture; state: ProjectState; work: ProjectWork; isReadOnly: boolean }) {
  const { programs, runningProblem } = picture;
  const pages = picture.webPages.flatMap((name) => ({ name, path: pagePath(picture.path, name) })).filter((one): one is { name: string; path: string } => one.path !== null);
  const hasPrograms = programs.length > 0 || runningProblem !== null;
  if (!hasPrograms && pages.length === 0) return null;
  return (
    <section className="project-section">
      {hasPrograms && (
        <>
          <SectionLabel>Running</SectionLabel>
          {runningProblem && <Problem text={runningProblem} />}
          <div className="project-rows">
            {programs.map((program) => (
              <ProgramRow key={program.id} program={program} state={state} work={work} isReadOnly={isReadOnly} />
            ))}
          </div>
          <Rule />
        </>
      )}
      {pages.length > 0 && (
        <div style={{ paddingTop: programs.length > 0 ? 16 : 0 }}>
          <SectionLabel>Pages</SectionLabel>
          <div className="project-rows">
            {pages.map(({ name, path }) => (
              <WorkLine key={name} title={name}>
                <SignButton icon="outside" title="Open" onClick={() => openFile(path)} />
              </WorkLine>
            ))}
          </div>
          <Rule />
        </div>
      )}
    </section>
  );
}
