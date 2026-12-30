import { useCallback, useEffect, useState } from "react";
import { api, openExternalUrl } from "../../api/client";
import { app, refresh, useApp } from "../../state/app";
import { ChoiceRow, MacLabel, Pill, ProblemLine, Quiet, Rule } from "../mac";
import { confirmed, type SureCall } from "../SureModal";
import { FormSheet, Line } from "./forms";
import { useEvery } from "./helper";
import { CopyButton, HelperNotice, Marked, Note, Said, Waits } from "./parts";
import { ProjectTaskTool } from "./ProjectTaskTool";
import { abilitiesOf, changesOrigin, inOrder, isConnected as isSignedIn, isWaiting, ORIGIN_CHANGE, plainAddress, saidBy, serverAddress, stateOf, type TaskTool } from "./taskTools";

const AUTH_NOTE = "Uses the tool’s own sign-in, or a scoped key saved in Windows Credential Manager. Hypergravity never sees your password.";

export function TrackersTab() {
  const isConnected = useApp((state) => state.isConnected);
  const lastError = useApp((state) => state.connection?.lastError);
  const projects = useApp((state) => state.projects);
  const [tools, setTools] = useState<TaskTool[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);

  const load = useCallback(async (isSilent = false) => {
    try {
      setTools((await api.listHosts()) as TaskTool[]);
      setProblem(null);
    } catch (error) {
      if (!isSilent) setProblem(saidBy(error));
    }
  }, []);
  useEffect(() => {
    if (isConnected) void load();
  }, [isConnected, load]);
  useEvery(isConnected && tools?.some(isWaiting) ? 2000 : null, () => load(true));

  const all = inOrder(tools ?? []);
  const groups = [
    { title: "Connected", tools: all.filter(isSignedIn) },
    { title: "Available", tools: all.filter((tool) => !isSignedIn(tool)) },
  ].filter((group) => group.tools.length > 0);
  const project = projects.find(({ path }) => path === chosen) ?? projects[0];

  return (
    <>
      {!isConnected && lastError && <HelperNotice text={lastError} />}
      <MacLabel>Task tools</MacLabel>
      <Note style={{ padding: "6px 0 12px" }}>{AUTH_NOTE}</Note>
      {!isConnected ? (
        <div className="set-tools-off">
          <p>Hypergravity is still starting. Try again in a moment.</p>
          <Pill small onClick={() => void refresh()}>Try again</Pill>
        </div>
      ) : (
        <>
          {problem && (
            <div className="set-tools-problem">
              <ProblemLine text={problem} onClose={() => setProblem(null)} />
              <Pill small onClick={() => void load()}>Try again</Pill>
            </div>
          )}
          {!tools && !problem && (
            <div className="set-tools-wait" role="status">
              <Waits />
              Checking sign-in status
            </div>
          )}
          {tools?.length === 0 && <Said>No task tools connected</Said>}
          {groups.map((group, index) => (
            <section key={group.title}>
              <MacLabel style={{ padding: `${index ? 20 : 4}px 0 6px` }}>{group.title}</MacLabel>
              {group.tools.map((tool) => (
                <ToolRow key={tool.id} tool={tool} onChange={(next) => setTools((now) => (now ?? []).map((one) => (one.id === next.id ? next : one)))} reload={() => load(true)} />
              ))}
              <Rule />
            </section>
          ))}
          <MacLabel style={{ padding: "28px 0 6px" }}>Task tool for each project</MacLabel>
          {project ? (
            <>
              <div role="radiogroup" aria-label="Task tool for each project">
                {projects.map(({ path, name }, index) => (
                  <ChoiceRow key={path} title={name} note={path} isOn={path === project.path} rule={index > 0} onChoose={() => setChosen(path)} />
                ))}
              </div>
              <Rule />
              <ProjectTaskTool key={project.path} path={project.path} tools={all} onOriginChange={() => load(true)} />
            </>
          ) : (
            <Said>No projects yet. Open a folder in Hypergravity to choose its task tool.</Said>
          )}
        </>
      )}
    </>
  );
}

