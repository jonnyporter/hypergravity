import { useContext, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { api, openExternalUrl } from "../../../api/client";
import { useApp, wordsOf } from "../../../state/app";
import { draftOf, putDraftOf } from "../../../state/drafts";
import { Store } from "../../../state/store";
import { editDraft, readDraft } from "../../composer/draft";
import { HGIconButton, HGMark } from "../../Icons";
import { Pill, Quiet, Rule, Sheet } from "../../mac";
import { Docs } from "../../side/words";
import { AroundContext } from "../around";
import { SandboxFrame, type Reply } from "./SandboxFrame";
import { LARGEST_PAGE, appended, bytesOf, errorReply, resultReply, type AppReference, type AppRights, type Asked } from "./policy";
import "../../../styles/sandbox.css";

/** A page runs for as long as it stands here. The one that was looked at longest ago makes room. */
const running = new Store<{ ids: string[] }>({ ids: [] });
const MOST_RUNNING = 4;
const run = (id: string) => running.set(({ ids }) => ({ ids: [...ids.filter((one) => one !== id), id].slice(-MOST_RUNNING) }));
const end = (id: string) => running.set(({ ids }) => ({ ids: ids.filter((one) => one !== id) }));

/** Something that lasts longer than a moment. */
function useLate(time = 400): boolean {
  const [isLate, setLate] = useState(false);
  useEffect(() => {
    const wait = window.setTimeout(() => setLate(true), time);
    return () => window.clearTimeout(wait);
  }, []);
  return isLate;
}

export function LoadingPreview() {
  const isLate = useLate();
  return (
    <span className="talk-sandbox-note">
      {isLate && <HGMark kind="working" size={16} />}
      {Docs.loadingPreview}
    </span>
  );
}

export function OpenLinkSheet({ link, onClose }: { link: { url: string; host: string } | null; onClose: () => void }) {
  if (!link) return null;
  const title = `Open ${link.host} in your browser?`;
  return createPortal(
    <Sheet open onClose={onClose} width={420} padding={26} label={title}>
      <div className="mac-ask">
        <h2 className="talk-sandbox-ask">{title}</h2>
        <div className="mac-ask-answers">
          <Pill autoFocus onClick={onClose}>Cancel</Pill>
          <Pill filled onClick={() => { onClose(); void openExternalUrl(link.url).catch(() => {}); }}>Open link</Pill>
        </div>
      </div>
    </Sheet>,
    document.body
  );
}

function DraftSheet({ onReplace, onAppend, onClose }: { onReplace: () => void; onAppend: () => void; onClose: () => void }) {
  return createPortal(
    <Sheet open onClose={onClose} width={460} padding={26} label="Replace your unsent draft?">
      <div className="mac-ask">
        <h2>Replace your unsent draft?</h2>
        <p className="talk-sandbox-explained">Your draft won’t change unless you replace it or append to it.</p>
        <div className="mac-ask-answers">
          <Pill autoFocus onClick={onClose}>Cancel</Pill>
          <Pill onClick={onReplace}>Replace draft</Pill>
          <Pill filled onClick={onAppend}>Append</Pill>
        </div>
      </div>
    </Sheet>,
    document.body
  );
}

/** A page or a drawing out of an answer, or the page of a tool, which may also ask for something. */
export function AppCard({ title, html, rules, app }: {
  title?: string | null;
  html: string;
  rules?: string | null;
  app?: { uri: string; rights: AppRights };
}) {
  const { sessionId } = useContext(AroundContext);
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const isRunning = running.use(({ ids }) => ids.includes(id));
  const [isLarge, setIsLarge] = useState(false);
  const [isRefused, setIsRefused] = useState(false);
  const [link, setLink] = useState<{ url: string; host: string } | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const [waiting, setWaiting] = useState<Array<{ key: number; tool: string }>>([]);
  const [problem, setProblem] = useState<string | null>(null);
  const isTooLarge = bytesOf(html) > LARGEST_PAGE;
  const name = title?.trim() || "Interactive preview";

  useEffect(() => {
    if (isTooLarge || !box.current) return;
    const watch = new IntersectionObserver(([one]) => one.isIntersecting && run(id));
    watch.observe(box.current);
    return () => {
      watch.disconnect();
      end(id);
    };
  }, [id, isTooLarge]);
  // What an ended page still waits for reaches nobody.
  useEffect(() => {
    if (!isRunning) setWaiting([]);
  }, [isRunning]);

  const place = (words: string, isAppended = false) =>
    putDraftOf(sessionId, editDraft(draftOf(sessionId), ({ prompt }) => ({ prompt: isAppended ? appended(prompt, words) : words })));

  const onAsked = async (asked: Exclude<Asked, { do: "answer" }>, reply: Reply) => {
    if (asked.do === "open") return setLink(asked);
    if (asked.do === "draft") {
      if (readDraft(draftOf(sessionId)).prompt.trim()) setDraft(asked.text);
      else place(asked.text);
      return;
    }
    const key = Date.now() + Math.random();
    setProblem(null);
    setWaiting((all) => [...all, { key, tool: asked.tool }]);
    const refuse = (words: string) => {
      setProblem(words);
      if (asked.id !== null) reply(errorReply(asked.id, -32001, words));
    };
    try {
      const { status, output } = await api.callMcpApp({ session: sessionId, server: asked.server, uri: app!.uri, tool: asked.tool, arguments: asked.arguments });
      if (status === "rejected") refuse(output);
      else if (asked.id !== null) reply(resultReply(asked.id, { content: [{ type: "text", text: output }], isError: status !== "completed" }));
    } catch (error) {
      refuse(wordsOf(error));
    } finally {
      setWaiting((all) => all.filter((one) => one.key !== key));
    }
  };

  let body: ReactNode;
  if (isTooLarge) body = <p className="is-bad">Preview exceeds the 256 KB limit.</p>;
  else if (isRefused) body = <p className="is-bad">{Docs.couldNotOpenFile}</p>;
  else if (!isRunning) body = <Quiet onClick={() => run(id)}>Show preview</Quiet>;
  else body = <SandboxFrame html={html} rules={rules} title={name} height={isLarge ? 720 : 480} rights={app?.rights} onAsked={(asked, reply) => void onAsked(asked, reply)} onProblem={() => setIsRefused(true)} />;
  return (
    <div ref={box} className="talk-sandbox">
      <Rule />
      <header>
        <div>
          <strong title={name}>{name}</strong>
          <small>No network, no file access</small>
        </div>
        {!isTooLarge && !isRefused && (
          <HGIconButton icon={isLarge ? "shrink" : "expand"} size={16} label={isLarge ? "Collapse" : "Expand"} onClick={() => { run(id); setIsLarge(!isLarge); }} />
        )}
      </header>
      {waiting.map((one) => <p key={one.key} role="status">Waiting for approval: {one.tool}</p>)}
      {problem && <p className="is-bad" role="alert">{problem}</p>}
      {body}
      <Rule />
      <OpenLinkSheet link={link} onClose={() => setLink(null)} />
      {draft !== null && (
        <DraftSheet
          onReplace={() => { place(draft); setDraft(null); }}
          onAppend={() => { place(draft, true); setDraft(null); }}
          onClose={() => setDraft(null)}
        />
      )}
    </div>
  );
}

interface Found {
  html: string;
  rules: string | null;
  title: string;
  server: string;
  tools: string[];
}

/** The page of a tool that an answer names. The helper knows it, and what it may call. */
export function ReferenceCard({ reference }: { reference: AppReference }) {
  const { sessionId } = useContext(AroundContext);
  const mode = useApp(({ sessions, details }) => (sessions.find((one) => one.id === sessionId) ?? details[sessionId]?.session)?.agent_mode ?? "agent");
  const [found, setFound] = useState<Found | "none" | null>(sessionId ? null : "none");
  const [turn, setTurn] = useState(0);
  const { server, uri } = reference;
  useEffect(() => {
    if (!sessionId) return;
    let isOver = false;
    setFound(null);
    api.getMcpApp(server, uri, sessionId).then(
      (page) => {
        if (isOver) return;
        const words = (value: unknown) => (typeof value === "string" ? value.trim() : "");
        setFound({
          html: typeof page.html === "string" ? page.html : "",
          rules: words(page.csp) || null,
          title: words(page.title),
          server: words(page.server_id),
          tools: (Array.isArray(page.allowed_tools) ? page.allowed_tools : []).map(words).filter(Boolean),
        });
      },
      () => !isOver && setFound("none")
    );
    return () => {
      isOver = true;
    };
  }, [sessionId, server, uri, turn]);

  if (found && found !== "none") {
    const rights = { server: found.server, tools: found.tools, mode };
    return <AppCard title={found.title || reference.title} html={found.html} rules={found.rules} app={found.server ? { uri, rights } : undefined} />;
  }
  return (
    <div className="talk-sandbox">
      <Rule />
      {found ? (
        <>
          <strong>{reference.title ?? "Interactive preview"}</strong>
          <p>{Docs.couldNotOpenFile}</p>
          {sessionId && <Quiet tone="ink" onClick={() => setTurn(turn + 1)}>{Docs.tryAgain}</Quiet>}
        </>
      ) : (
        <LoadingPreview />
      )}
      <Rule />
    </div>
  );
}
