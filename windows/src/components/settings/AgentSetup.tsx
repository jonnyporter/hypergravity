import { FitAddon } from "@xterm/addon-fit";
import { Terminal } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import { useEffect, useRef, useState } from "react";
import { api, openExternalUrl } from "../../api/client";
import { ManagedSocket } from "../../api/ws";
import { wordsOf } from "../../state/app";
import type { TerminalRecord } from "../../types/hypergravity";
import { Pill, Quiet } from "../mac";
import { confirmed } from "../SureModal";
import { CopyButton, Marked, Waits } from "./parts";
import { agentName, type Agent } from "./wire";

type Ended = TerminalRecord & { exit_code?: number | null };

/** Why it cannot be chosen, with what helps on this PC. */
function problemOf(agent: Agent): string {
  const name = agentName(agent);
  if (agent.state === "signed_out" && canAnswer(agent)) return `${name} isn’t signed in on your computer.`;
  if (agent.detail) return agent.detail;
  if (agent.state === "signed_out") return agent.command && !canSignIn(agent) ? `Not signed in to ${name}. Run \`${agent.command}\` in a terminal.` : `${name} isn’t signed in on your computer.`;
  if (agent.state === "checking") return `Checking ${name}`;
  if (agent.state === "missing") return `${name} isn’t installed on your computer.`;
  if (agent.state === "too_old") return `${name} is too old for Hypergravity. Update it on your computer.`;
  return `${name} isn’t responding.`;
}

/** The helper calls the app beside it "mac", on every system. */
const HERE = "mac";
const canSignIn = (agent: Agent) => agent.sign_in_on?.includes(HERE) === true;
const canAnswer = (agent: Agent) => agent.sign_in_asks === true && !canSignIn(agent) && !agent.place_id;
const secure = (link?: string | null) => (link?.startsWith("https://") ? link : null);

