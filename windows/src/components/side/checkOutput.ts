import { useEffect, useState } from "react";
import { ManagedSocket } from "../../api/ws";

interface Block {
  /** Stays the same when the beginning is dropped. */
  id: number;
  text: string;
  lines: number;
  /** What comes next takes the place of the last line, unless it goes on to a new one. */
  startsOver: boolean;
}

export type Printed = Record<string, Block[]>;

const BLOCK_LINES = 40;
/** The end is what one wants to see, so the beginning goes first. */
const MOST_BLOCKS = 100;

/**
 * Programs draw rules and push numbers to the right for 80 columns. In a box half as wide that
 * breaks every line in two, so long rows of the same sign and wide gaps get short.
 */
function tidyLine(line: string): string {
  if (line.length <= 44) return line;
  return line.replace(/([=\-_*#~])\1{8,}/g, "$1$1$1").replace(/(?!^) {4,}/g, "  ");
}

export const tidy = (text: string) => text.split("\n").map(tidyLine).join("\n");

const lastLine = (text: string) => text.lastIndexOf("\n") + 1;

/** A line that starts over, such as a progress bar, takes the place of what it said before. */
export function adding(text: string, old: Block[]): Block[] {
  const blocks = old.slice(0, -1);
  let last: Block = { ...(old.at(-1) ?? { id: 0, text: "", lines: 1, startsOver: false }) };
  for (const part of text.replace(/\r\n/g, "\n").split(/(\r|\n)/)) {
    if (part === "\r") last.startsOver = true;
    else if (part === "\n") {
      const start = lastLine(last.text);
      last = { ...last, startsOver: false, text: last.text.slice(0, start) + tidyLine(last.text.slice(start)) };
      if (last.lines >= BLOCK_LINES) {
        blocks.push(last);
        last = { id: last.id + 1, text: "", lines: 1, startsOver: false };
      } else {
        last = { ...last, text: `${last.text}\n`, lines: last.lines + 1 };
      }
    } else if (part) {
      last = { ...last, startsOver: false, text: (last.startsOver ? last.text.slice(0, lastLine(last.text)) : last.text) + part };
    }
  }
  return [...blocks, last].slice(-MOST_BLOCKS);
}

/** What the checks of a session print while they run, by the name of the check. */
export function useCheckOutput(session: string): { printed: Printed; latest: string | null } {
  const [heard, setHeard] = useState<{ printed: Printed; latest: string | null }>({ printed: {}, latest: null });
  useEffect(() => {
    let waiting: Array<{ check: string; text: string }> = [];
    let timer = 0;
    const show = () => {
      timer = 0;
      const news = waiting;
      waiting = [];
      setHeard((old) => {
        const printed = { ...old.printed };
        for (const { check, text } of news) printed[check] = adding(text, printed[check] ?? []);
        return { printed, latest: news.at(-1)?.check ?? old.latest };
      });
    };
    const socket = new ManagedSocket(
      { kind: "session", id: session },
      {
        onMessage: (raw) => {
          if (!raw.includes('"check_output"')) return;
          const event = JSON.parse(raw) as { type: string; check?: string; text?: string };
          if (event.type !== "check_output" || !event.text) return;
          waiting.push({ check: event.check ?? "", text: event.text });
          timer ||= window.setTimeout(show, 80);
        },
      }
    );
    return () => {
      clearTimeout(timer);
      socket.close();
    };
  }, [session]);
  return heard;
}
