import { memo, useMemo, useState, type ReactNode } from "react";
import { count } from "../../model/words";
import { HGIconButton } from "../Icons";
import { Quiet } from "../mac";
import { CodeReader, named } from "../side/codeColors";
import { Sideways, copy } from "../side/parts";
import { Linked } from "../side/spots";
import "../../styles/side.css";
import "../../styles/conversation.css";

/** A button that says for a moment that it worked. */
export function CopyButton({ text, label = "Copy", size = 16 }: { text: string | (() => string); label?: string; size?: number }) {
  const [isDone, setIsDone] = useState(false);
  return (
    <HGIconButton
      icon={isDone ? "check" : "copy"}
      label={isDone ? "Copied" : label}
      size={size}
      onClick={() => {
        copy(typeof text === "string" ? text : text());
        setIsDone(true);
        window.setTimeout(() => setIsDone(false), 1500);
      }}
    />
  );
}

/** Code the model wrote, with its language and a way to copy it. */
export const CodeBlock = memo(function CodeBlock({ language, code }: { language: string; code: string }) {
  const lines = useMemo(() => {
    const reader = new CodeReader(named(language));
    return code.split("\n").map((line) => reader.line(line));
  }, [language, code]);
  return (
    <div className="talk-code">
      <header>
        <span>{language ? language.toLowerCase() : "Code"}</span>
        <CopyButton text={code} size={14} />
      </header>
      <Sideways>
        <pre>
          {lines.map((runs, index) => (
            <span key={index}>
              {runs.map((run, at) => (run.part ? <span key={at} className={`code-${run.part}`}>{run.text}</span> : run.text))}
              {index < lines.length - 1 ? "\n" : ""}
            </span>
          ))}
        </pre>
      </Sideways>
    </div>
  );
});

/** What a command printed, or what a tool was given. It says how much more there is when it is long. */
export function OutputBox({ text, isRunning = false, isBad = false, limit = 12, wraps = false }: { text: string; isRunning?: boolean; isBad?: boolean; limit?: number; wraps?: boolean }) {
  const [showsAll, setShowsAll] = useState(false);
  const lines = text.split(/\r\n|\r|\n/);
  const isCut = !showsAll && lines.length > limit;
  // The end of an output says how it went, so that part is shown first.
  const shown = isCut ? lines.slice(-limit).join("\n") : text;
  const output: ReactNode = <pre className={wraps ? "is-wrapped" : undefined}><Linked text={shown} /></pre>;
  return (
    <div className={`talk-output${isBad ? " is-bad" : ""}`} role="group" aria-label={isRunning ? "Output so far" : "Output"}>
      {isCut && <Quiet onClick={() => setShowsAll(true)}>Show all {count(lines.length, "line")}</Quiet>}
      {wraps ? output : <Sideways>{output}</Sideways>}
    </div>
  );
}
