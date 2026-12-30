import { useEffect, useState } from "react";
import { openExternalUrl } from "../../../api/client";
import { number, shortTime } from "../../../model/words";
import { showThisPc } from "../../../state/window";
import { StatusMark } from "../../Icons";
import { MacLabel, Pill, ProblemLine, Quiet, Rule, Segments, SwitchRow } from "../../mac";
import { TopBar } from "../../TopBar";
import { BackLink, PcColumn } from "../parts";
import { COMMAND_WARNING } from "./AddServerSheet";
import { leavesOrigin, sameForm, serverChanges, serverForm, serverProblem, signInAddress, withEnvKeys, type ServerForm } from "./forms";
import { bytes, canSignIn, markOf, offersRetry, serverLine, type Server, type Tool, type Trust } from "./model";
import { FieldLabel, LOOKING, NoteBox, PageMessage, PathLine, ProjectField, SCOPES, TextField, TurningArc, useDetail } from "./parts";
import {
  UPDATE, cancelSignIn, dismissServerProblem, loadServer, removeServer, retryServer, saveServerKey, serverOf, signIn, stopServer, tools, updateServer, useTools, useToolsPage,
} from "./store";

const TRUST = [{ value: "ask", title: "Ask" }, { value: "allow", title: "Allow" }, { value: "blocked", title: "Block" }] as const;
const back = () => showThisPc("tools");

export function ToolServerPage({ id }: { id: string }) {
  return <ServerPage key={id} id={id} />;
}

