import { Fragment, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { number } from "../../model/words";
import { showSession, useWindow, win } from "../../state/window";
import type { ChatMessage } from "../../types/hypergravity";
import { OutputBox } from "../conversation/CodeBlock";
import { liveOf, useLive } from "../conversation/live";
import { ProviderMark } from "../conversation/ProviderMark";
import { argumentsOf, askedTask, describeTool, helperLabel, plainText, readableOutput } from "../conversation/stepWords";
import { HGDiscButton, HGIcon, HGIconButton, HGMark } from "../Icons";
import { Chevron, Quiet, Rule } from "../mac";
import { MarkdownContent } from "../MarkdownContent";
import { agentsOf, providerId, providerName, providersOf, teamsOf, type AgentEntry, type SwarmWorker, type Team, type TeamNote, type TeamSeat } from "./agentsWork";
import type { PanelProps } from "./context";
import { names } from "./parts";
import { openSpot } from "./spots";
import { AgentBoard, Agents as Words, Docs, Helpers, List, Screen, Summary } from "./words";

const choose = (agent: string | null) => win.set({ agent });
const openInMain = (session: string) => showSession(session);

/** The agents that this session asked for help: all of them, or one with what it did and a way to talk to it. */
export function Agents({ session, live }: PanelProps) {
  const entries = agentsOf(live.messages, session.agent_id ?? "");
  const chosen = useWindow((state) => state.agent);
  const entry = chosen ? entries.find((one) => one.id === chosen || one.session === chosen || one.workers.some((worker) => worker.id === chosen)) : undefined;
  if (entry) return <Detail key={chosen} sessionId={session.id} entry={entry} worker={entry.workers.find((one) => one.id === chosen)} />;
  if (chosen) {
    return (
      <div className="side-agents">
        <header className="side-agent-head">
          {entries.length > 0 && <HGIconButton icon="back" label={AgentBoard.back} onClick={() => choose(null)} />}
          <ProviderMark provider={providerId(session.agent_id)} size={15} />
          <div><h2>{Words.name}</h2></div>
          <Quiet row tone="accent" onClick={() => openInMain(chosen)}>{Helpers.openInMain}</Quiet>
        </header>
        <Rule />
        <Chat key={chosen} sessionId={chosen} />
      </div>
    );
  }
  if (!entries.length) return <p className="side-empty">{Screen.labelOtherAgent}</p>;
  return <All entries={entries} />;
}

function All({ entries }: { entries: AgentEntry[] }) {
  const titleOf = (one: AgentEntry) => one.swarmTitle ?? Helpers.swarm;
  const swarms = entries.filter((one) => one.isSwarm);
  const others = entries.filter((one) => !one.isSwarm && !one.seat);
  const [active, total] = [entries.reduce((sum, one) => sum + one.active, 0), entries.reduce((sum, one) => sum + one.total, 0)];
  return (
    <div className="side-agents">
      {(swarms.length > 0 || others.length > 0) && (
        <>
          <header className="side-agents-sum">
            {active > 0 && <HGMark kind="working" size={20} />}
            <strong>{active > 0 ? Helpers.workingTotal(active, total) : Helpers.count(total)}</strong>
            {providersOf(entries).map((one) => (
              <span key={one.id}>
                <ProviderMark provider={one.id} size={12} />
                {one.words}
              </span>
            ))}
          </header>
          <Rule />
        </>
      )}
      <div className="side-agents-scroll">
        {teamsOf(entries).map((team) => (
          <Fragment key={team.id}>
            <TeamBoard team={team} />
            <Rule />
          </Fragment>
        ))}
        {[...new Set(swarms.map(titleOf))].sort().map((title) => (
          <Swarm key={title} title={title} entries={swarms.filter((one) => titleOf(one) === title)} />
        ))}
        {others.length > 0 && swarms.length > 0 && <p className="side-agents-label">{Helpers.agents}</p>}
        {others.map((one, index) => (
          <Fragment key={one.id}>
            {index > 0 && <Rule />}
            <Entry entry={one} />
          </Fragment>
        ))}
      </div>
    </div>
  );
}

function Swarm({ title, entries }: { title: string; entries: AgentEntry[] }) {
  const active = entries.reduce((sum, one) => sum + one.active, 0);
  const total = entries.reduce((sum, one) => sum + one.workers.length, 0);
  return (
    <section>
      <header className="side-swarm-head">
        <HGMark kind={active > 0 ? "working" : "arrived"} size={20} />
        <strong>{title}</strong>
        <span>{active > 0 ? Helpers.workingOf(active, total) : Helpers.workers(total)}</span>
      </header>
      {entries.flatMap((entry) =>
        entry.workers.map((worker) => (
          <Fragment key={worker.id}>
            <Rule />
            <button type="button" className="side-agent" onClick={() => choose(worker.id)}>
              <HGMark kind={worker.status} size={20} />
              <ProviderMark provider={entry.provider} size={15} />
              <span>
                <span className="side-agent-facts">
                  <strong>{worker.name}</strong>
                  <small>{providerName(entry.provider)}</small>
                  {worker.model && <small className="is-model">{worker.model}</small>}
                </span>
                {worker.task && <span className="side-agent-task">{worker.task}</span>}
              </span>
            </button>
          </Fragment>
        )),
      )}
      <Rule />
    </section>
  );
}

function Entry({ entry }: { entry: AgentEntry }) {
  return (
    <button type="button" className="side-agent is-tall" onClick={() => choose(entry.session ?? entry.id)}>
      <HGMark kind={entry.status} size={20} />
      <ProviderMark provider={entry.provider} size={15} />
      <span>
        <strong>{entry.title}</strong>
        <span className="side-agent-facts">
          <small>{entry.model ?? providerName(entry.provider)}</small>
          {entry.session && <small className="is-open">{Helpers.interactive}</small>}
          {entry.children.length > 0 && <small>{Helpers.followUps(entry.children.length)}</small>}
        </span>
        {entry.task && <span className="side-agent-task">{entry.task}</span>}
      </span>
    </button>
  );
}

// A team

function TeamBoard({ team }: { team: Team }) {
  const [first] = team.members;
  const isOneModel = team.members.every(({ entry }) => entry.modelLabel === first.entry.modelLabel && entry.provider === first.entry.provider);
  return (
    <section className="side-team">
      <header>
        <div className="side-team-line">
          <h2>
            <HGIcon name={team.isSeparate ? "branch" : "eye"} size={16} color="var(--hg-muted)" />
            {team.isSeparate ? AgentBoard.copies : AgentBoard.review}
          </h2>
          <span>{team.progress}</span>
        </div>
        {(isOneModel || team.isReadOnly !== null) && (
          <div className="side-team-line">
            {isOneModel && <ModelLabel entry={first.entry} />}
            {team.isReadOnly !== null && (
              <span className="side-team-model">
                <HGIcon name={team.isReadOnly ? "eye" : "edit"} size={14} color="var(--hg-muted)" />
                {team.isReadOnly ? Helpers.reader : AgentBoard.editing}
              </span>
            )}
          </div>
        )}
        {team.decision && <p className={team.needsReview ? "is-bad" : undefined}>{team.decision}</p>}
        {team.combined && <Quiet tone="accent" icon="changes" onClick={() => openInMain(team.combined!)}>{Helpers.reviewCopy}</Quiet>}
      </header>
      {team.members.map(({ entry, seat }) => (
        <Fragment key={entry.id}>
          <Rule />
          <Member entry={entry} seat={seat} showsModel={!isOneModel} showsAccess={team.isSeparate && team.isReadOnly === null} />
        </Fragment>
      ))}
      {team.notes.length > 0 && (
        <>
          <Rule />
          <Notes notes={team.notes} />
        </>
      )}
    </section>
  );
}

function ModelLabel({ entry }: { entry: AgentEntry }) {
  return (
    <span className="side-team-model">
      <ProviderMark provider={entry.provider} size={14} />
      {entry.modelLabel}
    </span>
  );
}

function Member({ entry, seat, showsModel, showsAccess }: { entry: AgentEntry; seat: TeamSeat; showsModel: boolean; showsAccess: boolean }) {
  const isBad = Boolean(seat.problem) || seat.conflicts.length > 0;
  const facts = [
    seat.files.length > 0 && !seat.conflicts.length && (
      <span key="files" className="side-member-files">
        <HGIcon name="file" size={14} color="var(--hg-muted)" />
        <code>{seat.files.join(", ")}</code>
      </span>
    ),
    showsAccess && <span key="access">{seat.isReadOnly ? Helpers.reader : AgentBoard.editing}</span>,
    seat.after.length > 0 && <span key="after">{Helpers.after(seat.after.join(", "))}</span>,
  ].filter(Boolean);
  return (
    <button type="button" className="side-member" onClick={() => choose(entry.session ?? entry.id)}>
      <span className="side-member-number" aria-label={AgentBoard.agent(seat.owner)}>{seat.owner}</span>
      <span className="side-member-words">
        <span className="side-team-line">
          <strong>{entry.title}</strong>
          <span className={names("side-member-state", isBad ? "is-bad" : entry.status === "working" && "is-working")}>
            <HGMark kind={entry.status} size={14} aria-hidden />
            {entry.phase}
          </span>
        </span>
        {showsModel && <ModelLabel entry={entry} />}
        {seat.summary && <span className={names("side-member-summary", isBad ? "is-bad" : seat.result && "is-result")}>{seat.summary}</span>}
        {facts.length > 0 && <span className="side-member-facts">{facts}</span>}
      </span>
      <Chevron to="forward" width={5} />
    </button>
  );
}

const NEWEST = 3;

function Notes({ notes }: { notes: TeamNote[] }) {
  const [showsEarlier, setShowsEarlier] = useState(false);
  const hidden = Math.max(0, notes.length - NEWEST);
  return (
    <div className="side-team-notes">
      <h3>
        <HGIcon name="talk" size={16} color="var(--hg-muted)" />
        {Helpers.notes}
        <span>{number(notes.length)}</span>
      </h3>
      {hidden > 0 && <Quiet tone="accent" onClick={() => setShowsEarlier(!showsEarlier)}>{showsEarlier ? AgentBoard.latest : AgentBoard.earlier(hidden)}</Quiet>}
      {notes.slice(showsEarlier ? 0 : hidden).map((note) => (
        <Note key={note.id} note={note} />
      ))}
    </div>
  );
}

function Note({ note }: { note: TeamNote }) {
  const [isWhole, setIsWhole] = useState(false);
  const isLong = note.text.length > 220 || note.text.split("\n").length > 4;
  return (
    <div className={names("side-team-note", note.isChallenge && "is-challenge")}>
      {note.from && (
        <p className="side-team-route" aria-label={AgentBoard.route(note.from, note.to)}>
          <strong>{note.from}</strong> <span>→</span> {note.to}
        </p>
      )}
      {note.isChallenge && <p className="side-team-challenge">{AgentBoard.challenge}</p>}
      <p className={isLong && !isWhole ? "is-cut" : undefined}>{note.text}</p>
      {isLong && <Quiet tone="accent" onClick={() => setIsWhole(!isWhole)}>{isWhole ? Summary.less : Docs.showMore}</Quiet>}
    </div>
  );
}

// One agent

function Detail({ sessionId, entry, worker }: { sessionId: string; entry: AgentEntry; worker?: SwarmWorker }) {
  const title = worker?.name ?? entry.title;
  const model = worker?.model ?? entry.modelLabel;
  const { seat, session } = entry;
  const task = worker?.task ?? entry.task;
  const children = worker ? entry.children.filter((one) => one.helper_name === worker.name || argumentsOf(one).agent === worker.name) : entry.children;
  const result = seat ? null : readableOutput(entry.helper);
  return (
    <div className="side-agents">
      <header className="side-agent-head">
        <HGIconButton icon="back" label={AgentBoard.back} onClick={() => choose(null)} />
        <HGMark kind={worker?.status ?? entry.status} size={20} />
        <ProviderMark provider={entry.provider} size={15} />
        <div>
          <h2>{title}</h2>
          {model !== title && <p>{model}</p>}
        </div>
        {session && <Quiet row tone="accent" onClick={() => openInMain(session)}>{Helpers.openInMain}</Quiet>}
      </header>
      <Rule />
      {seat && (
        <>
          <SeatDetails seat={seat} phase={entry.phase} hasChat={Boolean(session)} />
          <Rule />
        </>
      )}
      {session ? (
        <Chat sessionId={session} />
      ) : (
        <>
          <div className="side-agents-scroll side-agent-work">
            {task && !seat && (
              <Block title={Helpers.task}>
                <p>{task}</p>
              </Block>
            )}
            {children.length > 0 && (
              <Block title={Helpers.activity}>
                {children.map((child) => {
                  const [asked, output] = [askedTask(child), readableOutput(child)];
                  return (
                    <div key={child.id} className="side-agent-child">
                      <strong>{helperLabel(child) ?? plainText(describeTool(child))}</strong>
                      {asked && <p>{asked}</p>}
                      {output && <OutputBox text={output} isRunning={child.status === "running"} isBad={child.status === "error"} wraps />}
                    </div>
                  );
                })}
              </Block>
            )}
            {result && (
              <Block title={Helpers.result}>
                <OutputBox text={result} isRunning={entry.helper.status === "running"} isBad={entry.helper.status === "error"} wraps />
              </Block>
            )}
          </div>
          <Rule />
          <Say
            placeholder={Helpers.askParent(title)}
            onSend={(words) => liveOf(sessionId).send({ content: entry.isSwarm ? `@${title} ${words}` : `Message ${title}: ${words}`, images: [] })}
          />
        </>
      )}
    </div>
  );
}

function Block({ title, isBad = false, children }: { title: string; isBad?: boolean; children: ReactNode }) {
  return (
    <section className="side-agent-block">
      <h3 className={isBad ? "is-bad" : undefined}>{title}</h3>
      {children}
    </section>
  );
}

/** Everything that is known of one seat of a team. */
function SeatDetails({ seat, phase, hasChat }: { seat: TeamSeat; phase: string; hasChat: boolean }) {
  const [isOpen, setIsOpen] = useState(true);
  const blocks: Array<[string, string]> = [
    [Helpers.result, seat.result],
    [Helpers.task, seat.assignment],
    [Helpers.overlap, seat.conflicts.join("\n")],
    [Helpers.peerReview, seat.review],
    [Helpers.response, seat.reply],
    [Helpers.changedFiles, seat.files.join("\n")],
    [Helpers.notes, seat.notes.join("\n\n")],
    [Helpers.access, seat.access],
    [Helpers.selection, seat.selection],
    [Helpers.metadata, [seat.reported, seat.usage].filter(Boolean).join("\n")],
  ];
  const isPickable = seat.isSeparate && seat.session && seat.files.length > 0 && seat.decision;
  return (
    <div className="side-seat">
      <button type="button" aria-expanded={isOpen} onClick={() => setIsOpen(!isOpen)}>
        <Chevron to={isOpen ? "down" : "forward"} width={isOpen ? 8 : 5} />
        {seat.after.length ? `${phase}, ${Helpers.after(seat.after.join(", "))}` : phase}
      </button>
      {isOpen && (
        <div className="side-seat-blocks" style={{ maxHeight: hasChat ? 285 : 393 }}>
          {blocks.map(([title, words]) => words && <Block key={title} title={title} isBad={title === Helpers.overlap}><p>{words}</p></Block>)}
        </div>
      )}
      {seat.problem && <p className="is-bad">{seat.problem}</p>}
      {seat.decision && (
        <>
          <Rule />
          <p>{seat.decision}</p>
        </>
      )}
      {seat.combined ? (
        <Quiet row tone="accent" onClick={() => openInMain(seat.combined)}>{Helpers.reviewCopy}</Quiet>
      ) : (
        isPickable && <Quiet row tone="accent" onClick={() => openInMain(seat.session)}>{Helpers.pickCopy}</Quiet>
      )}
    </div>
  );
}

// Talking to it

/** The conversation of the agent itself, in short. */
function Chat({ sessionId }: { sessionId: string }) {
  const [live, state] = useLive(sessionId);
  const box = useRef<HTMLDivElement>(null);
  const isAtEnd = useRef(true);
  const isWorking = state.state !== "idle";
  const said = state.messages.filter((one) => one.role !== "tool" && (one.content.trim() || one.tool_calls?.length));
  useLayoutEffect(() => {
    if (isAtEnd.current && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [state.messages]);
  useEffect(() => void live.load(), [live]);
  return (
    <>
      {(state.approvals.length > 0 || state.questions.length > 0) && (
        <>
          <div className="side-agent-waits">
            <HGMark kind="waiting" size={20} />
            <strong>{List.needsYou}</strong>
            <Quiet row tone="accent" onClick={() => openInMain(sessionId)}>{Helpers.openInMain}</Quiet>
          </div>
          <Rule />
        </>
      )}
      <div
        ref={box}
        className="side-agents-scroll side-agent-chat"
        onScroll={({ currentTarget: { scrollHeight, scrollTop, clientHeight } }) => (isAtEnd.current = scrollHeight - scrollTop - clientHeight < 60)}
      >
        {said.length === 0 && isWorking && (
          <p className="side-agent-busy">
            <HGMark kind="working" size={20} />
            {Helpers.working}
          </p>
        )}
        {said.map((message) => (
          <Said key={message.id} message={message} />
        ))}
        {state.problem && <p className="is-bad">{state.problem}</p>}
      </div>
      <Rule />
      <Say
        placeholder={Helpers.chat}
        label={isWorking ? Helpers.queue : Helpers.send}
        onSend={(words) => live.send({ content: words, images: [] })}
        onStop={isWorking ? () => live.stop() : undefined}
      />
    </>
  );
}

function Said({ message }: { message: ChatMessage }) {
  const words = message.content.trim();
  const steps = message.tool_calls?.length ?? 0;
  const isOwn = message.role === "user" || message.role === "steer";
  return (
    <div className={names("side-agent-said", isOwn && "is-own")}>
      <h3>{isOwn ? Helpers.you : Helpers.agent}</h3>
      {words && (message.role === "assistant" ? <MarkdownContent content={words} onOpenFile={(path, line) => openSpot({ path, line })} /> : <p>{words}</p>)}
      {steps > 0 && <small>{Helpers.steps(steps)}</small>}
    </div>
  );
}

function Say({ placeholder, label = Helpers.send, onSend, onStop }: { placeholder: string; label?: string; onSend: (words: string) => Promise<boolean>; onStop?: () => void }) {
  const [words, setWords] = useState("");
  const [isSending, setIsSending] = useState(false);
  const send = async () => {
    const said = words.trim();
    if (!said || isSending) return;
    setWords("");
    setIsSending(true);
    const arrived = await onSend(said).finally(() => setIsSending(false));
    // What didn't arrive isn't lost.
    if (!arrived) setWords((now) => now || said);
  };
  return (
    <form
      className="side-say"
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      <input value={words} placeholder={placeholder} aria-label={placeholder} autoComplete="off" onChange={(event) => setWords(event.target.value)} />
      {onStop && <HGIconButton type="button" icon="stop" label={Screen.labelStop} onClick={onStop} />}
      <HGDiscButton type="submit" icon="send" label={label} disabled={!words.trim() || isSending} />
    </form>
  );
}
