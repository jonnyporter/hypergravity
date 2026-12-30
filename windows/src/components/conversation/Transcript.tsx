import { memo, useContext, useMemo, type ReactNode } from "react";
import type { AgentInfo, ChatMessage, ComputerStep, Work } from "../../types/hypergravity";
import { workerWords } from "../composer/references";
import { HGIcon, HGIconButton } from "../Icons";
import type { MenuEntry } from "../mac";
import { ProblemLine } from "../mac";
import { MarkdownContent } from "../MarkdownContent";
import { copy } from "../side/parts";
import { putAwayAloud, toggleAloud, useAloud } from "./aloud";
import { AroundContext } from "./around";
import { askedIn } from "./asked";
import { HandOverLine, SentMessage, WithMenu } from "./Bubbles";
import { CopyButton } from "./CodeBlock";
import { ComputerStepLines } from "./ComputerSteps";
import type { ForkLink } from "./live";
import { quotesIn } from "./quotes";
import { StepList } from "./Steps";
import type { Item } from "./timeline";

/** What can be done with a message besides reading it. */
export interface MessageActions {
  onQuote: (message: ChatMessage) => void;
  onRestore: (messageId: string) => void;
  onShow: (messageId: string) => void;
  /** Goes on in another session from here. With `isBack` this one loses what came after. Null where that can't be done. */
  onBranch: ((messageId: string, isBack: boolean, takesFiles: boolean) => void) | null;
}

interface ItemProps extends MessageActions {
  item: Item;
  /** In its place among all messages, to name it in a menu. */
  numbers: Map<string, number>;
  seconds: Record<string, number>;
  computer: ComputerStep[];
  handover: Work["handover"];
  isLatestHandOver: boolean;
  isLastAnswer: boolean;
  /** All steps stand there, because somebody came for one of them. */
  isWhole: boolean;
  agents: AgentInfo[];
}

const branchEntries = (id: string, branch: MessageActions["onBranch"]): MenuEntry[] =>
  branch
    ? [
        "line",
        { title: "New session after this message", onChoose: () => branch(id, false, false) },
        { title: "Go back before this message", onChoose: () => branch(id, true, false) },
        { title: "Go back and restore files…", onChoose: () => branch(id, true, true) },
      ]
    : [];

/** A message or what was done. Compared by value, so that only the last one is drawn again while it writes. */
export const TranscriptItem = memo(function TranscriptItem({ item, numbers, seconds, computer, handover, isLatestHandOver, isLastAnswer, isWhole, agents, onQuote, onRestore, onShow, onBranch }: ItemProps) {
  const { sessionId } = useContext(AroundContext);
  if (item.kind === "activity") {
    const calls = new Set(item.steps.flatMap((step) => [...step.tools, ...step.subAgents.flatMap((one) => one.tools)].map((tool) => tool.id)));
    const done = computer.filter((step) => calls.has(step.call));
    const messages = [...new Set(item.steps.flatMap((step) => [...step.sources]))].filter((id) => numbers.has(id));
    return (
      <>
        <WithMenu entries={() => (onBranch ? messages.map((id) => ({ title: `Message ${numbers.get(id)}`, onChoose: () => {}, entries: branchEntries(id, onBranch).slice(1) })) : [])}>
          <StepList steps={item.steps} seconds={seconds} isWhole={isWhole} />
        </WithMenu>
        {done.length > 0 && <ComputerStepLines steps={done} sessionId={sessionId} />}
      </>
    );
  }
  const { message } = item;
  if (message.role === "assistant") {
    return (
      <WithMenu
        className="talk-answer"
        entries={() => [
          { title: "Quote", icon: "quote", onChoose: () => onQuote(message) },
          { title: "Copy answer", icon: "copy", onChoose: () => copy(message.content) },
          { title: "Read aloud", icon: "speak", onChoose: () => toggleAloud(sessionId, message.content) },
          ...branchEntries(message.id, onBranch),
        ]}
      >
        {message.worker && <small className="talk-worker">{workerWords(message.worker)}</small>}
        <MarkdownContent content={message.content} />
        {isLastAnswer && <AnswerVoice text={message.content} />}
      </WithMenu>
    );
  }
  const asked = askedIn(message);
  if (asked?.do === "hand_over") {
    return (
      <WithMenu entries={() => branchEntries(message.id, onBranch).slice(1)}>
        <HandOverLine message={message} asked={asked} handover={handover} isLatest={isLatestHandOver} agents={agents} />
      </WithMenu>
    );
  }
  return (
    <>
      <QuoteLinks text={message.content} onShow={onShow} />
      <WithMenu
        entries={() => [
          { title: "Copy message", icon: "copy", onChoose: () => copy(message.content) },
          { title: "Restore files to before this…", icon: "undo", onChoose: () => onRestore(message.id) },
          ...branchEntries(message.id, onBranch),
        ]}
      >
        <SentMessage message={message} note={message.role === "steer" ? "Sent while working" : undefined} />
      </WithMenu>
    </>
  );
});

/** Copy and read aloud, below the last answer while the pointer is over it. */
function AnswerVoice({ text }: { text: string }) {
  const { sessionId } = useContext(AroundContext);
  const { session, problem } = useAloud();
  const isReading = session === sessionId;
  return (
    <>
      <div className={`talk-answer-acts${isReading ? " is-reading" : ""}`}>
        <CopyButton text={text} label="Copy answer" size={18} />
        <HGIconButton icon={isReading ? "stop" : "speak"} label={isReading ? "Stop reading" : "Read aloud"} onClick={() => toggleAloud(sessionId, text)} />
      </div>
      {problem?.session === sessionId && <ProblemLine text={problem.text} onClose={putAwayAloud} />}
    </>
  );
}

/** The messages that this one is about. */
export function QuoteLinks({ text, onShow }: { text: string; onShow: (messageId: string) => void }) {
  const quotes = useMemo(() => quotesIn(text), [text]);
  if (!quotes.length) return null;
  return <Links>{quotes.map((quote, index) => <LinkLine key={index} icon="quote" title={quote.words.slice(0, 36)} onOpen={() => onShow(quote.message)} />)}</Links>;
}

/** Where this conversation goes on in another session, or came from. */
export function ForkLinks({ links, onOpen }: { links: ForkLink[] | undefined; onOpen: (link: ForkLink) => void }) {
  if (!links?.length) return null;
  return <>{links.map((link) => <LinkLine key={link.session_id} icon={link.parent ? "undo" : "branch"} title={link.title} onOpen={() => onOpen(link)} />)}</>;
}

const Links = ({ children }: { children: ReactNode }) => <div className="talk-links">{children}</div>;
const LinkLine = ({ icon, title, onOpen }: { icon: "quote" | "undo" | "branch"; title: string; onOpen: () => void }) => (
  <button type="button" className="talk-link" onClick={onOpen}><HGIcon name={icon} size={16} /><span>{title}</span></button>
);