function ServerPage({ id }: { id: string }) {
  useToolsPage();
  useDetail(() => void loadServer(id), back);
  const server = useTools((state) => serverOf(state, id));
  const isLoaded = useTools((state) => id in state.servers);
  const problem = useTools((state) => state.serverProblems[id]);
  const isMissing = useTools((state) => state.missing[`server:${id}`] === true);
  const isBusy = useTools((state) => state.saving[`server:${id}`] === true);
  const isSupported = useTools((state) => state.isSupported);
  const isReachable = useTools((state) => state.isReachable);
  const [form, setForm] = useState<ServerForm | null>(null);
  const [synced, setSynced] = useState<ServerForm | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const hasEdits = form !== null && synced !== null && !sameForm(form, synced);
  const isOff = !isReachable || isBusy;

  const sync = (from: Server) => {
    const next = serverForm(from);
    setForm(next);
    setSynced(next);
  };
  // What somebody is typing stays, whatever the helper says meanwhile.
  useEffect(() => {
    if (server && isLoaded && !hasEdits) sync(server);
  }, [server, isLoaded]);

  const save = async () => {
    if (!server || !form) return;
    const wrong = serverProblem(form);
    if (wrong) return setFormError(wrong);
    const patch = serverChanges(form, server);
    const answer = patch ? await updateServer(id, patch) : null;
    setFormError(answer?.problem ?? null);
    const now = serverOf(tools.get(), id);
    if (now && answer?.isDone !== false) sync(now);
  };

  if (!server || !isSupported || isMissing) {
    return (
      <div className="hg-column-page">
        <TopBar><BackLink title="Tools" onClick={back} /></TopBar>
        {!isSupported ? <PageMessage>{UPDATE}</PageMessage>
          : isMissing ? <PageMessage>This server is no longer available.</PageMessage>
          : problem ? <PageMessage>{problem}</PageMessage>
          : <PageMessage isLooking>{LOOKING}</PageMessage>}
      </div>
    );
  }

  const needsSignIn =
    canSignIn(server) && (server.state === "sign_in_needed" || (!server.hasSecret && server.state !== "ready" && server.state !== "signing_in"));
  const primary = !isReachable ? null : needsSignIn ? "signIn" : offersRetry(server) ? "retry" : isLoaded && hasEdits ? "save" : null;
  const endpoint = server.transport === "stdio" ? server.command : server.url;
  const isRunning = server.transport === "stdio" && (server.process !== null || server.state === "ready" || server.state === "connecting");

  return (
    <div className="hg-column-page">
      <TopBar>
        <BackLink title="Tools" onClick={back} />
        <span className="pt-bar-title" data-tauri-drag-region />
        {primary === "signIn" && <Pill filled disabled={isBusy} onClick={() => void signIn(id)}>Sign in</Pill>}
        {primary === "retry" && <Pill filled disabled={isBusy} onClick={() => void retryServer(id)}>Retry</Pill>}
        {primary === "save" && <Pill filled disabled={isBusy} onClick={() => void save()}>Save</Pill>}
      </TopBar>
      <PcColumn width={640} className={`pt-detail ${isReachable ? "" : "pt-cached"}`}>
        <header className="pt-head">
          <h1 className="mac-title">{server.name}</h1>
          <p className="pt-status">
            <Mark server={server} />
            {serverLine(server)}
          </p>
          {endpoint && <PathLine text={endpoint} />}
          {server.agentCount !== null && <p className="pt-note">Used by {server.agentCount} of 4 agents</p>}
          <SignInState server={server} isOff={isOff} />
          {(problem ?? server.lastError) && <ProblemLine text={problem ?? server.lastError!} onClose={problem ? () => dismissServerProblem(id) : undefined} />}
          {server.hasTooManyTools && <NoteBox>This server lists more than 64 tools. Only the first 64 are loaded here.</NoteBox>}
        </header>

        <SwitchRow title="Enable" isOn={server.enabled} disabled={isOff} onChange={(enabled) => void updateServer(id, { enabled })} />

        {isLoaded && form ? (
          <section className="pt-block is-wide">
            <MacLabel>Details</MacLabel>
            <Details server={server} form={form} isOff={isOff} onChange={(patch) => setForm({ ...form, ...patch })} />
            {formError && <p className="pt-error" role="alert">{formError}</p>}
            {hasEdits && primary !== "save" && <Quiet row tone="accent" disabled={isOff} onClick={() => void save()}>Save</Quiet>}
          </section>
        ) : (
          isReachable && !problem && (
            <p className="pt-block pt-looking" role="status">
              <TurningArc size={13} />
              {LOOKING}
            </p>
          )
        )}

        <SignInSection
          server={server}
          isLoaded={isLoaded}
          isOff={isOff}
          offersSignIn={primary !== "signIn"}
          onVariable={(name) => {
            if (!form || !synced) return;
            const [next, base] = withEnvKeys(form, synced, [...(serverOf(tools.get(), id)?.envKeys ?? []), name]);
            setForm(next);
            setSynced(base);
          }}
        />

        {isRunning && (
          <section className="pt-block is-tight">
            <MacLabel>Running process</MacLabel>
            <div className="pt-process">
              <div>
                {server.process?.pid != null && <p className="pt-mono">PID {server.process.pid}</p>}
                {server.process?.rss != null && server.process.rss > 0 && <p className="pt-note">{bytes(server.process.rss, 1024)}</p>}
                {server.process?.startedAt && <p className="pt-note is-dim">{shortTime(server.process.startedAt)}</p>}
              </div>
              <Pill small icon="stop" disabled={isOff} onClick={() => void stopServer(id)}>Stop</Pill>
            </div>
          </section>
        )}

        <section className="pt-block is-tight">
          <MacLabel trailing={server.tools.length ? number(server.tools.length) : null}>Tools</MacLabel>
          {server.tools.length ? (
            <div>
              {server.tools.map((tool) => (
                <ToolRow key={tool.name} tool={tool} isOff={isOff} onTrust={(mode) => void updateServer(id, { tool_policies: { [tool.name]: { mode } } })} />
              ))}
              <Rule />
            </div>
          ) : (
            <p className="pt-none">No tools reported yet</p>
          )}
        </section>

        <footer className="pt-block pt-foot">
          {primary !== "retry" && <Quiet row tone="accent" disabled={isOff} onClick={() => void retryServer(id)}>Retry</Quiet>}
          <Quiet row tone="bad" disabled={isOff} onClick={() => void removeServer(id).then(({ isDone }) => isDone && back())}>Remove</Quiet>
        </footer>
      </PcColumn>
    </div>
  );
}

function Mark({ server }: { server: Server }) {
  const mark = markOf(server);
  return mark && <StatusMark kind={mark} size={12} />;
}

function SignInState({ server, isOff }: { server: Server; isOff: boolean }) {
  if (server.state === "signing_in") {
    const page = signInAddress(server.signIn?.link);
    return (
      <div className="pt-signing-in">
        <p className="pt-looking" role="status">
          <TurningArc size={13} />
          <span>{server.signIn?.line ?? "Waiting for sign-in"}</span>
          <Quiet row disabled={isOff} onClick={() => void cancelSignIn(server.id)}>Cancel</Quiet>
        </p>
        {page && <Quiet row tone="accent" onClick={() => void openExternalUrl(page)}>Open sign-in page</Quiet>}
      </div>
    );
  }
  return server.signIn?.state === "failed" ? <p className="pt-error">{server.signIn.line ?? "Sign-in failed"}</p> : null;
}