function ToolRow({ tool, onChange, reload }: { tool: TaskTool; onChange: (tool: TaskTool) => void; reload: () => Promise<void> }) {
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const signIn = tool.sign_in;
  const hasFailed = signIn?.state === "failed";
  const url = plainAddress(tool.url);
  const path = `/api/hosts/${encodeURIComponent(tool.id)}`;

  const act = async (work: () => Promise<TaskTool | undefined>) => {
    setIsBusy(true);
    setProblem(null);
    try {
      const next = await work();
      if (next) onChange(next);
      else await reload();
    } catch (error) {
      setProblem(saidBy(error));
    }
    setIsBusy(false);
  };
  const enter = () => act(() => api.signInHost(tool.id) as Promise<TaskTool>);
  const leave = () => {
    const check: SureCall = { method: "DELETE", path: `${path}/sign-in` };
    return act(() => confirmed({ title: `Sign out of ${tool.name}?`, confirmLabel: "Sign out", check }, (code) => api.cancelHostSignIn(tool.id, code) as Promise<TaskTool>));
  };
  const forgetKey = (title: string, confirmLabel: string) =>
    act(async () => {
      const check: SureCall = { method: "POST", path: `${path}/token`, body: { clear: true } };
      await confirmed({ title, confirmLabel, destructive: true, check }, (code) => api.saveHostToken(tool.id, { clear: true }, code));
      return undefined;
    });

  return (
    <article className="set-tool">
      <header>
        <h4 title={tool.name}>{tool.name}</h4>
        <span className={tool.auth_state === "error" ? "is-bad" : undefined}>{stateOf(tool)}</span>
      </header>
      {abilitiesOf(tool) && <Note>{abilitiesOf(tool)}</Note>}
      {url && <p className="set-tool-code" title={url}>{url}</p>}
      {signIn && !hasFailed ? (
        <>
          {signIn.line && <Note><Marked text={signIn.line} /></Note>}
          {signIn.code && <p className="set-setup-code" aria-label={`Sign-in code: ${[...signIn.code].join(" ")}`}>{signIn.code}</p>}
          <div className="set-tool-acts">
            {signIn.link?.startsWith("https://") && <Pill small onClick={() => void openExternalUrl(signIn.link!)}>Open sign-in page</Pill>}
            {signIn.code && <CopyButton title="Copy code" text={signIn.code} tone="ink" hasIcon />}
            <Quiet disabled={isBusy} onClick={() => void leave()}>Cancel</Quiet>
          </div>
        </>
      ) : (
        <>
          {(problem ?? (hasFailed && signIn?.line)) && (
            <ProblemLine
              text={problem ?? signIn?.line ?? ""}
              onClose={() => {
                setProblem(null);
                if (hasFailed) onChange({ ...tool, sign_in: null });
              }}
            />
          )}
          <div className="set-tool-acts">
            {tool.auth_kind === "token" ? (
              <>
                <Pill small disabled={isBusy} onClick={() => setIsSaving(true)}>Save key</Pill>
                {tool.has_token && <Quiet tone="bad" disabled={isBusy} onClick={() => void forgetKey(`Remove saved key for ${tool.name}?`, "Remove key")}>Remove key</Quiet>}
              </>
            ) : isSignedIn(tool) ? (
              <Quiet disabled={isBusy} onClick={() => void (tool.auth_kind === "oauth" ? forgetKey(`Sign out of ${tool.name}?`, "Sign out") : leave())}>Sign out</Quiet>
            ) : (
              <>
                {tool.auth_state !== "unavailable" && <Pill small disabled={isBusy} onClick={() => void enter()}>Sign in</Pill>}
                {tool.auth_kind === "cli" && tool.sign_in_command && <CopyButton title="Copy command" text={tool.sign_in_command} hasIcon />}
              </>
            )}
          </div>
          {tool.auth_kind === "cli" && tool.auth_state === "unavailable" && tool.sign_in_command && <p className="set-tool-code is-whole">{tool.sign_in_command}</p>}
        </>
      )}
      {isSaving && <KeySheet tool={tool} onSaved={reload} onClose={() => setIsSaving(false)} />}
    </article>
  );
}

function KeySheet({ tool, onSaved, onClose }: { tool: TaskTool; onSaved: () => Promise<void>; onClose: () => void }) {
  const [token, setToken] = useState("");
  const [account, setAccount] = useState(tool.account ?? "");
  const [address, setAddress] = useState(plainAddress(tool.url) ?? "");
  const losesKey = Boolean(address.trim()) && (tool.has_token || isSignedIn(tool)) && changesOrigin(tool.url, address);
  return (
    <FormSheet
      title={tool.name}
      note={AUTH_NOTE}
      width={460}
      save="Save key"
      saving="Saving"
      onClose={onClose}
      onSave={async () => {
        if (!app.get().isConnected) return "Hypergravity is still starting. Try again in a moment.";
        if (!token.trim()) return "Enter a key to save.";
        const url = address.trim() ? serverAddress(address) : null;
        if (address.trim() && !url) return "Enter an HTTPS address without a key or query.";
        try {
          await api.saveHostToken(tool.id, { token: token.trim(), ...(account.trim() && { account: account.trim() }), ...(url && { url }) });
        } catch (error) {
          return saidBy(error);
        }
        await onSaved();
      }}
    >
      <Line title="Scoped key" placeholder={tool.has_token ? "Enter a new key to replace the saved one" : "Paste scoped key"} value={token} onChange={setToken} mono secret isFirst />
      <Line title="Account (optional)" value={account} onChange={setAccount} />
      <Line title="Server address (optional)" placeholder="https://tracker.example.com" value={address} onChange={setAddress} mono />
      {losesKey && <Note tone="bad">{ORIGIN_CHANGE}</Note>}
    </FormSheet>
  );
}