/** The sign-in of an agent that asks questions of its own. Its program runs on this PC, and nothing of the answers is kept. */
function SignInQuestions({ agent, lookAgain, onEnd }: { agent: Agent; lookAgain: () => Promise<void>; onEnd: (why?: string) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const opened = useRef<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [isOpen, setIsOpen] = useState(false);
  const [hasFailed, setHasFailed] = useState(false);
  const latest = useRef({ lookAgain, onEnd });
  latest.current = { lookAgain, onEnd };

  useEffect(() => {
    let isOver = false;
    let close = () => {};
    void api.signInAgentTerminal(agent.id).then(
      ({ id }) => {
        if (isOver || !box.current) return;
        opened.current = id;
        setIsOpen(true);
        const look = getComputedStyle(document.documentElement);
        const color = (name: string) => look.getPropertyValue(name).trim();
        const terminal = new Terminal({
          cursorBlink: true,
          fontFamily: color("--font-mono"),
          fontSize: 12.5,
          theme: { background: color("--hg-code"), foreground: color("--hg-ink"), cursor: color("--hg-accent"), selectionBackground: color("--hg-accent-soft") },
        });
        const fit = new FitAddon();
        terminal.loadAddon(fit);
        terminal.open(box.current);
        terminal.textarea?.setAttribute("aria-label", `Sign in, ${agentName(agent)}`);
        fit.fit();
        const socket = new ManagedSocket(
          { kind: "terminal", id },
          {
            onOpen: () => {
              socket.sendJson({ type: "resize", cols: terminal.cols, rows: terminal.rows });
              terminal.focus();
            },
            onMessage: (raw) => {
              const frame = JSON.parse(raw) as { type?: string; data?: string; code?: number | null };
              if (frame.type === "output" && frame.data) terminal.write(Uint8Array.from(atob(frame.data), (letter) => letter.charCodeAt(0)));
              if (frame.type !== "exit") return;
              opened.current = null;
              if (frame.code === 0) void latest.current.lookAgain().then(() => latest.current.onEnd());
              else setHasFailed(true);
            },
          },
          false
        );
        const typed = terminal.onData((text) => {
          const bytes = new TextEncoder().encode(text);
          socket.sendJson({ type: "input", data: btoa(String.fromCharCode(...bytes)) });
        });
        close = () => {
          typed.dispose();
          socket.close();
          terminal.dispose();
        };
      },
      (error) => !isOver && latest.current.onEnd(wordsOf(error))
    );
    return () => {
      isOver = true;
      close();
    };
  }, [agent.id, attempt]);

  const stop = () => {
    if (opened.current) void api.closeTerminal(opened.current).catch(() => {});
    onEnd();
  };
  return (
    <>
      {!isOpen && <Waits />}
      <div ref={box} className="set-questions" hidden={!isOpen} />
      <div className="set-agent-acts">
        {hasFailed && (
          <Pill
            small
            onClick={() => {
              setHasFailed(false);
              setIsOpen(false);
              setAttempt((now) => now + 1);
            }}
          >
            Try again
          </Pill>
        )}
        <Quiet onClick={stop}>{hasFailed ? "Dismiss" : "Cancel"}</Quiet>
      </div>
    </>
  );
}

/** Installs a program or brings it up to date, and shows what the installer says. */
export function AgentProgram({ agent, isUpdate = false, lookAgain }: { agent: Agent; isUpdate?: boolean; lookAgain: () => Promise<void> }) {
  const [isBusy, setIsBusy] = useState(false);
  const [offer, setOffer] = useState<{ latest: string; manager?: string } | null>(null);
  const [said, setSaid] = useState("");
  const [output, setOutput] = useState("");
  const isOver = useRef(false);
  useEffect(() => {
    isOver.current = false;
    return () => void (isOver.current = true);
  }, []);

  const follow = async (tab: TerminalRecord) => {
    while (!isOver.current) {
      const now = (await api.listTerminals(tab.session_id)).find(({ id }) => id === tab.id) as Ended | undefined;
      const log = await api.getTerminalLog(tab.id);
      if ("text" in log) setOutput(log.text.trimEnd());
      if (now?.status !== "running") return;
      await new Promise((resolve) => setTimeout(resolve, 500));
    }
  };
  const run = async () => {
    setIsBusy(true);
    try {
      if (isUpdate && !offer) {
        const release = await api.getAgentUpdate(agent.id);
        if (release.copy) setSaid(`${agent.version ?? ""} → ${release.latest ?? ""}\n${release.copy}`);
        else if (release.latest) {
          setOffer({ latest: release.latest, manager: release.manager });
          setSaid("");
        } else setSaid("No update found");
      } else {
        const verb = isUpdate ? "Update" : "Install";
        const check = { method: "POST", path: `/api/agents/${encodeURIComponent(agent.id)}/${verb.toLowerCase()}` } as const;
        const tab = await confirmed({ title: `${verb} ${agentName(agent)}?`, confirmLabel: verb, check }, (code) => (isUpdate ? api.updateAgent(agent.id, code) : api.installAgent(agent.id, code)));
        if (tab) {
          setOffer(null);
          setSaid("");
          await follow(tab);
          await lookAgain();
        }
      }
    } catch (error) {
      setSaid(wordsOf(error));
    }
    if (!isOver.current) setIsBusy(false);
  };

  return (
    <div className="set-program">
      {offer && <p className="set-note">{[`${agent.version ?? ""} → ${offer.latest}`, offer.manager].filter(Boolean).join(", ")}</p>}
      <div className="set-agent-acts">
        {isUpdate && !offer ? <Quiet tone="accent" disabled={isBusy} onClick={run}>Check for updates</Quiet> : <Pill small disabled={isBusy} onClick={run}>{isUpdate ? "Update" : "Install"}</Pill>}
        {isBusy && <Waits />}
      </div>
      {said ? <p className="set-note is-said">{said}</p> : output && <pre className="set-code is-log" tabIndex={0} aria-label="Terminal">{output}</pre>}
    </div>
  );
}

interface SetupProps {
  agent: Agent;
  onChange: (agent: Agent) => void;
  lookAgain: () => Promise<void>;
}

/** An agent that cannot work yet: what is wrong and the one thing that helps, or how far signing in to it is. */
export function AgentSetup({ agent, onChange, lookAgain }: SetupProps) {
  const [refusal, setRefusal] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const [isAnswering, setIsAnswering] = useState(false);
  useEffect(() => setRefusal(null), [agent.state]);

  const run = async (call: () => Promise<void>) => {
    setIsBusy(true);
    setRefusal(null);
    try {
      await call();
    } catch (error) {
      setRefusal(wordsOf(error));
    }
    setIsBusy(false);
  };
  const signIn = () => run(async () => onChange((await api.signInAgent(agent.id, HERE)) as unknown as Agent));
  const stop = () => run(async () => onChange((await api.signOutAgent(agent.id)) as unknown as Agent));

  const signing = agent.sign_in;
  const hasFailed = signing?.state === "failed";
  const isElsewhere = signing && !hasFailed && signing.on && signing.on !== HERE;
  const words = refusal ?? (isElsewhere ? "Signing in on your iPhone. Finish there, or cancel and start here." : signing?.line) ?? problemOf(agent);

  let help = null;
  if (agent.state === "signed_out" && canSignIn(agent)) help = <Pill small disabled={isBusy} onClick={signIn}>Sign in</Pill>;
  else if (agent.state === "signed_out" && canAnswer(agent)) help = <Pill small onClick={() => setIsAnswering(true)}>Sign in</Pill>;
  else if ((agent.state === "signed_out" || agent.state === "too_old") && agent.command)
    help = (
      <>
        {!words.includes(agent.command) && <pre className="set-code">{agent.command}</pre>}
        <CopyButton isPill title="Copy command" text={agent.command} />
      </>
    );
  else if ((agent.state === "missing" || agent.state === "too_old") && secure(agent.install?.page))
    help = <Pill small icon="outside" onClick={() => void openExternalUrl(agent.install!.page!)}>Open website</Pill>;
  else if (!agent.sign_in_on && agent.state !== "checking") help = <Pill small disabled={isBusy} onClick={() => run(lookAgain)}>{isBusy ? "Checking" : "Check again"}</Pill>;

  return (
    <div className="set-setup">
      <p className="set-setup-said"><Marked text={words} /></p>
      {signing ? (
        <>
          {!hasFailed && !isElsewhere && signing.code && (
            <p className="set-setup-code" role="img" aria-label={`Sign-in code ${[...signing.code].join(" ")}`}>{signing.code}</p>
          )}
          <div className="set-agent-acts">
            {hasFailed && canSignIn(agent) && <Pill small disabled={isBusy} onClick={signIn}>Sign in</Pill>}
            {!hasFailed && !isElsewhere && secure(signing.link) && <Pill small onClick={() => void openExternalUrl(signing.link!)}>Open sign-in page</Pill>}
            {!hasFailed && !isElsewhere && signing.code && <CopyButton title="Copy code" tone="ink" text={signing.code} />}
            <Quiet disabled={isBusy} onClick={stop}>{hasFailed ? "Dismiss" : "Cancel"}</Quiet>
          </div>
        </>
      ) : isAnswering ? (
        <SignInQuestions
          agent={agent}
          lookAgain={lookAgain}
          onEnd={(why) => {
            setIsAnswering(false);
            setRefusal(why ?? null);
          }}
        />
      ) : agent.kind === "builtin" && agent.state === "missing" && agent.install?.command ? (
        <AgentProgram agent={agent} lookAgain={lookAgain} />
      ) : (
        help
      )}
    </div>
  );
}