function Details({ server, form, isOff, onChange }: { server: Server; form: ServerForm; isOff: boolean; onChange: (patch: Partial<ServerForm>) => void }) {
  const field = (label: string, key: "url" | "command" | "args" | "envKeys" | "timeout", placeholder: string) => (
    <TextField label={label} placeholder={placeholder} value={form[key]} disabled={isOff} onChange={(value) => onChange({ [key]: value })} />
  );
  return (
    <>
      <div className="pt-choice is-wide">
        <FieldLabel>Scope</FieldLabel>
        <Segments label="Scope" height={30} disabled={isOff} options={SCOPES} value={form.scope} onChange={(scope) => onChange({ scope })} />
      </div>
      {form.scope === "project" && <ProjectField form={form} disabled={isOff} onChange={(project) => onChange({ project })} />}
      {server.transport === "http" && (
        <>
          {field("Address", "url", "https://mcp.example.com/mcp")}
          {server.hasSecret && leavesOrigin(server.url, form.url) && <NoteBox>Changing this address deletes the saved key.</NoteBox>}
        </>
      )}
      {server.transport === "stdio" && (
        <>
          <NoteBox>{COMMAND_WARNING}</NoteBox>
          {field("Command", "command", "npx")}
          {field("Arguments", "args", "-y server-package")}
          {field("Environment variables", "envKeys", "One name per line")}
        </>
      )}
      {field("Timeout (seconds)", "timeout", "30")}
    </>
  );
}

/** A value is only ever sent. Nothing shows it again. */
function SignInSection({ server, isLoaded, isOff, offersSignIn, onVariable }: { server: Server; isLoaded: boolean; isOff: boolean; offersSignIn: boolean; onVariable: (name: string) => void }) {
  const isVariable = server.transport === "stdio";
  const [name, setName] = useState<string | null>(null);
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const usual = !isLoaded ? "" : isVariable ? (server.envKeys[0] ?? "") : (server.headerName ?? "Authorization");
  const target = (name ?? usual).trim();

  const save = async () => {
    if (!value) return;
    if (!target) return setError(isVariable ? "Enter a variable name." : "Enter a header name.");
    setValue("");
    setIsSaving(true);
    const { isDone, problem } = await saveServerKey(server.id, isVariable, target, value);
    setIsSaving(false);
    setError(problem);
    if (isDone && isVariable) onVariable(target);
  };

  return (
    <section className="pt-block">
      <MacLabel trailing={<span className="pt-note">{server.hasSecret ? "Saved" : "Not set"}</span>}>Sign-in</MacLabel>
      {server.authKind === "oauth" ? (
        offersSignIn && server.state !== "signing_in" && canSignIn(server) && (
          <Quiet row tone="accent" disabled={isOff} onClick={() => void signIn(server.id)}>Sign in</Quiet>
        )
      ) : (
        server.transport !== "unknown" && (
          <form
            className="pt-secret"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <TextField
              label={isVariable ? "Variable name" : "Header name"}
              placeholder={isVariable ? "API_TOKEN" : "Authorization"}
              value={name ?? usual}
              disabled={isOff}
              onChange={setName}
            />
            <div className="pt-beside">
              <TextField label="Sign-in" isLabeled={false} className="is-key" type="password" autoComplete="new-password" placeholder="Paste value" value={value} onChange={setValue} />
              <Quiet row tone="accent" type="submit" disabled={isOff || isSaving || !value}>Save</Quiet>
            </div>
          </form>
        )
      )}
      {error && <p className="pt-error" role="alert">{error}</p>}
    </section>
  );
}

function ToolRow({ tool, isOff, onTrust }: { tool: Tool; isOff: boolean; onTrust: (mode: Trust) => void }) {
  return (
    <div className="pt-tool">
      <div>
        <span className="pt-mono" title={tool.name}>{tool.name}</span>
        {tool.claimsReadOnly && <span className="pt-note is-dim">Server claims read-only</span>}
      </div>
      {tool.description && <p className="pt-note">{tool.description}</p>}
      {tool.schemaChanged && <p className="pt-error">This tool changed since you allowed it. Review before allowing again.</p>}
      <Segments label={tool.name} options={TRUST} value={tool.mode} disabled={isOff} onChange={(mode) => mode !== tool.mode && onTrust(mode)} />
    </div>
  );
}
