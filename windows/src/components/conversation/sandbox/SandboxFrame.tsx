import { useEffect, useRef, useState } from "react";
import { dropSandboxPage, putSandboxPage, type SandboxPage } from "../../../api/native";
import { Gate, readAsked, type AppRights, type Asked } from "./policy";

export type Reply = (message: Record<string, unknown>) => void;

/** A page in a frame of its own. Only the page of a tool server has rights, and its frame passes on what it asks. */
export function SandboxFrame({ html, rules = null, title, height, rights, onAsked, onProblem }: {
  html: string;
  rules?: string | null;
  title: string;
  height: number;
  rights?: AppRights;
  onAsked?: (asked: Exclude<Asked, { do: "answer" }>, reply: Reply) => void;
  onProblem: () => void;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [page, setPage] = useState<SandboxPage | null>(null);
  const latest = useRef({ rights, onAsked, onProblem });
  latest.current = { rights, onAsked, onProblem };

  useEffect(() => {
    let isOver = false;
    let id: string | null = null;
    putSandboxPage(html, rules).then(
      (put) => {
        id = put.id;
        if (isOver) void dropSandboxPage(id);
        else setPage(put);
      },
      () => !isOver && latest.current.onProblem()
    );
    return () => {
      isOver = true;
      setPage(null);
      if (id) void dropSandboxPage(id);
    };
  }, [html, rules]);

  useEffect(() => {
    if (!page) return;
    const gate = new Gate();
    let isReady = false;
    const reply: Reply = (message) => {
      if (isReady) frame.current?.contentWindow?.postMessage(message, "*");
    };
    const onMessage = ({ source, data }: MessageEvent) => {
      const { rights, onAsked } = latest.current;
      if (!source || source !== frame.current?.contentWindow || typeof data !== "object" || data === null) return;
      if (data.ready) isReady = true;
      if (!rights || !onAsked) return;
      // The frame says that somebody clicked. The browser must have seen it too.
      if (data.gesture && document.activeElement === frame.current && navigator.userActivation.isActive) gate.touch(performance.now());
      if (!("message" in data)) return;
      const asked = readAsked(data.message, rights, gate, performance.now());
      if (asked.do !== "answer") onAsked(asked, reply);
      else if (asked.reply) reply(asked.reply);
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [page]);

  return (
    <div className="talk-sandbox-frame" style={{ height }}>
      {page && <iframe ref={frame} title={title} src={page.address} sandbox="allow-scripts" referrerPolicy="no-referrer" />}
    </div>
  );
}
