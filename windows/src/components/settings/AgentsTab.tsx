import { useEffect, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { notesOf, planLimits } from "../../model/limits";
import { count } from "../../model/words";
import { app, useApp, wordsOf } from "../../state/app";
import type { AgentInfo } from "../../types/hypergravity";
import { Pill, ProblemLine, Quiet, SwitchRow } from "../mac";
import { confirmed } from "../SureModal";
import { standingOf } from "../pc/workers/words";
import { AccountSheet, EndpointSheet, ProgramSheet } from "./AgentSheets";
import { AgentProgram, AgentSetup } from "./AgentSetup";
import { saidBy } from "./agentForms";
import { isRouteMissing, useAgents } from "./helper";
import { CopyButton, Heading, Marked, Note } from "./parts";
import { agentName, type Agent } from "./wire";

const WITH_ACCOUNTS = ["claude", "codex", "opencode", "kiro", "copilot"];
const OLDER = "Update Hypergravity on your computer to manage accounts, endpoints, and external agents.";

interface External {
  enabled: boolean;
  connected_clients?: number;
  tools?: string[];
  config_snippet?: string | null;
}

/** "Week: 41% used, resets Thu, Dec 31, 8:46 PM", in the order the agent names them. */
function usageOf(agent: Agent): string[] {
  const [row] = agent.usage?.length ? planLimits([agent as unknown as AgentInfo]) : [];
  if (!row) return [];
  const order = agent.usage!.map(({ name }) => name);
  const others = [row.main, ...row.others].sort((one, two) => order.indexOf(one.name) - order.indexOf(two.name));
  return notesOf({ ...row, main: { name: "", amount: "noNumbers", resetsAt: null }, others, asOf: null, lastsUntil: null });
}

function hostOf(address?: string | null): string | null {
  try {
    return address ? new URL(address).hostname : null;
  } catch {
    return null;
  }
}

function Head({ agent, children }: { agent: Agent; children?: ReactNode }) {
  const standing = standingOf(agent);
  return (
    <div className="set-agent-head">
      <h4 title={agentName(agent)}>{agentName(agent)}</h4>
      {standing && <span>{standing}</span>}
      {children}
    </div>
  );
}

interface BlockProps {
  agent: Agent;
  onChange: (agent: Agent) => void;
  lookAgain: () => Promise<void>;
  children?: ReactNode;
}

function AgentBlock({ agent, onChange, lookAgain, children }: BlockProps) {
  const isReady = agent.state === "ready";
  const lines = isReady ? usageOf(agent) : [];
  const notes = isReady ? (agent.notes ?? []) : [];
  const mustUpdate = agent.state === "too_old" && agent.update_command?.trim() && !agent.command?.trim();
  return (
    <>
      <Head agent={agent}>{children}</Head>
      {lines.length + notes.length > 0 && (
        <div className="set-agent-lines">
          {lines.map((line) => <p key={line}>{line}</p>)}
          {notes.map((note) => <p key={note}><Marked text={note} /></p>)}
        </div>
      )}
      {((!isReady && agent.state !== "checking") || agent.sign_in) && <AgentSetup agent={agent} onChange={onChange} lookAgain={lookAgain} />}
      {agent.can_check_update ? (
        <AgentProgram key={agent.version} agent={agent} isUpdate lookAgain={lookAgain} />
      ) : (
        mustUpdate && (
          <div className="set-agent-lines">
            {!agent.detail?.trim() && agent.version && <p><Marked text={`${agentName(agent)} ${agent.version} is older than recommended. Run \`${agent.update_command}\` in a terminal to update.`} /></p>}
            <CopyButton title="Copy command" text={agent.update_command!} />
          </div>
        )
      )}
    </>
  );
}

function EndpointRow({ agent, isLocked, onEdit, onRemove }: { agent: Agent; isLocked: boolean; onEdit: () => void; onRemove: () => void }) {
  const [isTesting, setIsTesting] = useState(false);
  const [result, setResult] = useState<{ text: string; isGood: boolean } | null>(null);
  const test = async () => {
    setIsTesting(true);
    setResult(null);
    try {
      const answer = (await api.testEndpoint(agent.id)) as { ok?: boolean; models?: unknown[]; detail?: string };
      const reason = answer.detail?.trim().replace(/(?<!\.)\.$/, "");
      const failed = `Endpoint test failed${reason ? `: ${reason}` : ""}.`;
      setResult({
        isGood: answer.ok === true,
        text: answer.ok ? (answer.models?.length ? `Connection worked, ${count(answer.models.length, "model")} found.` : "Connection worked.") : agent.has_key ? `${failed} Key stays saved.` : failed,
      });
    } catch (error) {
      setResult({ isGood: false, text: saidBy(error) });
    }
    setIsTesting(false);
  };
  return (
    <div className="set-agent">
      <Head agent={agent} />
      <Note>{[agent.protocol === "anthropic" ? "Anthropic" : "OpenAI", hostOf(agent.base_url)].filter(Boolean).join(", ")}</Note>
      {agent.default_model && <p className="set-agent-model">{agent.default_model}</p>}
      {agent.state !== "ready" && <Note>{agent.detail?.trim() || (agent.state === "checking" ? `Checking ${agent.name}` : `${agent.name} isn’t responding.`)}</Note>}
      {result && <ProblemLine text={result.text} isNote={result.isGood} onClose={() => setResult(null)} />}
      <div className="set-agent-acts">
        <Pill small disabled={isTesting || isLocked} onClick={test}>{isTesting ? "Checking connection" : "Test connection"}</Pill>
        <Quiet tone="accent" disabled={isLocked} onClick={onEdit}>Edit</Quiet>
        <Quiet tone="bad" disabled={isLocked} onClick={onRemove}>Remove</Quiet>
      </div>
    </div>
  );
}

function ExternalAgents() {
  const isConnected = useApp((state) => state.isConnected);
  const [state, setState] = useState<External | null>(null);
  const [isOlder, setIsOlder] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = async () => {
    setIsLoading(true);
    try {
      setState((await api.getExternalMcp()) as External);
      setProblem(null);
    } catch (error) {
      if (isRouteMissing(error)) setIsOlder(true);
      else setProblem(wordsOf(error));
    }
    setIsLoading(false);
  };
  useEffect(() => {
    if (isConnected) void load();
  }, [isConnected]);

  const change = async (call: () => Promise<void>) => {
    setIsBusy(true);
    setProblem(null);
    setNotice(null);
    try {
      await call();
    } catch (error) {
      setProblem(saidBy(error));
    }
    setIsBusy(false);
  };
  const clients = state?.enabled ? (state.connected_clients ?? 0) : 0;
  const snippet = state?.config_snippet?.trim();

  let body;
  if (isOlder) body = <p className="set-agents-none">{OLDER}</p>;
  else if (state)
    body = (
      <div className="set-external">
        <SwitchRow
          rule={false}
          title={state.enabled ? `On, ${count(state.tools?.length ?? 0, "tool")}` : "Off"}
          note={
            state.enabled
              ? "Accepting MCP requests on this computer using a separate access key. Merges always wait for your approval."
              : "Let other agents use MCP to check for clashes, run checks, save checkpoints, ask questions, request merges, update widgets, and follow session events."
          }
          isOn={state.enabled}
          disabled={isBusy}
          onChange={(enabled) =>
            void change(async () => {
              const check = { method: "PATCH", path: "/api/agents/mcp", body: { enabled } } as const;
              const answer = await confirmed({ title: "Change access for external agents?", confirmLabel: "Change access", check }, (code) => api.updateExternalMcp(enabled, code));
              if (answer) setState(answer as External);
            })
          }
        />
        {state.enabled && (
          <>
            {snippet ? <pre className="set-code">{snippet}</pre> : <Note>Turn on external agents to copy the setup.</Note>}
            <div className="set-agent-acts">
              <CopyButton isPill title="Copy setup" text={snippet} disabled={!snippet} />
              <Quiet
                disabled={isBusy}
                onClick={() =>
                  void change(async () => {
                    const check = { method: "POST", path: "/api/agents/mcp/rotate" } as const;
                    const answer = await confirmed({ title: "Reset access key?", confirmLabel: "Replace key", check }, (code) => api.rotateExternalMcp(code));
                    if (answer) setNotice("Access key updated. Copy the setup again if needed.");
                  })
                }
              >
                Reset access key
              </Quiet>
            </div>
          </>
        )}
        {problem ? <ProblemLine text={problem} onClose={() => setProblem(null)} /> : notice && <ProblemLine text={notice} isNote onClose={() => setNotice(null)} />}
      </div>
    );
  else if (!isConnected) body = <p className="set-agents-none">Connect to Hypergravity on your computer to manage external agents.</p>;
  else if (isLoading) body = <p className="set-agents-none">Checking status</p>;
  else
    body = (
      <div className="set-external">
        {problem ? <ProblemLine text={problem} onClose={() => setProblem(null)} /> : <Note>Couldn’t load external agents.</Note>}
        <div><Pill small onClick={() => void load()}>Try again</Pill></div>
      </div>
    );

  return (
    <>
      <Heading trailing={clients > 0 && `${count(clients, "app")} connected`}>External agents</Heading>
      <div className="set-agents">{body}</div>
    </>
  );
}

type Open = { kind: "account"; maker: string } | { kind: "program" } | { kind: "endpoint"; endpoint?: Agent };

/** The agents on this PC, their accounts, and what else may answer or ask. */
export function AgentsTab() {
  const { agents, hasLoaded, reload } = useAgents(true);
  const isConnected = useApp((state) => state.isConnected);
  const [open, setOpen] = useState<Open | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const builtIn = agents.filter((agent) => agent.kind === "builtin");
  const accounts = agents.filter((agent) => agent.kind === "account");
  const orphans = accounts.filter((account) => !builtIn.some(({ id }) => id === account.parent_id));
  const programs = agents.filter((agent) => agent.kind === "acp");
  const endpoints = agents.filter((agent) => agent.kind === "api");

  const put = (changed: AgentInfo) =>
    app.set(({ agents: all }) => ({ agents: all.some(({ id }) => id === changed.id) ? all.map((one) => (one.id === changed.id ? changed : one)) : [...all, changed] }));
  const lookAgain = async () => {
    try {
      app.set({ agents: await api.getAgents({ again: true, in_view: true }) });
    } catch {
      // The list is read again in a moment.
    }
  };
  const remove = async (agent: Agent) => {
    setProblem(null);
    const kinds = {
      account: { path: "accounts", confirmLabel: "Remove account", undoNote: "Sessions stay, and its sign-in folder stays on disk.", call: api.deleteAgentAccount },
      acp: { path: "acp", confirmLabel: "Remove agent", undoNote: "Your sessions won’t be deleted.", call: api.deleteAcpAgent },
      api: { path: "endpoints", confirmLabel: "Remove connection", undoNote: "Its API key is removed from Windows Credential Manager. Sessions stay.", call: api.deleteEndpoint },
    };
    const { path, call, ...words } = kinds[agent.kind as keyof typeof kinds];
    try {
      const question = { title: `Remove ${agentName(agent)}?`, ...words, destructive: true, check: { method: "DELETE", path: `/api/agents/${path}/${encodeURIComponent(agent.id)}` } } as const;
      if (await confirmed(question, (code) => call(agent.id, code))) {
        app.set(({ agents: all }) => ({ agents: all.filter(({ id }) => id !== agent.id) }));
        await reload();
      }
    } catch (error) {
      setProblem(saidBy(error));
    }
  };

  const block = (agent: Agent) => (
    <AgentBlock agent={agent} onChange={(changed) => put(changed as unknown as AgentInfo)} lookAgain={lookAgain}>
      {agent.kind !== "builtin" && <Quiet tone="bad" disabled={!isConnected} aria-label={`Remove, ${agentName(agent)}`} onClick={() => void remove(agent)}>Remove</Quiet>}
    </AgentBlock>
  );
  const add = (title: string, what: Open) => <Quiet tone="accent" disabled={!isConnected} onClick={() => setOpen(what)}>{title}</Quiet>;
  const sheet = { onClose: () => setOpen(null), onAdded: (agent: AgentInfo) => (put(agent), void reload()) };

  return (
    <>
      {problem && <div style={{ paddingBottom: 16 }}><ProblemLine text={problem} onClose={() => setProblem(null)} /></div>}
      <Heading isFirst>Installed agents</Heading>
      <Note style={{ paddingBottom: 10 }}>Agents run on this computer using your own account and plan. Hypergravity never sees your password.</Note>
      <div className="set-agents">
        {builtIn.map((agent) => {
          const own = accounts.filter(({ parent_id }) => parent_id === agent.id);
          return (
            <section key={agent.id} className="set-agent">
              {block(agent)}
              {own.length > 0 && <div>{own.map((account) => <div key={account.id} className="set-agent is-account">{block(account)}</div>)}</div>}
              {WITH_ACCOUNTS.includes(agent.id) && add("Add account", { kind: "account", maker: agent.id })}
            </section>
          );
        })}
        {orphans.map((account) => <section key={account.id} className="set-agent">{block(account)}</section>)}
        {builtIn.length + orphans.length === 0 && <p className="set-agents-none">{hasLoaded || !isConnected ? "No agents available on your computer." : "Checking status"}</p>}
      </div>

      <Heading trailing={add("Add agent program", { kind: "program" })}>Run an agent program</Heading>
      <div className="set-agents">
        {programs.map((agent) => <section key={agent.id} className="set-agent">{block(agent)}</section>)}
        {!programs.length && <p className="set-agents-none">No custom ACP agents yet.</p>}
      </div>

      <Heading trailing={add("Add model address", { kind: "endpoint" })}>Models by web address</Heading>
      <Note style={{ paddingBottom: 10 }}>API keys stay in Windows Credential Manager. Hypergravity never shows, logs, or passes them to other agents.</Note>
      <div className="set-agents">
        {endpoints.map((agent) => <EndpointRow key={agent.id} agent={agent} isLocked={!isConnected} onEdit={() => setOpen({ kind: "endpoint", endpoint: agent })} onRemove={() => void remove(agent)} />)}
        {!endpoints.length && <p className="set-agents-none">No custom endpoints yet.</p>}
      </div>

      <ExternalAgents />

      {open?.kind === "account" && <AccountSheet kind={open.maker} makers={builtIn.filter(({ id }) => WITH_ACCOUNTS.includes(id))} {...sheet} />}
      {open?.kind === "program" && <ProgramSheet {...sheet} />}
      {open?.kind === "endpoint" && <EndpointSheet endpoint={open.endpoint} {...sheet} />}
    </>
  );
}
